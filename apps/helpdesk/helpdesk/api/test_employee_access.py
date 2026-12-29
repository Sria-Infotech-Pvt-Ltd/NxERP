"""Employees see their own Project Budgeting tasks (helpdesk.integrations.external.employee_access, 2026-12-29).

Every AIRA and PBT call is mocked (mock_external_api); addresses are fictional."""

import json
from types import SimpleNamespace

import frappe
from frappe.tests.utils import FrappeTestCase

from helpdesk.api import employee_access as api
from helpdesk.api import contact as contact_api
from helpdesk.api import knowledge_base as kb_api
from helpdesk.api import task as task_api
from helpdesk.employee_scope import is_restricted_employee, read_only_for_employees
from helpdesk.integrations.external import employee_access, pbt_task_sync
from helpdesk.test_utils import (
    FakeResponse,
    aira_directory,
    aira_employee,
    create_agent,
    get_synced_task,
    make_agent_manager,
    make_system_manager,
    make_task,
    make_ticket,
    mock_external_api,
    pbt_feed,
    pbt_page,
    pbt_task,
    reset_pbt_sync_state,
    unique_email,
)

sign_up = getattr(api.sign_up, "__wrapped__", api.sign_up)  # the rate limit needs a real request


def employee_task(task_id: int, employee_id: str, updated: int = 1):
    return pbt_task(
        task_id,
        assignee={"resource_type": "employee", "resource_code": employee_id, "resource_name": f"Name {employee_id}"},
        updated_at=f"2026-11-18T09:00:{updated:02d}Z",
    )


