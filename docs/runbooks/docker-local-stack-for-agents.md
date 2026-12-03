# Docker local stack: the exact set of containers and settings (for AI agents and new developers)

Audience: an AI agent or developer who cloned this repository and sees wrong redirects, missing pages or missing UI. Read this whole file before changing anything. Every statement is labelled **FACT** (read from the repository or a command in it), **ASSUMPTION** (not proven on this machine) or **DECISION** (owner choice). Nothing below was re-run when this file was written: it was assembled from the repository at commit `c45eac2df` (`hybrid/phase-8-cutover`). Where it says "verify", run the command and trust the output, not this file.

Companion documents (do not duplicate them, follow them): `docs/runbooks/local-docker-setup.md` (fresh-clone steps), `deploy/docker/compose/isolated/README.md` (stack design), `docs/architecture-isolation/phase-6-user-actions.md` (site roles, peers, single sign-on), `docs/architecture/routes.md` (every route), `docs/HANDOVER.md`.

---

## 0. The three things that most often go wrong (check these first)

### 0.1 Wrong branch (the most likely cause of "UI features and pages are missing")

FACT (git, checked against `origin`): branch `phase-8d/retire-legacy-sync` is **2 commits ahead and 21 commits behind** `hybrid/phase-8-cutover`. It was cut at `4a2a9c9f6` (8C). It is not the latest work. It lacks, among others:

| Missing on `phase-8d/retire-legacy-sync` | Effect you will see |
| --- | --- |
| `c45eac2df` public page content, contact form, offices, header and footer | empty or thin `/platform`, `/security`, `/get-in-touch` etc. |
| `6cc9f1092` launcher shows display names, NXDESK header on the identity site | launcher tiles and header differ |
| `1110f761f` identity site: bare `/desk` goes through the router | dead page at the Desk root on `id` |
| `523123f8d`, `864a8f988` per-product login branding, Sria Helpdesk logo | generic login card |
| `e155dde93` login answer for a Website User had `//nxerp/go`; `.localhost` names on the edge; `dev-signup-link.sh` | new customers land on an error page; `*.localhost` does not work |
| `32a9649ff` India Compliance in the ERP image and `erp.env` | no GST features in NXERP |
| `130b4e183`, `230bb6101`, `8930df1cc` identity site lists connected apps, themed set-password/404/error pages, open signup | empty Products page on `id`, stock Frappe pages, "Signup is not available" |
| `7e7e6d7bb`, `6bd6ccc88`, `b4449ee50` handover, server and DNS docs | docs missing |

The two commits `phase-8d` has on top are `8c8e70742` (retires the in-process Helpdesk to ERPNext sync; shared read is the only mode) and `940aa0a1d` (a test note). DECISION (owner, `docs/HANDOVER.md`): the 8D change is **"do not merge before the decision point"** (`docs/runbooks/isolation-cutover.md`, step 8.8).

What to do:
- To see **everything that was built**, use `hybrid/phase-8-cutover`: `git fetch origin && git checkout hybrid/phase-8-cutover && git log -1 --oneline` must print `c45eac2df` or newer.
- Use `phase-8d/retire-legacy-sync` only to test the retired sync. An agent must not merge, rebase or push either branch; ask the owner.
- After switching branch you **must rebuild the image** (section 3) and recreate containers, because the code is baked into the image (see 0.3).

### 0.2 The wrong Docker layout (one site instead of three sites)

FACT: this repository has several compose files. Only the **isolated** one reproduces the real topology.

| Compose location | What it starts | Use it for the full product? |
| --- | --- | --- |
| `deploy/docker/compose/isolated/` (driven by `deploy/scripts/stack.sh`) | two database servers, three sites `id`, `hd`, `erp`, one edge | **Yes. This is the one.** |
| `deploy/docker/compose/shared/` (driven by `deploy/scripts/shared.sh`) | the shared read layer (database, projector, reconciler, Read API) | Yes, as an addition |
| `deploy/docker/compose/dev/compose.yaml` (`deploy/bootstrap/up.sh`) | ONE bench, ONE site `nxerp.localhost`, all apps on it, ports 8100/9100 | **No.** One site cannot show the identity site, the app-to-app redirects or single sign-on |
| `develop/`, `nxerp-develop/`, `staging-like/` | single-site or older staging layouts | No (reference, CI) |

