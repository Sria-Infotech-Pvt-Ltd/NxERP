"""The AIRA employee adapter. The unit tests need no database (a stdlib fake AIRA on a local port); the database tests skip without a
reachable MariaDB: run `deploy/scripts/shared.sh test`. All data here is fake (`user@example.test`, EMP-0001...).
"""

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PLATFORM = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PLATFORM))

from nxerp.shared_service import aira_employees as aira
from nxerp.shared_service.config import ConfigError
from nxerp.shared_service.tests.support import SharedDbTestCase

KEY = "eak_fake_test_key_0000"


def person(n, **extra):
	data = {
		"employee_id": f"EMP-{n:04d}",
		"full_name": f"Test Person {n}",
		"email": f"user{n}@example.test",
		"department": "Support",
		"designation": "Agent",
		"is_active": True,
	}
	data.update(extra)
	return data


class FakeAira:
	"""A fake AIRA employee list: paged, keyed by X-API-Key, repeating the last page past the end like the real one."""

	def __init__(self, people=None, page_size_limit=100):
		self.people = list(people or [])
		self.requests = []
		self.status = 200
		self.body_override = None
		self.page_size_limit = page_size_limit
		fake = self

		class Handler(BaseHTTPRequestHandler):
			def log_message(self, *args):
				pass

			def do_GET(self):
				parts = urlsplit(self.path)
				query = parse_qs(parts.query)
				fake.requests.append((parts.path, {k: v[0] for k, v in query.items()}, self.headers.get("X-API-Key")))
				if self.headers.get("X-API-Key") != KEY:
					return self.send(401, {"status": "error", "message": "bad key"})
				if fake.status != 200:
					return self.send(fake.status, {"status": "error"})
				if fake.body_override is not None:
					return self.send(200, fake.body_override)
				size = min(int(query.get("page_size", ["100"])[0]), fake.page_size_limit)
				page = int(query.get("page", ["1"])[0])
				rows = fake.people if query.get("include_inactive") == ["true"] else [p for p in fake.people if p.get("is_active") is not False]
				pages = max(1, -(-len(rows) // size))
				shown = min(page, pages)
				self.send(
					200,
					{
						"status": "success",
						"message": "ok",
						"data": {
							"count": len(rows),
							"page": shown,
							"page_size": size,
							"total_pages": pages,
							"results": rows[(shown - 1) * size : shown * size],
						},
					},
				)

			def send(self, status, body):
				raw = json.dumps(body).encode()
				self.send_response(status)
				self.send_header("Content-Type", "application/json")
				self.send_header("Content-Length", str(len(raw)))
				self.end_headers()
				self.wfile.write(raw)

		self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
		self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

	def start(self):
		self.thread.start()
		return self

	def stop(self):
		self.server.shutdown()
		self.server.server_close()


class TestMapping(unittest.TestCase):
	def test_only_allow_listed_fields_are_kept_and_the_rest_never_reaches_the_payload(self):
		raw = person(1, phone="000", salary=1, address="x", date_of_birth="2000-01-01")
		entity_id, payload = aira.map_employee(raw)
		self.assertEqual(entity_id, "EMP-0001")
		self.assertEqual(
			payload,
			{
				"display_name": "Test Person 1",
				"department": "Support",
				"designation": "Agent",
				"manager_employee_id": None,
				"active": 1,
			},
		)
		self.assertNotIn("user1@example.test", json.dumps(payload), "the email is not part of the contract")

	def test_alternative_names_and_nested_objects_are_read_like_helpdesk_reads_them(self):
		raw = {"employee_id": 7, "employee_name": "A B", "department_name": {"name": "Ops"}, "designation_name": "Lead"}
		self.assertEqual(
			aira.map_employee(raw),
			("7", {"display_name": "A B", "department": "Ops", "designation": "Lead", "manager_employee_id": None, "active": 1}),
		)

	def test_inactive_is_only_when_aira_says_false(self):
		self.assertEqual(aira.map_employee(person(1, is_active=False))[1]["active"], 0)
		self.assertEqual(aira.map_employee({k: v for k, v in person(1).items() if k != "is_active"})[1]["active"], 1)

	def test_a_record_without_an_id_or_a_name_is_rejected_not_guessed(self):
		for raw in (None, "x", {}, person(1, employee_id=""), person(1, employee_id="has space"), person(1, full_name="")):
			self.assertIsNone(aira.map_employee(raw), raw)

	def test_long_values_are_cut_to_the_column_size(self):
		_, payload = aira.map_employee(person(1, full_name="x" * 500))
		self.assertEqual(len(payload["display_name"]), 140)

	def test_a_repeated_id_keeps_the_last_record_and_bad_ones_are_counted(self):
		mapped, rejected = aira.map_all([person(1), person(1, full_name="Renamed"), {"bad": 1}])
		self.assertEqual((len(mapped), rejected, mapped["EMP-0001"]["display_name"]), (1, 1, "Renamed"))


class TestSettings(unittest.TestCase):
	def test_https_only_and_a_sane_interval(self):
		good = {"SHARED_AIRA_BASE_URL": "https://aira.example.test/", "SHARED_AIRA_KEY_FILE": "/x"}
		self.assertEqual(aira.settings_from_env(good).base_url, "https://aira.example.test")
		for bad in (
			{"SHARED_AIRA_BASE_URL": "http://aira.example.test"},
			{"SHARED_AIRA_BASE_URL": "https://aira.example.test/api"},
			{"SHARED_AIRA_BASE_URL": ""},
			{**good, "SHARED_AIRA_INTERVAL_SECONDS": "10"},
			{**good, "SHARED_AIRA_INTERVAL_SECONDS": "soon"},
		):
			with self.assertRaises(ConfigError, msg=bad):
				aira.settings_from_env(bad)
		insecure = {"SHARED_AIRA_BASE_URL": "http://127.0.0.1:9", "SHARED_ALLOW_INSECURE_FEED": "1"}
		self.assertEqual(aira.settings_from_env(insecure).base_url, "http://127.0.0.1:9")

	def test_the_key_file_must_hold_one_plain_key_and_the_key_is_never_in_an_error(self):
		with tempfile.TemporaryDirectory() as folder:
			path = Path(folder, "aira.key")
			path.write_text(KEY + "\n", encoding="utf-8")
			self.assertEqual(aira.read_key(str(path)), KEY)
			path.write_text("two words\n", encoding="utf-8")
			with self.assertRaises(ConfigError) as ctx:
				aira.read_key(str(path))
			self.assertNotIn("two words", str(ctx.exception))
			with self.assertRaises(ConfigError):
				aira.read_key(str(Path(folder, "missing")))


class TestClient(unittest.TestCase):
	def setUp(self):
		self.fake = FakeAira([person(n) for n in range(1, 251)]).start()
		self.addCleanup(self.fake.stop)

	def client(self, key=KEY):
		return aira.AiraClient(self.fake.base_url, key)

	def test_every_page_is_read_once_with_the_key_header_and_inactive_included(self):
		rows = self.client().fetch_all()
		self.assertEqual(len(rows), 250)
		self.assertEqual([r[1]["page"] for r in self.fake.requests], ["1", "2", "3"])
		self.assertTrue(all(r[1]["include_inactive"] == "true" and r[1]["page_size"] == "100" for r in self.fake.requests))
		self.assertTrue(all(r[2] == KEY and r[0] == "/api/external/employees/" for r in self.fake.requests))

	def test_a_wrong_key_is_rejected_and_a_server_error_is_unavailable(self):
		with self.assertRaises(aira.AiraRejected) as ctx:
			self.client("wrong_key_value").fetch_all()
		self.assertEqual(ctx.exception.status, 401)
		self.assertNotIn("wrong_key_value", str(ctx.exception))
		self.fake.status = 503
		with self.assertRaises(aira.AiraUnavailable):
			self.client().fetch_all()
		self.fake.status = 429
		with self.assertRaises(aira.AiraUnavailable):
			self.client().fetch_all()

	def test_an_unusable_body_changes_nothing(self):
		for body in ({"data": {"results": "no", "total_pages": 1}}, {"data": {"results": [], "total_pages": "x"}}, [], {"status": "ok"}):
			self.fake.body_override = body
			with self.assertRaises(aira.AiraUnavailable, msg=body):
				self.client().fetch_all()

	def test_an_upstream_that_never_stops_is_cut_off(self):
		self.fake.body_override = {"data": {"results": [], "total_pages": 10**6}}
		with self.assertRaises(aira.AiraUnavailable):
			self.client().fetch_all()
		self.assertEqual(len(self.fake.requests), aira.MAX_PAGES)

	def test_an_unreachable_host_is_unavailable(self):
		import socket

		with socket.socket() as probe:
			probe.bind(("127.0.0.1", 0))
			port = probe.getsockname()[1]  # nothing listens here once the probe closes
		with self.assertRaises(aira.AiraUnavailable):
			aira.AiraClient(f"http://127.0.0.1:{port}", KEY).get_page(1)


class TestSyncAgainstARealDatabase(SharedDbTestCase):
	def setUp(self):
		self.fake = FakeAira([person(n) for n in range(1, 4)]).start()
		self.addCleanup(self.fake.stop)
		self._tmp = tempfile.TemporaryDirectory()
		self.addCleanup(self._tmp.cleanup)
		key_file = Path(self._tmp.name, "aira.key")
		key_file.write_text(KEY + "\n", encoding="utf-8")
		self.settings = aira.AiraSettings(self.fake.base_url, str(key_file), 900)
		root = self.connect("root")
		with root.cursor() as cur:
			for table in ("entity_employee_ref", "sync_cursor", "sync_metric", "sync_dead_letter"):
				cur.execute(f"DELETE FROM `{table}`")  # noqa: S608
		root.commit()
		root.close()
		self.syncer = aira.AiraSyncer(lambda: self.connect("projector"), self.settings)

	def rows(self):
		root = self.connect("root")
		try:
			with root.cursor() as cur:
				cur.execute("SELECT * FROM entity_employee_ref ORDER BY entity_id")
				return {r["entity_id"]: r for r in cur.fetchall()}
		finally:
			root.close()

	def cursor_seq(self):
		root = self.connect("root")
		try:
			with root.cursor() as cur:
				cur.execute("SELECT last_seq, state FROM sync_cursor WHERE source_app = 'aira_hrms'")
				return cur.fetchone()
		finally:
			root.close()

	def test_first_run_inserts_the_second_changes_nothing(self):
		first = self.syncer.run_once()
		self.assertEqual((first["status"], first["inserted"], first["unchanged"]), ("ok", 3, 0))
		rows = self.rows()
		self.assertEqual(set(rows), {"EMP-0001", "EMP-0002", "EMP-0003"})
		row = rows["EMP-0002"]
		self.assertEqual(
			(row["source_app"], row["tenant_id"], row["display_name"], row["department"], row["active"], row["manager_employee_id"]),
			("aira_hrms", "ORG-001", "Test Person 2", "Support", 1, None),
		)
		self.assertEqual(self.cursor_seq(), {"last_seq": 1, "state": "live"})
		before = self.rows()
		second = self.syncer.run_once()
		self.assertEqual((second["inserted"], second["updated"], second["unchanged"], second["removed"]), (0, 0, 3, 0))
		self.assertEqual(self.rows(), before, "a replay changes nothing, not even synced_at")
		self.assertEqual(self.cursor_seq()["last_seq"], 2)

	def test_a_change_is_applied_and_only_that_row_changes(self):
		self.syncer.run_once()
		before = self.rows()
		self.fake.people[0]["designation"] = "Senior Agent"
		result = self.syncer.run_once()
		self.assertEqual((result["updated"], result["unchanged"]), (1, 2))
		after = self.rows()
		self.assertEqual(after["EMP-0001"]["designation"], "Senior Agent")
		self.assertEqual(after["EMP-0002"], before["EMP-0002"])

	def test_an_employee_who_leaves_is_a_tombstone_with_no_personal_data_and_can_come_back(self):
		self.syncer.run_once()
		gone = self.fake.people.pop(2)
		result = self.syncer.run_once()
		self.assertEqual(result["removed"], 1)
		row = self.rows()["EMP-0003"]
		self.assertIsNotNone(row["deleted_at"])
		self.assertEqual((row["display_name"], row["department"], row["designation"]), (None, None, None))
		self.fake.people.append(gone)
		self.assertEqual(self.syncer.run_once()["updated"], 1)
		row = self.rows()["EMP-0003"]
		self.assertIsNone(row["deleted_at"])
		self.assertEqual(row["display_name"], "Test Person 3")

	def test_an_inactive_employee_stays_listed_as_inactive(self):
		self.fake.people[1]["is_active"] = False
		self.syncer.run_once()
		self.assertEqual(self.rows()["EMP-0002"]["active"], 0)

	def test_a_failed_or_empty_read_changes_nothing_and_is_counted(self):
		self.syncer.run_once()
		before, seq = self.rows(), self.cursor_seq()
		self.fake.status = 503
		self.assertEqual(self.syncer.run_once()["status"], "skipped")
		self.fake.status = 200
		self.fake.people.clear()
		self.assertEqual(self.syncer.run_once(), {"status": "skipped", "reason": "UnsafeChange"})
		self.assertEqual((self.rows(), self.cursor_seq()), (before, seq))
		root = self.connect("root")
		with root.cursor() as cur:
			cur.execute("SELECT value FROM sync_metric WHERE source = 'aira_hrms' AND name = 'errors'")
			self.assertEqual(cur.fetchone()["value"], 2)
		root.close()

	def test_removing_most_of_a_real_table_at_once_is_refused(self):
		self.fake.people[:] = [person(n) for n in range(1, 21)]
		self.syncer.run_once()
		self.fake.people[:] = self.fake.people[:5]
		result = self.syncer.run_once()
		self.assertEqual(result, {"status": "skipped", "reason": "UnsafeChange"})
		self.assertEqual(sum(1 for r in self.rows().values() if r["deleted_at"] is None), 20)

	def test_a_rejected_key_stops_the_source_and_is_visible_in_the_metrics(self):
		self.syncer.run_once()
		key_file = Path(self._tmp.name, "aira.key")
		key_file.write_text("a_different_key_value\n", encoding="utf-8")
		result = self.syncer.run_once()
		self.assertEqual(result, {"status": "rejected", "http": 401})
		root = self.connect("root")
		with root.cursor() as cur:
			cur.execute("SELECT value FROM sync_metric WHERE source = 'aira_hrms' AND name = 'source_stopped'")
			self.assertEqual(cur.fetchone()["value"], 1)
		root.close()

	def test_the_helpdesk_view_exposes_only_the_granted_columns_of_live_rows(self):
		self.syncer.run_once()
		conn = self.connect("migrate")
		try:
			from nxerp.shared_service import accounts, grants, views

			grants.sync(conn)
			views.apply_views(conn, views.render_all(grants.read_grants(conn)), self.db_name, accounts.all_accounts(self.env))
			accounts.apply_object_grants(conn, self.env)
		finally:
			conn.close()
		report = self.connect("report:helpdesk")
		try:
			with report.cursor() as cur:
				cur.execute("SELECT * FROM v_helpdesk_employee_ref ORDER BY entity_id")
				rows = cur.fetchall()
		finally:
			report.close()
		self.assertEqual(len(rows), 3)
		self.assertTrue({"display_name", "department", "designation", "active"} <= set(rows[0]))
		self.assertNotIn("email", json.dumps(rows, default=str))
		self.assertNotIn("example.test", json.dumps(rows, default=str))


if __name__ == "__main__":
	unittest.main()
