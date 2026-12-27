<script setup lang="ts">
import { computed, ref } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  Bell,
  Bot,
  Eye,
  Pause,
  Pencil,
  Play,
  Plus,
  Repeat,
  RotateCcw,
  Send,
  Trash2,
  XCircle,
} from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type {
  ReminderCreateRequest,
  ReminderResponse,
  ReminderStatus,
  ReminderUpdateRequest,
} from '@/client'
import {
  cancelReminderApiRemindersReminderIdCancelPostMutation,
  createReminderApiRemindersPostMutation,
  deleteReminderApiRemindersReminderIdDeleteMutation,
  listChatsApiChatsGetOptions,
  listRemindersApiRemindersGetOptions,
  listRemindersApiRemindersGetQueryKey,
  listRolesApiRolesGetOptions,
  pauseReminderApiRemindersReminderIdPausePostMutation,
  resumeReminderApiRemindersReminderIdResumePostMutation,
  retryReminderApiRemindersReminderIdRetryPostMutation,
  updateReminderApiRemindersReminderIdPatchMutation,
} from '@/client/@tanstack/vue-query.gen'
import { useAuthStore } from '@/stores/auth'
import PageHeader from '@/components/layout/PageHeader.vue'
import DataTableShell from '@/components/data/DataTableShell.vue'
import DataToolbar from '@/components/data/DataToolbar.vue'
import RowActions from '@/components/data/RowActions.vue'
import StatTile from '@/components/data/StatTile.vue'
import TablePagination from '@/components/data/TablePagination.vue'
import UserAvatar from '@/components/data/UserAvatar.vue'
import ReminderFormDialog from '@/components/ReminderFormDialog.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { DropdownMenuItem, DropdownMenuSeparator } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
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
import { useConfirm } from '@/composables/useConfirm'
import { formatDateTime, formatRelative } from '@/lib/format'

const auth = useAuthStore()
const queryClient = useQueryClient()

const PAGE_SIZE = 25
const page = ref(1)
const search = ref('')
const statusFilter = ref<ReminderStatus | 'all'>('all')

const editing = ref<Partial<ReminderResponse> | null>(null)
const selected = ref<ReminderResponse | null>(null)
const { target: toDelete, open: deleteOpen, ask: askDelete } = useConfirm<ReminderResponse>()

const queryParams = computed(() => ({
  query: {
    status: statusFilter.value === 'all' ? undefined : statusFilter.value,
    search: search.value.trim() || undefined,
    skip: (page.value - 1) * PAGE_SIZE,
    limit: PAGE_SIZE,
  },
}))

const { data, isPending, isError, refetch } = useQuery(
  computed(() => listRemindersApiRemindersGetOptions(queryParams.value)),
)
const { data: chatsData } = useQuery(
  listChatsApiChatsGetOptions({ query: { page: 1, size: 200 } }),
)
const { data: rolesData } = useQuery(listRolesApiRolesGetOptions())

const items = computed(() => data.value?.items ?? [])
const total = computed(() => data.value?.total ?? 0)
const counts = computed(
  () =>
    data.value?.counts ?? {
      pending: 0,
      processing: 0,
      paused: 0,
      sent: 0,
      failed: 0,
      cancelled: 0,
      total: 0,
    },
)
const timezone = computed(() => data.value?.timezone ?? 'Europe/Moscow')
const chats = computed(() => chatsData.value?.items ?? [])
const roles = computed(() => rolesData.value?.items ?? [])

const STATUS_META: Record<
  ReminderStatus,
  { label: string; variant: 'default' | 'secondary' | 'destructive' | 'outline' }
> = {
  pending: { label: 'Ожидает', variant: 'default' },
  processing: { label: 'Отправляется', variant: 'secondary' },
  paused: { label: 'На паузе', variant: 'outline' },
  sent: { label: 'Отправлено', variant: 'secondary' },
  failed: { label: 'Ошибка', variant: 'destructive' },
  cancelled: { label: 'Отменено', variant: 'outline' },
}

const STATUS_TABS: { id: ReminderStatus | 'all'; label: string }[] = [
  { id: 'all', label: 'Все' },
  { id: 'pending', label: 'Ожидают' },
  { id: 'paused', label: 'На паузе' },
  { id: 'sent', label: 'Отправленные' },
  { id: 'failed', label: 'Ошибки' },
  { id: 'cancelled', label: 'Отменённые' },
]