ASSUMPTION: the teammate started `dev/compose.yaml` (the file open in the editor when this was requested) or started the isolated stack without the settings in section 5. Either gives exactly the symptoms reported: no identity site, no peers, no single sign-on, so routing "mismatches". Confirm with `docker ps --format '{{.Names}}'`: the correct set is listed in section 2.

### 0.3 Code is baked into the image

FACT (`deploy/docker/Dockerfile`): `apps/helpdesk` and `apps/nxerp_platform` are copied into the image at build time. The isolated stacks run that image (`NXERP_IMAGE_TAG` in each env file). Changing a branch, pulling, or editing files **does not change the running sites** until you build a new image, put its tag into `id.env`, `hd.env`, `erp.env` (and `shared.env`), recreate the containers, and run `bench migrate`. A teammate on an old image tag sees old behaviour whatever branch they have checked out.

Also FACT: `apps/helpdesk/frappe-ui` is a git submodule (`.gitmodules`). Clone with `git clone --recurse-submodules`, or run `git submodule update --init --recursive`, before building. An empty `frappe-ui` breaks the Helpdesk front end.

---

## 1. Hostnames: what the browser must use

FACT (`deploy/scripts/edge-gen.sh`, `server.block.template`): the edge routes by **host name**, not by port. A bare `127.0.0.1:<port>` gets **404 by design**.

| Role | Production | Local (edge port 8180 as in the local guide) |
| --- | --- | --- |
| Identity site `id` (front page, product list, sign-up, the one sign-in) | `https://nxdesk.nxsys.in` | `http://id.localhost:8180/` |
| Sria Helpdesk site `hd` | `https://helpdesk.nxsys.in` | `http://hd.localhost:8180/` |
| NXERP site `erp` | `https://nxerp.nxsys.in` | `http://erp.localhost:8180/` |

Each site also answers to `<prefix>.<NXERP_DOMAIN>` (default `*.example.test`). `*.localhost` resolves to your own machine in Chrome and Edge with no hosts-file change. FACT: a production name such as `nxerp.nxsys.in` is **not** reachable from a laptop; if a local page sends you there, a peer origin or a Social Login Key still holds a production URL (section 5).

---

## 2. The complete container inventory

A correct, complete local install has **five Compose projects**, one shared network set, and these containers. FACT (compose files in `deploy/docker/compose/`).

| Compose project | Started by | Containers | Volumes |
| --- | --- | --- | --- |
| `nxerp-db` | `stack.sh db up` | `mariadb-standard` (used by `id`, `hd`), `mariadb-restricted` (used by `erp`) | `mariadb-standard-data`, `mariadb-restricted-data` |
| `nxerp-id` | `stack.sh id up` | `redis-cache`, `redis-queue`, `backend`, `websocket`, `queue-worker`, `scheduler` (one-shots `configurator` and `create-site` exit) | `sites`, `redis-queue-data` |
| `nxerp-hd` | `stack.sh hd up` | same six | same |
| `nxerp-erp` | `stack.sh erp up` | same six | same |
| `nxerp-edge` | `stack.sh edge up` | `edge` (nginx; publishes only `127.0.0.1:${NXERP_EDGE_PORT}`) | none |
| `nxerp-shared` (optional but part of the full product) | `shared.sh up` | `shared-db`, `shared-projector`, `shared-reconciler`, `shared-api` | `shared-db-data` |

Networks (FACT):

