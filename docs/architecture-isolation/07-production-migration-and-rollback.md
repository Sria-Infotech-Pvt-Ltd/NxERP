# 07 Production migration and rollback

**Status: design only. No step here has been rehearsed or run.** Stage 6 depends on Stage 2 database data that does not exist yet (no dev site was available), so every extraction step below is a JUDGMENT to be proven in the rehearsal (section 4). Hard rule: rehearsals use a **restored copy** in an isolated environment; production is never touched by the rehearsal.

## 1. Strategy (JUDGMENT)

| Question | Choice | Reason |
| --- | --- | --- |
| Extract-and-load or dual-run? | **Extract-and-load per app, short freeze, no dual-write** | The only bidirectional write path between Helpdesk and ERPNext is the feature being removed (D2, D4, D5); Frappe has no multi-master replication, so dual-run would need a bespoke two-way sync of tickets, emails and files. |
| Which app moves? | **Keep the existing site as the `erp` site; extract Helpdesk and identity out of it** | ERPNext holds the larger, more sensitive dataset and its identifiers stay untouched; the source remains complete until the decision point, which makes rollback real. |
| How is Helpdesk extracted? | **Restore a full backup of the source into the new `hd` site, then remove what is not Helpdesk** (`bench uninstall-app erpnext`, `payments`, then prune orphaned core rows) | Frappe has no per-app export. Restoring a whole backup preserves record names, creation and modified stamps, Versions, comments, assignments, email threads (Communication), attachments (File rows plus the file tree) and `Dynamic Link` rows exactly; row-level extraction would have to rebuild all of those relationships. |
| How is `id` built? | **Fresh site with only `nxerp`, then an identity-only copy**: `User`, `Has Role`, `Role`, `Role Profile`, and the User rows of `__Auth` (password hashes and 2FA secrets) | Keeps logins and 2FA working with no forced password reset, and keeps ERP/Helpdesk personal data out of `id`. Hash and 2FA storage details are ASSUMPTIONS to confirm in rehearsal (`__Auth` layout in v16.53.0). |
| What happens to users? | `id` is the source of truth; each app site keeps its existing `User` rows (ownership and audit links need them), disables those without a grant, and receives enabled ones by provisioning | Deleting users would orphan `owner`/`modified_by`/assignments. |

## 2. Migration order

| Step | Action | Outcome | Rollback at this step |
| --- | --- | --- | --- |
| M0 | Harden the **current** site without moving data: per-stack-style secrets, encrypted backups, first restore drill, container limits, root credential out of long-running containers | cheaper blast radius immediately | revert config |
| M1 | Build the three stacks in staging; run V1 to V6 on empty sites | isolation controls proven before any data moves | discard staging |
| M2 | Implement and test federation (OAuth, provisioning, reconcile) on staging with fake users | login and grant flow works | discard |
| M3 | **Rehearsal 1 to n** on a restored copy of production backup (section 4) until two consecutive passes | runbook with measured timings | discard |
| M4 | Production change window: freeze, backup, restore to `hd` and `id`, prune, reconcile, **canary**, open (section 5) | `hd` and `id` live; source still complete | section 6 |
| M5 | Decision point D (section 6): after D, remove Helpdesk and telephony from the `erp` site; drop leftover Helpdesk rows | `erp` holds only ERP data | forward-fix only |
| M6 | Move `erp` to its own restricted DB instance (second MariaDB container; dump and restore of one site) | tier separation | restore from RP-erp; DNS/proxy flip |

## 3. What must be preserved, and how it is checked

| Item | Mechanism | Check |
| --- | --- | --- |
| Records and identifiers (`name`) | whole-backup restore | row count and `name` set equality per HD DocType (source vs `hd`) |
| Relationships (Link, `Dynamic Link`, child tables) | same | every Link in HD DocTypes resolves in `hd` (query over `tabDocField` Link fields, left-join check) |
| Version history, comments, assignments (ToDo), tags | same | counts per `reference_doctype` in `Version`, `Comment`, `ToDo`, `Tag Link` limited to HD DocTypes |
| Email threads | `Communication` plus `Email Queue` | count by `reference_doctype = 'HD Ticket'`; `message_id` set equality; sample 20 tickets compare thread order |
| Attachments | `File` rows plus copy of `public/files` and `private/files` | row count; SHA-256 manifest of every referenced file equal on both sides |
| Customers (HD Customer, contacts, members) | same | counts; `erpnext_customer` values kept as opaque IDs |
| In-flight emails | disable polling on one side at a time (below) | no duplicate tickets after cutover (count of tickets with the same `message_id` = 0) |
| Logins and 2FA | identity-only copy | authenticate a seeded test user per role on `id`; 2FA user still prompts for OTP |
| SLA timers | `hourly_long` job runs only on `hd` after cutover | open-ticket SLA statuses equal before/after within one cycle |
| Business reconciliation | owner-run | ticket counts by status/priority/agent match a saved report from the source taken at freeze |
| ERP unaffected | n/a | ERP row counts for Customer, Sales Invoice, GL Entry unchanged by M2 to M4 |

## 4. Dress rehearsal (Gate 6): runbook with pass/fail

Environment: an isolated machine or stack, restored from the latest production backup copy. Before anything runs, **neutralise the copy** so it cannot contact real people: set `mute_emails`, `disable_scheduler` and clear outbound/inbound credentials of every `Email Account`, disable webhooks and any integration keys, and strip or fake personal data where the test does not need it. Write down which database you touch.

