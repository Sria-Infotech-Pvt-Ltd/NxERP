"""AIRA links on HD Agent: the hourly AIRA match only suggests (helpdesk.integrations.external.aira_mapping), an
Agent Manager confirms, and only a Confirmed link of an active agent receives Project Budgeting employee tasks.
Also the one-off upgrade of earlier, unconfirmed AIRA Employee IDs. Every AIRA and PBT call is mocked; all people
and ids are fictional."""

import json
from unittest.mock import patch

import frappe
import requests
from frappe.tests.utils import FrappeTestCase

from helpdesk.api import aira_link as aira_link_api
from frappe.utils.synchronization import filelock

from helpdesk.integrations.external import (
    aira_connection_check,
    aira_link,
    aira_mapping,
    aira_verification,
    hrms,
    pbt_task_sync,
)
from helpdesk.integrations.external.client import ExternalAPIError
from helpdesk.integrations.external.mapping import map_aira_employee_to_user, map_aira_employees_to_users
from helpdesk.patches import require_confirmed_aira_links
from helpdesk.test_utils import (
    AIRA_LINK_CLEARED,
    INVALID_JSON,
    FakePBTServer,
    FakeResponse,
    aira_directory,
    aira_employee,
    confirm_aira_link_as,
    create_agent,
    get_synced_task,
    make_agent_manager,
    make_system_manager,
    make_task,
    mock_external_api,
    pbt_task,
    reset_pbt_sync_state,
    set_agent_active,
    set_agent_aira_employee_id,
    set_agent_aira_link_as,
    unique_email,
)

EMPLOYEE = "aira-employee@example.com"
OTHER = "aira-other@example.com"
STRANGER = aira_employee("EMP9", "someone.else@example.com")
LINK_FIELDS = ("aira_link_status", "aira_employee_id", "aira_suggested_employee_id")


def link(user):
    return frappe.db.get_value("HD Agent", {"user": user}, list(AIRA_LINK_CLEARED), as_dict=True)


def link_summary(user):
    row = link(user)
    return tuple(row[f] for f in LINK_FIELDS)


def employee_task(task_id, code):
    return pbt_task(task_id, assignee={"resource_type": "employee", "resource_code": code, "resource_name": code})


def reset_agents(*users):
    frappe.set_user("Administrator")
    for user in users:
        create_agent(user)
        frappe.db.set_value("HD Agent", {"user": user}, {**AIRA_LINK_CLEARED, "is_active": 1})


