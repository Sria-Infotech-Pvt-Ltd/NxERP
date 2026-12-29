<template>
  <div class="p-5 pb-10 px-10 w-full overflow-scroll relative">
    <LayoutHeader>
      <template #left-header>
        <div class="text-lg-medium text-ink-gray-9">{{ __("My Tasks") }}</div>
      </template>
    </LayoutHeader>
    <div class="max-w-4xl 2xl:max-w-5xl pt-4 sm:px-5 w-full flex flex-col gap-4">
      <div v-if="status.loading || tasks.loading" class="text-base text-ink-gray-5">
        {{ __("Loading...") }}
      </div>
      <div
        v-else-if="status.data?.status !== 'Approved'"
        class="rounded-8 bg-surface-gray-2 p-5 text-base text-ink-gray-7"
      >
        <template v-if="status.data?.status === 'Rejected'">
          {{ __("Your request was not approved. Please contact your administrator.") }}
        </template>
        <template v-else>
          {{ __("Your account is waiting for admin approval. You will see your tasks here once it is approved.") }}
        </template>
      </div>
      <div
        v-else-if="!tasks.data?.length"
        class="rounded-8 bg-surface-gray-2 p-5 text-base text-ink-gray-7"
      >
        {{ __("You have no Project Budgeting tasks right now.") }}
      </div>
      <ul v-else class="flex flex-col divide-y divide-outline-gray-1 rounded-8 border border-outline-gray-2">
        <li
          v-for="task in tasks.data"
          :key="task.name"
          class="flex cursor-pointer items-center justify-between gap-4 px-4 py-3 hover:bg-surface-gray-1"
          @click="router.push({ name: 'MyTask', params: { taskId: task.name } })"
        >
          <div class="min-w-0">
            <div class="truncate text-base-medium text-ink-gray-9">{{ task.subject }}</div>
            <div class="truncate text-sm text-ink-gray-5">
              {{ [task.pbt_project_name, task.pbt_milestone_name].filter(Boolean).join(" / ") }}
            </div>
          </div>
          <div class="flex shrink-0 items-center gap-3 text-sm text-ink-gray-6">
            <span v-if="task.due_date">{{ __("Due") }} {{ task.due_date }}</span>
            <Badge :label="task.status" variant="subtle" />
          </div>
        </li>
      </ul>
    </div>
  </div>
</template>

<script setup lang="ts">
import { LayoutHeader } from "@/components";
import { __ } from "@/translation";
import { Badge, createResource, usePageMeta } from "frappe-ui";
import { useRouter } from "vue-router";

const router = useRouter();

// Read-only: the server returns only the caller's own tasks, and only once their access is approved.
const status = createResource({
  url: "helpdesk.api.employee_access.get_my_status",
  method: "GET",
  auto: true,
});
const tasks = createResource({
  url: "helpdesk.api.employee_access.get_my_tasks",
  method: "GET",
  auto: true,
});

usePageMeta(() => ({ title: __("My Tasks") }));
</script>