| # | Step | Pass criterion |
| --- | --- | --- |
| R1 | Restore backup into scratch stack `rehearsal-src`; run `bench --site <site> list-apps` and the Stage 2 queries from `evidence-log.md` section C | app list and table-by-app inventory recorded (turns Stage 2 from UNVERIFIED to FACT) |
| R2 | Freeze `rehearsal-src` (`maintenance_mode`), take a backup, record timestamp `T0` and per-DocType counts | backup verifies (checksums, `gzip -t`, existing `backup.sh` checks) |
| R3 | Restore that backup into `rehearsal-hd`; `uninstall-app erpnext` and `payments`; prune non-HD core rows; copy file tree | command exits 0; no ERPNext DocType or table remains in `db_hd`; time recorded |
| R4 | Build `rehearsal-id`: fresh site, identity-only copy | users, roles and `__Auth` rows equal for sampled users; test login with a seeded user succeeds without password reset; 2FA user prompts |
| R5 | Run all reconciliation checks in section 3 | every check equal, zero tolerance except SLA timer within one cycle |
| R6 | Run V1 to V4: the hd DB account cannot read the erp DB; networks; grants | all pass |
| R7 | Federation: login at `id`, open `hd` with no second prompt; revoke grant; user disabled within bound | V8 passes |
| R8 | Bridge: Customer webhook and `customer_context` call with correct, wrong and missing token | V9, V11 pass |
| R9 | **Rollback rehearsal** (section 6): create tickets on `rehearsal-hd`, run delta export, import into `rehearsal-src`, lift freeze | delta applied, zero lost records, source usable |
| R10 | Re-run R2 to R8 from scratch with a timer | total freeze duration is within the window the owner accepts (ASSUMPTION: 2 hours); two consecutive clean runs |

Output: timings, row counts, defects, and a go/no-go signed off by the owner role.

## 5. Cutover plan

| Time | Action | Owner (role) |
| --- | --- | --- |
| T-7d | Announce window; re-run the latest rehearsal on a fresh backup; confirm rollback bundle tool works | release manager |
| T-1d | Lower DNS TTL; verify backup and restore point RP0 | infrastructure owner |
| T0 | Notify; `maintenance_mode` on source; stop inbound email polling on source; flush the outgoing Email Queue; final backup RP0 verified | infrastructure owner |
| T0+ | Restore to `hd` and `id`; prune; run reconciliation | database lead |
| T0+ | Start `hd` with **customer portal and inbound email still off**; internal canary: agents only | support lead |
| canary pass | Enable inbound email polling on `hd` (only there), open customer portal; edge rule redirects `host/helpdesk/*` to the `hd` origin; users sign in once at `id` | release manager |
| +48 h | Elevated monitoring (signals in 04); daily restore point RP2 | operations |

A freeze window **is required** (no safe live copy of one Frappe site into two without it).

## 6. Rollback (reasoned step by step)

Fact first: **reverting code does not reverse database changes.** Rollback here means pointing users back at a database that was never modified, plus replaying writes made elsewhere.

| Phase | State | Rollback action | What is lost or at risk |
| --- | --- | --- | --- |
| Before canary opens | Source site untouched except `maintenance_mode`; `hd`, `id` not serving customers | Re-enable polling on source, lift `maintenance_mode`, point edge back; discard `hd`/`id` | nothing (agent canary writes are re-entered or exported) |
| Canary to decision point D | Customers and email now write to `hd`; source Helpdesk data is frozen at T0 and goes stale | Put `hd` in maintenance; run the **delta export** (every HD DocType, `Communication`, `File`, `Comment`, `ToDo` with `modified > T0`, plus new files) and import into the source; lift source freeze; flip edge | Risk: delta import conflicts (same `name`, naming series collisions). Mitigation: rehearsed in R9; reserve a naming-series offset on `hd` at cutover so new `HD Ticket` numbers cannot collide |
| After D | Helpdesk and telephony removed from the `erp` site, leftover rows dropped | **No rollback.** Forward-fix on `hd`; restore a backup only as disaster recovery (RP-final retained 90 days) | any change after D is lost on restore |

Decision point D: **the earlier of 7 days after opening to customers or the owner's sign-off after the first full business cycle**, and always preceded by RP-final (full backup of `erp` and `hd`, restore drill passed). D is a recorded decision with the release manager and owner roles; after it, M5 runs.
Restore points: RP0 (source at T0), RP1 (`hd` after prune, before opening), RP2 (daily on `hd`), RP-final (before M5), RP-erp (before M6).
Divergent writes: only possible between canary and D; handled by the delta tool above; the tool is a **new artifact** (05) and a hard prerequisite of M4.
Identity rollback: `id` holds no business data, and app sites keep their own User rows, so reverting means re-enabling local login on the source site (`disable_user_pass_login = 0`) and pointing the edge back.

## 7. Risks to prove in rehearsal

| Risk | Test |
| --- | --- |
| `uninstall-app erpnext` fails or leaves orphans in a restored copy | R3 (UNVERIFIED) |
| Core rows (Contact, Communication, File) of ERP documents remain in `hd` and carry ERP personal data | R5 prune check; classify per owner Q8 |
| `__Auth` copy does not preserve 2FA or API secrets | R4 |
| Webhook or emails reach real recipients from a clone | neutralise step before R1 |
| Duplicate ticket from two pollers | polling rule in section 5; duplicate count check |
| Naming-series collision on rollback | reserved offset; R9 |