| Network | Created by | Purpose |
| --- | --- | --- |
| `nxerp-db-standard` (172.30.10.0/24, internal) | `stack.sh db up` | `id` and `hd` to `mariadb-standard` |
| `nxerp-db-restricted` (172.30.20.0/24, internal) | `stack.sh db up` | `erp` to `mariadb-restricted` |
| `nxerp-api` (external) | **you**: `docker network create nxerp-api` | app-to-app traffic; only each stack's `backend` joins it; the shared layer joins it when `SHARED_SYNC_NETWORK=nxerp-api` |
| `nxerp-<stack>_default` | compose | each stack; the edge joins all of them |

Expected `docker ps` after a full start, besides the one-shots: 2 + 6 + 6 + 6 + 1 + 4 = **25 running containers**. Fewer means a stack or the shared layer is not up.

Sites and apps (FACT, the three `*.env.example` files):

| Stack | `NXERP_SITE` | `NXERP_STACK_APPS` (install order) | Tier |
| --- | --- | --- | --- |
| `id` | `id.example.test` | `nxerp` | standard |
| `hd` | `hd.example.test` | `telephony helpdesk nxerp` | standard |
| `erp` | `erp.example.test` | `payments erpnext india_compliance nxerp` | restricted |

The `nxerp` platform app is on **every** site; ERPNext is only on `erp`, Helpdesk only on `hd`, and `id` has no product app. That is why the identity site must list the other sites as **peers** (section 5).

---

## 3. Build the image (once per branch change)

```bash
# Git Bash on Windows. From the repository root, on the branch you want to see.
git submodule update --init --recursive
GIT_TOKEN=<read token for the private Helpdesk/app repos> deploy/docker/build.sh
# prints:  image: ghcr.io/sria-infotech-pvt-ltd/nxerp:<version>-<12 char sha>
```

- FACT (`deploy/docker/build.sh`): the tag ends `-dirty` when `git status --porcelain` is not empty, and untracked folders count. Build from a clean checkout so the tag maps to a commit.
- Never paste the token into a file, a command history that is shared, or a chat. `GIT_TOKEN` is passed as a BuildKit secret and is not stored in a layer.
- If you cannot build, ask the owner for a tag that someone already built **from the same commit** and `docker pull` it. A tag from another commit gives the wrong behaviour (0.3).

## 4. Env files and start order

```bash
cd deploy/env/isolated
cp stacks.list.example stacks.list
for n in db edge id hd erp; do cp $n.env.example $n.env; done
chmod 600 *.env
```

Fill in (never commit; `.gitignore` already excludes them):

| File | Set |
| --- | --- |
| `db.env` | two different `NXERP_DB_ROOT_PASSWORD_*` values (random, `python -c "import secrets; print(secrets.token_urlsafe(24))"`) |
| `id.env`, `hd.env`, `erp.env` | `NXERP_ADMIN_PASSWORD` (different in each) and `NXERP_IMAGE_TAG` (the tag from step 3, **identical in all three**) |
| `edge.env` | `NXERP_DOMAIN=example.test`, `NXERP_EDGE_PORT=8180` (or see 5.5 for 8080) |

Keep the `*_STACK_APPS` and `*_EXPECT_APPS` lines of each file **as shipped**. Removing `india_compliance`, `payments` or `telephony` gives a different product.

Start order (FACT, `isolated/README.md`). Stopping is the reverse.

```bash
docker network create nxerp-api                 # once
deploy/scripts/stack.sh db up                   # wait until: stack.sh db ps  -> both healthy
for s in id hd erp; do deploy/scripts/stack.sh $s create-site; deploy/scripts/stack.sh $s up; done
deploy/scripts/stack.sh edge up                 # regenerates the edge config from stacks.list first
for s in id hd erp; do deploy/scripts/stack.sh $s health; done      # each ends: healthy
```

Optional but part of the product (Helpdesk customer card, Read API):

```bash
NXERP_IMAGE_TAG=<tag> deploy/scripts/shared.sh init-env   # writes deploy/env/shared/shared.env (mode 600, random passwords)
# in shared.env: SHARED_SYNC_NETWORK=nxerp-api   (so the shared layer joins the stacks' app network)
# fill deploy/env/shared/sources.json from sources.example.json (feed base URLs of hd and erp, host_header = their site names)
deploy/scripts/shared.sh up && deploy/scripts/shared.sh status
```

