"""A fake AIRA HRMS employee API for local development and demos. Stdlib only. Fake people only (EMP-0001..., user@example.test).

	python3 -I scripts/dev_fake_aira.py [--port 8890] [--count 12]

It answers GET /api/external/employees/ like the real one (X-API-Key header, page, page_size up to 100, include_inactive, body
{status, message, data: {count, page, page_size, total_pages, results}}, the last page repeated past the end) with the key
`dev-fake-aira-key`. While it runs, POST /dev/change?employee_id=EMP-0003&department=Finance (also full_name, designation,
is_active=false) changes a person, to watch the change travel to the shared layer and the Helpdesk form.
Never point anything real at it.
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

KEY = "dev-fake-aira-key"
DEPARTMENTS = ["Support", "Engineering", "Finance", "Operations"]
DESIGNATIONS = ["Agent", "Engineer", "Accountant", "Lead"]


def make_people(count: int) -> list:
	return [
		{
			"employee_id": f"EMP-{n:04d}",
			"full_name": f"Demo Person {n}",
			"email": f"user{n}@example.test",
			"department": DEPARTMENTS[n % 4],
			"designation": DESIGNATIONS[n % 4],
			"is_active": n % 7 != 0,
		}
		for n in range(1, count + 1)
	]


def make_handler(people: list):
	class Handler(BaseHTTPRequestHandler):
		def log_message(self, *args):
			pass

		def send(self, status, body):
			raw = json.dumps(body).encode()
			self.send_response(status)
			self.send_header("Content-Type", "application/json")
			self.send_header("Content-Length", str(len(raw)))
			self.end_headers()
			self.wfile.write(raw)

		def do_GET(self):
			parts = urlsplit(self.path)
			query = {k: v[0] for k, v in parse_qs(parts.query).items()}
			if self.headers.get("X-API-Key") != KEY:
				return self.send(401, {"status": "error", "message": "Invalid or inactive API key."})
			if parts.path != "/api/external/employees/":
				return self.send(404, {"status": "error", "message": "Not found"})
			size = max(1, min(int(query.get("page_size", "100")), 100))
			rows = people if query.get("include_inactive") == "true" else [p for p in people if p["is_active"]]
			pages = max(1, -(-len(rows) // size))
			page = min(max(int(query.get("page", "1")), 1), pages)
			self.send(
				200,
				{
					"status": "success",
					"message": "ok",
					"data": {
						"count": len(rows),
						"page": page,
						"page_size": size,
						"total_pages": pages,
						"results": rows[(page - 1) * size : page * size],
					},
				},
			)

		def do_POST(self):
			parts = urlsplit(self.path)
			query = {k: v[0] for k, v in parse_qs(parts.query).items()}
			if parts.path != "/dev/change":
				return self.send(404, {"status": "error"})
			for person in people:
				if person["employee_id"] == query.get("employee_id"):
					for field in ("full_name", "department", "designation"):
						if field in query:
							person[field] = query[field]
					if "is_active" in query:
						person["is_active"] = query["is_active"] == "true"
					return self.send(200, {"status": "success", "changed": person["employee_id"]})
			self.send(404, {"status": "error", "message": "no such employee"})

	return Handler


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--port", type=int, default=8890)
	parser.add_argument("--count", type=int, default=12)
	args = parser.parse_args()
	server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(make_people(args.count)))
	print(f"fake AIRA on http://127.0.0.1:{args.port} (key {KEY}); Ctrl+C to stop")
	server.serve_forever()