class TestAiraEmployeeMatching(FrappeTestCase):
    def setUp(self):
        reset_agents(EMPLOYEE, OTHER)
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def match(self, rows, **kwargs):
        with mock_external_api(aira_directory(rows, **kwargs)):
            return aira_mapping.run_matching()

    def test_a_new_agent_has_no_link(self):
        user = unique_email("aira-new")
        create_agent(user)
        row = link(user)
        self.assertEqual(row.aira_link_status, "Not linked")
        self.assertEqual(
            {k: v for k, v in row.items() if k != "aira_link_status" and v}, {}, "no id, suggestion or confirmation"
        )
        self.assertIsNone(map_aira_employee_to_user("EMP1"))

    def test_an_unlinked_agent_gets_a_suggestion_by_email_ignoring_case_and_nothing_else(self):
        stats = self.match([aira_employee("EMP1", EMPLOYEE.upper())])
        self.assertEqual(stats["suggested"], 1)
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))
        row = link(EMPLOYEE)
        self.assertFalse(row.aira_confirmed_by or row.aira_confirmed_on or row.aira_email_fingerprint)
        self.assertEqual(link_summary(OTHER), ("Not linked", None, None))
        self.assertIsNone(map_aira_employee_to_user("EMP1"))

    def test_every_page_is_read(self):
        rows = [aira_employee(f"X{n}", f"x{n}@example.com") for n in range(150)] + [aira_employee("EMP1", EMPLOYEE)]
        self.match(rows)
        self.assertEqual(link(EMPLOYEE).aira_suggested_employee_id, "EMP1")

    def test_an_email_shared_by_two_active_employees_suggests_nobody(self):
        stats = self.match([aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", EMPLOYEE)])
        self.assertEqual(stats["ambiguous"], 1)
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_an_inactive_employee_is_not_suggested(self):
        self.match([aira_employee("EMP1", EMPLOYEE, is_active=False)])
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_an_inactive_agent_gets_no_suggestion(self):
        set_agent_active(EMPLOYEE, False)
        self.match([aira_employee("EMP1", EMPLOYEE)])
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_inactive_employees_are_requested_and_only_needed_fields_are_kept(self):
        rows = [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", OTHER, is_active=False)]
        with mock_external_api(aira_directory(rows)) as calls:
            directory = hrms.get_employee_directory()
        self.assertEqual(calls[0][1], {"page": 1, "page_size": 100, "include_inactive": "true"})
        self.assertEqual(calls[0][2]["X-API-Key"], "test-hrms-key")
        self.assertEqual(
            directory,
            [
                {"employee_id": "EMP1", "email": EMPLOYEE, "is_active": True},
                {"employee_id": "EMP2", "email": OTHER, "is_active": False},
            ],
        )

    def test_a_record_seen_twice_while_the_list_shifts_is_counted_once(self):
        def shifting(url, params, headers):
            # Page 2 repeats the last row of page 1, as when a record is added during paging.
            page = params["page"]
            results = [aira_employee("EMP1", EMPLOYEE)] if page == 1 else [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", OTHER)]
            return FakeResponse(
                {"status": "success", "data": {"count": 2, "page": page, "page_size": 1, "total_pages": 2, "results": results}}
            )

        with mock_external_api(shifting) as calls:
            directory = hrms.get_employee_directory()
        self.assertEqual([c[1]["page"] for c in calls], [1, 2])
        self.assertEqual([e["employee_id"] for e in directory], ["EMP1", "EMP2"])

    def test_matching_never_writes_the_employee_id_or_a_confirmation(self):
        self.match([aira_employee("EMP1", EMPLOYEE)])
        self.assertIsNone(link(EMPLOYEE).aira_employee_id)
        for changes in (
            {"aira_employee_id": "EMP1"},
            {"aira_link_status": "Confirmed"},
            {"aira_confirmed_by": "Administrator"},
            {"aira_email_fingerprint": "0" * 64},
        ):
            with self.subTest(changes=list(changes)):
                doc = frappe.get_doc("HD Agent", {"user": EMPLOYEE})
                doc.update(changes)
                doc.flags.from_aira_matching = True
                with self.assertRaises(frappe.PermissionError):
                    doc.save(ignore_permissions=True)
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))

    def test_matching_never_changes_a_suggested_confirmed_or_paused_link(self):
        manager = make_agent_manager()
        self.match([aira_employee("OLD", EMPLOYEE)])
        confirm_aira_link_as(manager, OTHER, "EMP-C")
        third = unique_email("aira-third")
        reset_agents(third)
        confirm_aira_link_as(manager, third, "EMP-P")
        set_agent_aira_link_as(manager, third, "Paused", aira_pause_reason="Checking with HR")

        rows = [aira_employee("NEW", EMPLOYEE), aira_employee("EMP-X", OTHER), aira_employee("EMP-Y", third)]
        stats = self.match(rows)
        self.assertEqual(stats["suggested"], 0)
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "OLD"))
        self.assertEqual(link_summary(OTHER), ("Confirmed", "EMP-C", None))
        self.assertEqual(link_summary(third), ("Paused", "EMP-P", None))
        self.assertEqual(stats["confirmed_review"], 1, "EMP-C is no longer listed with OTHER's email")

    def test_an_id_confirmed_for_another_agent_is_never_suggested(self):
        manager = make_agent_manager()
        confirm_aira_link_as(manager, OTHER, "EMP1")
        stats = self.match([aira_employee("EMP1", EMPLOYEE)])
        self.assertEqual(stats["conflicts"], 1)
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))
        self.assertEqual(link_summary(OTHER), ("Confirmed", "EMP1", None))

    def test_confirmed_links_aira_no_longer_backs_are_counted_and_left_alone(self):
        manager = make_agent_manager()
        confirm_aira_link_as(manager, EMPLOYEE, "EMP1")
        confirm_aira_link_as(manager, OTHER, "EMP2")
        backed = self.match([aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", OTHER)])
        for rows in (
            [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", OTHER, is_active=False)],
            [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", "renamed@example.com")],
            [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2-FIXED", OTHER)],
        ):
            with self.subTest(rows=[r["employee_id"] for r in rows]):
                stats = self.match(rows)
                self.assertEqual(stats["confirmed_review"] - backed["confirmed_review"], 1)
                self.assertEqual(link_summary(OTHER), ("Confirmed", "EMP2", None))

    def test_an_error_body_changes_nothing(self):
        self.match([aira_employee("EMP1", EMPLOYEE)])
        error = {"status": "error", "message": "Something failed.", "data": {}}
        with mock_external_api(lambda *a: FakeResponse(error)), self.assertRaises(ExternalAPIError):
            aira_mapping.run_matching()
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))

    def test_a_successful_empty_list_changes_nothing_however_often_it_comes(self):
        manager = make_agent_manager()
        self.match([aira_employee("EMP1", EMPLOYEE)])
        confirm_aira_link_as(manager, OTHER, "EMP2")
        for run in range(4):
            stats = self.match([])
            self.assertTrue(stats["empty_list"], run)
            self.assertEqual(stats["suggested"], 0, run)
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))
        self.assertEqual(link_summary(OTHER), ("Confirmed", "EMP2", None))

    def test_a_list_with_no_usable_record_counts_as_empty(self):
        stats = self.match([{**aira_employee("", EMPLOYEE)}, {**aira_employee("EMP2", OTHER), "full_name": ""}])
        self.assertTrue(stats["empty_list"])
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_the_hourly_job_warns_about_an_empty_list_without_changing_anything(self):
        self.match([aira_employee("EMP1", EMPLOYEE)])
        before = frappe.db.count("Error Log")
        with mock_external_api(aira_directory([])):
            aira_mapping.run_hourly_job()
        self.assertEqual(frappe.db.count("Error Log"), before + 1)
        log = frappe.get_last_doc("Error Log")
        self.assertIn("empty employee list", log.method)
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))

    def test_an_incomplete_employee_list_changes_nothing(self):
        rows = [aira_employee(f"X{n}", f"x{n}@example.com") for n in range(150)] + [aira_employee("EMP1", EMPLOYEE)]
        with self.assertRaises(Exception):
            self.match(rows, fail_page=2)
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_active_agents_with_no_link_and_no_match_are_counted(self):
        # Other agents on the test site are counted too, so compare runs instead of absolute numbers.
        without = self.match([aira_employee("EMP2", OTHER)])  # EMPLOYEE has no AIRA employee
        frappe.db.set_value("HD Agent", {"user": OTHER}, AIRA_LINK_CLEARED)
        suggested = self.match([aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", OTHER)])
        self.assertEqual(without["unmatched_active"] - suggested["unmatched_active"], 1)
        self.assertEqual(suggested["awaiting_confirmation"] - without["awaiting_confirmation"], 1)
        set_agent_active(EMPLOYEE, False)
        frappe.db.set_value("HD Agent", {"user": EMPLOYEE}, AIRA_LINK_CLEARED)
        inactive = self.match([aira_employee("EMP2", OTHER)])
        self.assertEqual(inactive["unmatched_active"], suggested["unmatched_active"], "an inactive agent is not counted")

    def test_the_review_log_holds_counts_only_and_is_written_once_per_change(self):
        rows = [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", EMPLOYEE)]
        title = "AIRA employee matching: agents need review"
        before = frappe.db.count("Error Log", {"method": title})
        with mock_external_api(aira_directory(rows)):
            aira_mapping.run_hourly_job()
            aira_mapping.run_hourly_job()
        self.assertEqual(frappe.db.count("Error Log", {"method": title}), before + 1)
        log = frappe.get_last_doc("Error Log")
        self.assertIn("1 with an email shared by several AIRA employees", log.error)
        self.assertIn("awaiting an Agent Manager's confirmation", log.error)
        for private in (EMPLOYEE, OTHER, "EMP1", "EMP2", "Employee EMP"):
            self.assertNotIn(private, log.error)

        with mock_external_api(aira_directory([aira_employee("EMP1", EMPLOYEE)])):
            aira_mapping.run_hourly_job()
        self.assertEqual(frappe.db.count("Error Log", {"method": title}), before + 2)

    def test_the_hourly_job_does_nothing_unless_the_sync_is_on(self):
        rows = [aira_employee("EMP1", EMPLOYEE)]
        with mock_external_api(aira_directory(rows), {"PBT_TASK_SYNC": "0"}) as calls:
            aira_mapping.run_hourly_job()
        self.assertEqual(calls, [])
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_the_scheduled_hourly_job_never_contacts_aira_even_with_the_sync_on(self):
        # Owner decision 2026-12-28: the job stays registered in hooks.py but does nothing.
        self.assertIn(
            "helpdesk.integrations.external.aira_mapping.sync_aira_employee_ids",
            frappe.get_hooks("scheduler_events")["cron"]["15 * * * *"],
        )
        rows = [aira_employee("EMP1", EMPLOYEE)]
        errors = frappe.db.count("Error Log")
        with mock_external_api(aira_directory(rows), {"PBT_TASK_SYNC": "1"}) as calls:
            self.assertIsNone(aira_mapping.sync_aira_employee_ids())
        self.assertEqual(calls, [])
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))
        self.assertEqual(frappe.db.count("Error Log"), errors)


class TestAiraLinkRules(FrappeTestCase):
    """What an Agent Manager, an agent and Helpdesk itself may do with an agent's AIRA link."""

    def setUp(self):
        reset_agents(EMPLOYEE, OTHER)
        self.manager = make_agent_manager()
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def test_a_manager_confirms_a_link_and_helpdesk_records_who_and_when(self):
        confirm_aira_link_as(self.manager, EMPLOYEE, " EMP1 ")
        row = link(EMPLOYEE)
        self.assertEqual((row.aira_link_status, row.aira_employee_id), ("Confirmed", "EMP1"))
        self.assertEqual(row.aira_confirmed_by, self.manager)
        self.assertTrue(row.aira_confirmed_on and row.aira_mapped_on)
        self.assertEqual(row.aira_email_fingerprint, aira_link.email_fingerprint(EMPLOYEE))
        self.assertEqual(map_aira_employee_to_user("EMP1"), EMPLOYEE)

    def test_a_manager_accepts_a_suggestion_by_confirming_it(self):
        with mock_external_api(aira_directory([aira_employee("EMP1", EMPLOYEE)])):
            aira_mapping.run_matching()
        agent = frappe.get_doc("HD Agent", {"user": EMPLOYEE})
        confirm_aira_link_as(self.manager, EMPLOYEE, agent.aira_suggested_employee_id)
        self.assertEqual(link_summary(EMPLOYEE), ("Confirmed", "EMP1", None))
        self.assertEqual(link(EMPLOYEE).aira_confirmed_by, self.manager)

    def test_an_id_is_linked_only_by_confirming(self):
        for status in ("Not linked", "Suggested"):
            with self.subTest(status=status), self.assertRaises(frappe.ValidationError):
                set_agent_aira_link_as(self.manager, EMPLOYEE, status, "EMP1")
        with self.assertRaises(frappe.ValidationError):
            set_agent_aira_link_as(self.manager, EMPLOYEE, employee_id="EMP1")
        with self.assertRaises(frappe.ValidationError):
            set_agent_aira_link_as(self.manager, EMPLOYEE, "Confirmed", None)
        with self.assertRaises(frappe.ValidationError):
            set_agent_aira_link_as(self.manager, EMPLOYEE, "Confirmed", "EMP1")
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_only_a_confirmed_link_can_be_paused_and_a_pause_keeps_the_id(self):
        with self.assertRaises(frappe.ValidationError):
            set_agent_aira_link_as(self.manager, EMPLOYEE, "Paused", "EMP1")
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        set_agent_aira_link_as(self.manager, EMPLOYEE, "Paused", aira_pause_reason="Email changed in AIRA")
        row = link(EMPLOYEE)
        self.assertEqual((row.aira_link_status, row.aira_employee_id), ("Paused", "EMP1"))
        self.assertEqual(row.aira_pause_reason, "Email changed in AIRA")
        self.assertIsNone(map_aira_employee_to_user("EMP1"))
        with self.assertRaises(frappe.ValidationError):
            set_agent_aira_link_as(self.manager, EMPLOYEE, employee_id="EMP2")

        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        row = link(EMPLOYEE)
        self.assertEqual((row.aira_link_status, row.aira_pause_reason), ("Confirmed", None))
        self.assertEqual(map_aira_employee_to_user("EMP1"), EMPLOYEE)

    def test_unlinking_clears_the_id_and_the_confirmation(self):
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        set_agent_aira_link_as(self.manager, EMPLOYEE, "Not linked")
        row = link(EMPLOYEE)
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))
        self.assertFalse(row.aira_confirmed_by or row.aira_confirmed_on)
        self.assertIsNone(map_aira_employee_to_user("EMP1"))

    def test_an_agent_cannot_change_their_own_link(self):
        for status, employee_id, extra in (
            ("Confirmed", "EMP-STOLEN", {}),
            ("Paused", None, {}),
            ("Not linked", None, {"aira_pause_reason": "mine"}),
        ):
            with self.subTest(status=status), self.assertRaises(frappe.PermissionError):
                set_agent_aira_link_as(EMPLOYEE, EMPLOYEE, status, employee_id, **extra)
        frappe.set_user(EMPLOYEE)
        agent = frappe.db.get_value("HD Agent", {"user": EMPLOYEE})
        for field, value in (("aira_employee_id", "EMP-STOLEN"), ("aira_link_status", "Confirmed")):
            with self.subTest(field=field), self.assertRaises(frappe.PermissionError):
                frappe.client.set_value("HD Agent", agent, field, value)
        frappe.set_user("Administrator")
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_nobody_types_in_link_details_helpdesk_records(self):
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        for field, value in (
            ("aira_employee_id", "EMP2"),
            ("aira_confirmed_by", "Administrator"),
            ("aira_confirmed_on", "2026-01-01 00:00:00"),
            ("aira_email_fingerprint", "0" * 64),
            ("aira_suggested_employee_id", "EMP2"),
            ("aira_record_id", "R-1"),
            ("aira_mapping_source", "Manual"),
        ):
            with self.subTest(field=field), self.assertRaises(frappe.ValidationError):
                set_agent_aira_link_as("Administrator", EMPLOYEE, **{field: value})
        self.assertEqual(link(EMPLOYEE).aira_confirmed_by, self.manager)

    def test_a_form_save_of_unchanged_link_details_is_accepted(self):
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        agent = frappe.get_doc("HD Agent", {"user": EMPLOYEE})
        confirmed_on = str(agent.aira_confirmed_on)
        set_agent_aira_link_as(self.manager, EMPLOYEE, aira_confirmed_on=confirmed_on, agent_name=agent.agent_name)
        self.assertEqual(link(EMPLOYEE).aira_confirmed_by, self.manager)

    def test_an_agent_cannot_deactivate_or_reactivate_themselves(self):
        with self.assertRaises(frappe.PermissionError):
            set_agent_active(EMPLOYEE, False, as_user=EMPLOYEE)
        agent = frappe.db.get_value("HD Agent", {"user": EMPLOYEE})
        frappe.set_user(EMPLOYEE)
        with self.assertRaises(frappe.PermissionError):
            frappe.client.set_value("HD Agent", agent, "is_active", 0)
        frappe.set_user("Administrator")
        self.assertEqual(frappe.db.get_value("HD Agent", agent, "is_active"), 1)

        set_agent_active(EMPLOYEE, False, as_user=self.manager)
        with self.assertRaises(frappe.PermissionError):
            set_agent_active(EMPLOYEE, True, as_user=EMPLOYEE)
        self.assertEqual(frappe.db.get_value("HD Agent", agent, "is_active"), 0)
        set_agent_active(EMPLOYEE, True, as_user=self.manager)
        self.assertEqual(frappe.db.get_value("HD Agent", agent, "is_active"), 1)

    def test_an_agent_can_still_change_their_own_availability(self):
        frappe.set_user(EMPLOYEE)
        agent = frappe.get_doc("HD Agent", {"user": EMPLOYEE})
        agent.availability = agent.availability
        agent.user_image = None
        agent.save()

    def test_only_confirmed_links_of_active_agents_with_enabled_users_map(self):
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        confirm_aira_link_as(self.manager, OTHER, "EMP2")
        self.assertEqual(map_aira_employees_to_users(["EMP1", "EMP2", "EMP3", None]), {"EMP1": EMPLOYEE, "EMP2": OTHER})
        set_agent_active(OTHER, False, as_user=self.manager)
        self.assertEqual(map_aira_employees_to_users(["EMP1", "EMP2"]), {"EMP1": EMPLOYEE})
        frappe.db.set_value("User", EMPLOYEE, "enabled", 0)
        self.assertEqual(map_aira_employees_to_users(["EMP1", "EMP2"]), {})


