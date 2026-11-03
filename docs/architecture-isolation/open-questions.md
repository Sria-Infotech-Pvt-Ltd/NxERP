# Open questions

Execution mode was one autonomous pass, so none of these blocked the work. Each lists the **assumption taken** (owner can override) and what changes if the answer differs.

| ID | Question | Assumption taken | If the answer differs |
| --- | --- | --- | --- |
| Q1 | How many sites does production actually run? (repo shows one; production host is not described) | One site, six apps (same as staging-like) | If production already has several sites, Stage 2 and the migration order change; re-run Stage 1 against production metadata, read-only (`ls sites/`, `bench --site all list-apps`, no secrets) |
| Q2 | Hosting platform for production (single VM, several VMs, cloud) | One Docker host | More hosts make the "dedicated host" trigger cheap and strengthen the design |
| Q3 | Clients-per-instance model: does one NXERP instance serve one organisation only? | One organisation | A multi-client SaaS would need per-client DB or per-client stacks; this design does not address it |
| Q4 | May Helpdesk keep **writing** to ERPNext Customers (D2, D4, D5)? | No: ERPNext owns Customer master data; Helpdesk read-only | If yes, the bridge needs a scoped write API (a bigger attack surface) |
| Q5 | Who manages business roles (`Agent`, `Sales User`, ...): each app's admins or `id`? | Each app's admins; `id` only grants app access | If `id`, `id` must carry per-app role catalogues and provisioning grows |
| Q6 | Is a cross-origin redirect to per-app hostnames acceptable for "one login"? | Yes, with SSO so the user signs in once | Path routing on one host is possible but shares cookies across stacks and weakens isolation |
| Q7 | Where do **customers** (portal users) authenticate? | On `id` (one identity per person, per CLAUDE.md), provisioned to `hd` only | Local Helpdesk customer accounts would break "no per-app credentials"; putting customers on `id` makes `id` hold customer PII (classify it standard tier) |
| Q8 | Data classification: which ERPNext and Helpdesk data are regulated (financial, HR, personal)? Any compliance obligations (retention, residency)? | Finance and future HR are restricted; Helpdesk and identity standard | Changes the tier of each app and the pruning rules for core rows (Contact, Communication) in `hd` |
| Q9 | Acceptable freeze window and acceptable `id` outage | 2 hours; id outage tolerated for minutes, existing app sessions continue | A shorter window needs delta tooling earlier |
| Q10 | Is `telephony` going to be used by apps other than Helpdesk? | No | If yes, it can no longer sit inside the `hd` stack |

## Facts only a human or a live environment can supply (UNVERIFIED items)

| Item | Needed | Exact command in `evidence-log.md` |
| --- | --- | --- |
| Installed apps and table ownership | a dev site or restored copy | section C1 to C3 |
| DB grants of the live account, global privileges, wildcard hosts | same | C4 |
| Whether ERPNext code reads Helpdesk data | the bench `apps/` directory | C6 |
| Whether sessions live in Redis cache (H2 residual risk) | bench source | C7 |
| Role mapping from login claims (H5) | bench source plus a spike | C8 |
| Production site count | read-only access by the owner | Q1 |
| Rehearsal results | scratch environment | 07 section 4 |
