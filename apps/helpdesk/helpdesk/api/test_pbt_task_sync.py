"""Project Budgeting tasks copied into HD Task (helpdesk.integrations.external.pbt_task_sync).

Every PBT call is mocked (mock_external_api); the task shape follows PBT's documented GET /tasks/."""

import time
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api.task import (
    bulk_assign,
    get_pbt_projects,
    bulk_update_status,
    get_task,
    update_status,
    update_task_fields,
)
from helpdesk.helpdesk.doctype.hd_task.hd_task import notify_overdue_tasks, permission_query
from helpdesk.integrations.external import pbt, pbt_task_sync
from helpdesk.test_utils import (
    FAKE_EXTERNAL_CONFIG,
    FakePBTServer,
    FakeResponse,
    create_agent,
    get_synced_task,
    make_agent_manager,
    make_system_manager,
    unique_email,
    make_task,
    mock_external_api,
    pbt_feed,
    pbt_page,
    pbt_task,
    reset_pbt_sync_state,
    set_agent_aira_employee_id,
)

EMPLOYEE = "pbt-employee@example.com"
OTHER = "pbt-other@example.com"


class TestPBTTaskSync(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        create_agent(EMPLOYEE)
        create_agent(OTHER)
        set_agent_aira_employee_id(EMPLOYEE, "E-1")
        set_agent_aira_employee_id(OTHER, None)
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def sync(self, *pages, config=None):
        with mock_external_api(pbt_feed(*pages), config) as calls:
            stats = pbt_task_sync.run_sync()
        return stats, calls

    # --- reading the feed ----------------------------------------------------------------------

    def test_a_task_is_copied_with_every_field(self):
        stats, calls = self.sync(pbt_page([pbt_task(101)]))
        self.assertEqual(stats["created"], 1)
        self.assertEqual(calls[0][1]["page_size"], 100)
        self.assertNotIn("updated_since", calls[0][1], "the first run loads everything")

        doc = get_synced_task(101)
        self.assertEqual(doc.source, "Project Budgeting")
        self.assertEqual(doc.subject, "Test PBT Task")
        self.assertEqual(doc.description, "First line<br>Second &lt;line&gt;")
        self.assertEqual((doc.status, doc.pbt_task_status), ("In Progress", "in_progress"))
        self.assertEqual((doc.pbt_project_id, doc.pbt_project_name), ("5", "Test PBT Project"))
        self.assertEqual((doc.pbt_milestone_id, doc.pbt_milestone_name), ("17", "Test PBT Milestone"))
        self.assertEqual((str(doc.start_date), str(doc.due_date)), ("2026-11-01", "2026-11-30"))
        self.assertEqual((doc.pbt_allocated_hours, doc.pbt_consumed_hours), (40.0, 12.5))
        self.assertEqual(str(doc.pbt_updated_at), "2026-11-18 09:00:00")

    def test_status_mapping(self):
        rows = [
            pbt_task(1, "planned", updated_at="2026-11-18T09:00:01Z"),
            pbt_task(2, "in_progress", updated_at="2026-11-18T09:00:02Z"),
            pbt_task(3, "completed", updated_at="2026-11-18T09:00:03Z"),
            pbt_task(4, "needs_attention", updated_at="2026-11-18T09:00:04Z"),
        ]
        self.sync(pbt_page(rows))
        self.assertEqual(get_synced_task(1).status, "Planned")
        self.assertEqual(get_synced_task(2).status, "In Progress")
        self.assertEqual(get_synced_task(3).status, "Completed")
        blocked = get_synced_task(4)
        self.assertEqual(blocked.status, "Blocked")
        self.assertEqual(blocked.blocked_reason, "Needs attention in Project Budgeting")

    def test_a_status_change_in_pbt_skips_the_helpdesk_workflow(self):
        self.sync(pbt_page([pbt_task(7, "planned")]))
        # Planned -> Completed is not a Helpdesk transition; PBT's status still wins.
        self.sync(pbt_page([pbt_task(7, "completed", updated_at="2026-11-19T09:00:00Z")]))
        self.assertEqual(get_synced_task(7).status, "Completed")

    def test_a_second_run_updates_instead_of_duplicating_and_asks_only_for_changes(self):
        self.sync(pbt_page([pbt_task(9)]))
        stats, calls = self.sync(pbt_page([pbt_task(9, title="Renamed", updated_at="2026-11-20T08:00:00Z")]))
        self.assertEqual(calls[0][1]["updated_since"], "2026-11-18T09:00:00Z")
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(frappe.db.count("HD Task", {"pbt_task_id": "9"}), 1)
        self.assertEqual(get_synced_task(9).subject, "Renamed")

    def test_an_unchanged_task_is_not_saved_again(self):
        self.sync(pbt_page([pbt_task(11)]))
        modified = get_synced_task(11).modified
        stats, _ = self.sync(pbt_page([pbt_task(11)]))
        self.assertEqual(stats["unchanged"], 1)
        self.assertEqual(get_synced_task(11).modified, modified)

    def test_more_pages_restart_from_the_newest_change(self):
        first = pbt_page(
            [pbt_task(20, updated_at="2026-11-18T09:30:00Z"), pbt_task(21, updated_at="2026-11-18T10:00:00Z")],
            page=1,
            total_pages=2,
        )
        second = pbt_page([pbt_task(22, updated_at="2026-11-18T11:00:00Z")], page=1, total_pages=1)
        stats, calls = self.sync(first, second)
        self.assertEqual(stats["created"], 3)
        self.assertEqual(calls[1][1]["updated_since"], "2026-11-18T10:00:00Z")
        self.assertEqual(calls[1][1]["page"], 1)

    def test_a_page_with_one_timestamp_moves_to_the_next_page(self):
        same = "2026-11-18T10:00:00Z"
        first = pbt_page([pbt_task(31, updated_at=same)], page=1, total_pages=2)
        # The checkpoint stays the same, so the next request must ask for page 2, not page 1 again.
        second = pbt_page([pbt_task(32, updated_at=same)], page=2, total_pages=2)
        self.sync(pbt_page([pbt_task(30, updated_at=same)]))
        stats, calls = self.sync(first, second)
        self.assertEqual([c[1]["page"] for c in calls], [1, 2])
        self.assertEqual(stats["created"], 2)

    def test_a_runaway_feed_stops_at_the_request_cap(self):
        def endless(url, params, headers):
            n = len(calls)
            stamp = f"2026-12-01T{n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}Z"
            return pbt_page([pbt_task(1000 + n, updated_at=stamp)], total_pages=99)

        with mock_external_api(endless) as calls:
            stats = pbt_task_sync.run_sync()
        self.assertEqual(stats["requests"], pbt_task_sync.MAX_REQUESTS)

    def test_a_server_error_stops_the_run_keeps_the_cursor_and_backs_off(self):
        self.sync(pbt_page([pbt_task(41)]))
        cursor = pbt_task_sync.load_cursor()
        stats, _ = self.sync(FakeResponse({"detail": "upstream secret"}, 500))
        self.assertEqual((stats["requests"], stats["stopped"]), (1, "api error"))
        self.assertTrue(frappe.db.exists("HD Task", {"pbt_task_id": "41"}))
        self.assertEqual(pbt_task_sync.load_cursor(), cursor)
        self.assertTrue(pbt_task_sync.is_paused())
        self.assertEqual(int(frappe.cache.get_value(pbt_task_sync.FAILURES_KEY)), 1)

        # Paused: the scheduler entry point makes no request until the pause ends or is cleared.
        with mock_external_api(pbt_feed(pbt_page([]))) as calls:
            pbt_task_sync.sync_tasks()
        self.assertEqual(calls, [])

        pbt_task_sync.resume()
        self.sync(FakeResponse({}, 503))
        self.sync(FakeResponse({}, 503))
        self.assertEqual(int(frappe.cache.get_value(pbt_task_sync.FAILURES_KEY)), 2)

    def test_one_bad_task_does_not_stop_the_others(self):
        bad_employee = {"resource_type": "employee", "resource_code": "E-BAD", "resource_name": "Bad"}
        bad = pbt_task(51, assignee=bad_employee, updated_at="2026-11-18T09:00:01Z")
        good = pbt_task(52, updated_at="2026-11-18T09:00:02Z")
        real_apply = pbt_task_sync.apply_assignee

        def failing_apply(doc, assignee):
            if assignee and assignee.get("resource_code") == "E-BAD":
                raise RuntimeError("simulated failure")
            return real_apply(doc, assignee)

        with patch.object(pbt_task_sync, "apply_assignee", failing_apply):
            stats, _ = self.sync(pbt_page([bad, good]))
        self.assertEqual((stats["failed"], stats["created"]), (1, 1))
        self.assertTrue(frappe.db.exists("HD Task", {"pbt_task_id": "52"}))

    def test_rows_without_an_id_or_title_are_dropped(self):
        self.assertIsNone(pbt.normalize_task({"title": "x"}))
        self.assertIsNone(pbt.normalize_task({"task_id": 1, "title": ""}))
        self.assertIsNone(pbt.normalize_task("nonsense"))

    def test_the_scheduler_job_does_nothing_unless_switched_on(self):
        with mock_external_api(pbt_feed(pbt_page([pbt_task(61)])), {"PBT_TASK_SYNC": "0"}) as calls:
            pbt_task_sync.sync_tasks()
        self.assertEqual(calls, [])

    def test_the_switch_works_when_site_config_stores_it_as_a_number(self):
        # `bench set-config -p PBT_TASK_SYNC 1` stores int 1; reading it used to raise and stop every run
        config = {**FAKE_EXTERNAL_CONFIG, "PBT_TASK_SYNC": ""}
        with patch.dict(frappe.conf, {"PBT_TASK_SYNC": 1}):
            with mock_external_api(pbt_feed(pbt_page([pbt_task(62)])), config) as calls:
                pbt_task_sync.sync_tasks()
            self.assertTrue(calls)
            self.assertTrue(get_synced_task(62))
        with patch.dict(frappe.conf, {"PBT_TASK_SYNC": 0}):
            with mock_external_api(pbt_feed(pbt_page([pbt_task(63)])), config) as calls:
                pbt_task_sync.sync_tasks()
            self.assertEqual(calls, [])

    # --- who is assigned and who sees it ---------------------------------------------------------

    def test_an_employee_task_is_not_given_to_the_linked_agent_but_keeps_the_employee_id(self):
        # Owner decision 2026-12-28: administrators manage synced tasks; the AIRA Employee ID is kept for reference.
        self.sync(pbt_page([pbt_task(71)]))
        doc = get_synced_task(71)
        self.assertFalse(doc.assigned_to)
        self.assertEqual((doc.hrms_employee_id, doc.hrms_employee_name), ("E-1", "Test Employee"))
        self.assertEqual((doc.pbt_assignee_type, doc.pbt_assignee_code), ("employee", "E-1"))

    def test_an_unknown_employee_freelancer_or_no_assignee_leaves_the_task_unassigned(self):
        rows = [
            pbt_task(81, assignee={"resource_type": "employee", "resource_code": "E-404", "resource_name": "X"}),
            pbt_task(82, assignee={"resource_type": "freelancer", "resource_code": "F-1", "resource_name": "Free"}),
            pbt_task(83, assignee={}),
        ]
        self.sync(pbt_page(rows))
        for task_id in (81, 82, 83):
            self.assertFalse(get_synced_task(task_id).assigned_to, task_id)
        freelancer = get_synced_task(82)
        self.assertEqual((freelancer.assignee_type, freelancer.pbt_assignee_name), ("Freelancer", "Free"))

    def test_only_administrators_see_synced_tasks(self):
        rows = [
            pbt_task(91, updated_at="2026-11-18T09:00:01Z"),
            pbt_task(
                92,
                assignee={"resource_type": "employee", "resource_code": "E-2", "resource_name": "Y"},
                updated_at="2026-11-18T09:00:02Z",
            ),
        ]
        self.sync(pbt_page(rows))
        mine = get_synced_task(91).name
        theirs = get_synced_task(92).name

        frappe.set_user(EMPLOYEE)
        visible = frappe.get_list("HD Task", filters={"source": "Project Budgeting"}, pluck="name")
        self.assertNotIn(mine, visible, "a linked agent is not given their PBT task")
        self.assertNotIn(theirs, visible)
        self.assertTrue(permission_query(EMPLOYEE))

        frappe.set_user("Administrator")
        self.assertEqual(permission_query("Administrator"), "")
        visible = frappe.get_list("HD Task", filters={"source": "Project Budgeting"}, pluck="name")
        self.assertIn(mine, visible)
        self.assertIn(theirs, visible)

    def test_no_notification_is_sent_by_the_sync(self):
        before = frappe.db.count("Notification Log", {"for_user": EMPLOYEE})
        self.sync(pbt_page([pbt_task(95)]))
        self.assertEqual(frappe.db.count("Notification Log", {"for_user": EMPLOYEE}), before)

    def test_no_overdue_reminder_for_a_synced_task(self):
        self.sync(pbt_page([pbt_task(96, end_date="2020-01-01")]))
        notify_overdue_tasks()
        self.assertFalse(
            frappe.db.exists("Notification Log", {"document_name": get_synced_task(96).name, "for_user": EMPLOYEE})
        )

    # --- read-only in Helpdesk -------------------------------------------------------------------

    def test_a_synced_task_cannot_be_changed_in_helpdesk(self):
        self.sync(pbt_page([pbt_task(97)]))
        doc = get_synced_task(97)
        # Administrators manage synced tasks, but even they cannot change what PBT owns.
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.ValidationError):
            update_task_fields(doc.name, {"priority": "High"})
        with self.assertRaises(frappe.ValidationError):
            update_status(doc.name, "In Review")
        frappe.set_user("Administrator")
        doc.reload()
        doc.subject = "Changed in Helpdesk"
        with self.assertRaises(frappe.ValidationError):
            doc.save()

    def test_a_helpdesk_user_cannot_create_or_convert_a_pbt_task(self):
        with self.assertRaises(frappe.ValidationError):
            make_task("Fake", pbt_task_id="999")
        local = make_task("Local task")
        local.pbt_task_id = "998"
        with self.assertRaises(frappe.ValidationError):
            local.save()

    def test_the_task_page_shows_a_synced_task_read_only_but_allows_files(self):
        task_id = 98
        self.sync(pbt_page([pbt_task(task_id)]))
        frappe.set_user("Administrator")
        with mock_external_api(pbt_feed(pbt_page([]))):
            task = get_task(get_synced_task(98).name)
        self.assertFalse(task["permissions"]["write"])
        self.assertFalse(task["permissions"]["delete"])
        self.assertTrue(task["permissions"]["attach"])
        self.assertEqual(task["allowed_statuses"], [])
        self.assertEqual(task["source_url"], f"https://pbt-web.invalid/task-management?taskId={task_id}")

    def test_the_patch_clears_only_synced_task_assignees_and_keeps_their_history(self):
        from helpdesk.patches import clear_pbt_task_assignees

        self.sync(pbt_page([pbt_task(99)]))
        task = get_synced_task(99).name
        frappe.db.set_value("HD Task", task, "assigned_to", EMPLOYEE)  # as the earlier code had assigned it
        comment = frappe.get_doc("HD Task", task).add_comment("Comment", "A note that must stay").name
        local = make_task("Local task", assigned_to=EMPLOYEE).name
        before = frappe.db.get_value("HD Task", task, ["subject", "status", "pbt_assignee_code", "hrms_employee_id"])

        clear_pbt_task_assignees.execute()
        self.assertFalse(frappe.db.get_value("HD Task", task, "assigned_to"))
        self.assertEqual(frappe.db.get_value("HD Task", task, ["subject", "status", "pbt_assignee_code", "hrms_employee_id"]), before)
        self.assertTrue(frappe.db.exists("Comment", comment))
        self.assertEqual(frappe.db.get_value("HD Task", local, "assigned_to"), EMPLOYEE, "Helpdesk tasks stay")

        modified = frappe.db.get_value("HD Task", task, "modified")
        clear_pbt_task_assignees.execute()
        self.assertEqual(frappe.db.get_value("HD Task", task, "modified"), modified, "running again changes nothing")

    def test_helpdesk_tasks_are_unchanged(self):
        local = make_task("Local task")
        self.assertEqual(local.source, "Helpdesk")
        task = get_task(local.name)
        self.assertTrue(task["permissions"]["write"])
        self.assertIsNone(task["source_url"])


