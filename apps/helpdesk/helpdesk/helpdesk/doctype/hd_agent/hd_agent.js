// Copyright (c) 2022, Frappe Technologies and contributors
// For license information, please see license.txt

// AIRA link actions for Agent Managers. The server checks the manager and AIRA again on every action; these buttons
// only make the workflow clear. Ordinary agents see the fields read-only and no buttons.
const AIRA_API = "helpdesk.api.aira_link.";

frappe.ui.form.on("HD Agent", {
  refresh(frm) {
    if (frm.is_new() || !frappe.user.has_role(["Agent Manager", "System Manager"])) {
      return;
    }
    const status = frm.doc.aira_link_status || "Not linked";
    const group = __("AIRA Link");
    frm.add_custom_button(
      status === "Confirmed" ? __("Confirm a different employee") : __("Confirm AIRA Link"),
      () => openConfirmDialog(frm),
      group
    );
    if (status === "Confirmed") {
      frm.add_custom_button(__("Pause"), () => openPauseDialog(frm), group);
    }
    if (status !== "Not linked") {
      frm.add_custom_button(__("Remove link"), () => removeLink(frm), group);
    }
    if (status === "Suggested" && frm.doc.aira_suggested_employee_id) {
      frm.dashboard.set_headline(
        __(
          "AIRA employee ID {0} is only a suggestion and grants nothing. Check it with Confirm AIRA Link.",
          [frappe.utils.escape_html(frm.doc.aira_suggested_employee_id)]
        )
      );
    } else if (status === "Paused") {
      frm.dashboard.set_headline(
        __("This AIRA link is paused and grants nothing until it is confirmed again.")
      );
    }
  },
});

function callAira(method, args) {
  return frappe.call({ method: AIRA_API + method, args, freeze: true });
}

function openConfirmDialog(frm) {
  let checkedId = null;
  const dialog = new frappe.ui.Dialog({
    title: __("Confirm AIRA Link"),
    fields: [
      {
        fieldname: "employee_id",
        fieldtype: "Data",
        label: __("AIRA Employee ID"),
        reqd: 1,
        default: frm.doc.aira_suggested_employee_id || "",
        description: __("A suggestion is only a candidate. Check it in AIRA before confirming."),
        onchange: () => {
          if (dialog.get_value("employee_id") !== checkedId) {
            checkedId = null;
            dialog.set_value("verified", 0);
            dialog.fields_dict.candidate.$wrapper.html("");
          }
        },
      },
      {
        fieldname: "check",
        fieldtype: "Button",
        label: __("Check in AIRA"),
        click: () => checkCandidate(),
      },
      { fieldname: "candidate", fieldtype: "HTML" },
      {
        fieldname: "verified",
        fieldtype: "Check",
        label: __("I have checked that this AIRA employee is the same person as this agent"),
      },
    ],
    primary_action_label: __("Confirm link"),
    primary_action(values) {
      const employeeId = (values.employee_id || "").trim();
      if (!checkedId || checkedId !== employeeId) {
        frappe.msgprint(__("Check the employee in AIRA first."));
        return;
      }
      if (!values.verified) {
        frappe.msgprint(__("Tick the box once you have checked it is the same person."));
        return;
      }
      callAira("confirm_aira_link", { agent: frm.doc.name, employee_id: employeeId, verified: 1 }).then(() => {
        dialog.hide();
        frappe.show_alert({ message: __("AIRA link confirmed"), indicator: "green" });
        frm.reload_doc();
      });
    },
  });

  function checkCandidate() {
    const employeeId = (dialog.get_value("employee_id") || "").trim();
    if (!employeeId) {
      frappe.msgprint(__("Enter the AIRA Employee ID."));
      return;
    }
    checkedId = null;
    dialog.set_value("verified", 0);
    callAira("check_aira_candidate", { agent: frm.doc.name, employee_id: employeeId }).then((r) => {
      const c = r.message;
      const esc = (v) => frappe.utils.escape_html(v || __("not given"));
      const emailNote = c.email_matches_agent
        ? __("AIRA's email for this employee is this agent's Help Desk email.")
        : __("AIRA's email for this employee is NOT this agent's Help Desk email. Make sure it is the same person.");
      dialog.fields_dict.candidate.$wrapper.html(`
        <div class="frappe-card p-3 mb-3">
          <div><b>${__("Name")}:</b> ${esc(c.employee_name)}</div>
          <div><b>${__("Department")}:</b> ${esc(c.department)}</div>
          <div><b>${__("Designation")}:</b> ${esc(c.designation)}</div>
          <div class="mt-2 ${c.email_matches_agent ? "text-success" : "text-danger"}">${emailNote}</div>
        </div>`);
      checkedId = employeeId;
    });
  }

  dialog.show();
}

function openPauseDialog(frm) {
  frappe.prompt(
    [{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }],
    (values) =>
      callAira("pause_aira_link", { agent: frm.doc.name, reason: values.reason }).then(() => frm.reload_doc()),
    __("Pause AIRA Link"),
    __("Pause")
  );
}

function removeLink(frm) {
  frappe.confirm(__("Remove this agent's AIRA link? Their Project Budgeting tasks go back to managers."), () =>
    callAira("remove_aira_link", { agent: frm.doc.name }).then(() => frm.reload_doc())
  );
}
