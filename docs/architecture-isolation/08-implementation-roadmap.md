# 08 Implementation roadmap

Owners are roles. Every stage ends in an approval gate: a named role signs the stage off against its verification criteria. "Approved by owner" below means the product/IT owner, not an assumption (ASSUMPTION: roles exist as named; map to people in the owner action list). Effort sizes are relative (S under 1 week, M 1 to 3 weeks, L over 3 weeks) and are JUDGMENT.

| Stage | Outcome | Depends on | Key risks | Verification criteria | Owner role | Size |
| --- | --- | --- | --- | --- | --- | --- |
| **S0 Decisions and runtime facts** | Owner answers Q1 to Q8 (open-questions.md); Stage 2 queries run on a dev copy (evidence-log section C); production site count known | this document set | production is multi-site already (would change scope) | Stage 2 UNVERIFIED items turned FACT or ASSUMPTION; ADR-008 drafted | Product owner, architect | S |
| **S1 Harden the current single site** | Root credential out of long-running containers; per-service secrets; encrypted backups; first restore drill; container limits | none (can start now) | low | V5, V7 pass on the current stack | Infrastructure owner | S |
| **S2 Stack template and networks** | One stack template (compose project, own Redis, `sites` volume, network, DB user, `create-site` one-shot); two MariaDB instances; edge routes by host | S1 | topology complexity; nothing has run on GitHub CI yet (FACT) | V1 to V4, V6 pass on empty stacks | Platform engineer | M |
| **S3 Federation** | OAuth provider on `id`, Social Login Key on app sites, provisioning with outbox, reconcile, revoke; `safe_target` allowlist; registry `origin` | S2; spike result on role mapping and userinfo | **security-critical code**; open-redirect regression | V8 passes; the full existing matrix passes per site; two reviewers on `routing.py` and `federation/` (CODEOWNERS) | Platform engineer, security reviewer | L |
| **S4 ERP bridge** | `nxerp.bridge.v1` provider; Helpdesk consumer replacing D1/D2/D4/D5/D6; removal of write path HD to ERP | S2; owner decision Q4 | behaviour change for support teams using the sync | V9, V11 pass; Helpdesk suite passes with ERPNext absent and present | Helpdesk lead, platform engineer | M |
| **S5 Delta tool and migration tooling** | prune scripts, reconcile scripts, delta export/import, identity-only copy | S3, S4 | tool correctness | rehearsal R1 to R10 pass twice in a row | Database lead | M |
| **S6 Dress rehearsals** | measured runbook, accepted freeze window | S5 | `uninstall-app` surprises (UNVERIFIED) | section 4 of 07 all pass | Release manager | M |
| **S7 Production cutover (Helpdesk and `id`)** | `hd` and `id` live; source complete | S6, owner sign-off, V10 pen test | cutover defects | reconciliation equal; canary passes | Release manager, owner | S |
| **S8 Decision point D and cleanup** | Helpdesk removed from `erp` site | S7, 7 days | irreversible step | RP-final restore drill passed; owner sign-off recorded | Owner, release manager | S |
| **S9 Restricted DB tier** | `erp` on its own MariaDB instance | S8 | dump/restore time for the largest site | V1, V2 on the new instance; restore drill | Database lead | S to M |
| **S10 Operate** | monitoring (04 section 2), quarterly per-app restore drills, per-app rotation of DB, Redis and bridge secrets | S9 | alert fatigue | drills logged | Operations | ongoing |

Dependencies in one line: S0 and S1 first and in parallel; S2 then S3 and S4 in parallel; S5, S6, S7, S8, S9 in order.

New-app procedure once S2 to S3 exist: copy the stack template; add one `AppEntry` with `origin`; grant via `id`; add contract tests. No existing stack changes (R5).