Read `docs/runbooks/shared-layer-recovery.md` and `docs/architecture/shared-data-contracts.md` before you touch it. ASSUMPTION: the exact `sources.json` values for a local run are not written down anywhere in the repository for the isolated local set; derive them from the stack names (`http://hd-backend:8000` with `host_header` `hd.example.test`) and verify `shared.sh status`.

---

## 5. The settings `create-site` does NOT make (this is the routing)

FACT: `create-site` (in `stack.compose.yaml`) runs `new-site`, `install-app`, `set-config host_name`, `enable-scheduler`. It does **not** set the site role, create peers, the provisioning user, OAuth clients or the Social Login Key. `docs/runbooks/local-docker-setup.md` steps 1 to 6 stop at "tell each site its address" and the peer origins. Without the items below the three sites work as three unrelated Frappe sites, which looks like "mismatched routing".

Expected behaviour once configured (FACT, `docs/architecture/routes.md`):

| You do | Expected |
| --- | --- |
| open `id` `/` as a guest | NXDESK front page; product tiles link to `hd` and `erp` (origins from the peers) |
| open `erp` `/login?app=erpnext` as a guest | NXERP login with ONE button "Sign in with NXERP" that goes to `id` (`/login`), plus the password form |
| sign in on `id` as a user holding **two or more** app grants (the Administrator-created test user with both) | `id` `/nxerp/go` sends them to the **launcher `id` `/nxerp/apps`** |
| sign in on `id` as a user holding **only** ERPNext | lands on `erp` `/desk/home` |
| sign in as a user holding **no** grant | `/nxerp/no-access` |

So: **going from the NXERP login to the identity site's `/nxerp/apps` is the designed result for a person who holds both apps.** It is only a bug if a person with exactly one grant ends there, or if the origin in the address is a production host while testing locally. ASSUMPTION: this is what the reported `nxerp.nxsys.in/login?app=erpnext` to `nxdesk.nxsys.in/nxerp/apps` case was; check the user's grants (`NXERP Access: ...` roles) on `id` before changing code.

### 5.1 Site roles (step 6.2 of `phase-6-user-actions.md`)

```bash
deploy/scripts/stack.sh id  bench set-config nxerp_site_role identity
deploy/scripts/stack.sh hd  bench set-config nxerp_site_role app
deploy/scripts/stack.sh erp bench set-config nxerp_site_role app
for s in id hd erp; do deploy/scripts/stack.sh $s bench migrate; done      # creates the Peer DocType and the NXERP Provisioner role
```

On a laptop the identity site must allow `http` origins: `deploy/scripts/stack.sh id bench set-config developer_mode 1`. Never do this on a server. Site config is cached up to 60 seconds.

### 5.2 Host names (each site's own address)

```bash
for s in id hd erp; do deploy/scripts/stack.sh $s bench set-config host_name http://$s.localhost:8180; done
```

### 5.3 Provisioning user and peers (steps 6.3 and 6.4)

On `hd` and `erp`: create a user `svc-provisioner@example.test` with only the role `NXERP Provisioner`, generate API keys (the secret is shown once; keep it in your password manager).
On `id`, open Desk `NXERP Peer` and create two enabled records:

| Field | helpdesk record | erpnext record |
| --- | --- | --- |
| App Key | `helpdesk` | `erpnext` |
| Origin | `http://hd.localhost:8180` | `http://erp.localhost:8180` |
| Internal URL | `http://hd-backend:8000` | `http://erp-backend:8000` |
| Site Name | `hd.example.test` | `erp.example.test` |
| API Key / Secret | from `hd` | from `erp` |

FACT: the edge refuses `nxerp.federation.*` and `nxerp.shared.*` for outside callers, so the Internal URL goes over the `nxerp-api` network, never through the edge.

### 5.4 Single sign-on (steps 6.5 and 6.6)