function setStatus(next: ReminderStatus | 'all') {
  statusFilter.value = next
  page.value = 1
}

function invalidate() {
  queryClient.invalidateQueries({ queryKey: listRemindersApiRemindersGetQueryKey() })
}

const createMutation = useMutation({
  ...createReminderApiRemindersPostMutation(),
  onSuccess: () => {
    invalidate()
    editing.value = null
    toast.success('Напоминание создано')
  },
  onError: () => toast.error('Не удалось создать напоминание'),
})

const updateMutation = useMutation({
  ...updateReminderApiRemindersReminderIdPatchMutation(),
  onSuccess: () => {
    invalidate()
    editing.value = null
    toast.success('Напоминание обновлено')
  },
  onError: () => toast.error('Не удалось обновить напоминание'),
})

const cancelMutation = useMutation({
  ...cancelReminderApiRemindersReminderIdCancelPostMutation(),
  onSuccess: () => {
    invalidate()
    toast.success('Напоминание отменено')
  },
  onError: () => toast.error('Не удалось отменить напоминание'),
})

const pauseMutation = useMutation({
  ...pauseReminderApiRemindersReminderIdPausePostMutation(),
  onSuccess: () => {
    invalidate()
    toast.success('Напоминание поставлено на паузу')
  },
  onError: () => toast.error('Не удалось поставить на паузу'),
})

const resumeMutation = useMutation({
  ...resumeReminderApiRemindersReminderIdResumePostMutation(),
  onSuccess: () => {
    invalidate()
    toast.success('Напоминание возобновлено')
  },
  onError: () => toast.error('Не удалось возобновить напоминание'),
})

const retryMutation = useMutation({
  ...retryReminderApiRemindersReminderIdRetryPostMutation(),
  onSuccess: () => {
    invalidate()
    toast.success('Напоминание поставлено на повторную отправку')
  },
  onError: () => toast.error('Не удалось повторить отправку'),
})

const deleteMutation = useMutation({
  ...deleteReminderApiRemindersReminderIdDeleteMutation(),
  onSuccess: () => {
    invalidate()
    if (selected.value?.id === toDelete.value?.id) selected.value = null
    toast.success('Напоминание удалено')
  },
  onError: () => toast.error('Не удалось удалить напоминание'),
})

function handleCreate(payload: ReminderCreateRequest) {
  createMutation.mutate({ body: payload })
}

function handleUpdate(id: number, payload: ReminderUpdateRequest) {
  updateMutation.mutate({ path: { reminder_id: id }, body: payload })
}
</script>

