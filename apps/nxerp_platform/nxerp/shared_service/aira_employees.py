"""AIRA HRMS -> shared `employee_ref`: the first linked-product feed. No frappe.

AIRA HRMS is a separate application (not Frappe, not in this repository), so it has no outbox or feed of its own. This module is the
adapter that lives on OUR side: it reads AIRA's read-only employee list over HTTPS and writes it into the shared database through
the same single writer rules as every other source (apply.apply_row: the version rule, tombstones, one transaction with the cursor).

	read every employee (paged, include_inactive=true)  ->  map to the `employee_ref` fields  ->  compare with what is stored
	->  upsert what changed, tombstone what AIRA no longer lists  ->  move the cursor  ->  one commit

Decisions (docs/architecture-isolation/external-sources.md):
- The stamp is `(run time in UTC, run counter)`. AIRA does not send a modified time, so "changed" is decided by comparing the payload
  with the stored row, and only changed rows are written.
- A read that is not complete (a failed page, a missing page count, too many pages) changes nothing: a partial list must never
  look like a delete.
- An empty list, or one that would remove more than half of a non-trivial table, is refused. A broken upstream must not erase the table.
- Only the contract's allow-listed fields are kept. AIRA sends an email and more; they are dropped here, before anything is stored
  (the contract excludes personal email, phone, salary and the rest by design).
- The key is read from a file outside the repository, sent in `X-API-Key`, and never logged or put in an error message.
"""

import http.client
import json
import logging
import re
import ssl
import time
import urllib.parse
from datetime import UTC, datetime

from nxerp.shared import registry
from nxerp.shared_service import apply
from nxerp.shared_service.config import ConfigError, insecure_allowed
from nxerp.shared_service.metrics import Metrics

log = logging.getLogger("nxerp.shared.aira")

SOURCE = "aira_hrms"
ENTITY = "employee_ref"
LIST_PATH = "/api/external/employees/"
PAGE_SIZE = 100  # AIRA's maximum
MAX_PAGES = 50  # 5,000 employees; more means something is wrong, not a bigger company
CONNECT_TIMEOUT = 3
READ_TIMEOUT = 20
MIN_ROWS_FOR_MASS_DELETE_GUARD = 10
DEFAULT_KEY_FILE = "/etc/nxerp-shared/aira.key"
DEFAULT_INTERVAL_SECONDS = 900
KEY_SHAPE = re.compile(r"^[A-Za-z0-9_\-.]{8,200}$")
ID_SHAPE = re.compile(r"^[^\s]{1,140}$")

# The first key present wins (the same names Helpdesk reads in integrations/external/hrms.py).
FIELD_CANDIDATES = {
	"display_name": ("full_name", "employee_name"),
	"department": ("department", "department_name"),
	"designation": ("designation", "designation_name"),
}


class AiraUnavailable(RuntimeError):
	"""Network error, timeout, 5xx, 429 or a body that is not usable: try again later, change nothing."""


class AiraRejected(RuntimeError):
	"""AIRA refused the request (a wrong or revoked key is 401/403): do not retry in a loop."""

	def __init__(self, status: int):
		super().__init__(f"AIRA answered HTTP {status}")
		self.status = status


class UnsafeChange(RuntimeError):
	"""The list read from AIRA would change the table in a way that looks like a fault, not a business change."""


# ---- settings --------------------------------------------------------------------------------------------


class AiraSettings:
	def __init__(self, base_url: str, key_file: str, interval: int = DEFAULT_INTERVAL_SECONDS):
		self.base_url = base_url
		self.key_file = key_file
		self.interval = interval