OAuth clients on `id` and the Social Login Key `frappe` on each app site are created by `nxerp.federation.setup.configure_identity_site` and `configure_app_site` (secrets only through environment variables listed in `NXERP_PASSTHROUGH`, never on a command line; the exact commands are in `phase-6-user-actions.md`).

**The local-name trap.** ASSUMPTION (reasoning from `edge-gen.sh`, not run): the app site's backend makes a server-to-server call to the identity origin (the OAuth token call). Inside a container `id.localhost` is the container itself, so `NXERP_IDENTITY_ORIGIN=http://id.localhost:8180` will let the browser step work and the token step fail. The edge gives every stack network the aliases `<prefix>.<NXERP_DOMAIN>` on port **8080** (the edge's inner port). A setup that satisfies both the browser and the containers is therefore the `example.test` names with the edge on 8080:

- `edge.env`: `NXERP_EDGE_PORT=8080`; `host_name`, peer origins and `NXERP_IDENTITY_ORIGIN` all `http://id.example.test:8080` style (`hd.example.test:8080`, `erp.example.test:8080`);
- the browser maps `*.example.test` to 127.0.0.1 with `scripts/open-nxdesk-local.cmd` (a separate Chrome window), or a hosts-file entry for the three names.

The repository records single sign-on as verified on the staging set (`docs/PROGRESS.md`, Phase 6) and as "not re-verified on the local set". Treat local SSO as unverified until section 6, check 8, passes.

### 5.5 Local login stays on

