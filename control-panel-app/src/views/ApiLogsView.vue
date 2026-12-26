<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { Check, Copy, RefreshCw, Terminal, Trash2, X } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type { ApiLogResponse } from '@/client'
import {
  deleteApiLogsApiApiLogsDeleteMutation,
  listApiLogPathsApiApiLogsPathsGetOptions,
  listApiLogPathsApiApiLogsPathsGetQueryKey,
  listApiLogsApiApiLogsGetOptions,
  listApiLogsApiApiLogsGetQueryKey,
} from '@/client/@tanstack/vue-query.gen'
import PageHeader from '@/components/layout/PageHeader.vue'
import DataToolbar from '@/components/data/DataToolbar.vue'
import DataTableShell from '@/components/data/DataTableShell.vue'
import TablePagination from '@/components/data/TablePagination.vue'
import CopyableId from '@/components/data/CopyableId.vue'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useListQuery } from '@/composables/useListQuery'
import { formatDateTime, formatRelative } from '@/lib/format'

const ALL = 'all'

const queryClient = useQueryClient()
const { page, pageSize, searchInput, search } = useListQuery({ size: 25 })

const selectedPath = ref<string>(ALL)
const selectedMethod = ref<string>(ALL)
const selectedStatus = ref<string>(ALL)
const selected = ref<ApiLogResponse | null>(null)
const clearDialogOpen = ref(false)
const copiedBlock = ref<'request' | 'response' | null>(null)

const { data: paths } = useQuery(listApiLogPathsApiApiLogsPathsGetOptions())

const filters = computed(() => ({
  path: selectedPath.value === ALL ? undefined : selectedPath.value,
  method: selectedMethod.value === ALL ? undefined : selectedMethod.value,
  ok: selectedStatus.value === ALL ? undefined : selectedStatus.value === 'ok',
  search_query: search.value || undefined,
}))

watch(filters, () => {
  page.value = 1
})

const { data, isPending, isFetching, isError, refetch } = useQuery(
  computed(() =>
    listApiLogsApiApiLogsGetOptions({
      query: { page: page.value, size: pageSize.value, ...filters.value },
    }),
  ),
)

const clearMutation = useMutation({
  ...deleteApiLogsApiApiLogsDeleteMutation(),
  onSuccess: (res) => {
    toast.success(`Журнал очищен (удалено записей: ${res.deleted})`)
    selected.value = null
    clearDialogOpen.value = false
    page.value = 1
    queryClient.invalidateQueries({ queryKey: listApiLogsApiApiLogsGetQueryKey() })
    queryClient.invalidateQueries({ queryKey: listApiLogPathsApiApiLogsPathsGetQueryKey() })
  },
  onError: () => {
    toast.error('Не удалось очистить журнал')
  },
})

const chips = computed(() => {
  const items: { key: string; label: string; clear: () => void }[] = []
  if (selectedPath.value !== ALL)
    items.push({
      key: 'path',
      label: `Метод: ${selectedPath.value}`,
      clear: () => (selectedPath.value = ALL),
    })
  if (selectedMethod.value !== ALL)
    items.push({
      key: 'method',
      label: `HTTP: ${selectedMethod.value}`,
      clear: () => (selectedMethod.value = ALL),
    })
  if (selectedStatus.value !== ALL)
    items.push({
      key: 'status',
      label: selectedStatus.value === 'ok' ? 'Статус: успешно' : 'Статус: ошибки',
      clear: () => (selectedStatus.value = ALL),
    })
  return items
})

function clearAllFilters() {
  selectedPath.value = ALL
  selectedMethod.value = ALL
  selectedStatus.value = ALL
  searchInput.value = ''
}

function prettyJson(value: unknown): string {
  return JSON.stringify(value, null, 2)
}

function entryPreview(entry: ApiLogResponse): string {
  if (entry.error) return entry.error
  if (entry.path === '/events/get' && entry.response_body) {
    const events = entry.response_body.events
    if (Array.isArray(events)) {
      const types = events
        .map((e) => (typeof e === 'object' && e !== null && 'type' in e ? String(e.type) : '?'))
        .join(', ')
      return `Событий: ${events.length}${types ? ` (${types})` : ''}`
    }
  }
  if (entry.request_params) {
    const chatId = entry.request_params.chatId ?? entry.request_params.threadId
    const text = entry.request_params.text
    if (chatId && text) return `${chatId} — ${String(text).slice(0, 60)}`
    if (chatId) return String(chatId)
  }
  return ''
}

