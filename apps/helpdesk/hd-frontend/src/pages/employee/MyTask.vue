<template>
  <div class="p-5 pb-10 px-10 w-full overflow-scroll relative">
    <LayoutHeader>
      <template #left-header>
        <div class="flex items-center gap-2 text-lg-medium text-ink-gray-9">
          <Button variant="ghost" :label="__('My Tasks')" @click="router.push({ name: 'MyTasks' })" />
          <span class="text-ink-gray-4">/</span>
          <span class="truncate">{{ task.data?.subject || taskId }}</span>
        </div>
      </template>
    </LayoutHeader>
    <div class="max-w-4xl 2xl:max-w-5xl pt-4 sm:px-5 w-full flex flex-col gap-5">
      <div v-if="task.loading" class="text-base text-ink-gray-5">{{ __("Loading...") }}</div>
      <div v-else-if="task.error" class="rounded-8 bg-surface-gray-2 p-5 text-base text-ink-gray-7">
        {{ __("This task was not found.") }}
      </div>
      <template v-else-if="task.data">
        <div class="flex items-center gap-3">
          <h1 class="text-xl-semibold text-ink-gray-9">{{ task.data.subject }}</h1>
          <Badge :label="task.data.status" variant="subtle" />
        </div>
        <p class="text-sm text-ink-gray-5">
          {{ __("From Project Budgeting. Read-only: changes are made in Project Budgeting.") }}
        </p>
        <dl class="grid grid-cols-1 gap-x-6 gap-y-3 rounded-8 border border-outline-gray-2 p-4 text-base sm:grid-cols-2">
          <template v-for="row in details" :key="row.label">
            <div>
              <dt class="text-sm text-ink-gray-5">{{ row.label }}</dt>
              <dd class="text-ink-gray-9">{{ row.value ?? "-" }}</dd>
            </div>
          </template>
        </dl>
        <div v-if="task.data.description" class="flex flex-col gap-2">
          <div class="text-sm text-ink-gray-5">{{ __("Description") }}</div>
          <!-- sanitised on the server (helpdesk.api.employee_access.get_my_task) -->
          <div class="prose prose-sm max-w-none text-ink-gray-8" v-html="task.data.description" />
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { LayoutHeader } from "@/components";
import { __ } from "@/translation";
import { Badge, Button, createResource, usePageMeta } from "frappe-ui";
import { computed } from "vue";
import { useRouter } from "vue-router";

const props = defineProps<{ taskId: string }>();
const router = useRouter();

const task = createResource({
  url: "helpdesk.api.employee_access.get_my_task",
  method: "GET",
  params: { name: props.taskId },
  auto: true,
});

const details = computed(() => {
  const t = task.data || {};
  return [
    { label: __("Project"), value: t.pbt_project_name },
    { label: __("Milestone"), value: t.pbt_milestone_name },
    { label: __("Start date"), value: t.start_date },
    { label: __("Due date"), value: t.due_date },
    { label: __("Allocated hours"), value: t.pbt_allocated_hours },
    { label: __("Consumed hours"), value: t.pbt_consumed_hours },
    { label: __("Priority"), value: t.priority },
  ];
});

usePageMeta(() => ({ title: task.data?.subject || __("Task") }));
</script>
