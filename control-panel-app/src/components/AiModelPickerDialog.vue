<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { Check, RefreshCw, Search, X } from 'lucide-vue-next'
import type { AiModelOption } from '@/client'
import { listModelsEndpointApiAiModelsGetOptions } from '@/client/@tanstack/vue-query.gen'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'

const props = defineProps<{
  open: boolean
  title: string
  description?: string
  modelValue: string
  allowEmpty?: boolean
  emptyLabel?: string
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  select: [modelId: string]
}>()

const search = ref('')
const refreshCounter = ref(0)

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) search.value = ''
  },
)

const { data, isPending, isFetching } = useQuery(
  computed(() => ({
    ...listModelsEndpointApiAiModelsGetOptions({
      query: { refresh: refreshCounter.value > 0 },
    }),
    enabled: props.open,
    staleTime: 60_000,
  })),
)

const filtered = computed<AiModelOption[]>(() => {
  const items = data.value?.items ?? []
  const q = search.value.trim().toLowerCase()
  if (!q) return items.slice(0, 150)
  const tokens = q.split(/\s+/).filter(Boolean)
  return items
    .filter((item) => {
      const hay = `${item.id} ${item.name}`.toLowerCase()
      return tokens.every((t) => hay.includes(t))
    })
    .slice(0, 150)
})

const totalMatched = computed(() => {
  const items = data.value?.items ?? []
  const q = search.value.trim().toLowerCase()
  if (!q) return items.length
  const tokens = q.split(/\s+/).filter(Boolean)
  return items.filter((item) => {
    const hay = `${item.id} ${item.name}`.toLowerCase()
    return tokens.every((t) => hay.includes(t))
  }).length
})

const exactMatch = computed(() => {
  const q = search.value.trim()
  if (!q) return true
  return (data.value?.items ?? []).some((item) => item.id.toLowerCase() === q.toLowerCase())
})

function formatContext(len: number | null): string | null {
  if (!len) return null
  if (len >= 1_000_000) return `${(len / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
  if (len >= 1_000) return `${Math.round(len / 1_000)}K`
  return String(len)
}

function formatPrice(prompt: number | null, completion: number | null): string | null {
  if (prompt === null && completion === null) return null
  if (prompt === 0 && (completion === 0 || completion === null)) return 'Бесплатно'
  const fmt = (v: number | null) =>
    v === null ? '—' : `$${v < 0.01 ? v.toFixed(4) : v.toFixed(2)}`
  return `${fmt(prompt)} / ${fmt(completion)} за 1M`
}

function choose(id: string) {
  emit('select', id)
  emit('update:open', false)
}
</script>

<template>
  <Dialog :open="open" @update:open="emit('update:open', $event)">
    <DialogContent class="flex max-h-[85vh] flex-col gap-4 sm:max-w-2xl">
      <DialogHeader>
        <DialogTitle>{{ title }}</DialogTitle>
        <DialogDescription v-if="description">{{ description }}</DialogDescription>
      </DialogHeader>

      <div class="flex items-center gap-2">
        <div class="relative flex-1">
          <Search
            class="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <Input
            v-model="search"
            placeholder="Поиск по названию или id (например claude, gemini flash, gpt-4.1)…"
            class="pl-9 font-mono text-sm"
            autofocus
          />
        </div>
        <Button
          variant="outline"
          size="icon"
          title="Обновить список моделей со шлюза"
          :disabled="isFetching"
          @click="refreshCounter++"
        >
          <RefreshCw class="size-4" :class="isFetching ? 'animate-spin' : ''" />
        </Button>
      </div>

      <div
        v-if="data?.error"
        class="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive"
      >
        Не удалось загрузить список моделей со шлюза: {{ data.error }}. Вы всё равно можете ввести
        идентификатор модели в поле поиска выше и выбрать его вручную.
      </div>

      <div class="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>
          <template v-if="isPending">Загружаю список моделей…</template>
          <template v-else>
            Найдено: {{ totalMatched }}
            <template v-if="totalMatched > filtered.length">
              (показаны первые {{ filtered.length }})
            </template>
          </template>
        </span>
        <Button
          v-if="allowEmpty && modelValue"
          variant="ghost"
          size="sm"
          class="h-7 px-2 text-xs"
          @click="choose('')"
        >
          <X class="size-3.5" />
          {{ emptyLabel || 'Сбросить (по умолчанию)' }}
        </Button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto rounded-lg border">
        <div v-if="isPending" class="space-y-2 p-3">
          <Skeleton v-for="i in 6" :key="i" class="h-12 w-full" />
        </div>

        <div v-else class="divide-y">
          <button
            v-if="search.trim() && !exactMatch"
            type="button"
            class="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left text-sm transition-colors hover:bg-muted/60"
            @click="choose(search.trim())"
          >
            <div class="min-w-0">
              <div class="font-medium">Использовать введённый ID</div>
              <div class="truncate font-mono text-xs text-muted-foreground">
                {{ search.trim() }}
              </div>
            </div>
            <Badge variant="outline">Вручную</Badge>
          </button>

          <button
            v-for="item in filtered"
            :key="item.id"
            type="button"
            class="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-muted/60"
            :class="item.id === modelValue ? 'bg-muted/40' : ''"
            @click="choose(item.id)"
          >
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2">
                <span class="truncate text-sm font-medium">{{ item.name }}</span>
                <Check v-if="item.id === modelValue" class="size-4 shrink-0 text-primary" />
              </div>
              <div class="truncate font-mono text-xs text-muted-foreground">{{ item.id }}</div>
            </div>
            <div class="flex shrink-0 flex-col items-end gap-1">
              <Badge
                v-if="formatContext(item.context_length)"
                variant="secondary"
                class="text-[11px]"
              >
                {{ formatContext(item.context_length) }} ctx
              </Badge>
              <span
                v-if="formatPrice(item.prompt_price_per_m, item.completion_price_per_m)"
                class="text-[11px] text-muted-foreground tabular-nums"
              >
                {{ formatPrice(item.prompt_price_per_m, item.completion_price_per_m) }}
              </span>
            </div>
          </button>

          <div
            v-if="!filtered.length && !search.trim()"
            class="p-6 text-center text-sm text-muted-foreground"
          >
            Список моделей пуст
          </div>
        </div>
      </div>
    </DialogContent>
  </Dialog>
</template>