async function copyJson(kind: 'request' | 'response', content: string) {
  try {
    await navigator.clipboard.writeText(content)
    copiedBlock.value = kind
    setTimeout(() => {
      if (copiedBlock.value === kind) copiedBlock.value = null
    }, 1500)
  } catch {
    toast.error('Не удалось скопировать')
  }
}
</script>

<template>
  <div>
    <PageHeader>
      <template #actions>
        <Button variant="outline" size="sm" :disabled="isFetching" @click="refetch()">
          <RefreshCw class="size-4" :class="{ 'animate-spin': isFetching }" />
          Обновить
        </Button>
        <Button
          variant="outline"
          size="sm"
          class="text-destructive hover:text-destructive"
          :disabled="clearMutation.isPending.value"
          @click="clearDialogOpen = true"
        >
          <Trash2 class="size-4" />
          Очистить
        </Button>
      </template>
    </PageHeader>

    <DataToolbar v-model:search="searchInput" placeholder="Поиск по пути, параметрам, ответу">
      <template #filters>
        <Select v-model="selectedPath">
          <SelectTrigger size="sm" class="w-56">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem :value="ALL">Любой метод API</SelectItem>
            <SelectItem v-for="path in paths ?? []" :key="path" :value="path">
              {{ path }}
            </SelectItem>
          </SelectContent>
        </Select>

        <Select v-model="selectedStatus">
          <SelectTrigger size="sm" class="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem :value="ALL">Любой статус</SelectItem>
            <SelectItem value="ok">Успешные</SelectItem>
            <SelectItem value="error">Ошибки</SelectItem>
          </SelectContent>
        </Select>

        <Select v-model="selectedMethod">
          <SelectTrigger size="sm" class="w-32">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem :value="ALL">Любой HTTP</SelectItem>
            <SelectItem value="GET">GET</SelectItem>
            <SelectItem value="POST">POST</SelectItem>
          </SelectContent>
        </Select>
      </template>
    </DataToolbar>

    <div v-if="chips.length" class="mb-4 flex flex-wrap items-center gap-2">
      <Badge
        v-for="chip in chips"
        :key="chip.key"
        variant="secondary"
        class="cursor-pointer gap-1 pr-1"
        @click="chip.clear()"
      >
        {{ chip.label }}
        <X class="size-3" />
      </Badge>
      <Button variant="ghost" size="sm" class="h-6 text-muted-foreground" @click="clearAllFilters">
        Сбросить всё
      </Button>
    </div>

    <DataTableShell
      :loading="isPending"
      :error="isError ? true : undefined"
      :empty="!data?.items.length"
      :columns="5"
      :rows="8"
      :empty-icon="Terminal"
      :empty-title="chips.length || search ? 'Под фильтры ничего не подошло' : 'Записей пока нет'"
      :empty-description="
        chips.length || search
          ? 'Сбросьте часть фильтров или измените запрос.'
          : 'Здесь появятся все запросы и сырые ответы VK Teams Bot API (пустые /events/get пропускаются).'
      "
      @retry="refetch()"
    >
      <template #header>
        <TableHeader>
          <TableRow>
            <TableHead class="w-36">Когда</TableHead>
            <TableHead class="w-64">Запрос</TableHead>
            <TableHead class="w-32">Статус</TableHead>
            <TableHead class="w-24 text-right">Время</TableHead>
            <TableHead>Детали</TableHead>
          </TableRow>
        </TableHeader>
      </template>

      <template #body>
        <TableBody>
          <TableRow
            v-for="entry in data?.items ?? []"
            :key="entry.id"
            tabindex="0"
            class="cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            @click="selected = entry"
            @keydown.enter="selected = entry"
            @keydown.space.prevent="selected = entry"
          >
            <TableCell class="whitespace-nowrap text-muted-foreground">
              <Tooltip :delay-duration="400">
                <TooltipTrigger as="span">{{ formatRelative(entry.ts) }}</TooltipTrigger>
                <TooltipContent>{{ formatDateTime(entry.ts) }}</TooltipContent>
              </Tooltip>
            </TableCell>
            <TableCell>
              <div class="flex items-center gap-2">
                <Badge variant="outline" class="font-mono text-[11px]">{{ entry.method }}</Badge>
                <span class="truncate font-mono text-xs">{{ entry.path }}</span>
              </div>
            </TableCell>
            <TableCell>
              <Badge :variant="entry.ok ? 'secondary' : 'destructive'">
                {{ entry.ok ? 'OK' : 'Ошибка' }}
                <span v-if="entry.status_code" class="ml-1 opacity-75">
                  {{ entry.status_code }}
                </span>
              </Badge>
            </TableCell>
            <TableCell class="text-right font-mono text-xs text-muted-foreground">
              {{ entry.duration_ms }} мс
            </TableCell>
            <TableCell class="max-w-md truncate text-xs">
              <span :class="entry.error ? 'text-destructive' : 'text-muted-foreground'">
                {{ entryPreview(entry) }}
              </span>
            </TableCell>
          </TableRow>
        </TableBody>
      </template>
    </DataTableShell>

    <TablePagination
      v-if="data"
      :page="page"
      :size="pageSize"
      :total="data.total"
      :pages="data.pages"
      items-label="запросов"
      @update:page="page = $event"
    />

    <Sheet :open="selected !== null" @update:open="selected = null">
      <SheetContent class="w-full gap-0 sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle class="flex items-center gap-2 font-mono text-base">
            <Badge variant="outline">{{ selected?.method }}</Badge>
            <span>{{ selected?.path }}</span>
          </SheetTitle>
          <SheetDescription>
            {{ selected ? formatDateTime(selected.ts) : '' }}
          </SheetDescription>
        </SheetHeader>
        <div v-if="selected" class="space-y-4 overflow-y-auto px-4 pb-6 text-sm">
          <dl class="divide-y">
            <div class="flex justify-between gap-4 py-2">
              <dt class="text-muted-foreground">Статус</dt>
              <dd>
                <Badge :variant="selected.ok ? 'secondary' : 'destructive'">
                  {{ selected.ok ? 'OK' : 'Ошибка' }}
                  <span v-if="selected.status_code" class="ml-1 opacity-75">
                    HTTP {{ selected.status_code }}
                  </span>
                </Badge>
              </dd>
            </div>
            <div class="flex justify-between gap-4 py-2">
              <dt class="text-muted-foreground">Длительность</dt>
              <dd class="font-mono text-xs">{{ selected.duration_ms }} мс</dd>
            </div>
            <div v-if="selected.error" class="flex justify-between gap-4 py-2">
              <dt class="text-muted-foreground">Ошибка</dt>
              <dd class="text-right font-mono text-xs text-destructive">{{ selected.error }}</dd>
            </div>
            <div v-if="selected.trace_id" class="flex justify-between gap-4 py-2">
              <dt class="text-muted-foreground">Трассировка</dt>
              <dd>
                <CopyableId :value="selected.trace_id" :max="28" />
              </dd>
            </div>
          </dl>

          <div v-if="selected.request_params">
            <div class="mb-1.5 flex items-center justify-between">
              <span class="text-xs font-medium text-muted-foreground">Параметры запроса</span>
              <Button
                variant="ghost"
                size="sm"
                class="h-6 px-2 text-xs"
                @click="copyJson('request', prettyJson(selected.request_params))"
              >
                <Check v-if="copiedBlock === 'request'" class="size-3.5" />
                <Copy v-else class="size-3.5" />
                {{ copiedBlock === 'request' ? 'Скопировано' : 'Копировать' }}
              </Button>
            </div>
            <pre
              class="max-h-72 overflow-auto rounded-md border bg-muted/50 p-3 font-mono text-xs leading-relaxed"
              >{{ prettyJson(selected.request_params) }}</pre
            >
          </div>

          <div v-if="selected.response_body || selected.response_text">
            <div class="mb-1.5 flex items-center justify-between">
              <span class="text-xs font-medium text-muted-foreground">Сырой ответ API</span>
              <Button
                variant="ghost"
                size="sm"
                class="h-6 px-2 text-xs"
                @click="
                  copyJson(
                    'response',
                    selected.response_body
                      ? prettyJson(selected.response_body)
                      : (selected.response_text ?? ''),
                  )
                "
              >
                <Check v-if="copiedBlock === 'response'" class="size-3.5" />
                <Copy v-else class="size-3.5" />
                {{ copiedBlock === 'response' ? 'Скопировано' : 'Копировать' }}
              </Button>
            </div>
            <pre
              class="max-h-[32rem] overflow-auto rounded-md border bg-muted/50 p-3 font-mono text-xs leading-relaxed"
              >{{
                selected.response_body ? prettyJson(selected.response_body) : selected.response_text
              }}</pre
            >
          </div>
        </div>
      </SheetContent>
    </Sheet>

    <AlertDialog v-model:open="clearDialogOpen">
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Очистить журнал API?</AlertDialogTitle>
          <AlertDialogDescription>
            Будут удалены все сохранённые запросы и ответы VK Teams API. Новые записи продолжат
            поступать автоматически.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Отмена</AlertDialogCancel>
          <AlertDialogAction
            class="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            :disabled="clearMutation.isPending.value"
            @click="clearMutation.mutate({})"
          >
            Очистить
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </div>
</template>