Do not tick "Disable Username/Password Login" locally (step 6.8). Keep a working `Administrator` password (it is `NXERP_ADMIN_PASSWORD` in that stack's env file).

---

## 6. Verification checklist (run in order; stop at the first failure)

| # | Check | Command / action | Expected |
| --- | --- | --- | --- |
| 1 | Branch and commit | `git log -1 --oneline` | `c45eac2df` or newer on `hybrid/phase-8-cutover` |
| 2 | Image tag in use | `docker inspect nxerp-id-backend-1 --format '{{.Config.Image}}'` (same for hd, erp) | the tag built from that commit, identical for all three |
| 3 | Containers | `docker ps --format '{{.Names}}\t{{.Status}}'` | the inventory of section 2, no `unhealthy`, no restart loop |
| 4 | Databases private | `docker network inspect nxerp-db-restricted --format '{{.Internal}}'` | `true`; no MariaDB container has a published port |
| 5 | Edge by name | `curl -s -o /dev/null -w '%{http_code}' -H 'Host: hd.example.test' http://127.0.0.1:8180/login`, same for `id`, `erp` | `200` each; bare `http://127.0.0.1:8180/` gives `404` (correct) |
| 6 | Apps per site | `deploy/scripts/stack.sh <s> bench --site <site> list-apps` or `stack.sh <s> health` | `id`: frappe, nxerp; `hd`: frappe, telephony, helpdesk, nxerp; `erp`: frappe, payments, erpnext, india_compliance, nxerp |
| 7 | Roles and peers | `docker compose -p nxerp-id exec backend bash -lc 'cd /home/frappe/frappe-bench && python3 -c "import json;print(json.load(open(\"sites/id.example.test/site_config.json\")).get(\"nxerp_site_role\"))"'` (prints only that key, no secrets; repeat with `-p nxerp-hd` / `nxerp-erp`), then Desk of `id` list `NXERP Peer` | `identity` on `id`, `app` on `hd` and `erp`; two enabled Peer rows |
| 8 | Identity routing | in a private window open `id` `/`, then a product tile, then sign in on `id` with a two-app test user | tiles go to the **local** hosts; the user reaches `/nxerp/apps` on `id`; a one-app user reaches that app |
| 9 | Federation is not public | `curl -s -o /dev/null -w '%{http_code}' -H 'Host: hd.example.test' 'http://127.0.0.1:8180/api/method/nxerp.federation.api.list_provisioned'` | `404` |
| 10 | Pages from the latest branch | open `id` `/platform`, `/security`, `/get-in-touch` | real content (cards, offices, contact form), not a stub |

Tests (FACT, `docs/runbooks/local-docker-setup.md`): `deploy/scripts/shared.sh test` for the shared layer; site tests with `bench --site <site> run-tests --app nxerp --module nxerp.tests.<name>` after `allow_tests`. FACT (`docs/HANDOVER.md`): 17 older page tests that fetch pages over HTTP fail on the test bench with a 404 on login; that is a known environment problem, not your change.

---

## 7. Symptom to cause

| Symptom | Most likely cause | Fix |
| --- | --- | --- |
| A page or UI feature from the demo is missing | old branch (0.1) or old image (0.3) | check 1 and 2, rebuild, recreate, `bench migrate` |
| `/` on `127.0.0.1:<port>` gives 404 | by design | use the `.localhost` or `.example.test` names |
| Login goes to a `*.nxsys.in` host | production peer origin or `host_name` copied from a backup or from documents | set local values (5.2, 5.3); check the Social Login Key `frappe` base URL |
| Login lands on `id` `/nxerp/apps` | designed for two-app users (section 5 table) | check the user's `NXERP Access:` roles on `id` |
| No "Sign in with NXERP" button on `hd` or `erp` | `nxerp_site_role` not `app`, or no Social Login Key | 5.1, 5.4 |
| Tiles on `id` missing or wrong | no enabled NXERP Peer, or `nxerp_site_role` not `identity` | 5.1, 5.3 |
| SSO: button works, then an error after returning | identity origin not reachable from inside the container | 5.4 local-name trap |
| `create-site` fails | databases unhealthy or `nxerp-api` missing | `stack.sh db ps`; `docker network ls`; run `create-site` again (it cleans up) |
| New customer lands on `http://nxerp/go` | the `//nxerp/go` bug, fixed in `e155dde93` | newer branch and image |
| No India Compliance menus on `erp` | image or `erp.env` from before `32a9649ff` | newer branch; for an existing site `docs/runbooks/india-compliance.md` |
| Helpdesk desk screens blank after build | `frappe-ui` submodule not initialised | `git submodule update --init --recursive`, rebuild |
| Script prints a Windows path error | PowerShell or a wrong shell | use Git Bash; scripts are LF (`.gitattributes`) |
| Edge answers 404 for a stack | stack missing in `stacks.list` or the edge was not regenerated | `stack.sh edge up` |

---

## 8. Rules for an agent working here

1. Inspect first: `git status`, `git log -1`, `docker ps`, the env files' **keys** (never print values). Report what you saw.
2. Never print, copy, commit or paste a password, token, API secret or the contents of any `*.env`, `secrets/` or `site_config.json`. Refer to them by name.
3. Never run `down -v`, `drop-site`, `restore`, `docker system prune` or `NXERP_ALLOW_DESTROY=1` without the owner's explicit approval; they delete data.
4. Do not touch the production server or any `*.nxsys.in` host. Local only.
5. Do not copy apps into one package, edit upstream ERPNext, Frappe or India Compliance, or "fix" routing by adding code before the section 6 checks show a configuration cause. Platform names and URLs live in `nxerp/branding.py` and the registry (`CLAUDE.md`).
6. Do not merge or push any branch, and do not merge `phase-8d/retire-legacy-sync` (owner decision, 0.1).
7. Report with FACT, ASSUMPTION and DECISION labels, and say plainly what you did not run.
8. After a change that matters, add a dated entry to `docs/PROGRESS.md`.

## 9. Open points (not decided in the repository)

- ASSUMPTION: the reported production path was the designed launcher behaviour (section 5). Not reproduced.
- UNVERIFIED: local single sign-on on the isolated set with `*.localhost` names (5.4); full fresh-clone build and `create-site` from zero was last verified in the earlier local run (`docs/PROGRESS.md`, 2026-11-23), not for this file.
- UNVERIFIED: `shared/sources.json` values for the local isolated set (section 4).
- OWNER DECISION pending: when to merge the 8D retirement of the old sync (`isolation-cutover.md`, step 8.8).