def settings_from_env(env=None) -> AiraSettings:
	import os

	env = os.environ if env is None else env
	base_url = (env.get("SHARED_AIRA_BASE_URL") or "").strip()
	if not re.match(r"^https?://[^/\s]+/?$", base_url):
		raise ConfigError("SHARED_AIRA_BASE_URL must be http(s)://host[:port] with no path")
	if base_url.startswith("http://") and not insecure_allowed(env):
		raise ConfigError("SHARED_AIRA_BASE_URL is http://: https only (SHARED_ALLOW_INSECURE_FEED=1 is for a throwaway test stack)")
	try:
		interval = int(env.get("SHARED_AIRA_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS))
	except ValueError as exc:
		raise ConfigError("SHARED_AIRA_INTERVAL_SECONDS must be a whole number") from exc
	if interval < 300:
		raise ConfigError("SHARED_AIRA_INTERVAL_SECONDS must be at least 300 (AIRA allows 600 requests an hour)")
	return AiraSettings(base_url.rstrip("/"), env.get("SHARED_AIRA_KEY_FILE", DEFAULT_KEY_FILE), interval)


def read_key(path: str) -> str:
	"""The AIRA API key: the first line of `path`. Never logged."""
	try:
		with open(path, encoding="utf-8") as handle:
			line = handle.readline().strip()
	except OSError as exc:
		raise ConfigError(f"cannot read the AIRA key file: {type(exc).__name__}") from exc
	if not KEY_SHAPE.fullmatch(line):
		raise ConfigError("the AIRA key file must hold one line, the API key, and nothing else")
	return line


# ---- reading AIRA ----------------------------------------------------------------------------------------


class AiraClient:
	def __init__(self, base_url: str, key: str, connect_timeout=CONNECT_TIMEOUT, read_timeout=READ_TIMEOUT):
		parts = urllib.parse.urlsplit(base_url)
		self._https = parts.scheme == "https"
		self._host = parts.hostname
		self._port = parts.port or (443 if self._https else 80)
		self._key = key
		self.connect_timeout = connect_timeout
		self.read_timeout = read_timeout

	def _connection(self):
		if self._https:
			return http.client.HTTPSConnection(
				self._host, self._port, timeout=self.connect_timeout, context=ssl.create_default_context()
			)
		return http.client.HTTPConnection(self._host, self._port, timeout=self.connect_timeout)

	def get_page(self, page: int) -> dict:
		query = urllib.parse.urlencode({"page": page, "page_size": PAGE_SIZE, "include_inactive": "true"})
		conn = self._connection()
		try:
			conn.connect()
			conn.sock.settimeout(self.read_timeout)
			conn.request("GET", f"{LIST_PATH}?{query}", headers={"X-API-Key": self._key, "Accept": "application/json"})
			response = conn.getresponse()
			raw = response.read()
			status = response.status
		except (OSError, http.client.HTTPException) as exc:
			raise AiraUnavailable(f"{type(exc).__name__} talking to AIRA") from exc
		finally:
			conn.close()
		if status >= 500 or status == 429:
			raise AiraUnavailable(f"AIRA answered HTTP {status}")
		if status != 200:
			raise AiraRejected(status)
		try:
			body = json.loads(raw)
		except ValueError as exc:
			raise AiraUnavailable("AIRA answered something that is not JSON") from exc
		return body

	def fetch_all(self) -> list:
		"""Every employee record, active or not, in AIRA's order. Raises unless every page was read."""
		rows, page = [], 1
		while True:
			if page > MAX_PAGES:
				raise AiraUnavailable("AIRA reported more pages than expected")
			body = self.get_page(page)
			data = body.get("data") if isinstance(body, dict) else None
			if not isinstance(data, dict) or not isinstance(data.get("results"), list):
				raise AiraUnavailable("AIRA's answer has no data.results list")
			total_pages = data.get("total_pages")
			if isinstance(total_pages, bool) or not isinstance(total_pages, int) or total_pages < 0:
				raise AiraUnavailable("AIRA's answer has no usable total_pages")
			rows.extend(data["results"])
			if page >= total_pages:
				return rows
			page += 1


# ---- mapping ---------------------------------------------------------------------------------------------


def _first(raw: dict, keys: tuple):
	for key in keys:
		value = raw.get(key)
		if isinstance(value, dict):  # a nested {"name": ...} object
			value = value.get("name")
		if value not in (None, ""):
			return str(value).strip()
	return None


def map_employee(raw, contract: dict | None = None):
	"""(entity_id, payload) for one AIRA record, or None when it cannot be used (no id or no name). Allow-listed fields only."""
	if not isinstance(raw, dict):
		return None
	contract = contract or registry.get_contract(ENTITY)
	sizes = {f["shared"]: f.get("max_length", 140) for f in contract["fields"]}
	entity_id = raw.get("employee_id")
	entity_id = str(entity_id).strip() if entity_id not in (None, "") and not isinstance(entity_id, (dict, list)) else None
	if not entity_id or not ID_SHAPE.fullmatch(entity_id):
		return None
	payload = {field: _first(raw, keys) for field, keys in FIELD_CANDIDATES.items()}
	if not payload["display_name"]:
		return None
	for name, value in payload.items():
		if value is not None and len(value) > sizes[name]:
			payload[name] = value[: sizes[name]]
	payload["manager_employee_id"] = None  # AIRA does not send a manager (docs: external-sources.md)
	payload["active"] = 0 if raw.get("is_active") is False else 1
	return entity_id, payload


def map_all(records: list, contract: dict | None = None) -> tuple:
	"""({entity_id: payload}, rejected_count). A repeated id keeps its last record (AIRA repeats the last page past the end)."""
	mapped, rejected = {}, 0
	for raw in records:
		result = map_employee(raw, contract)
		if result is None:
			rejected += 1
			continue
		mapped[result[0]] = result[1]
	return mapped, rejected


# ---- the sync --------------------------------------------------------------------------------------------


def _now_stamp(clock=time.time) -> str:
	return datetime.fromtimestamp(clock(), UTC).strftime("%Y-%m-%d %H:%M:%S")


def _stored_rows(cur, contract: dict) -> dict:
	columns = ", ".join(f"`{f['shared']}`" for f in contract["fields"])
	cur.execute(
		f"SELECT entity_id, deleted_at, {columns} FROM entity_employee_ref WHERE source_app = %s",  # noqa: S608 (names from the contract)
		(SOURCE,),
	)
	return {row["entity_id"]: row for row in cur.fetchall()}


def sync_employees(conn, records: list, metrics: Metrics | None = None, clock=time.time) -> dict:
	"""Apply one complete read of AIRA's employee list. Returns counts only. Raises UnsafeChange before writing anything unsafe."""
	contract = registry.get_contract(ENTITY)
	if not contract or contract["owner_app"] != SOURCE or contract["status"] != "active":
		raise ConfigError("the employee_ref contract is not an active contract of aira_hrms")
	metrics = metrics or Metrics()
	mapped, rejected = map_all(records, contract)
	result = {"fetched": len(records), "rejected": rejected, "inserted": 0, "updated": 0, "unchanged": 0, "removed": 0}
	if not mapped:
		raise UnsafeChange("AIRA returned no usable employees: nothing was changed")

	with conn.cursor() as cur:
		stored = _stored_rows(cur, contract)
		cursor = apply.get_cursor(cur, SOURCE)
		live_before = {k for k, v in stored.items() if v["deleted_at"] is None}
		gone = live_before - set(mapped)
		if len(live_before) >= MIN_ROWS_FOR_MASS_DELETE_GUARD and len(gone) * 2 > len(live_before):
			raise UnsafeChange(
				f"{len(gone)} of {len(live_before)} employees would be removed at once: nothing was changed"
			)
		seq, stamp = cursor["last_seq"] + 1, _now_stamp(clock)
		for entity_id, payload in sorted(mapped.items()):
			row = stored.get(entity_id)
			if row is not None and row["deleted_at"] is None and apply.row_hash(contract, row) == _payload_hash(contract, payload):
				result["unchanged"] += 1
				continue
			apply.apply_row(
				cur,
				contract,
				source_app=SOURCE,
				entity_id=entity_id,
				tenant_id=contract["tenant"]["value"],
				payload=payload,
				source_modified=stamp,
				last_seq=seq,
				contract_version=contract["contract_version"],
			)
			result["inserted" if row is None else "updated"] += 1
		for entity_id in sorted(gone):
			apply.apply_row(
				cur,
				contract,
				source_app=SOURCE,
				entity_id=entity_id,
				tenant_id=contract["tenant"]["value"],
				payload=None,
				source_modified=stamp,
				last_seq=seq,
				contract_version=contract["contract_version"],
				deleted=True,
			)
			result["removed"] += 1
		apply.set_cursor(cur, SOURCE, seq, None, state="live")
	conn.commit()
	metrics.inc(SOURCE, "applied", result["inserted"] + result["updated"] + result["removed"])
	metrics.set(SOURCE, "lag_seconds", 0)
	metrics.mark_success(SOURCE)
	return result


def _payload_hash(contract: dict, payload: dict) -> str:
	from nxerp.shared import payload as payload_module

	return payload_module.payload_hash({f["shared"]: payload.get(f["shared"]) for f in contract["fields"]})


class AiraSyncer:
	"""Run `sync_employees` once, or on a timer. A failure backs off and never changes the table."""

	def __init__(self, connect, settings: AiraSettings, client_factory=None, metrics=None, sleep=time.sleep):
		self._connect = connect
		self.settings = settings
		self._client_factory = client_factory or (lambda: AiraClient(settings.base_url, read_key(settings.key_file)))
		self.metrics = metrics or Metrics()
		self._sleep = sleep
		self.stopping = False

	def run_once(self) -> dict:
		conn = self._connect()
		try:
			try:
				records = self._client_factory().fetch_all()
				result = sync_employees(conn, records, self.metrics)
				result["status"] = "ok"
			except AiraRejected as exc:
				conn.rollback()
				log.error("AIRA rejected the request (HTTP %s): the key may be wrong or revoked", exc.status)
				self.metrics.inc(SOURCE, "errors")
				self.metrics.set(SOURCE, "source_stopped", 1)
				result = {"status": "rejected", "http": exc.status}
			except (AiraUnavailable, UnsafeChange) as exc:
				conn.rollback()
				log.warning("AIRA employee sync skipped: %s", exc)
				self.metrics.inc(SOURCE, "errors")
				result = {"status": "skipped", "reason": type(exc).__name__}
			else:
				self.metrics.set(SOURCE, "source_stopped", 0)
			self.metrics.flush(conn)
			return result
		finally:
			conn.close()

	def run_forever(self) -> None:
		while not self.stopping:
			try:
				result = self.run_once()
				log.info("AIRA employee sync: %s", json.dumps(result, sort_keys=True))
			except Exception as exc:  # never die on one bad run; the supervisor would only restart it into the same state
				log.error("AIRA employee sync failed: %s", type(exc).__name__)
			waited = 0
			while not self.stopping and waited < self.settings.interval:
				self._sleep(1)
				waited += 1