SAME_TIME = "2026-12-01T10:00:00Z"
# The task sample of PBT's handoff document (2026-12-22), with fake names.
HANDOFF_TASK = {
    "task_id": 128,
    "title": "Build API",
    "description": "REST endpoints",
    "status": "in_progress",
    "status_display": "In Progress",
    "project_id": 5,
    "project_name": "Apollo Portal",
    "milestone_id": 17,
    "milestone_name": "M2",
    "assignee": {"resource_type": "employee", "resource_code": "EMP90001", "resource_name": "Test Employee"},
    "start_date": "2026-03-01",
    "end_date": "2026-03-20",
    "time_tracked": True,
    "allocated_hours": "4.00",
    "consumed_hours": "1.50",
    "created_by_name": "Test Admin",
    "created_at": "2026-02-25T10:15:00Z",
    "updated_at": "2026-03-02T08:40:11Z",
}


def same_time_tasks(first_id: int, count: int, **extra):
    return [pbt_task(first_id + n, updated_at=SAME_TIME, **extra) for n in range(count)]


class TestPBTTaskSyncSafety(FrappeTestCase):
    """Paging, the daily check for deleted tasks, the request budget and error handling, against FakePBTServer."""

    def setUp(self):
        frappe.set_user("Administrator")
        create_agent(EMPLOYEE)
        set_agent_aira_employee_id(EMPLOYEE, "E-1")
        reset_pbt_sync_state()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def run_with(self, server, job=None):
        with mock_external_api(server):
            return (job or pbt_task_sync.run_sync)()

    def synced_count(self):
        return frappe.db.count("HD Task", {"pbt_task_id": ["is", "set"]})

    # --- paging ------------------------------------------------------------------------------------

    def test_more_than_100_tasks_with_one_timestamp_are_all_loaded_once(self):
        later = [pbt_task(900 + n, updated_at=f"2026-12-01T11:00:0{n}Z") for n in range(5)]
        server = FakePBTServer(same_time_tasks(1, 250) + later)
        stats = self.run_with(server)
        self.assertEqual((stats["created"], stats["failed"]), (255, 0))
        self.assertEqual(self.synced_count(), 255)
        # The 250 equal timestamps are read as pages 1-3, never by moving the time past them.
        self.assertEqual([p.get("page") for _, p in server.requests], [1, 2, 3])
        self.assertEqual([p.get("updated_since") for _, p in server.requests], [None, SAME_TIME, SAME_TIME])

        stats = self.run_with(server)
        self.assertEqual((stats["created"], stats["updated"]), (0, 0), "a second run only re-reads, never duplicates")
        self.assertEqual(self.synced_count(), 255)

    def test_a_run_stopped_by_the_request_limit_continues_from_its_cursor(self):
        server = FakePBTServer(same_time_tasks(1, 250))
        with patch.object(pbt_task_sync, "MAX_REQUESTS", 1):
            counts = []
            for _ in range(4):
                self.run_with(server)
                counts.append(self.synced_count())
        self.assertEqual(counts, [100, 200, 250, 250])
        self.assertEqual(pbt_task_sync.load_cursor(), {"since": SAME_TIME, "page": 3})

    def test_a_task_added_at_an_already_read_timestamp_is_not_missed(self):
        server = FakePBTServer(same_time_tasks(1, 100))
        self.run_with(server)
        server.add(pbt_task(5000, updated_at=SAME_TIME))
        stats = self.run_with(server)
        self.assertEqual(stats["created"], 1)
        self.assertEqual(self.synced_count(), 101)

    def test_the_last_task_returned_again_is_skipped_by_its_id(self):
        server = FakePBTServer([pbt_task(1, updated_at=SAME_TIME)])
        self.run_with(server)
        modified = get_synced_task(1).modified
        stats = self.run_with(server)
        self.assertEqual(server.requests[-1][1]["updated_since"], SAME_TIME)
        self.assertEqual((stats["unchanged"], stats["updated"]), (1, 0))
        self.assertEqual(get_synced_task(1).modified, modified)

    def test_the_database_refuses_a_second_copy_of_a_pbt_task(self):
        self.run_with(FakePBTServer([pbt_task(1)]))
        copy = frappe.new_doc("HD Task")
        pbt_task_sync.apply_task(copy, pbt.normalize_task(pbt_task(1)), None)
        with self.assertRaises(frappe.UniqueValidationError):
            pbt_task_sync.save_synced(copy)

    def test_a_long_title_and_a_multi_line_description_are_kept_safely(self):
        title = "T" * 255
        self.run_with(FakePBTServer([pbt_task(1, title=title, description="<b>one</b>\ntwo")]))
        doc = get_synced_task(1)
        self.assertEqual(doc.subject, title)
        self.assertEqual(doc.description, "&lt;b&gt;one&lt;/b&gt;<br>two")

    # --- daily check for deleted tasks -------------------------------------------------------------

    def reconcile(self, server):
        return self.run_with(server, pbt_task_sync.run_reconciliation)

    def test_a_task_deleted_in_pbt_is_cancelled_and_keeps_its_comments_and_files(self):
        server = FakePBTServer([pbt_task(1), pbt_task(2, status="completed")], projects={"5": "Test PBT Project"})
        self.run_with(server)
        doc = get_synced_task(1)
        doc.add_comment("Comment", "A note before the deletion")
        attachment = frappe.get_doc(
            {"doctype": "File", "file_name": "note.txt", "content": b"kept", "is_private": 1,
             "attached_to_doctype": "HD Task", "attached_to_name": doc.name}
        ).insert(ignore_permissions=True)

        server.delete(1)
        stats = self.reconcile(server)
        self.assertEqual(stats["cancelled"], 1)
        doc.reload()
        self.assertEqual(doc.status, "Cancelled")
        self.assertTrue(doc.pbt_removed_on)
        comments = frappe.get_all("Comment", filters={"reference_name": doc.name, "comment_type": "Comment"}, pluck="content")
        self.assertIn("A note before the deletion", comments)
        self.assertIn("Removed from Project Budgeting", comments)
        self.assertTrue(frappe.db.exists("File", attachment.name))
        # A completed task still listed in PBT is not touched.
        self.assertEqual(get_synced_task(2).status, "Completed")
        self.assertFalse(get_synced_task(2).pbt_removed_on)

    def test_a_failed_project_read_cancels_nothing(self):
        server = FakePBTServer([pbt_task(1)], projects={"5": "Test PBT Project"})
        self.run_with(server)
        server.delete(1)
        server.responses["/api/v1/projects/5/tasks/"] = FakeResponse({"status": "error", "message": "x", "data": None}, 502)
        stats = self.reconcile(server)
        self.assertEqual((stats["cancelled"], stats["stopped"]), (0, "api error"))
        self.assertNotEqual(get_synced_task(1).status, "Cancelled")
        self.assertTrue(pbt_task_sync.is_paused())

    def test_an_inconsistent_or_partial_project_list_cancels_nothing(self):
        server = FakePBTServer([pbt_task(1), pbt_task(2)], projects={"5": "Test PBT Project"})
        self.run_with(server)
        # PBT says two tasks exist but sends one: the list is not trusted.
        server.responses["/api/v1/projects/5/tasks/"] = pbt_page([pbt_task(2)], count=2)
        stats = self.reconcile(server)
        self.assertEqual((stats["cancelled"], stats["skipped"]), (0, 1))

        # A task repeated across pages (it moved while the pages were read) is not trusted either.
        server.responses["/api/v1/projects/5/tasks/"] = lambda path, params: pbt_page(
            [pbt_task(2)], page=int(params["page"]), total_pages=2, count=2
        )
        stats = self.reconcile(server)
        self.assertEqual((stats["cancelled"], stats["skipped"]), (0, 1))

        # A run stopped by its request limit cancels nothing.
        del server.responses["/api/v1/projects/5/tasks/"]
        server.delete(1)
        with patch.object(pbt_task_sync, "RECONCILE_MAX_REQUESTS", 1):
            stats = self.reconcile(server)
        self.assertEqual((stats["cancelled"], stats["stopped"]), (0, "request limit"))
        self.assertNotEqual(get_synced_task(1).status, "Cancelled")

    def test_a_deleted_project_cancels_its_tasks_only_when_pbt_confirms_it(self):
        server = FakePBTServer([pbt_task(1)], projects={"5": "Test PBT Project"})
        self.run_with(server)

        # 404 for the tasks while the project list still has the project: not proof, nothing changes.
        server.responses["/api/v1/projects/5/tasks/"] = FakeResponse({"status": "error", "message": "Project not found.", "data": None}, 404)
        stats = self.reconcile(server)
        self.assertEqual((stats["cancelled"], stats["skipped"]), (0, 1))

        # Gone from the complete project list and 404 for its tasks: the project was deleted.
        del server.responses["/api/v1/projects/5/tasks/"]
        server.projects = {}
        stats = self.reconcile(server)
        self.assertEqual(stats["cancelled"], 1)
        self.assertEqual(get_synced_task(1).status, "Cancelled")

    def test_the_daily_check_repairs_missed_tasks_and_renamed_projects_and_milestones(self):
        server = FakePBTServer([pbt_task(1)], projects={"5": "Test PBT Project"})
        self.run_with(server)
        # A task the feed never delivered, and renames that did not change updated_at.
        server.add(pbt_task(2, updated_at="2026-01-01T00:00:00Z"))
        server.tasks["1"]["milestone_name"] = "Renamed milestone"
        server.projects = {"5": "Renamed project"}
        stats = self.reconcile(server)
        self.assertEqual(stats["repaired"], 2)
        self.assertEqual(get_synced_task(2).subject, "Test PBT Task")
        renamed = get_synced_task(1)
        self.assertEqual((renamed.pbt_project_name, renamed.pbt_milestone_name), ("Renamed project", "Renamed milestone"))

    def test_a_cancelled_task_is_not_cancelled_twice_and_returns_if_pbt_lists_it_again(self):
        server = FakePBTServer([pbt_task(1)], projects={"5": "Test PBT Project"})
        self.run_with(server)
        removed = server.tasks.pop("1")
        self.reconcile(server)
        self.assertEqual(self.reconcile(server)["cancelled"], 0)
        server.add({**removed, "updated_at": "2026-12-20T00:00:00Z"})
        self.run_with(server)
        doc = get_synced_task(1)
        self.assertEqual((doc.status, doc.pbt_removed_on), ("In Progress", None))

    # --- request budget and errors -----------------------------------------------------------------

    def test_jobs_stop_at_their_hourly_share_and_staff_keep_the_rest(self):
        server = FakePBTServer(same_time_tasks(1, 250), projects={"5": "Test PBT Project"})
        before = frappe.db.count("Error Log")
        with patch.object(pbt, "JOB_HOURLY_LIMIT", 2), patch.object(pbt, "HOURLY_LIMIT", 3):
            stats = self.run_with(server)
            self.assertEqual(stats["stopped"], "request limit")
            self.assertEqual(len(server.requests), 2)
            stats = self.run_with(server, pbt_task_sync.run_reconciliation)
            self.assertEqual(len(server.requests), 2, "the daily check sends nothing either")
            # Reaching the limit is not an error: no pause, no log.
            self.assertFalse(pbt_task_sync.is_paused())
            self.assertEqual(frappe.db.count("Error Log"), before)

            # Staff project lookups may use what the jobs left, and no more.
            manager = make_agent_manager()
            frappe.set_user(manager)
            with mock_external_api(server):
                self.assertEqual(len(get_pbt_projects()), 1)
                with self.assertRaises(frappe.ValidationError):
                    get_pbt_projects()
            frappe.set_user("Administrator")
            self.assertEqual(len(server.requests), 3)
            self.assertEqual(pbt.requests_in_last_hour(), 3)

    def test_a_retry_counts_as_a_request(self):
        server = FakePBTServer([pbt_task(1)])
        answers = [FakeResponse({"status": "error", "message": "x", "data": {"retry_after_seconds": 1}}, 429)]

        def first_limited(path, params):
            if answers:
                return answers.pop()
            del server.responses[path]
            return server(f"http://pbt.invalid{path}", params, {})

        server.responses["/api/v1/tasks/"] = first_limited
        with mock_external_api(server) as http_calls:
            pbt_task_sync.run_sync()
        self.assertEqual(len(http_calls), 2, "the 429 and its retry")
        self.assertEqual(pbt.requests_in_last_hour(), 2)

    def test_the_limit_counts_a_rolling_hour_not_a_clock_hour(self):
        now = time.time()
        with patch.object(pbt, "HOURLY_LIMIT", 2):
            with patch.object(pbt.time, "time", return_value=now - 1800):
                pbt.reserve_request()
                pbt.reserve_request()
            with self.assertRaises(pbt.RequestLimitReached):
                pbt.reserve_request()  # 30 minutes later the two are still inside the hour
            with patch.object(pbt.time, "time", return_value=now + 1801):
                pbt.reserve_request()  # an hour after them they no longer count

    # --- the API contract (handoff document of 2026-12-22, fake responses only) --------------------------

    def test_the_documented_task_sample_is_read_field_by_field(self):
        task = pbt.normalize_task(HANDOFF_TASK)
        self.assertEqual(
            {k: task[k] for k in ("task_id", "project_id", "milestone_id", "status", "updated_at", "complete")},
            {"task_id": "128", "project_id": "5", "milestone_id": "17", "status": "in_progress",
             "updated_at": "2026-03-02T08:40:11Z", "complete": True},
        )
        self.run_with(FakePBTServer([HANDOFF_TASK]))
        doc = get_synced_task(128)
        self.assertEqual((doc.pbt_project_id, doc.pbt_milestone_id), ("5", "17"))
        self.assertEqual((doc.pbt_allocated_hours, doc.pbt_consumed_hours), (4.0, 1.5))
        self.assertEqual(doc.pbt_assignee_code, "EMP90001")

    def test_untracked_hours_and_an_empty_description(self):
        row = {**HANDOFF_TASK, "time_tracked": False, "allocated_hours": None, "consumed_hours": None, "description": ""}
        self.run_with(FakePBTServer([row]))
        doc = get_synced_task(128)
        # Frappe stores an empty Float as 0, so untracked hours read 0.
        self.assertEqual((doc.pbt_allocated_hours, doc.pbt_consumed_hours, doc.description), (0.0, 0.0, None))

    def test_project_task_list_paging_ids_and_completed_tasks(self):
        rows = [{**HANDOFF_TASK, "task_id": 1000 + n, "status": "completed" if n % 2 else "in_progress"} for n in range(150)]
        server = FakePBTServer(rows, projects={"5": "Apollo Portal"})
        self.run_with(server)
        server.delete(1003)
        stats = self.reconcile(server)
        task_pages = [p["page"] for path, p in server.requests if path == "/api/v1/projects/5/tasks/"]
        self.assertEqual(task_pages, [1, 2])
        self.assertTrue(all(p["page_size"] == 100 for path, p in server.requests if path.startswith("/api/v1/projects/")))
        self.assertEqual(stats["cancelled"], 1)
        self.assertEqual(get_synced_task(1003).status, "Cancelled")
        self.assertEqual(get_synced_task(1001).status, "Completed")

    def test_a_project_task_row_missing_documented_fields_never_overwrites_a_task(self):
        server = FakePBTServer([HANDOFF_TASK], projects={"5": "Apollo Portal"})
        self.run_with(server)
        before = get_synced_task(128)
        # The handoff does not list this endpoint's fields: a sparse row may only prove the task still exists.
        sparse = {"task_id": 128, "title": "Build API", "milestone_name": "M2 renamed", "updated_at": "2026-12-30T00:00:00Z"}
        server.responses["/api/v1/projects/5/tasks/"] = pbt_page([sparse])
        stats = self.reconcile(server)
        after = get_synced_task(128)
        self.assertEqual(stats["cancelled"], 0)
        self.assertEqual((after.pbt_assignee_code, after.status, after.pbt_updated_at), (before.pbt_assignee_code, before.status, before.pbt_updated_at))
        self.assertEqual(after.pbt_milestone_name, "M2 renamed")
        # A sparse row for an unknown task does not create one.
        server.responses["/api/v1/projects/5/tasks/"] = pbt_page([sparse, {"task_id": 129, "title": "New"}])
        self.reconcile(server)
        self.assertFalse(frappe.db.exists("HD Task", {"pbt_task_id": "129"}))

    def test_a_run_does_not_clear_the_site_cache(self):
        frappe.cache.set_value("hd_pbt_test_marker", "kept")
        self.run_with(FakePBTServer(same_time_tasks(1, 150)))
        self.run_with(FakePBTServer([pbt_task(1)], projects={"5": "Test PBT Project"}), pbt_task_sync.run_reconciliation)
        frappe.local.cache = {}
        self.assertEqual(frappe.cache.get_value("hd_pbt_test_marker"), "kept")
        frappe.cache.delete_value("hd_pbt_test_marker")

    def test_a_rejected_key_pauses_for_an_hour_and_logs_once_without_secrets(self):
        server = FakePBTServer([pbt_task(1)])
        server.responses["/api/v1/tasks/"] = FakeResponse({"status": "error", "message": "Invalid or inactive API key.", "data": None}, 401)
        before = frappe.db.count("Error Log")
        with mock_external_api(server):
            pbt_task_sync.sync_tasks()
            pbt_task_sync.sync_tasks()
            pbt_task_sync.reconcile_tasks()
        self.assertEqual(len(server.requests), 1, "no request is repeated after a 401")
        self.assertEqual(frappe.db.count("Error Log"), before + 1)
        log = frappe.get_last_doc("Error Log")
        for secret in ("test-pbt-key", "pbt.invalid", "Invalid or inactive"):
            self.assertNotIn(secret, log.error or "")
        paused_until = frappe.cache.get_value(pbt_task_sync.PAUSE_KEY)
        self.assertAlmostEqual(paused_until - int(time.time()), pbt_task_sync.AUTH_PAUSE, delta=60)

    def test_a_rate_limit_waits_as_long_as_pbt_asks(self):
        server = FakePBTServer([pbt_task(1)])
        server.responses["/api/v1/tasks/"] = FakeResponse(
            {"status": "error", "message": "Rate limit reached. Try again later.", "data": {"retry_after_seconds": 900}}, 429
        )
        stats = self.run_with(server)
        self.assertEqual(stats["stopped"], "api error")
        paused_until = frappe.cache.get_value(pbt_task_sync.PAUSE_KEY)
        self.assertAlmostEqual(paused_until - int(time.time()), 900, delta=60)

    def test_a_short_rate_limit_is_retried_once_in_the_same_run(self):
        server = FakePBTServer([pbt_task(1)])
        answers = [FakeResponse({"status": "error", "message": "x", "data": {"retry_after_seconds": 2}}, 429)]

        def first_limited(path, params):
            if answers:
                return answers.pop()
            del server.responses[path]
            return server(f"http://pbt.invalid{path}", params, {})

        server.responses["/api/v1/tasks/"] = first_limited
        stats = self.run_with(server)
        self.assertEqual(stats["created"], 1)
        self.assertFalse(pbt_task_sync.is_paused())

    # --- protection ----------------------------------------------------------------------------------

    def test_a_synced_task_cannot_be_deleted(self):
        self.run_with(FakePBTServer([pbt_task(1)]))
        name = get_synced_task(1).name
        with self.assertRaises(frappe.ValidationError):
            frappe.delete_doc("HD Task", name)
        self.assertTrue(frappe.db.exists("HD Task", name))
        with mock_external_api(pbt_feed(pbt_page([]))):
            self.assertFalse(get_task(name)["permissions"]["delete"])

    def test_bulk_actions_refuse_synced_tasks_and_still_change_local_ones(self):
        self.run_with(FakePBTServer([pbt_task(1)]))
        synced_name = get_synced_task(1).name
        local = make_task("Local task")
        manager = make_agent_manager()
        frappe.set_user(manager)
        result = bulk_assign([synced_name, local.name], manager)
        self.assertEqual([f["name"] for f in result["failed"]], [synced_name])
        self.assertEqual(result["updated"], [local.name])
        result = bulk_update_status([synced_name], "Cancelled")
        self.assertEqual([f["name"] for f in result["failed"]], [synced_name])
        frappe.set_user("Administrator")
        self.assertEqual(get_synced_task(1).status, "In Progress")

    def test_unmatched_and_freelancer_tasks_are_seen_by_super_admins_only(self):
        rows = [
            pbt_task(1, assignee={"resource_type": "employee", "resource_code": "E-404", "resource_name": "X"}),
            pbt_task(2, assignee={"resource_type": "freelancer", "resource_code": "F-1", "resource_name": "Free"}),
            pbt_task(3, assignee={}),
        ]
        self.run_with(FakePBTServer(rows))
        names = {get_synced_task(i).name for i in (1, 2, 3)}
        for name in names:
            doc = frappe.get_doc("HD Task", name)
            self.assertEqual((doc.assigned_to, doc.owner), (None, "Administrator"))

        manager = make_agent_manager()
        super_admin = make_system_manager()
        for user in (EMPLOYEE, manager):
            frappe.set_user(user)
            self.assertFalse(names & set(frappe.get_list("HD Task", pluck="name")), user)
        frappe.set_user(super_admin)
        self.assertEqual(names & set(frappe.get_list("HD Task", pluck="name")), names)


