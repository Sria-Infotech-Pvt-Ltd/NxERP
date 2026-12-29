<template>
  <SettingsLayoutBase
    :title="__('Employee Requests')"
    :description="
      __(
        'Employees whose email matches AIRA are approved automatically. Approve or reject the others here; an approved employee sees only their own Project Budgeting tasks.'
      )
    "
  >
    <template #header-actions>
      <Select :options="filterOptions" v-model="filter" class="w-44" />
    </template>
    <template #content>
      <div v-if="requests.loading" class="text-base text-ink-gray-5">{{ __("Loading...") }}</div>
      <div v-else-if="!requests.data?.length" class="text-base text-ink-gray-5">
        {{ __("No requests.") }}
      </div>
      <ul v-else class="flex flex-col gap-2">
        <li
          v-for="r in requests.data"
          :key="r.name"
          class="flex flex-col gap-3 rounded-8 border border-outline-gray-2 px-4 py-3"
        >
          <div class="flex items-start justify-between gap-4">
            <div class="min-w-0">
              <div class="truncate text-base-medium text-ink-gray-9">{{ r.full_name || r.user }}</div>
              <div class="truncate text-sm text-ink-gray-5">{{ r.user }}</div>
              <div class="mt-1 text-sm text-ink-gray-6">
                {{ __("AIRA email check") }}: {{ r.aira_match ? __(r.aira_match) : __("Not checked yet") }}
                <template v-if="r.aira_employee_id">
                  · {{ __("Employee") }} {{ r.aira_employee_id }}
                  <template v-if="r.aira_employee_name">({{ r.aira_employee_name }})</template>
                </template>
              </div>
              <div v-if="r.note" class="mt-1 text-sm text-ink-gray-5">{{ r.note }}</div>
            </div>
            <Badge :label="__(r.status)" :theme="theme(r.status)" variant="subtle" />
          </div>
          <div v-if="active === r.name" class="flex flex-wrap items-end gap-2">
            <div class="w-64">
              <Select
                :options="employeeOptions"
                v-model="employeeId"
                :placeholder="__('Choose the AIRA employee')"
              />
            </div>
            <FormControl
              class="w-40"
              type="text"
              v-model="employeeId"
              :placeholder="__('or type the ID')"
            />
            <Button
              variant="solid"
              :label="__('Approve')"
              :disabled="!employeeId"
              :loading="approveResource.loading"
              @click="approveResource.submit({ name: r.name, employee_id: employeeId })"
            />
            <Button variant="ghost" :label="__('Cancel')" @click="active = null" />
          </div>
          <div v-else class="flex gap-2">
            <Button
              v-if="r.status !== 'Approved'"
              :label="__('Approve')"
              @click="startApprove(r)"
            />
            <Button
              v-if="r.status !== 'Rejected'"
              variant="ghost"
              theme="red"
              :label="r.status === 'Approved' ? __('Remove access') : __('Reject')"
              :loading="rejectResource.loading && rejecting === r.name"
              @click="reject(r)"
            />
          </div>
        </li>
      </ul>
    </template>
  </SettingsLayoutBase>
</template>

<script setup lang="ts">
import SettingsLayoutBase from "@/components/layouts/SettingsLayoutBase.vue";
import { __ } from "@/translation";
import { Badge, Button, FormControl, Select, createResource, toast } from "frappe-ui";
import { computed, ref, watch } from "vue";

const filter = ref("Waiting for approval");
const filterOptions = [
  { label: __("Waiting for approval"), value: "Waiting for approval" },
  { label: __("Approved"), value: "Approved" },
  { label: __("Rejected"), value: "Rejected" },
  { label: __("All"), value: "" },
];

const requests = createResource({
  url: "helpdesk.api.employee_access.get_requests",
  method: "GET",
  makeParams: () => ({ status: filter.value || undefined }),
  auto: true,
});
watch(filter, () => requests.reload());

// Employee ids found on synced tasks: read from Helpdesk, no AIRA call.
const taskEmployees = createResource({
  url: "helpdesk.api.employee_access.get_task_employees",
  method: "GET",
  auto: true,
});
const employeeOptions = computed(() =>
  (taskEmployees.data || []).map((e) => ({
    label: `${e.employee_name || e.employee_id} (${e.employee_id}) · ${e.tasks} ${__("tasks")}`,
    value: e.employee_id,
  }))
);

const active = ref<string | null>(null);
const employeeId = ref("");
const rejecting = ref<string | null>(null);

function startApprove(r) {
  active.value = r.name;
  employeeId.value = r.aira_employee_id || "";
}

function theme(status: string) {
  return status === "Approved" ? "green" : status === "Rejected" ? "red" : "orange";
}

const approveResource = createResource({
  url: "helpdesk.api.employee_access.approve",
  method: "POST",
  onSuccess() {
    toast.success(__("Approved"));
    active.value = null;
    requests.reload();
  },
  onError(err) {
    toast.error(err?.messages?.[0] || __("Could not approve"));
  },
});

const rejectResource = createResource({
  url: "helpdesk.api.employee_access.reject",
  method: "POST",
  onSuccess() {
    toast.success(__("Done"));
    rejecting.value = null;
    requests.reload();
  },
  onError(err) {
    rejecting.value = null;
    toast.error(err?.messages?.[0] || __("Could not reject"));
  },
});

function reject(r) {
  rejecting.value = r.name;
  rejectResource.submit({ name: r.name });
}
</script>
