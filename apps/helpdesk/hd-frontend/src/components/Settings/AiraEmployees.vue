<template>
  <SettingsLayoutBase
    :title="__('AIRA Employees')"
    :description="
      __(
        'Every active employee in AIRA, with their Helpdesk account and Project Budgeting tasks. Read from AIRA when opened; nothing is changed. Employees join with Sign up on the login page.'
      )
    "
  >
    <template #header-actions>
      <div class="flex items-center gap-2">
        <FormControl
          class="w-56"
          type="text"
          v-model="search"
          :placeholder="__('Search name, email or ID')"
        />
        <Select :options="filterOptions" v-model="filter" class="w-48" />
        <Button
          :label="__('Refresh')"
          :loading="employees.loading"
          @click="employees.reload()"
        />
      </div>
    </template>
    <template #content>
      <div v-if="employees.loading && !employees.data" class="text-base text-ink-gray-5">
        {{ __("Reading AIRA...") }}
      </div>
      <ErrorMessage v-else-if="employees.error" :message="employees.error" />
      <template v-else>
        <div class="mb-2 text-sm text-ink-gray-5">
          {{ __("{0} of {1} employees", [rows.length, employees.data?.total || 0]) }}
        </div>
        <div v-if="!rows.length" class="text-base text-ink-gray-5">{{ __("No employees.") }}</div>
        <ul v-else class="flex flex-col gap-2">
          <li
            v-for="e in rows"
            :key="e.employee_id"
            class="flex items-start justify-between gap-4 rounded-8 border border-outline-gray-2 px-4 py-3"
          >
            <div class="min-w-0">
              <div class="truncate text-base-medium text-ink-gray-9">
                {{ e.employee_name || e.employee_id }}
              </div>
              <div class="truncate text-sm text-ink-gray-5">
                {{ e.email || __("No email in AIRA") }} · {{ e.employee_id }}
              </div>
              <div v-if="e.department || e.designation" class="mt-1 text-sm text-ink-gray-6">
                {{ [e.designation, e.department].filter(Boolean).join(" · ") }}
              </div>
            </div>
            <div class="flex shrink-0 flex-col items-end gap-1">
              <Badge :label="__(e.account)" :theme="theme(e.account)" variant="subtle" />
              <span class="text-sm text-ink-gray-5">
                {{ __("{0} Project Budgeting tasks", [e.tasks]) }}
              </span>
            </div>
          </li>
        </ul>
      </template>
    </template>
  </SettingsLayoutBase>
</template>

<script setup lang="ts">
import SettingsLayoutBase from "@/components/layouts/SettingsLayoutBase.vue";
import { __ } from "@/translation";
import { Badge, Button, ErrorMessage, FormControl, Select, createResource } from "frappe-ui";
import { computed, ref } from "vue";

type AiraEmployee = {
  employee_id: string;
  employee_name: string | null;
  email: string | null;
  department: string | null;
  designation: string | null;
  account: string;
  user: string | null;
  tasks: number;
};

const search = ref("");
const filter = ref("");
const filterOptions = [
  { label: __("All"), value: "" },
  { label: __("No Helpdesk account"), value: "No Helpdesk account" },
  { label: __("Approved"), value: "Approved" },
  { label: __("Waiting"), value: "waiting" },
  { label: __("Rejected"), value: "Rejected" },
  { label: __("With tasks"), value: "tasks" },
];

// Super Admin only; the server checks again. One AIRA read, cached for a few minutes on the server.
const employees = createResource({
  url: "helpdesk.api.employee_access.get_aira_employees",
  method: "GET",
  auto: true,
});

const rows = computed<AiraEmployee[]>(() => {
  const q = search.value.trim().toLowerCase();
  return ((employees.data?.employees || []) as AiraEmployee[]).filter((e) => {
    if (filter.value === "waiting" && !e.account.startsWith("Waiting")) return false;
    if (filter.value === "tasks" && !e.tasks) return false;
    if (filter.value && !["waiting", "tasks"].includes(filter.value) && e.account !== filter.value)
      return false;
    if (!q) return true;
    return [e.employee_name, e.email, e.employee_id].some((v) => (v || "").toLowerCase().includes(q));
  });
});

function theme(account: string) {
  if (account === "Approved") return "green";
  if (account === "Rejected") return "red";
  if (account.startsWith("Waiting")) return "orange";
  return "gray";
}
</script>