class TestPBTTaskSuperAdminOnly(FrappeTestCase):
    """Only the Administrator user and System Managers reach a synced task, its comments, files, assignment
    and shares (owner decision, 2026-12-28). Agent Manager alone never does; Helpdesk's own tasks are unchanged."""

    def setUp(self):
        frappe.set_user("Administrator")
        reset_pbt_sync_state()
        with mock_external_api(pbt_feed(pbt_page([pbt_task(7001)]))):
            pbt_task_sync.run_sync()
        self.task = get_synced_task(7001).name

        self.super_admin = create_agent(unique_email("pbt-sm")).name  # can open the Helpdesk task pages
        frappe.get_doc("User", self.super_admin).add_roles("System Manager")
        self.plain_super_admin = make_system_manager("pbt-sm-plain")  # no agent record: Desk and /api only
        self.manager = make_agent_manager("pbt-am")
        self.web_manager = make_agent_manager("pbt-am-web")  # may list Comments in Frappe
        frappe.get_doc("User", self.web_manager).add_roles("Website Manager")
        self.agent = create_agent(unique_email("pbt-agent")).name
        # A reviewer or creator recorded on the stored row still grants nothing on a synced task.
        frappe.db.set_value("HD Task", self.task, {"reviewer": self.agent}, update_modified=False)

        frappe.get_doc("HD Task", self.task).add_comment("Comment", "Internal note")
        self.comment = frappe.db.get_value(
            "Comment", {"reference_doctype": "HD Task", "reference_name": self.task, "comment_type": "Comment"}
        )
        self.file = frappe.get_doc(
            {
                "doctype": "File",
                "file_name": "pbt-note.txt",
                "content": b"private note",
                "is_private": 1,
                "attached_to_doctype": "HD Task",
                "attached_to_name": self.task,
            }
        ).insert(ignore_permissions=True)
        # Frappe lets an uploader open their own file; on a synced task that must not count.
        frappe.db.set_value("File", self.file.name, "owner", self.manager, update_modified=False)

        frappe.set_user(self.agent)
        self.local = make_task("Helpdesk own task")
        frappe.set_user("Administrator")

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    @property
    def outsiders(self):
        return (self.manager, self.web_manager, self.agent)

    @property
    def super_admins(self):
        return ("Administrator", self.super_admin, self.plain_super_admin)

    def test_only_super_admins_can_open_list_or_count_a_synced_task(self):
        from helpdesk.api.task import VIEWS, get_task_counts, get_tasks

        for user in self.outsiders:
            frappe.set_user(user)
            for ptype in ("read", "select", "write", "delete", "share", "create"):
                self.assertFalse(frappe.has_permission("HD Task", ptype, doc=self.task, user=user), (user, ptype))
            self.assertNotIn(self.task, frappe.get_list("HD Task", pluck="name"), user)
            self.assertNotIn(self.task, frappe.get_list("HD Task", pluck="name", filters={"name": self.task}))
            with self.assertRaises(frappe.PermissionError, msg=user):
                frappe.get_doc("HD Task", self.task).check_permission("read")
            with self.assertRaises(frappe.PermissionError, msg=user):
                get_task(self.task)
            for view in VIEWS:
                names = [r["name"] for r in get_tasks(view=view, page_size=100)["data"]]
                self.assertNotIn(self.task, names, (user, view))
            visible = frappe.get_list("HD Task", pluck="name", limit_page_length=0)
            self.assertEqual(get_task_counts()["all"], len(visible), user)

        for user in self.super_admins:
            frappe.set_user(user)
            self.assertTrue(frappe.has_permission("HD Task", "read", doc=self.task, user=user), user)
            self.assertIn(self.task, frappe.get_list("HD Task", pluck="name"), user)
        frappe.set_user(self.super_admin)
        task = get_task(self.task)
        self.assertEqual(task["permissions"], {"write": False, "attach": True, "comment": True, "delete": False, "remove_files": True, "email": True})
        self.assertIsNone(task["assigned_to"])
        self.assertTrue(task["hrms_employee_id"] and task["pbt_assignee_name"] and task["pbt_assignee_type"])

    def test_an_agent_manager_cannot_change_assign_or_delete_a_synced_task(self):
        from helpdesk.api.task import add_comment, assign_task

        frappe.set_user(self.manager)
        calls = [
            lambda: update_task_fields(self.task, {"priority": "High"}),
            lambda: update_status(self.task, "Cancelled"),
            lambda: assign_task(self.task, "Employee", hrms_employee_id="E-1"),
            lambda: add_comment(self.task, "note"),
            lambda: frappe.delete_doc("HD Task", self.task),
        ]
        for call in calls:
            with self.assertRaises(frappe.PermissionError):
                call()
        frappe.set_user("Administrator")
        doc = frappe.get_doc("HD Task", self.task)
        self.assertEqual((doc.status, doc.assigned_to), ("In Progress", None))

    def test_a_super_admin_still_cannot_change_a_synced_task_but_may_comment(self):
        from helpdesk.api.task import add_comment

        frappe.set_user(self.super_admin)
        with self.assertRaises(frappe.ValidationError):
            update_task_fields(self.task, {"priority": "High"})
        with self.assertRaises(frappe.ValidationError):
            frappe.delete_doc("HD Task", self.task)
        comments = add_comment(self.task, "Super admin note")["comments"]
        self.assertIn("Super admin note", comments[-1]["content"])

    def test_comments_on_a_synced_task_are_for_super_admins_only(self):
        from frappe.desk.form.utils import add_comment as desk_add_comment

        for user in self.outsiders:
            frappe.set_user(user)
            self.assertFalse(frappe.has_permission("Comment", "read", doc=self.comment, user=user), user)
        frappe.set_user(self.web_manager)
        listed = frappe.get_list("Comment", filters={"reference_name": self.task}, pluck="name")
        self.assertNotIn(self.comment, listed)
        frappe.set_user(self.manager)
        with self.assertRaises(frappe.PermissionError):
            desk_add_comment("HD Task", self.task, "sneaky", self.manager, self.manager)

        for user in self.super_admins:
            frappe.set_user(user)
            self.assertTrue(frappe.has_permission("Comment", "read", doc=self.comment, user=user), user)
            listed = frappe.get_list("Comment", filters={"reference_name": self.task}, pluck="name")
            self.assertIn(self.comment, listed, user)

    def test_private_files_on_a_synced_task_are_for_super_admins_only(self):
        from frappe.core.doctype.file.utils import find_file_by_url

        for user in self.outsiders:
            frappe.set_user(user)
            self.assertFalse(frappe.has_permission("File", "read", doc=self.file.name, user=user), user)
            # the /private/files download path, which does not consult has_permission hooks
            self.assertIsNone(find_file_by_url(self.file.file_url), user)
            listed = frappe.get_list("File", filters={"attached_to_name": self.task}, pluck="name")
            self.assertNotIn(self.file.name, listed, user)
        for user in self.super_admins:
            frappe.set_user(user)
            self.assertTrue(frappe.has_permission("File", "read", doc=self.file.name, user=user), user)
            self.assertEqual(find_file_by_url(self.file.file_url).name, self.file.name, user)
            listed = frappe.get_list("File", filters={"attached_to_name": self.task}, pluck="name")
            self.assertIn(self.file.name, listed, user)

    def test_assign_to_and_sharing_are_refused_for_a_synced_task_even_for_super_admins(self):
        from frappe.desk.form import assign_to

        for user in ("Administrator", self.super_admin):
            frappe.set_user(user)
            with self.assertRaises(frappe.PermissionError, msg=user):
                assign_to.add({"doctype": "HD Task", "name": self.task, "assign_to": [self.manager]})
            with self.assertRaises(frappe.PermissionError, msg=user):
                assign_to.add({"doctype": "HD Task", "name": self.task, "assign_to": [user]})
            with self.assertRaises(frappe.PermissionError, msg=user):
                frappe.share.add("HD Task", self.task, self.manager, read=1)
            with self.assertRaises(frappe.PermissionError, msg=user):
                frappe.share.add("HD Task", self.task, everyone=1, read=1)
        frappe.set_user("Administrator")
        self.assertFalse(frappe.db.exists("ToDo", {"reference_type": "HD Task", "reference_name": self.task}))
        self.assertFalse(frappe.db.exists("DocShare", {"share_doctype": "HD Task", "share_name": self.task}))
        self.assertIsNone(frappe.db.get_value("HD Task", self.task, "assigned_to"))
        self.assertFalse(frappe.parse_json(frappe.db.get_value("HD Task", self.task, "_assign") or "[]"))

    def test_helpdesk_own_tasks_keep_their_access_assignment_and_sharing(self):
        from frappe.desk.form import assign_to

        frappe.set_user(self.manager)
        self.assertIn(self.local.name, frappe.get_list("HD Task", pluck="name"))
        self.assertTrue(frappe.has_permission("HD Task", "delete", doc=self.local.name))
        frappe.set_user(self.agent)
        self.assertIn(self.local.name, frappe.get_list("HD Task", pluck="name"))
        self.assertTrue(frappe.has_permission("HD Task", "write", doc=self.local.name))
        other = create_agent(unique_email("pbt-other-agent")).name
        frappe.set_user(other)
        self.assertNotIn(self.local.name, frappe.get_list("HD Task", pluck="name"))

        frappe.set_user("Administrator")
        assign_to.add({"doctype": "HD Task", "name": self.local.name, "assign_to": [other]})
        self.assertTrue(frappe.db.exists("ToDo", {"reference_type": "HD Task", "reference_name": self.local.name}))
        frappe.share.add("HD Task", self.local.name, self.manager, read=1)
        self.assertTrue(frappe.db.exists("DocShare", {"share_doctype": "HD Task", "share_name": self.local.name}))
        frappe.get_doc("HD Task", self.local.name).add_comment("Comment", "local note")
        frappe.set_user(self.web_manager)
        listed = frappe.get_list("Comment", filters={"reference_name": self.local.name}, pluck="name")
        self.assertTrue(listed, "comments on Helpdesk tasks stay listable")
