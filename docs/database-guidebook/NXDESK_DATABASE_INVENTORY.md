# NXDESK database inventory

Investigated 2026-12-03, read-only. V = verified, I = inferred, U = unknown. Same facts as `NXDESK_DATABASE_COMPLETE_GUIDEBOOK.html`.

## Engines

| Environment | Engine | Version | Where | Label |
|---|---|---|---|---|
| Local Docker | MariaDB | 11.8.9 (`mariadb:11.8`) | 3 containers, no host port published | V |
| Production (Hostinger `srv1914640`, Ubuntu 24.04.4) | MariaDB | 10.11.14 | systemd service on the same host, `db_host` 127.0.0.1 | V |
| Staging / CI | Docker stacks described in workflows | n/a | whether any run happened | U |

## Databases

| Database | Site | Applications | Tables | Server | Status |
|---|---|---|---|---|---|
| `_47f6ec8e9c9f77af` | erp.example.test (local) | frappe, erpnext, payments, nxerp, india_compliance | 800 | mariadb-restricted | V |
| `_ef340b4788ffbe8d` | hd.example.test (local) | frappe, telephony, helpdesk, nxerp | 329 (326 InnoDB, 3 MyISAM) | mariadb-standard | V |
| `_f697081c82d64570` | id.example.test (local, identity) | frappe, nxerp | 271 | mariadb-standard | V |
| `_c09ed61809dd079c` | not identified | ? | 767 | mariadb-restricted | V count, U owner |
| `nxerp_shared` | none (shared read layer) | plain SQL | 24 | shared-db | V |
| `_812d4f6bbe23bd00`, `_3fbf87de71b08455` | nxerp-scratch.localhost, phase3.localhost | frappe, erpnext, helpdesk, nxerp | not counted | scratch stack | V config |
| `nxerp_db` | nxerp.nxsys.in (prod) | see site_config | not queried | prod MariaDB | V name, U contents |
| `_cff2e701e0382be5` | nxdesk.nxsys.in (prod, identity) | see site_config | not queried | prod MariaDB | V name |
| `helpdesk_db` | helpdesk.nxsys.in (prod) | see site_config | not queried | prod MariaDB | V name |

Foreign-key constraints: 0 in every Frappe database (V). Links are varchar columns checked by Frappe code.

## Important tables (hd site, row counts only; no record contents read)

| Table | App | Purpose | Key columns | Rows |
|---|---|---|---|---|
| tabDocType | frappe | record type definitions | name, module, istable, issingle | 357 |
| tabDocField | frappe | field definitions | parent, fieldname, fieldtype, options | 4033 |
| tabUser | frappe | logins | name (email), enabled, user_type | 27 |
| tabRole | frappe | roles | name | 39 |
| tabSingles | frappe | settings key/value | doctype, field, value | 655 |
| tabVersion | frappe | change history | ref_doctype, docname, data | 558 |
| tabCommunication | frappe | emails and comments | reference_doctype, reference_name, communication_type | 192 |
| tabHD Ticket | helpdesk | tickets | name, subject, raised_by, status, priority, ticket_type, agent_group, customer, contact, sla, creation | 53 |
| tabHD Agent / HD Team / HD Customer | helpdesk | agents, teams, customer orgs | name | 21 / 10 / not counted |
| tabNXERP Peer | nxerp | sibling app registry | internal URL, site name, API key | V exists in erp DB |
| tabNXERP Enquiry | nxerp | public contact-form messages | full_name, email, message, kind, status | not present locally (migrate not run) |

Indexes on tabHD Ticket: PRIMARY(name), creation, modified, status, sla, FULLTEXT(subject), FULLTEXT(description) (V).

Shared database tables (V): entity_customer, entity_contact, entity_ticket_summary, entity_user_ref, entity_org_unit, entity_employee_ref, entity_project_ref, consumer_credential, consumer_grant, contract_registry, read_audit, sync_cursor, sync_metric, sync_dead_letter, schema_migrations, plus `ctl_*` tables and `v_*` views.

## Unknowns

Production table counts and contents; production MariaDB data directory and bind address; purpose of `_c09ed61809dd079c`; contents of older local volumes (`frappe-dev_*`, `nxerp-develop_*`, `nxerp-dev_*`).