class TestAiraConnectionCheck(FrappeTestCase):
    """aira_connection_check.check_aira: one request, counts and field names only."""

    PERSON = aira_employee("EMP1", "private.person@example.com")
    PRIVATE = ("EMP1", "private.person@example.com", "Employee EMP1", "0000000000", "Sample Department", "test-hrms-key")

    def setUp(self):
        frappe.set_user("Administrator")

    def assert_nothing_private(self, report):
        text = json.dumps(report)
        for value in self.PRIVATE:
            self.assertNotIn(value, text)

    def test_one_request_with_page_size_one_and_only_counts_and_field_names(self):
        rows = [self.PERSON] + [aira_employee(f"X{n}", f"x{n}@example.com") for n in range(4)]
        errors = frappe.db.count("Error Log")
        with mock_external_api(aira_directory(rows, page_size=1)) as calls:
            report = aira_connection_check.check_aira()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "http://hrms.invalid/api/external/employees/")
        self.assertEqual(calls[0][1], {"page": 1, "page_size": 1})
        self.assertEqual(
            report,
            {
                "configured": True,
                "requests_sent": 1,
                "http_status": 200,
                "fields": ["data", "message", "status"],
                "body_status": "success",
                "data_fields": ["count", "page", "page_size", "results", "total_pages"],
                "count": 5,
                "page": 1,
                "page_size": 1,
                "total_pages": 5,
                "records_returned": 1,
                "record_fields": sorted(self.PERSON),
            },
        )
        self.assert_nothing_private(report)
        self.assertEqual(frappe.db.count("Error Log"), errors)
        self.assertIsNone(frappe.cache.get_value(hrms.EMPLOYEES_CACHE_KEY, expires=True, use_local_cache=False))

    def test_redirects_are_not_followed_and_nothing_is_retried(self):
        config = {"HRMS_API_BASE_URL": "http://hrms.invalid", "HRMS_API_KEY": "test-hrms-key"}
        with patch("requests.get", return_value=FakeResponse({}, 302)) as get, patch.dict("os.environ", config):
            report = aira_connection_check.check_aira()
        self.assertEqual(get.call_count, 1)
        self.assertIs(get.call_args.kwargs["allow_redirects"], False)
        self.assertEqual(report["http_status"], 302)

    def test_error_answers_show_the_status_only(self):
        for status, body in ((401, {"detail": "Invalid key for private.person@example.com"}), (429, {}), (500, None)):
            with self.subTest(status=status), mock_external_api(lambda *a, s=status, b=body: FakeResponse(b, s)) as calls:
                report = aira_connection_check.check_aira()
            self.assertEqual(len(calls), 1)
            self.assertEqual(report["http_status"], status)
            self.assert_nothing_private(report)

    def test_an_error_body_from_aira_shows_its_status_word_but_not_its_message(self):
        error = {"status": "error", "message": "No employee private.person@example.com", "data": {}}
        with mock_external_api(lambda *a: FakeResponse(error, 404)):
            report = aira_connection_check.check_aira()
        self.assertEqual((report["http_status"], report["body_status"]), (404, "error"))
        self.assert_nothing_private(report)

    def test_unexpected_bodies_are_described_by_type(self):
        with mock_external_api(lambda *a: INVALID_JSON):
            self.assertEqual(aira_connection_check.check_aira()["body"], "not JSON")
        with mock_external_api(lambda *a: FakeResponse(["private.person@example.com"])):
            report = aira_connection_check.check_aira()
        self.assertEqual(report["body"], "list")
        self.assert_nothing_private(report)

    def test_network_failures_show_the_error_type_only(self):
        def fail(*a):
            raise requests.exceptions.ConnectionError("http://hrms.invalid/?key=test-hrms-key")

        with mock_external_api(fail):
            report = aira_connection_check.check_aira()
        self.assertEqual(report["error"], "ConnectionError")
        self.assert_nothing_private(report)

    def test_without_url_and_key_nothing_is_sent(self):
        for config in ({}, {"HRMS_API_BASE_URL": "http://hrms.invalid"}, {"HRMS_API_KEY": "test-hrms-key"}):
            with self.subTest(config=list(config)), mock_external_api(aira_directory([self.PERSON]), config) as calls:
                self.assertEqual(aira_connection_check.check_aira(), {"configured": False, "requests_sent": 0})
            self.assertEqual(calls, [])

    def test_it_cannot_be_called_over_http(self):
        self.assertNotIn(aira_connection_check.check_aira, frappe.whitelisted)