<template>
  <div class="space-y-6">
    <PageHeader>
      <template #actions>
        <Badge variant="outline" class="hidden sm:inline-flex">TZ: {{ timezone }}</Badge>
        <Button size="sm" @click="editing = {}">
          <Plus class="mr-1.5 size-4" />
          Создать
        </Button>
      </template>
    </PageHeader>

    <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <StatTile label="Ожидают" :value="counts.pending" />
      <StatTile label="На паузе" :value="counts.paused" />
      <StatTile label="Отправлено" :value="counts.sent" />
      <StatTile label="С ошибкой" :value="counts.failed" />
    </div>

    <DataToolbar>
      <div class="flex flex-wrap items-center gap-1.5">
        <Button
          v-for="tab in STATUS_TABS"
          :key="tab.id"
          size="sm"
          :variant="statusFilter === tab.id ? 'default' : 'outline'"
          class="h-8 text-xs"
          @click="setStatus(tab.id)"
        >
          {{ tab.label }}
        </Button>
      </div>
      <Input
        v-model="search"
        placeholder="Поиск по тексту..."
        class="h-8 w-full sm:w-64"
        @update:model-value="page = 1"
      />
    </DataToolbar>

    <DataTableShell
      :loading="isPending"
      :error="isError"
      :empty="items.length === 0"
      :columns="7"
      empty-title="Напоминаний пока нет"
      empty-description="Попросите бота в чате «@бот напомни завтра в 17:00 ...» или создайте вручную."
      :empty-icon="Bell"
      @retry="refetch"
    >
      <TableHeader>
        <TableRow>
          <TableHead class="w-44">Когда</TableHead>
          <TableHead>Чат</TableHead>
          <TableHead>Кому</TableHead>
          <TableHead>Текст</TableHead>
          <TableHead class="w-24">Режим</TableHead>
          <TableHead class="w-28">Статус</TableHead>
          <TableHead class="w-12" />
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow
          v-for="item in items"
          :key="item.id"
          class="cursor-pointer"
          @click="selected = item"
        >
          <TableCell class="whitespace-nowrap">
            <div class="text-sm font-medium">{{ formatDateTime(item.remind_at) }}</div>
            <div class="flex items-center gap-1.5 text-xs text-muted-foreground">
              <span>{{ formatRelative(item.remind_at) }}</span>
              <Badge v-if="item.recurrence_cron" variant="outline" class="h-4 px-1 text-[10px]">
                <Repeat class="mr-0.5 size-2.5" />
                {{ item.recurrence_label || item.recurrence_cron }}
              </Badge>
            </div>
          </TableCell>

          <TableCell class="max-w-44 truncate text-sm">
            {{ item.chat_title }}
          </TableCell>

          <TableCell>
            <div class="flex flex-wrap items-center gap-1">
              <div
                v-for="user in item.mentions.slice(0, 3)"
                :key="user.id"
                class="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-xs"
              >
                <UserAvatar :name="user.display_name" :photo-url="user.photo_url" size="xs" />
                <span class="max-w-24 truncate">{{ user.display_name }}</span>
              </div>
              <span v-if="item.mentions.length > 3" class="text-xs text-muted-foreground">
                +{{ item.mentions.length - 3 }}
              </span>
              <Badge
                v-for="role in item.mention_roles"
                :key="role.id"
                variant="secondary"
                class="text-xs"
              >
                #{{ role.name }}
              </Badge>
            </div>
          </TableCell>

          <TableCell class="max-w-xs">
            <p v-if="item.text" class="line-clamp-2 text-sm">{{ item.text }}</p>
            <p v-else class="line-clamp-2 text-sm italic text-muted-foreground">Без текста</p>
            <p v-if="item.error" class="mt-0.5 truncate text-xs text-destructive">
              {{ item.error }}
            </p>
          </TableCell>

          <TableCell>
            <Badge variant="outline" class="gap-1 text-xs">
              <Bot v-if="item.delivery_mode === 'agent'" class="size-3" />
              <Send v-else class="size-3" />
              {{ item.delivery_mode === 'agent' ? 'ИИ' : 'Прямой' }}
            </Badge>
          </TableCell>

          <TableCell>
            <Badge :variant="STATUS_META[item.status].variant">
              {{ STATUS_META[item.status].label }}
            </Badge>
          </TableCell>

          <TableCell @click.stop>
            <RowActions>
              <DropdownMenuItem @click="selected = item">
                <Eye class="mr-2 size-4" />
                Подробнее
              </DropdownMenuItem>
              <template v-if="item.can_manage">
                <DropdownMenuItem
                  v-if="item.status === 'pending' || item.status === 'paused'"
                  @click="editing = item"
                >
                  <Pencil class="mr-2 size-4" />
                  Изменить
                </DropdownMenuItem>
                <DropdownMenuItem
                  v-if="item.status === 'pending'"
                  @click="pauseMutation.mutate({ path: { reminder_id: item.id } })"
                >
                  <Pause class="mr-2 size-4" />
                  На паузу
                </DropdownMenuItem>
                <DropdownMenuItem
                  v-if="item.status === 'paused'"
                  @click="resumeMutation.mutate({ path: { reminder_id: item.id } })"
                >
                  <Play class="mr-2 size-4" />
                  Возобновить
                </DropdownMenuItem>
                <DropdownMenuItem
                  v-if="item.status === 'failed'"
                  @click="retryMutation.mutate({ path: { reminder_id: item.id } })"
                >
                  <RotateCcw class="mr-2 size-4" />
                  Повторить
                </DropdownMenuItem>
                <DropdownMenuItem
                  v-if="item.status !== 'sent' && item.status !== 'cancelled'"
                  @click="cancelMutation.mutate({ path: { reminder_id: item.id } })"
                >
                  <XCircle class="mr-2 size-4" />
                  Отменить
                </DropdownMenuItem>
              </template>
              <template v-if="auth.isAdmin">
                <DropdownMenuSeparator />
                <DropdownMenuItem class="text-destructive" @click="askDelete(item)">
                  <Trash2 class="mr-2 size-4" />
                  Удалить
                </DropdownMenuItem>
              </template>
            </RowActions>
          </TableCell>
        </TableRow>
      </TableBody>
    </DataTableShell>

    <TablePagination
      v-if="total > PAGE_SIZE"
      :page="page"
      :size="PAGE_SIZE"
      :total="total"
      :pages="Math.max(1, Math.ceil(total / PAGE_SIZE))"
      items-label="напоминаний"
      @update:page="page = $event"
    />

    <ReminderFormDialog
      :reminder="editing"
      :chats="chats"
      :roles="roles"
      :current-user-id="auth.user?.id ?? ''"
      :timezone="timezone"
      :pending="createMutation.isPending.value || updateMutation.isPending.value"
      @create="handleCreate"
      @update="handleUpdate"
      @close="editing = null"
    />

    <Sheet :open="selected !== null" @update:open="selected = null">
      <SheetContent v-if="selected" class="w-full overflow-y-auto sm:max-w-md">
        <SheetHeader>
          <SheetTitle class="flex items-center gap-2">
            Напоминание #{{ selected.id }}
            <Badge :variant="STATUS_META[selected.status].variant">
              {{ STATUS_META[selected.status].label }}
            </Badge>
          </SheetTitle>
          <SheetDescription>
            {{ selected.chat_title }} · создал {{ selected.creator.display_name }}
          </SheetDescription>
        </SheetHeader>

        <div class="mt-6 space-y-4 text-sm">
          <div>
            <div class="text-xs font-medium text-muted-foreground">Суть</div>
            <p v-if="selected.text" class="mt-1 whitespace-pre-wrap rounded-md bg-muted/50 p-3">
              {{ selected.text }}
            </p>
            <p
              v-else
              class="mt-1 rounded-md bg-muted/50 p-3 text-xs italic text-muted-foreground"
            >
              Без текста
            </p>
          </div>

          <div v-if="selected.context_summary">
            <div class="text-xs font-medium text-muted-foreground">Контекст при создании</div>
            <p class="mt-1 whitespace-pre-wrap rounded-md border p-3 text-xs">
              {{ selected.context_summary }}
            </p>
          </div>

          <div class="grid grid-cols-2 gap-3 text-xs">
            <div>
              <div class="text-muted-foreground">Срабатывание</div>
              <div class="mt-0.5 font-medium">{{ formatDateTime(selected.remind_at) }}</div>
            </div>
            <div>
              <div class="text-muted-foreground">Режим</div>
              <div class="mt-0.5 font-medium">
                {{ selected.delivery_mode === 'agent' ? 'ИИ-агент' : 'Прямой шаблон' }}
              </div>
            </div>
            <div v-if="selected.recurrence_cron">
              <div class="text-muted-foreground">Повторение</div>
              <div class="mt-0.5 font-mono">
                {{ selected.recurrence_cron }}
                <span v-if="selected.recurrence_label" class="font-sans text-muted-foreground">
                  ({{ selected.recurrence_label }})
                </span>
              </div>
            </div>
            <div v-if="selected.run_count > 0">
              <div class="text-muted-foreground">Срабатываний</div>
              <div class="mt-0.5 font-medium">{{ selected.run_count }}</div>
            </div>
          </div>

          <div v-if="selected.last_sent_text">
            <div class="text-xs font-medium text-muted-foreground">
              Последнее отправленное сообщение ({{ formatDateTime(selected.last_sent_at) }})
            </div>
            <p class="mt-1 whitespace-pre-wrap rounded-md border bg-muted/30 p-3 text-xs">
              {{ selected.last_sent_text }}
            </p>
          </div>

          <div v-if="selected.error">
            <div class="text-xs font-medium text-destructive">Ошибка / примечание</div>
            <p class="mt-1 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-xs">
              {{ selected.error }}
            </p>
          </div>
        </div>
      </SheetContent>
    </Sheet>

    <AlertDialog :open="deleteOpen" @update:open="deleteOpen = $event">
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Удалить напоминание #{{ toDelete?.id }}?</AlertDialogTitle>
          <AlertDialogDescription>
            Запись будет удалена из базы без возможности восстановления.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Отмена</AlertDialogCancel>
          <AlertDialogAction
            @click="toDelete && deleteMutation.mutate({ path: { reminder_id: toDelete.id } })"
          >
            Удалить
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </div>
</template>
