<template>
  <SettingsLayoutBase
    :description="__('Customers are managed in NXERP. Helpdesk reads them and asks NXERP to change them.')"
  >
    <template #title>
      <h1 class="text-md-semibold text-ink-gray-8">{{ __("NXERP customers") }}</h1>
    </template>
    <template #content>
      <div
        v-if="status.loading && !status.data"
        class="flex items-center justify-center absolute inset-x-0 top-5.5 bottom-0"
      >
        <LoadingIndicator class="w-4" />
      </div>
      <!-- Since Phase 8D this is the only mode: customers come from NXERP through the Read API and changes go through its command API -->
      <div v-else class="flex flex-col gap-3">
        <span class="text-base-medium text-ink-gray-8">
          {{ __("Customers are managed in NXERP") }}
        </span>
        <span class="text-p-sm text-ink-gray-6">
          {{
            __(
              "Helpdesk reads customer details from NXERP and asks NXERP to change them. It does not create, rename or delete customers."
            )
          }}
        </span>
        <div class="flex flex-col gap-1 text-p-sm text-ink-gray-7">
          <span>
            {{ __("Reading customer details") }}:
            {{ status.data?.read_configured ? __("configured") : __("not configured") }}
          </span>
          <span>
            {{ __("Changing customer details") }}:
            {{ status.data?.commands_configured ? __("configured") : __("not configured") }}
          </span>
        </div>
      </div>
    </template>
  </SettingsLayoutBase>
</template>

<script setup lang="ts">
import SettingsLayoutBase from "@/components/layouts/SettingsLayoutBase.vue";
import { __ } from "@/translation";
import { LoadingIndicator, createResource } from "frappe-ui";

const status = createResource({
  url: "helpdesk.integrations.shared.api.get_status",
  auto: true,
});
</script>