class TestPBTTaskReassignment(FrappeTestCase):
    """Only an active agent with a Confirmed AIRA link receives Project Budgeting employee tasks."""

    def setUp(self):
        reset_agents(EMPLOYEE, OTHER)
        self.manager = make_agent_manager()
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def sync(self, *tasks):
        with mock_external_api(FakePBTServer(tasks)):
            pbt_task_sync.run_sync()

    def visible_to(self, user):
        frappe.set_user(user)
        try:
            return set(frappe.get_list("HD Task", pluck="name"))
        finally:
            frappe.set_user("Administrator")

    def add_history(self, task_name):
        doc = frappe.get_doc("HD Task", task_name)
        comment = doc.add_comment("Comment", "A note that must stay")
        attachment = frappe.get_doc(
            {"doctype": "File", "file_name": "note.txt", "content": b"kept", "is_private": 1,
             "attached_to_doctype": "HD Task", "attached_to_name": task_name}
        ).insert(ignore_permissions=True)
        return comment.name, attachment.name

    def assert_history_kept(self, task_name, comment, attachment):
        self.assertTrue(frappe.db.exists("HD Task", task_name))
        self.assertTrue(frappe.db.exists("Comment", comment))
        self.assertTrue(frappe.db.exists("File", attachment))

    def test_a_suggestion_from_the_email_match_grants_no_task(self):
        self.sync(employee_task(1, "EMP1"))
        with mock_external_api(aira_directory([aira_employee("EMP1", EMPLOYEE)])):
            aira_mapping.run_matching()
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertNotIn(get_synced_task(1).name, self.visible_to(EMPLOYEE))

    def test_link_changes_never_give_a_synced_task_to_the_agent_and_keep_its_history(self):
        self.sync(employee_task(1, "EMP9"))
        task = get_synced_task(1).name
        comment, attachment = self.add_history(task)
        self.assertFalse(get_synced_task(1).assigned_to)

        # Administrators manage synced tasks: a confirmed link gives the agent nothing.
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP9")
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertNotIn(task, self.visible_to(EMPLOYEE))

        set_agent_aira_link_as(self.manager, EMPLOYEE, "Paused", aira_pause_reason="Under review")
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertNotIn(task, self.visible_to(EMPLOYEE))
        # Only super admins see synced tasks; the Agent Manager role alone does not.
        self.assertNotIn(task, self.visible_to(self.manager))
        for super_admin in (make_system_manager(), "Administrator"):
            self.assertIn(task, self.visible_to(super_admin), super_admin)
        self.assert_history_kept(task, comment, attachment)

        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP9")
        self.assertFalse(get_synced_task(1).assigned_to)

        set_agent_aira_link_as(self.manager, EMPLOYEE, "Not linked")
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertNotIn(task, self.visible_to(EMPLOYEE))
        self.assert_history_kept(task, comment, attachment)

    def test_a_confirmed_id_moved_to_another_agent_gives_neither_agent_the_synced_task(self):
        self.sync(employee_task(1, "EMP9"))
        task = get_synced_task(1).name
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP9")
        set_agent_aira_link_as(self.manager, EMPLOYEE, "Not linked")
        confirm_aira_link_as(self.manager, OTHER, "EMP9")
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertNotIn(task, self.visible_to(EMPLOYEE))
        self.assertNotIn(task, self.visible_to(OTHER))
        self.assertNotIn(task, self.visible_to(self.manager))
        self.assertIn(task, self.visible_to(make_system_manager()))

    def test_deactivating_or_reactivating_an_agent_never_hands_over_a_synced_task(self):
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        self.sync(employee_task(1, "EMP1"))
        local = make_task("Local task", assigned_to=EMPLOYEE)
        self.assertFalse(get_synced_task(1).assigned_to)

        set_agent_active(EMPLOYEE, False, as_user=self.manager)
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertNotIn(get_synced_task(1).name, self.visible_to(EMPLOYEE))
        self.assertEqual(frappe.db.get_value("HD Task", local.name, "assigned_to"), EMPLOYEE, "Helpdesk tasks stay")

        set_agent_active(EMPLOYEE, True, as_user=self.manager)
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertEqual(frappe.db.get_value("HD Task", local.name, "assigned_to"), EMPLOYEE, "Helpdesk tasks stay")

    def test_a_new_synced_task_goes_to_no_agent_even_with_a_confirmed_link(self):
        with mock_external_api(aira_directory([aira_employee("EMP1", EMPLOYEE)])):
            aira_mapping.run_matching()
        confirm_aira_link_as(self.manager, OTHER, "EMP2")
        self.sync(employee_task(1, "EMP1"), employee_task(2, "EMP2"))
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertFalse(get_synced_task(2).assigned_to)

    def test_an_hrms_employee_on_a_helpdesk_task_is_assigned_only_through_a_confirmed_link(self):
        employee = {
            "employee_id": "EMP1",
            "employee_name": "Employee EMP1",
            "department": "Sample Department",
            "designation": "Sample Title",
            "email": EMPLOYEE,  # the same email as the agent: not enough on its own
        }
        target = "helpdesk.helpdesk.doctype.hd_task.hd_task.hrms.get_employee"
        with patch(target, return_value=employee):
            unlinked = make_task("Unlinked employee task", hrms_employee_id="EMP1")
        self.assertIsNone(unlinked.assigned_to)

        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        with patch(target, return_value=employee):
            linked = make_task("Linked employee task", hrms_employee_id="EMP1")
        self.assertEqual(linked.assigned_to, EMPLOYEE)


class TestConfirmedAiraLinkUpgrade(FrappeTestCase):
    """helpdesk.patches.require_confirmed_aira_links: earlier AIRA Employee IDs become suggestions."""

    MAPPED_ON = "2026-12-01 10:00:00"

    def setUp(self):
        reset_agents(EMPLOYEE, OTHER)
        self.confirmed = unique_email("aira-confirmed")
        reset_agents(self.confirmed)
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def old_mapping(self, user, employee_id, source):
        """As the earlier code stored it: an id with no confirmation (the status column defaults to Not linked)."""
        frappe.db.set_value(
            "HD Agent",
            {"user": user},
            {"aira_employee_id": employee_id, "aira_mapping_source": source, "aira_mapped_on": self.MAPPED_ON},
        )

    def test_earlier_ids_become_suggestions_and_lose_their_tasks_but_keep_history(self):
        self.old_mapping(EMPLOYEE, "EMP1", "Automatic")
        self.old_mapping(OTHER, "EMP2", "Manual")
        set_agent_aira_employee_id(self.confirmed, "EMP3")
        with mock_external_api(FakePBTServer([employee_task(1, "EMP1"), employee_task(2, "EMP2"), employee_task(3, "EMP3")])):
            pbt_task_sync.run_sync()
        # The earlier code had assigned the first two tasks through those ids.
        frappe.db.set_value("HD Task", get_synced_task(1).name, "assigned_to", EMPLOYEE)
        frappe.db.set_value("HD Task", get_synced_task(2).name, "assigned_to", OTHER)
        task = get_synced_task(1).name
        doc = frappe.get_doc("HD Task", task)
        comment = doc.add_comment("Comment", "Written before the upgrade").name
        local = make_task("Local task", assigned_to=EMPLOYEE).name
        versions = frappe.db.count("Version", {"ref_doctype": "HD Agent", "docname": EMPLOYEE})

        require_confirmed_aira_links.execute()

        for user, old_id, source in ((EMPLOYEE, "EMP1", "Automatic"), (OTHER, "EMP2", "Manual")):
            row = link(user)
            self.assertEqual(link_summary(user), ("Suggested", None, old_id), user)
            self.assertEqual(row.aira_mapping_source, source, "who set it is kept")
            self.assertEqual(str(row.aira_mapped_on), self.MAPPED_ON, "when it was set is kept")
            self.assertFalse(row.aira_confirmed_by or row.aira_confirmed_on or row.aira_email_fingerprint)
        self.assertEqual(link_summary(self.confirmed), ("Confirmed", "EMP3", None))
        self.assertFalse(get_synced_task(1).assigned_to)
        self.assertFalse(get_synced_task(2).assigned_to)
        self.assertFalse(get_synced_task(3).assigned_to, "synced tasks are managed by administrators")
        self.assertEqual(frappe.db.get_value("HD Task", local, "assigned_to"), EMPLOYEE, "Helpdesk tasks stay")
        self.assertTrue(frappe.db.exists("Comment", comment))
        version = frappe.get_all(
            "Version", filters={"ref_doctype": "HD Agent", "docname": EMPLOYEE}, pluck="data", order_by="creation desc"
        )
        self.assertEqual(len(version), versions + 1)
        self.assertIn("EMP1", version[0], "the earlier id is in the version history")

        before = {u: link(u) for u in (EMPLOYEE, OTHER, self.confirmed)}
        require_confirmed_aira_links.execute()
        self.assertEqual({u: link(u) for u in (EMPLOYEE, OTHER, self.confirmed)}, before, "running again changes nothing")

    def test_agents_without_an_id_end_up_not_linked(self):
        frappe.db.set_value("HD Agent", {"user": EMPLOYEE}, "aira_link_status", "")
        require_confirmed_aira_links.execute()
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))