class EmployeeAccessBase(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.set_single_value("Website Settings", "disable_signup", 0)
        reset_pbt_sync_state()
        with mock_external_api(pbt_feed(pbt_page([employee_task(8001, "E-10", 1), employee_task(8002, "E-20", 2)]))):
            pbt_task_sync.run_sync()
        self.mine = get_synced_task(8001).name
        self.theirs = get_synced_task(8002).name
        self.local = make_task("Helpdesk own task").name

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback()
        reset_pbt_sync_state()

    def signed_up(self, email=None, name="Test Employee"):
        email = email or unique_email("emp").replace("@example.com", "@example.test")
        frappe.set_user("Guest")
        result = sign_up(email, name)
        frappe.set_user("Administrator")
        self.assertIn(result[0], (0, 1, 2))  # Frappe's own answer, which the login page shows
        return email

    def login(self, email, directory_rows=None, handler=None):
        """As in a real login, the hook runs with the person themselves as the session user."""
        handler = handler or aira_directory(directory_rows or [])
        frappe.set_user(email)
        try:
            with mock_external_api(handler) as calls:
                employee_access.on_login(SimpleNamespace(user=email))
        finally:
            frappe.set_user("Administrator")
        return calls

    def as_user(self, user, fn, *args):
        frappe.set_user(user)
        try:
            return fn(*args)
        finally:
            frappe.set_user("Administrator")


class TestEmployeeAccess(EmployeeAccessBase):
    # --- sign-up ---------------------------------------------------------------------------------------------------

    def test_sign_up_creates_a_website_user_waiting_for_first_login_without_customer_roles(self):
        email = self.signed_up()
        user = frappe.get_doc("User", email)
        self.assertEqual(user.user_type, "Website User")
        self.assertFalse({"HD Customer", "HD Customer Manager", "HD Employee", "Agent"} & set(frappe.get_roles(email)))
        self.assertEqual(frappe.db.get_value("HD Employee Access", email, "status"), "Waiting for first login")

    def test_sign_up_with_an_existing_account_creates_nothing_and_answers_the_same(self):
        agent = create_agent(unique_email("existing-agent")).name
        self.signed_up(agent)
        self.assertFalse(frappe.db.exists("HD Employee Access", agent))
        self.assertNotIn("HD Employee", frappe.get_roles(agent))

    def test_the_login_page_sign_up_is_the_employee_sign_up(self):
        self.assertEqual(
            frappe.get_hooks("override_whitelisted_methods")["frappe.core.doctype.user.user.sign_up"][-1],
            "helpdesk.api.employee_access.sign_up",
        )

    def test_sign_up_is_refused_when_signup_is_disabled(self):
        frappe.db.set_single_value("Website Settings", "disable_signup", 1)
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            sign_up(unique_email("emp"), "Someone")

    # --- the first-login AIRA check ----------------------------------------------------------------------------------

    def test_a_matching_email_is_approved_at_first_login_and_sees_only_their_tasks(self):
        email = self.signed_up()
        calls = self.login(email, [aira_employee("E-10", email.upper()), aira_employee("E-20", "other@example.test")])
        self.assertEqual(len(calls), 1, "one read-only AIRA list call")
        doc = frappe.get_doc("HD Employee Access", email)
        self.assertEqual((doc.status, doc.aira_match, doc.aira_employee_id), ("Approved", "Matched", "E-10"))
        self.assertIn("HD Employee", frappe.get_roles(email))
        # approved: the agent screens, limited to their own work (helpdesk.employee_scope)
        self.assertIn("Agent", frappe.get_roles(email))
        self.assertEqual(frappe.db.get_value("HD Agent", email, "is_active"), 1)

        names = [t["name"] for t in self.as_user(email, api.get_my_tasks)]
        self.assertIn(self.mine, names)
        self.assertFalse({self.theirs, self.local} & set(names))
        self.assertEqual({frappe.db.get_value("HD Task", n, "hrms_employee_id") for n in names}, {"E-10"})
        self.assertEqual(self.as_user(email, api.get_my_status)["status"], "Approved")
        self.assertEqual(self.as_user(email, api.get_my_task, self.mine)["name"], self.mine)
        with self.assertRaises(frappe.DoesNotExistError):
            self.as_user(email, api.get_my_task, self.theirs)
        with self.assertRaises(frappe.DoesNotExistError):
            self.as_user(email, api.get_my_task, self.local)

        self.assertEqual(self.login(email, [aira_employee("E-10", email)]), [], "no AIRA call once decided")

    def test_a_task_stays_unassigned_and_read_only_for_the_employee(self):
        email = self.signed_up()
        self.login(email, [aira_employee("E-10", email)])
        self.assertIsNone(frappe.db.get_value("HD Task", self.mine, "assigned_to"))
        frappe.set_user(email)
        # their own Project Budgeting task: read, never change (owner decision, 2026-12-29)
        self.assertTrue(frappe.has_permission("HD Task", "read", doc=self.mine, user=email))
        for ptype in ("write", "delete", "share"):
            self.assertFalse(frappe.has_permission("HD Task", ptype, doc=self.mine, user=email), ptype)
        from helpdesk.api.task import update_task_fields

        self.assertRaises(frappe.PermissionError, update_task_fields, self.mine, {"priority": "High"})
        self.assertFalse(frappe.has_permission("HD Employee Access", "read", doc=email, user=email))
        self.assertFalse(frappe.has_permission("HD Employee Access", "write", doc=email, user=email))

    def test_no_match_waits_for_approval_and_notifies_super_admins(self):
        email = self.signed_up()
        self.login(email, [aira_employee("E-10", "someone.else@example.test")])
        doc = frappe.get_doc("HD Employee Access", email)
        self.assertEqual((doc.status, doc.aira_match, doc.aira_employee_id), ("Waiting for approval", "Not matched", None))
        self.assertIn("HD Employee", frappe.get_roles(email), "they may see the waiting message")
        self.assertEqual(self.as_user(email, api.get_my_tasks), [])
        self.assertEqual(self.as_user(email, api.get_my_status)["status"], "Waiting for approval")
        self.assertTrue(
            frappe.db.exists(
                "Notification Log", {"for_user": "Administrator", "document_type": "HD Employee Access", "document_name": email}
            )
        )
        self.assertEqual(self.login(email, [aira_employee("E-10", email)]), [], "a clear no-match is not re-checked")

    def test_two_employees_with_the_same_email_wait_for_approval(self):
        email = self.signed_up()
        self.login(email, [aira_employee("E-10", email), aira_employee("E-20", email)])
        self.assertEqual(frappe.db.get_value("HD Employee Access", email, "status"), "Waiting for approval")

    def test_an_inactive_employee_is_not_matched(self):
        email = self.signed_up()
        self.login(email, [aira_employee("E-10", email, is_active=False)])
        self.assertEqual(frappe.db.get_value("HD Employee Access", email, "aira_match"), "Not matched")

    def test_aira_unreachable_waits_and_is_checked_again_at_the_next_login(self):
        email = self.signed_up()
        self.login(email, handler=lambda url, params, headers: FakeResponse({}, 500))
        doc = frappe.get_doc("HD Employee Access", email)
        self.assertEqual((doc.status, doc.aira_match), ("Waiting for approval", "Check failed"))
        self.login(email, [aira_employee("E-10", email)])
        self.assertEqual(frappe.db.get_value("HD Employee Access", email, "status"), "Approved")

    def test_an_error_never_blocks_the_login(self):
        email = self.signed_up()

        def boom(url, params, headers):
            raise RuntimeError("unexpected")

        self.login(email, handler=boom)  # must not raise
        self.assertNotEqual(frappe.db.get_value("HD Employee Access", email, "status"), "Approved")

    def test_other_users_logging_in_are_not_checked(self):
        agent = create_agent(unique_email("plain-agent")).name
        self.assertEqual(self.login(agent, [aira_employee("E-10", agent)]), [])
        self.assertEqual(self.login("Administrator", []), [])
        self.assertFalse(frappe.db.exists("HD Employee Access", agent))

    # --- the Super Admin's decision ----------------------------------------------------------------------------------

    def test_only_a_super_admin_can_list_approve_or_reject(self):
        email = self.signed_up()
        self.login(email, [])
        manager = make_agent_manager()
        for user in (manager, email):
            for fn, args in ((api.get_requests, ()), (api.approve, (email, "E-10")), (api.reject, (email,)),
                             (api.get_task_employees, ())):
                with self.assertRaises(frappe.PermissionError, msg=(user, fn.__name__)):
                    self.as_user(user, fn, *args)
            self.assertFalse(frappe.has_permission("HD Employee Access", "read", doc=email, user=user))
        self.assertEqual(frappe.db.get_value("HD Employee Access", email, "status"), "Waiting for approval")

    def test_approving_with_an_employee_id_shows_their_tasks_and_rejecting_removes_access(self):
        email = self.signed_up()
        self.login(email, [])
        super_admin = make_system_manager()
        choices = self.as_user(super_admin, api.get_task_employees)
        self.assertEqual({c["employee_id"] for c in choices} >= {"E-10", "E-20"}, True)
        self.assertIn(email, [r["name"] for r in self.as_user(super_admin, api.get_requests, "Waiting for approval")])

        result = self.as_user(super_admin, api.approve, email, "E-20")
        self.assertEqual((result["status"], result["aira_employee_id"], result["decided_by"]), ("Approved", "E-20", super_admin))
        self.assertEqual(result["aira_employee_name"], "Name E-20")
        names = [t["name"] for t in self.as_user(email, api.get_my_tasks)]
        self.assertIn(self.theirs, names)
        self.assertNotIn(self.mine, names)
        self.assertEqual({frappe.db.get_value("HD Task", n, "hrms_employee_id") for n in names}, {"E-20"})

        result = self.as_user(super_admin, api.reject, email, "Left the company")
        self.assertEqual(result["status"], "Rejected")
        self.assertNotIn("HD Employee", frappe.get_roles(email))
        with self.assertRaises(frappe.PermissionError):
            self.as_user(email, api.get_my_tasks)

    def test_an_invalid_employee_id_is_refused(self):
        email = self.signed_up()
        self.login(email, [])
        for bad in ("", "../x", "a b", "x" * 65):
            with self.assertRaises(frappe.ValidationError, msg=bad):
                api.approve(email, bad)

    def test_a_non_employee_cannot_use_the_employee_api(self):
        agent = create_agent(unique_email("api-agent")).name
        for fn, args in ((api.get_my_tasks, ()), (api.get_my_status, ()), (api.get_my_task, (self.mine,))):
            with self.assertRaises(frappe.PermissionError, msg=fn.__name__):
                self.as_user(agent, fn, *args)

    def test_the_hd_employee_role_is_portal_only(self):
        self.assertEqual(frappe.db.get_value("Role", "HD Employee", "desk_access"), 0)


class TestLimitedEmployee(EmployeeAccessBase):
    """An approved employee in the agent screens sees only their own work (owner decision, 2026-12-29)."""

    def approved_employee(self, employee_id="E-10"):
        email = self.signed_up()
        self.login(email, [aira_employee(employee_id, email)])
        self.assertEqual(frappe.db.get_value("HD Employee Access", email, "status"), "Approved")
        return email

    def ticket(self, assigned_to=None):
        name = make_ticket(subject="Employee scope", raised_by="customer@example.test").name
        if assigned_to:
            frappe.db.set_value("HD Ticket", name, "_assign", json.dumps([assigned_to]))
        return name

    def test_an_approved_employee_is_limited_and_a_super_admin_is_not(self):
        email = self.approved_employee()
        self.assertTrue(is_restricted_employee(email))
        self.assertFalse(is_restricted_employee(make_system_manager()))
        self.assertFalse(is_restricted_employee("Administrator"))

    def test_tickets_only_those_assigned_to_them_and_they_may_reply(self):
        email = self.approved_employee()
        theirs, other, other_agent = self.ticket(email), self.ticket(), self.ticket(create_agent(unique_email("ag")).name)
        names = set(frappe.get_list("HD Ticket", filters={"name": ["in", [theirs, other, other_agent]]}, pluck="name", user=email))
        self.assertEqual(names, {theirs})
        self.assertTrue(frappe.has_permission("HD Ticket", "read", doc=theirs, user=email))
        self.assertTrue(frappe.has_permission("HD Ticket", "write", doc=theirs, user=email))
        for name in (other, other_agent):
            self.assertFalse(frappe.has_permission("HD Ticket", "read", doc=name, user=email))
            self.assertFalse(frappe.has_permission("HD Ticket", "write", doc=name, user=email))
        new = frappe.get_doc({"doctype": "HD Ticket", "subject": "x", "raised_by": email})
        self.assertFalse(frappe.has_permission("HD Ticket", "create", doc=new, user=email))

    def test_an_underscore_in_another_address_does_not_match(self):
        email = self.approved_employee()
        lookalike = email.replace("@", "x@").replace("emp", "emq", 1)
        other = self.ticket(lookalike)
        self.assertNotIn(other, frappe.get_list("HD Ticket", filters={"name": other}, pluck="name", user=email))

    def test_tasks_own_helpdesk_and_own_project_budgeting_tasks_read_only(self):
        email = self.approved_employee("E-10")
        mine_local = make_task("Assigned to the employee", assigned_to=email).name
        names = set(frappe.get_list("HD Task", pluck="name", user=email))
        self.assertTrue({self.mine, mine_local} <= names)
        self.assertFalse({self.theirs, self.local} & names)
        self.assertTrue(frappe.has_permission("HD Task", "read", doc=self.mine, user=email))
        for ptype in ("write", "delete"):
            self.assertFalse(frappe.has_permission("HD Task", ptype, doc=self.mine, user=email))
        self.assertFalse(frappe.has_permission("HD Task", "read", doc=self.theirs, user=email))
        self.assertTrue(frappe.has_permission("HD Task", "write", doc=mine_local, user=email))

        task = self.as_user(email, task_api.get_task, self.mine)
        p = task["permissions"]
        # read-only task, but comments and files are allowed (owner decision, 2026-12-29); no emails, no file removal
        self.assertEqual((p["write"], p["delete"], p["attach"], p["comment"], p["remove_files"], p["email"]),
                         (False, False, True, True, False, False))
        my_view = {t["name"] for t in self.as_user(email, task_api.get_tasks, None, "my")["data"]}
        self.assertTrue({self.mine, mine_local} <= my_view)
        with self.assertRaises(frappe.PermissionError):
            self.as_user(email, task_api.update_status, self.mine, "Completed")
        status_before = frappe.db.get_value("HD Task", self.mine, "status")
        frappe.get_doc("HD Task", self.mine).add_comment("Comment", "Note from the admin")
        after = self.as_user(email, task_api.add_comment, self.mine, "<p>Started</p>")
        texts = [c["content"] for c in after["comments"]]
        self.assertTrue(any("Note from the admin" in t for t in texts) and any("Started" in t for t in texts))
        self.assertEqual(frappe.db.get_value("HD Task", self.mine, "status"), status_before, "a note never changes the task")
        with self.assertRaises(frappe.PermissionError):
            self.as_user(email, task_api.add_comment, self.theirs, "x")
        # comment and file lists show their own task's notes, never another employee's
        frappe.get_doc("HD Task", self.theirs).add_comment("Comment", "Other employee note")
        visible = frappe.get_list("Comment", filters={"reference_doctype": "HD Task", "comment_type": "Comment"}, pluck="reference_name", user=email, limit_page_length=0)
        self.assertIn(self.mine, visible)
        self.assertNotIn(self.theirs, visible)
        mine_file = frappe.get_doc({"doctype": "File", "file_name": "mine.txt", "content": b"x", "is_private": 1,
                                    "attached_to_doctype": "HD Task", "attached_to_name": self.mine}).insert(ignore_permissions=True)
        their_file = frappe.get_doc({"doctype": "File", "file_name": "theirs.txt", "content": b"y", "is_private": 1,
                                     "attached_to_doctype": "HD Task", "attached_to_name": self.theirs}).insert(ignore_permissions=True)
        self.assertTrue(frappe.has_permission("File", "read", doc=mine_file.name, user=email))
        self.assertFalse(frappe.has_permission("File", "read", doc=their_file.name, user=email))
        files = frappe.get_list("File", filters={"attached_to_doctype": "HD Task"}, pluck="name", user=email, limit_page_length=0)
        self.assertIn(mine_file.name, files)
        self.assertNotIn(their_file.name, files)
        with self.assertRaises(frappe.PermissionError):
            self.as_user(email, task_api.get_task, self.theirs)

    def test_no_task_creation_and_no_external_lookups(self):
        email = self.approved_employee()
        for fn, args in ((task_api.create_task, ({"subject": "x"},)), (task_api.get_task_form_options, ()),
                         (task_api.get_pbt_projects, ()), (task_api.get_hrms_employees, ()),
                         (task_api.get_hrms_employee, ("E-10",))):
            with mock_external_api(lambda *a, **k: self.fail("no external call")):
                with self.assertRaises(frappe.PermissionError, msg=fn.__name__):
                    self.as_user(email, fn, *args)

    def test_knowledge_base_customers_and_contacts_are_read_only(self):
        email = self.approved_employee()
        article = frappe.get_doc({"doctype": "HD Article", "title": "Read me", "content": "x"}).insert(ignore_permissions=True)
        self.assertTrue(frappe.has_permission("HD Article", "read", doc=article.name, user=email))
        for ptype in ("write", "delete"):
            self.assertFalse(frappe.has_permission("HD Article", ptype, doc=article.name, user=email))
        for fn, args in ((kb_api.delete_articles, ([article.name],)), (kb_api.create_category, ("New",)),
                         (kb_api.move_to_category, ("General", [article.name])), (kb_api.merge_category, ("a", "b")),
                         (contact_api.create_contact, ({"first_name": "X"},)), (contact_api.edit_contact, ("x", {})),
                         (contact_api.delete_contact, ("x",))):
            with self.assertRaises(frappe.PermissionError, msg=fn.__name__):
                self.as_user(email, fn, *args)
        self.assertTrue(frappe.db.exists("HD Article", article.name))

        contact = frappe.get_doc({"doctype": "Contact", "first_name": "Read Only"}).insert(ignore_permissions=True)
        self.assertTrue(frappe.has_permission("Contact", "read", doc=contact.name, user=email))
        self.assertFalse(frappe.has_permission("Contact", "write", doc=contact.name, user=email))
        customer = frappe.get_doc({"doctype": "HD Customer", "customer_name": unique_email("cust")}).insert(ignore_permissions=True)
        self.assertTrue(frappe.has_permission("HD Customer", "read", doc=customer.name, user=email))
        self.assertFalse(frappe.has_permission("HD Customer", "write", doc=customer.name, user=email))
        # the employee rule leaves everyone else to the usual rules
        agent = create_agent(unique_email("plain-agent")).name
        self.assertTrue(read_only_for_employees(contact, "write", agent))

    def test_rejecting_switches_the_agent_screens_off_and_approving_again_on(self):
        email = self.approved_employee()
        super_admin = make_system_manager()
        self.as_user(super_admin, api.reject, email)
        self.assertNotIn("Agent", frappe.get_roles(email))
        self.assertEqual(frappe.db.get_value("HD Agent", email, "is_active"), 0)
        self.assertEqual(frappe.db.get_value("User", email, "user_type"), "Website User")
        self.as_user(super_admin, api.approve, email, "E-10")
        self.assertIn("Agent", frappe.get_roles(email))
        self.assertEqual(frappe.db.get_value("HD Agent", email, "is_active"), 1)

    def test_an_employee_approved_earlier_gets_the_agent_screens_at_their_next_login_without_aira(self):
        email = self.approved_employee()
        employee_access.close_agent_screens(email)
        calls = self.login(email, [])
        self.assertEqual(len(calls), 0, "no AIRA call")
        self.assertIn("Agent", frappe.get_roles(email))

    def test_an_ordinary_agent_is_not_limited(self):
        agent = create_agent(unique_email("ordinary")).name
        self.assertFalse(is_restricted_employee(agent))
        other = self.ticket()
        self.assertTrue(frappe.has_permission("HD Ticket", "read", doc=other, user=agent))


class TestAiraEmployeesScreen(EmployeeAccessBase):
    def test_lists_aira_employees_with_their_helpdesk_account_and_tasks(self):
        approved = self.signed_up()
        self.login(approved, [aira_employee("E-10", approved)])
        rows = [aira_employee("E-10", approved), aira_employee("E-20", "nobody@example.test"), aira_employee("E-30", "third@example.test")]
        super_admin = make_system_manager()
        with mock_external_api(aira_directory(rows)) as calls:
            from helpdesk.integrations.external import hrms
            hrms.clear_employee_cache()
            data = self.as_user(super_admin, api.get_aira_employees)
        self.assertEqual(data["total"], 3)
        by_id = {r["employee_id"]: r for r in data["employees"]}
        self.assertEqual((by_id["E-10"]["account"], by_id["E-10"]["tasks"]), ("Approved", 1))
        self.assertEqual((by_id["E-20"]["account"], by_id["E-20"]["tasks"]), ("No Helpdesk account", 1))
        self.assertEqual(by_id["E-30"]["tasks"], 0)
        self.assertGreaterEqual(len(calls), 1)

    def test_only_a_super_admin_may_open_it(self):
        employee = self.signed_up()
        self.login(employee, [aira_employee("E-10", employee)])
        for user in (make_agent_manager(), employee, create_agent(unique_email("aira-agent")).name):
            with mock_external_api(lambda *a, **k: self.fail("no AIRA call")):
                with self.assertRaises(frappe.PermissionError, msg=user):
                    self.as_user(user, api.get_aira_employees)
