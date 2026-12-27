<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { toast } from 'vue-sonner'
import type { AiToolResponse } from '@/client'
import {
  listToolsEndpointApiAiToolsGetOptions,
  listToolsEndpointApiAiToolsGetQueryKey,
  updateToolEndpointApiAiToolsToolNamePutMutation,
} from '@/client/@tanstack/vue-query.gen'
import PageSection from '@/components/layout/PageSection.vue'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'

const queryClient = useQueryClient()

const { data: tools, isPending } = useQuery(listToolsEndpointApiAiToolsGetOptions())

const toggleMutation = useMutation({
  ...updateToolEndpointApiAiToolsToolNamePutMutation(),
  onSuccess: (updated) => {
    queryClient.setQueryData<AiToolResponse[]>(listToolsEndpointApiAiToolsGetQueryKey(), (prev) =>
      prev ? prev.map((item) => (item.name === updated.name ? updated : item)) : prev,
    )
    toast.success(`Инструмент ${updated.name} ${updated.enabled ? 'включён' : 'выключен'}`)
  },
  onError: () => toast.error('Не удалось обновить инструмент'),
})

function toggleTool(toolName: string, enabled: boolean) {
  toggleMutation.mutate({ path: { tool_name: toolName }, body: { enabled } })
}
</script>

<template>
  <Skeleton v-if="isPending" class="h-64 w-full" />

  <PageSection
    v-else-if="tools"
    title="Инструменты агента"
    description="По одному переключателю на каждый инструмент: отключённые не попадают в контекст модели и не тратят токены"
  >
    <div class="divide-y rounded-lg border">
      <div
        v-for="tool in tools"
        :key="tool.name"
        class="flex items-center justify-between gap-4 px-4 py-3"
      >
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-sm font-medium">{{ tool.title }}</span>
            <code class="rounded bg-muted px-1.5 py-0.5 font-mono text-xs text-muted-foreground">
              {{ tool.name }}
            </code>
            <Badge v-if="tool.admin_only" variant="outline">Только админ</Badge>
            <Badge v-if="tool.mutates" variant="secondary">Изменяет данные</Badge>
          </div>
          <p v-if="tool.description" class="mt-0.5 text-sm text-muted-foreground">
            {{ tool.description }}
          </p>
        </div>

        <Switch
          :model-value="tool.enabled"
          :disabled="toggleMutation.isPending.value"
          @update:model-value="toggleTool(tool.name, Boolean($event))"
        />
      </div>
    </div>
  </PageSection>
</template>