class TestAiraEmailFingerprint(FrappeTestCase):
    def test_the_same_email_in_any_case_or_spacing_gives_the_same_fingerprint(self):
        fingerprint = aira_link.email_fingerprint("person@example.test")
        self.assertRegex(fingerprint, r"^v1:[0-9a-f]{64}$")
        for same in (" Person@Example.TEST ", "PERSON@EXAMPLE.TEST", "\uff50erson@example.test"):  # fullwidth p
            with self.subTest(email=same):
                self.assertEqual(aira_link.email_fingerprint(same), fingerprint)
                self.assertTrue(aira_link.fingerprint_matches(fingerprint, same))
        self.assertNotEqual(aira_link.email_fingerprint("person2@example.test"), fingerprint)
        self.assertFalse(aira_link.fingerprint_matches(fingerprint, "person2@example.test"))

    def test_the_fingerprint_does_not_contain_the_email_and_depends_on_the_site_key(self):
        fingerprint = aira_link.email_fingerprint("person@example.test")
        self.assertNotIn("person", fingerprint)
        import hashlib

        self.assertNotEqual(fingerprint[3:], hashlib.sha256(b"person@example.test").hexdigest(), "keyed, not a bare hash")
        with patch("helpdesk.integrations.external.aira_link.get_encryption_key", return_value="another-site-key"):
            self.assertNotEqual(aira_link.email_fingerprint("person@example.test"), fingerprint)

    def test_unusable_emails_give_no_fingerprint(self):
        for bad in (None, "", "   ", "no-at-sign", "a@b@example.test", "first last@example.test", "@example.test", "x@", 5):
            with self.subTest(email=bad):
                self.assertIsNone(aira_link.normalize_email(bad))
                with self.assertRaises(ValueError):
                    aira_link.email_fingerprint(bad)
                self.assertFalse(aira_link.fingerprint_matches(aira_link.email_fingerprint("p@example.test"), bad))
        self.assertFalse(aira_link.fingerprint_matches(None, "p@example.test"))
        self.assertFalse(aira_link.fingerprint_matches("v1:not-a-fingerprint", "p@example.test"))


