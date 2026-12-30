# See the AIRA employee feed work on your own machine (fake AIRA, nothing real)

Needs: Docker, Python 3.14 with `pymysql` and `werkzeug`, Git Bash. Takes about five minutes. Run every block from the repository root. All people are fake (`EMP-0001`..., `user@example.test`).

1. A throwaway database and the shared tables
```
docker run -d --name nxs-demo-mdb -e MARIADB_ROOT_PASSWORD=demo_root_pw_1 -p 127.0.0.1:33711:3306 mariadb:10.11
export SHARED_DB_HOST=127.0.0.1 SHARED_DB_PORT=33711 SHARED_DB_NAME=nxerp_shared SHARED_DB_ROOT_PASSWORD=demo_root_pw_1
for r in MIGRATE PROJECTOR READAPI; do export SHARED_${r}_PASSWORD=$(python -c "import secrets;print(secrets.token_urlsafe(18))"); done
export SHARED_MIGRATE_USER=shared_migrate SHARED_PROJECTOR_USER=shared_projector SHARED_READAPI_USER=shared_readapi SHARED_REPORT_RO_APPS=
export PYTHONPATH=apps/nxerp_platform
for c in create-accounts migrate "grants sync" views; do python -m nxerp.shared_service $c; done
```
2. The fake AIRA (leave it running in a second terminal): `python -I scripts/dev_fake_aira.py`
3. Feed it into the shared layer
```
echo dev-fake-aira-key > /tmp/aira.key
export SHARED_AIRA_BASE_URL=http://127.0.0.1:8890 SHARED_ALLOW_INSECURE_FEED=1 SHARED_AIRA_KEY_FILE=/tmp/aira.key
python -m nxerp.shared_service aira-employees --once      # expect "inserted": 12
```
4. The Read API and a Helpdesk token
```
python -m nxerp.shared_service tokens create --app helpdesk      # the token is shown once
python -c "from werkzeug.serving import run_simple; from nxerp.shared_service.readapi import create_app; run_simple('0.0.0.0', 8210, create_app(), threaded=True)"
curl -H "Authorization: Bearer <token>" "http://127.0.0.1:8210/v1/employee_ref?limit=3"
```
5. Helpdesk reading it (the Frappe test bench container; set the token in the container's environment): `helpdesk.integrations.shared.employees.get_employees()` with `nxerp_shared_employees` = 1 returns the active people with `"source": "shared"`.
6. Watch a change travel: `curl -X POST "http://127.0.0.1:8890/dev/change?employee_id=EMP-0003&department=Finance"`, run step 3 again (`"updated": 1`), read again in step 5.

Clean up: `docker rm -f nxs-demo-mdb`, stop the two Python processes.