class TestAiraLinkConfirmation(FrappeTestCase):
    """The HD Agent form's Confirm AIRA Link action (helpdesk.api.aira_link)."""

    def setUp(self):
        reset_agents(EMPLOYEE, OTHER)
        self.manager = make_agent_manager()
        self.agent = frappe.db.get_value("HD Agent", {"user": EMPLOYEE})
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def call(self, fn, rows, user=None, details=None, **kwargs):
        frappe.set_user(user or self.manager)
        try:
            with mock_external_api(aira_directory(rows, details=details)) as calls:
                return fn(**kwargs), calls
        finally:
            frappe.set_user("Administrator")

    def confirm(self, rows, employee_id="EMP1", user=None, details=None, verified=1):
        return self.call(
            aira_link_api.confirm_aira_link, rows, user, details,
            agent=self.agent, employee_id=employee_id, verified=verified,
        )

    def assert_not_linked(self):
        row = link(EMPLOYEE)
        self.assertIn(row.aira_link_status, ("Not linked", "Suggested"))
        self.assertFalse(row.aira_employee_id or row.aira_email_fingerprint or row.aira_confirmed_by)
        self.assertIsNone(map_aira_employee_to_user("EMP1"))

    def test_checking_a_candidate_shows_who_it_is_but_never_the_email(self):
        with mock_external_api(aira_directory([aira_employee("EMP1", EMPLOYEE)])):
            aira_mapping.run_matching()
        rows = [aira_employee("EMP1", EMPLOYEE)]
        result, calls = self.call(aira_link_api.check_aira_candidate, rows, agent=self.agent, employee_id="EMP1")
        self.assertEqual(
            result,
            {
                "employee_id": "EMP1",
                "employee_name": "Employee EMP1",
                "department": "Sample Department",
                "designation": "Sample Title",
                "email_matches_agent": True,
                "is_suggestion": True,
            },
        )
        self.assertNotIn(EMPLOYEE, json.dumps(result))
        self.assertEqual(calls[0][1]["include_inactive"], "true", "the whole list, inactive included, is read")
        self.assertTrue(calls[-1][0].endswith("/employees/EMP1/"), "then the detail record")
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"), "checking changes nothing")

        other_email = [aira_employee("EMP1", "personal.address@example.test")]
        result, _calls = self.call(aira_link_api.check_aira_candidate, other_email, agent=self.agent, employee_id="EMP1")
        self.assertFalse(result["email_matches_agent"])
        self.assertNotIn("personal.address", json.dumps(result))

    def test_a_manager_confirms_and_the_aira_email_is_kept_only_as_a_fingerprint(self):
        # A personal AIRA email that differs from the Help Desk email can be confirmed by a manager.
        result, _calls = self.confirm([aira_employee("EMP1", "Personal.Address@Example.test"), STRANGER])
        row = link(EMPLOYEE)
        self.assertEqual((row.aira_link_status, row.aira_employee_id), ("Confirmed", "EMP1"))
        self.assertEqual((row.aira_confirmed_by, result["aira_confirmed_by"]), (self.manager, self.manager))
        self.assertTrue(row.aira_confirmed_on)
        self.assertEqual(row.aira_email_fingerprint, aira_link.email_fingerprint("personal.address@example.test"))
        self.assertNotIn("personal", json.dumps(result, default=str))
        self.assertNotIn("aira_email_fingerprint", result)
        self.assertEqual(map_aira_employee_to_user("EMP1"), EMPLOYEE)
        notes = frappe.get_all(
            "Comment", filters={"reference_doctype": "HD Agent", "reference_name": self.agent}, pluck="content"
        )
        self.assertTrue(any("confirmed for employee ID EMP1" in n for n in notes))
        self.assertFalse(any("personal" in n.lower() or "v1:" in n for n in notes))

    def test_the_manager_must_say_they_checked_the_person(self):
        with self.assertRaises(frappe.ValidationError):
            self.confirm([aira_employee("EMP1", EMPLOYEE)], verified=0)
        self.assert_not_linked()

    def test_an_ordinary_agent_cannot_check_confirm_pause_or_remove_even_their_own_link(self):
        rows = [aira_employee("EMP1", EMPLOYEE)]
        for fn, kwargs in (
            (aira_link_api.check_aira_candidate, {"agent": self.agent, "employee_id": "EMP1"}),
            (aira_link_api.confirm_aira_link, {"agent": self.agent, "employee_id": "EMP1", "verified": 1}),
            (aira_link_api.pause_aira_link, {"agent": self.agent, "reason": "mine"}),
            (aira_link_api.remove_aira_link, {"agent": self.agent}),
        ):
            with self.subTest(fn=fn.__name__):
                with self.assertRaises(frappe.PermissionError):
                    _result, calls = self.call(fn, rows, user=EMPLOYEE, **kwargs)
        # The inner functions check too, whatever calls them.
        frappe.set_user(EMPLOYEE)
        with self.assertRaises(frappe.PermissionError), mock_external_api(aira_directory(rows)) as calls:
            aira_link.confirm(self.agent, "EMP1", 1)
        frappe.set_user("Administrator")
        self.assertEqual(calls, [], "AIRA is not even asked")
        self.assert_not_linked()

    def test_a_confirmation_save_is_refused_unless_it_is_complete_and_by_a_manager(self):
        cases = (
            (EMPLOYEE, {}),  # not a manager
            (None, {"aira_email_fingerprint": "made-up"}),
            (None, {"aira_email_fingerprint": None}),
            (None, {"aira_confirmed_by": "Administrator"}),  # someone else as the confirming user
            (None, {"aira_record_id": "R-1"}),
        )
        for user, override in cases:
            with self.subTest(user=user, override=list(override)):
                frappe.set_user(user or self.manager)
                doc = frappe.get_doc("HD Agent", self.agent)
                doc.update(
                    {
                        "aira_link_status": "Confirmed",
                        "aira_employee_id": "EMP1",
                        "aira_email_fingerprint": aira_link.email_fingerprint(EMPLOYEE),
                        "aira_confirmed_by": user or self.manager,
                        "aira_confirmed_on": frappe.utils.now_datetime(),
                        **override,
                    }
                )
                doc.flags.from_aira_confirmation = True
                with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
                    doc.save(ignore_permissions=True)
                frappe.set_user("Administrator")
        self.assert_not_linked()

    def test_unclear_or_unusable_aira_answers_are_refused_and_nothing_is_stored(self):
        cases = {
            "not listed": ([STRANGER], None),
            "inactive": ([aira_employee("EMP1", EMPLOYEE, is_active=False)], None),
            "no email": ([aira_employee("EMP1", None)], None),
            "odd email": ([aira_employee("EMP1", "two@at@example.test")], None),
            "email shared with another active employee": (
                [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", EMPLOYEE.upper())], None,
            ),
            "id listed twice with different emails": (
                [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP1", "changed@example.test")], None,
            ),
            "detail record disagrees": (
                [aira_employee("EMP1", EMPLOYEE)], {"EMP1": aira_employee("EMP1", "changed@example.test")},
            ),
            "empty list": ([], None),
        }
        for name, (rows, details) in cases.items():
            with self.subTest(case=name), self.assertRaises(frappe.ValidationError):
                self.confirm(rows, details=details)
            self.assert_not_linked()

    def test_an_inactive_namesake_does_not_make_an_email_ambiguous(self):
        self.confirm([aira_employee("EMP1", EMPLOYEE), aira_employee("EMP0", EMPLOYEE, is_active=False)])
        self.assertEqual(link_summary(EMPLOYEE), ("Confirmed", "EMP1", None))

    def test_aira_failures_and_incomplete_lists_store_nothing(self):
        rows = [aira_employee(f"X{n}", f"x{n}@example.test") for n in range(150)] + [aira_employee("EMP1", EMPLOYEE)]
        frappe.set_user(self.manager)
        try:
            for handler in (
                aira_directory(rows, fail_page=2),
                lambda *a: FakeResponse({"status": "error", "message": "Something failed.", "data": {}}),
                lambda *a: FakeResponse({}, 302),
            ):
                with self.subTest(handler=handler), mock_external_api(handler):
                    with self.assertRaises(frappe.ValidationError):
                        aira_link_api.confirm_aira_link(self.agent, "EMP1", 1)
        finally:
            frappe.set_user("Administrator")
        self.assert_not_linked()

    def test_an_id_linked_to_another_agent_cannot_be_confirmed_again(self):
        confirm_aira_link_as(self.manager, OTHER, "EMP1", email=EMPLOYEE)
        with self.assertRaises(frappe.ValidationError):
            self.confirm([aira_employee("EMP1", EMPLOYEE)])
        self.assertEqual(link_summary(OTHER), ("Confirmed", "EMP1", None))
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))
        self.assertFalse(link(EMPLOYEE).aira_email_fingerprint)

    def test_aira_changes_after_confirmation_never_update_the_link_by_themselves(self):
        self.confirm([aira_employee("EMP1", EMPLOYEE)])
        before = link(EMPLOYEE)
        for rows in (
            [aira_employee("EMP1", "renamed@example.test")],  # email changed
            [aira_employee("EMP1-FIXED", EMPLOYEE)],  # id corrected
            [aira_employee("EMP1", EMPLOYEE, is_active=False)],
        ):
            with self.subTest(rows=rows[0]["employee_id"]), mock_external_api(aira_directory(rows)):
                aira_mapping.run_matching()
            self.assertEqual(link(EMPLOYEE), before)
        # The change can be noticed later (Phase 3) from the fingerprint, without the stored email.
        self.assertFalse(aira_link.fingerprint_matches(before.aira_email_fingerprint, "renamed@example.test"))
        self.assertTrue(aira_link.fingerprint_matches(before.aira_email_fingerprint, EMPLOYEE))

    def test_suggestions_are_never_confirmed_automatically(self):
        for _run in range(3):
            with mock_external_api(aira_directory([aira_employee("EMP1", EMPLOYEE)])):
                aira_mapping.run_hourly_job()
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))
        self.assert_not_linked()

    def test_pause_needs_a_reason_and_reconfirming_takes_a_fresh_fingerprint(self):
        self.confirm([aira_employee("EMP1", EMPLOYEE)])
        with self.assertRaises(frappe.ValidationError):
            self.call(aira_link_api.pause_aira_link, [], agent=self.agent, reason="  ")
        self.call(aira_link_api.pause_aira_link, [], agent=self.agent, reason="Email changed in AIRA")
        row = link(EMPLOYEE)
        self.assertEqual((row.aira_link_status, row.aira_employee_id), ("Paused", "EMP1"))
        self.assertIsNone(map_aira_employee_to_user("EMP1"))

        self.confirm([aira_employee("EMP1", "new.address@example.test")])
        row = link(EMPLOYEE)
        self.assertEqual((row.aira_link_status, row.aira_pause_reason), ("Confirmed", None))
        self.assertEqual(row.aira_email_fingerprint, aira_link.email_fingerprint("new.address@example.test"))
        self.assertEqual(map_aira_employee_to_user("EMP1"), EMPLOYEE)

        self.call(aira_link_api.remove_aira_link, [], agent=self.agent)
        self.assert_not_linked()
        notes = frappe.get_all(
            "Comment",
            filters={"reference_doctype": "HD Agent", "reference_name": self.agent, "comment_type": "Info"},
            pluck="content",
            order_by="creation asc",
        )
        joined = " | ".join(notes)
        for expected in ("confirmed for employee ID EMP1", "paused for employee ID EMP1", "Email changed in AIRA",
                         "AIRA link removed (was employee ID EMP1)"):
            self.assertIn(expected, joined)

    def test_confirming_a_different_employee_records_the_previous_id(self):
        self.confirm([aira_employee("EMP1", EMPLOYEE)])
        self.confirm([aira_employee("EMP2", EMPLOYEE)], employee_id="EMP2")
        self.assertEqual(link_summary(EMPLOYEE), ("Confirmed", "EMP2", None))
        notes = frappe.get_all(
            "Comment", filters={"reference_doctype": "HD Agent", "reference_name": self.agent}, pluck="content"
        )
        self.assertTrue(any("employee ID EMP2 (was EMP1)" in n for n in notes))

    def test_agents_cannot_read_the_fingerprint(self):
        self.confirm([aira_employee("EMP1", EMPLOYEE)])
        frappe.set_user(EMPLOYEE)
        try:
            self.assertFalse(frappe.client.get("HD Agent", self.agent).get("aira_email_fingerprint"))
            try:
                rows = frappe.get_list("HD Agent", filters={"name": self.agent}, fields=["name", "aira_email_fingerprint"])
            except frappe.PermissionError:
                rows = []
            self.assertFalse(any(r.get("aira_email_fingerprint") for r in rows))
        finally:
            frappe.set_user("Administrator")

    def test_confirming_and_pausing_keep_a_synced_task_unassigned_and_its_history(self):
        with mock_external_api(FakePBTServer([employee_task(1, "EMP1")])):
            pbt_task_sync.run_sync()
        task = get_synced_task(1).name
        doc = frappe.get_doc("HD Task", task)
        comment = doc.add_comment("Comment", "A note that must stay").name
        attachment = frappe.get_doc(
            {"doctype": "File", "file_name": "note.txt", "content": b"kept", "is_private": 1,
             "attached_to_doctype": "HD Task", "attached_to_name": task}
        ).insert(ignore_permissions=True).name
        self.assertFalse(get_synced_task(1).assigned_to)
        self.confirm([aira_employee("EMP1", EMPLOYEE)])
        self.assertFalse(get_synced_task(1).assigned_to)
        self.call(aira_link_api.pause_aira_link, [], agent=self.agent, reason="Checking")
        self.assertFalse(get_synced_task(1).assigned_to)
        for doctype, name in (("HD Task", task), ("Comment", comment), ("File", attachment)):
            self.assertTrue(frappe.db.exists(doctype, name), doctype)


LIST_URL = "http://hrms.invalid/api/external/employees/"


def complete_reads(*reads):
    """A fake AIRA whose n-th complete list read answers from reads[n] (the last one repeats). An entry is a list of
    rows, or "error" (HTTP 500), "redirect" (HTTP 302), "rate_limited" (HTTP 429) or ("incomplete", rows) whose
    second page fails. Detail lookups answer from the read in progress."""
    state = {"read": -1}

    def handler(url, params, headers):
        if url == LIST_URL and int(params.get("page", 1)) == 1:
            state["read"] += 1
        current = reads[min(max(state["read"], 0), len(reads) - 1)]
        if current == "error":
            return FakeResponse({"status": "error", "message": "Server error", "data": {}}, 500)
        if current == "redirect":
            return FakeResponse({}, 302)
        if current == "rate_limited":
            return FakeResponse({"status": "error", "message": "Rate limit exceeded.", "data": {}}, 429)
        if isinstance(current, tuple):
            return aira_directory(current[1], fail_page=2)(url, params, headers)
        return aira_directory(current)(url, params, headers)

    return handler


def list_reads(calls):
    return sum(1 for url, params, _h in calls if url == LIST_URL and int(params.get("page", 1)) == 1)


class TestAiraLinkVerification(FrappeTestCase):
    """The check of Confirmed links (aira_verification, run by aira_mapping.run_hourly_job, no longer scheduled)."""

    def setUp(self):
        reset_agents(EMPLOYEE, OTHER)
        self.manager = make_agent_manager()
        self.agent = frappe.db.get_value("HD Agent", {"user": EMPLOYEE})
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        self.confirmed = link(EMPLOYEE)
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def hourly(self, *reads):
        with mock_external_api(complete_reads(*reads)) as calls:
            aira_mapping.run_hourly_job()
        return calls

    def assert_paused(self, reason):
        row = link(EMPLOYEE)
        self.assertEqual(row.aira_link_status, "Paused")
        self.assertEqual(row.aira_pause_reason, aira_verification.REASON_PREFIX + aira_verification.REASONS[reason])
        # The id, fingerprint and confirmation are kept as they were.
        for field in ("aira_employee_id", "aira_email_fingerprint", "aira_confirmed_by", "aira_confirmed_on"):
            self.assertEqual(row[field], self.confirmed[field], field)
        self.assertIsNone(map_aira_employee_to_user("EMP1"))

    def assert_still_confirmed(self):
        self.assertEqual(link(EMPLOYEE), self.confirmed)
        self.assertEqual(map_aira_employee_to_user("EMP1"), EMPLOYEE)

    def test_an_unchanged_link_stays_confirmed_after_one_read(self):
        before_checks = frappe.db.count("Error Log", {"method": ["like", "AIRA link check%"]})
        calls = self.hourly([aira_employee("EMP1", EMPLOYEE.upper()), STRANGER])
        self.assertEqual(list_reads(calls), 1)
        self.assert_still_confirmed()
        self.assertEqual(frappe.db.count("Error Log", {"method": ["like", "AIRA link check%"]}), before_checks)

    def test_an_email_change_pauses_the_link_and_keeps_the_synced_task_and_its_history(self):
        with mock_external_api(FakePBTServer([employee_task(1, "EMP1")])):
            pbt_task_sync.run_sync()
        task = get_synced_task(1).name
        self.assertFalse(get_synced_task(1).assigned_to)
        comment = frappe.get_doc("HD Task", task).add_comment("Comment", "A note that must stay").name
        attachment = frappe.get_doc(
            {"doctype": "File", "file_name": "note.txt", "content": b"kept", "is_private": 1,
             "attached_to_doctype": "HD Task", "attached_to_name": task}
        ).insert(ignore_permissions=True).name

        self.hourly([aira_employee("EMP1", "renamed@example.test")])
        self.assert_paused("email_changed")
        self.assertFalse(get_synced_task(1).assigned_to)
        frappe.set_user(EMPLOYEE)
        self.assertNotIn(task, frappe.get_list("HD Task", pluck="name"))
        frappe.set_user(self.manager)
        self.assertNotIn(task, frappe.get_list("HD Task", pluck="name"))
        frappe.set_user(make_system_manager())
        self.assertIn(task, frappe.get_list("HD Task", pluck="name"))
        frappe.set_user("Administrator")
        for doctype, name in (("HD Task", task), ("Comment", comment), ("File", attachment)):
            self.assertTrue(frappe.db.exists(doctype, name), doctype)
        notes = frappe.get_all(
            "Comment", filters={"reference_doctype": "HD Agent", "reference_name": self.agent}, pluck="content"
        )
        self.assertTrue(any("paused for employee ID EMP1" in n and "hourly AIRA check" in n for n in notes))

    def test_an_id_change_pauses_at_once_without_a_second_read(self):
        calls = self.hourly([aira_employee("EMP1-NEW", EMPLOYEE)])
        self.assertEqual(list_reads(calls), 1)
        self.assert_paused("id_changed")

    def test_a_reused_id_pauses_the_link(self):
        # EMP1 now belongs to someone else and the person is listed under a new id.
        self.hourly([aira_employee("EMP1", "new.holder@example.test"), aira_employee("EMP7", EMPLOYEE)])
        self.assert_paused("id_changed")

    def test_a_reused_id_with_the_person_gone_pauses_the_link(self):
        self.hourly([aira_employee("EMP1", "new.holder@example.test")])
        self.assert_paused("email_changed")

    def test_an_inactive_employee_pauses_the_link(self):
        self.hourly([aira_employee("EMP1", EMPLOYEE, is_active=False)])
        self.assert_paused("inactive")

    def test_conflicting_records_pause_the_link(self):
        for rows in (
            [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP1", "changed@example.test")],
            [aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", EMPLOYEE)],
        ):
            with self.subTest(rows=[r["employee_id"] for r in rows]):
                frappe.db.set_value("HD Agent", self.agent, {"aira_link_status": "Confirmed", "aira_pause_reason": None})
                self.hourly(rows)
                self.assert_paused("conflict")

    def test_an_inactive_namesake_is_not_a_conflict(self):
        self.hourly([aira_employee("EMP1", EMPLOYEE), aira_employee("EMP0", EMPLOYEE, is_active=False)])
        self.assert_still_confirmed()

    def test_missing_once_and_listed_on_the_second_read_stays_confirmed(self):
        calls = self.hourly([STRANGER], [aira_employee("EMP1", EMPLOYEE), STRANGER])
        self.assertEqual(list_reads(calls), 2)
        self.assert_still_confirmed()

    def test_missing_from_two_complete_reads_pauses_and_reads_only_twice(self):
        calls = self.hourly([STRANGER])
        self.assertEqual(list_reads(calls), 2, "exactly one more read, never more")
        self.assert_paused("missing")

    def test_listed_with_another_email_on_the_second_read_pauses_for_that(self):
        self.hourly([STRANGER], [aira_employee("EMP1", "renamed@example.test")])
        self.assert_paused("email_changed")

    def test_a_failed_second_read_is_no_evidence(self):
        rows = [aira_employee(f"X{n}", f"x{n}@example.test") for n in range(150)]
        for second in ("error", "redirect", "rate_limited", [], ("incomplete", rows)):
            with self.subTest(second=second if isinstance(second, str) else type(second).__name__):
                before = frappe.db.count("Error Log", {"method": "AIRA link check: second read failed"})
                calls = self.hourly([STRANGER], second)
                self.assertEqual(list_reads(calls), 2)
                self.assert_still_confirmed()
                self.assertEqual(
                    frappe.db.count("Error Log", {"method": "AIRA link check: second read failed"}), before + 1
                )

    def test_a_failed_empty_or_incomplete_first_read_changes_nothing(self):
        rows = [aira_employee(f"X{n}", f"x{n}@example.test") for n in range(150)]
        for first in ("error", "redirect", "rate_limited", [], ("incomplete", rows)):
            with self.subTest(first=first if isinstance(first, str) else type(first).__name__):
                calls = self.hourly(first)
                self.assertEqual(list_reads(calls), 1, "no second read after a failed first read")
                self.assert_still_confirmed()

    def test_a_changed_encryption_key_pauses_links_it_can_no_longer_verify(self):
        with patch("helpdesk.integrations.external.aira_link.get_encryption_key", return_value="another-site-key"):
            self.hourly([aira_employee("EMP1", EMPLOYEE)])
        self.assert_paused("email_changed")

    def test_a_link_without_a_fingerprint_is_paused(self):
        frappe.db.set_value("HD Agent", self.agent, "aira_email_fingerprint", None)
        self.confirmed = link(EMPLOYEE)
        self.hourly([aira_employee("EMP1", EMPLOYEE)])
        self.assert_paused("email_changed")

    def test_a_paused_link_never_comes_back_by_itself(self):
        self.hourly([aira_employee("EMP1", EMPLOYEE, is_active=False)])
        self.assert_paused("inactive")
        for _run in range(3):
            self.hourly([aira_employee("EMP1", EMPLOYEE)])
        self.assert_paused("inactive")
        # Only a manager's fresh confirmation restores it.
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1")
        self.assertEqual(link(EMPLOYEE).aira_link_status, "Confirmed")
        self.assertEqual(map_aira_employee_to_user("EMP1"), EMPLOYEE)

    def test_inactive_agents_links_are_checked_too(self):
        set_agent_active(EMPLOYEE, False, as_user=self.manager)
        self.hourly([aira_employee("EMP1", "renamed@example.test")])
        self.assertEqual(link(EMPLOYEE).aira_link_status, "Paused")

    def test_other_links_are_judged_on_their_own(self):
        confirm_aira_link_as(self.manager, OTHER, "EMP2")
        self.hourly([aira_employee("EMP1", "renamed@example.test"), aira_employee("EMP2", OTHER)])
        self.assertEqual(link(EMPLOYEE).aira_link_status, "Paused")
        self.assertEqual(link(OTHER).aira_link_status, "Confirmed")
        self.assertEqual(map_aira_employee_to_user("EMP2"), OTHER)

    def test_the_log_holds_counts_only(self):
        confirm_aira_link_as(self.manager, OTHER, "EMP2")
        self.hourly([aira_employee("EMP1", "renamed@example.test"), aira_employee("EMP2", OTHER, is_active=False)])
        log = frappe.get_last_doc("Error Log", filters={"method": "AIRA link check: links paused"})
        self.assertIn("2 paused", log.error)
        self.assertIn("1 inactive", log.error)
        fingerprints = [link(u).aira_email_fingerprint for u in (EMPLOYEE, OTHER)]
        for private in (EMPLOYEE, OTHER, "renamed", "EMP1", "EMP2", "Employee EMP", "v1:", *fingerprints):
            self.assertNotIn(private, log.error)

    def test_an_overlapping_run_does_nothing(self):
        with filelock(aira_mapping.LOCK_NAME, timeout=1):
            calls = self.hourly([aira_employee("EMP1", "renamed@example.test")])
        self.assertEqual(calls, [])
        self.assert_still_confirmed()

    def test_a_link_a_manager_changed_meanwhile_is_left_alone(self):
        agent = frappe.get_all(
            "HD Agent", filters={"name": self.agent}, fields=["name", "aira_employee_id", "aira_email_fingerprint"]
        )[0]
        confirm_aira_link_as(self.manager, EMPLOYEE, "EMP1", email="newer.address@example.test")
        self.assertFalse(aira_verification.pause_link(agent, "email_changed"))
        self.assertEqual(link(EMPLOYEE).aira_link_status, "Confirmed")

    def test_the_check_can_only_pause(self):
        for changes in (
            {"aira_link_status": "Paused", "aira_employee_id": "EMP2"},
            {"aira_link_status": "Paused", "aira_email_fingerprint": aira_link.email_fingerprint(OTHER)},
            {"aira_link_status": "Not linked"},
            {"aira_pause_reason": "only a reason"},
        ):
            with self.subTest(changes=list(changes)):
                doc = frappe.get_doc("HD Agent", self.agent)
                doc.update(changes)
                doc.flags.from_aira_verification = True
                with self.assertRaises(frappe.PermissionError):
                    doc.save(ignore_permissions=True)
        self.assert_still_confirmed()

    def test_the_hourly_job_still_suggests_from_the_same_read(self):
        calls = self.hourly([aira_employee("EMP1", EMPLOYEE), aira_employee("EMP2", OTHER)])
        self.assertEqual(list_reads(calls), 1)
        self.assert_still_confirmed()
        self.assertEqual(link_summary(OTHER), ("Suggested", None, "EMP2"))


class TestAiraCheckLimits(FrappeTestCase):
    """Limits on the managers' Check in AIRA / Confirm actions."""

    def setUp(self):
        reset_agents(EMPLOYEE, OTHER)
        self.manager = make_agent_manager()
        self.agent = frappe.db.get_value("HD Agent", {"user": EMPLOYEE})

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()

    def test_a_manager_may_check_only_so_often_per_hour(self):
        rows = [aira_employee("EMP1", EMPLOYEE)]
        second_manager = make_agent_manager()
        frappe.set_user(self.manager)
        try:
            with patch.object(aira_link, "USER_ACTION_LIMIT", 2), mock_external_api(aira_directory(rows)) as calls:
                for _n in range(2):
                    aira_link_api.check_aira_candidate(self.agent, "EMP1")
                sent = len(calls)
                with self.assertRaises(frappe.ValidationError):
                    aira_link_api.check_aira_candidate(self.agent, "EMP1")
                with self.assertRaises(frappe.ValidationError):
                    aira_link_api.confirm_aira_link(self.agent, "EMP1", 1)
                self.assertEqual(len(calls), sent, "a refused check sends nothing to AIRA")
                # Another manager is counted separately.
                frappe.set_user(second_manager)
                aira_link_api.check_aira_candidate(self.agent, "EMP1")
        finally:
            frappe.set_user("Administrator")
        self.assertEqual(link_summary(EMPLOYEE), ("Not linked", None, None))

    def test_all_manager_checks_share_an_hourly_aira_request_budget_and_fail_closed(self):
        rows = [aira_employee(f"X{n}", f"x{n}@example.test") for n in range(150)] + [aira_employee("EMP1", EMPLOYEE)]
        frappe.set_user(self.manager)
        try:
            with patch.object(aira_link, "MANUAL_REQUEST_LIMIT", 2), mock_external_api(aira_directory(rows)) as calls:
                # Two list pages fit; the detail record would be the third request.
                with self.assertRaises(frappe.ValidationError):
                    aira_link_api.confirm_aira_link(self.agent, "EMP1", 1)
                self.assertEqual(len(calls), 2)
                with self.assertRaises(frappe.ValidationError):
                    aira_link_api.check_aira_candidate(self.agent, "EMP1")
                self.assertEqual(len(calls), 2, "nothing more is sent once the budget is spent")
        finally:
            frappe.set_user("Administrator")
        row = link(EMPLOYEE)
        self.assertEqual(row.aira_link_status, "Not linked")
        self.assertFalse(row.aira_email_fingerprint or row.aira_employee_id)

    def test_the_hourly_job_does_not_use_the_managers_budget(self):
        with patch.object(aira_link, "MANUAL_REQUEST_LIMIT", 0), mock_external_api(
            aira_directory([aira_employee("EMP1", EMPLOYEE)])
        ) as calls:
            aira_mapping.run_hourly_job()
        self.assertEqual(list_reads(calls), 1)
        self.assertEqual(link_summary(EMPLOYEE), ("Suggested", None, "EMP1"))

