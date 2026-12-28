<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type {
  ChatResponse,
  ReminderCreateRequest,
  ReminderDeliveryMode,
  ReminderResponse,
  ReminderUpdateRequest,
  RoleResponse,
} from '@/client'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Spinner } from '@/components/ui/spinner'
import { Textarea } from '@/components/ui/textarea'

const props = defineProps<{
  reminder: Partial<ReminderResponse> | null
  chats: ChatResponse[]
  roles: RoleResponse[]
  currentUserId: string
  timezone: string
  pending?: boolean
}>()

const emit = defineEmits<{
  create: [payload: ReminderCreateRequest]
  update: [id: number, payload: ReminderUpdateRequest]
  close: []
}>()

const RECURRENCE_PRESETS = [
  { id: 'none', label: 'Разовое', cron: '' },
  { id: 'daily_10', label: 'Каждый день в 10:00', cron: '0 10 * * *' },
  { id: 'weekdays_10', label: 'По будням в 10:00', cron: '0 10 * * 1-5' },
  { id: 'weekly_mon_10', label: 'Каждый понедельник в 10:00', cron: '0 10 * * 1' },
  { id: 'custom', label: 'Свой cron (5 полей)', cron: '' },
] as const

const chatId = ref('')
const text = ref('')
const remindAtLocal = ref('')
const deliveryMode = ref<ReminderDeliveryMode>('agent')
const recurrencePreset = ref<string>('none')
const recurrenceCron = ref('')
const recurrenceLabel = ref('')
const recurrenceEndLocal = ref('')
const mentionUsersRaw = ref('')
const selectedRoleIds = ref<string[]>([])

const initialRemindAtLocal = ref('')
const initialRecurrenceEndLocal = ref('')

const isEdit = computed(() => Boolean(props.reminder?.id))

/** Отформатировать UTC ISO в `YYYY-MM-DDTHH:mm` в часовом поясе бота `tz`. */
function isoToTzInput(iso: string | null | undefined, tz: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: tz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).formatToParts(d)
    const get = (type: string) => parts.find((p) => p.type === type)?.value ?? '00'
    return `${get('year')}-${get('month')}-${get('day')}T${get('hour')}:${get('minute')}`
  } catch {
    const pad = (n: number) => String(n).padStart(2, '0')
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
  }
}

/** Перевести локальный ввод `YYYY-MM-DDTHH:mm` в поясе `tz` в UTC ISO-строку. */
function tzInputToIso(value: string, tz: string): string | null {
  const m = value.trim().match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/)
  if (!m) return null
  const [, y, mo, da, h, mi] = m.map(Number) as [number, number, number, number, number, number]
  const targetUtcMs = Date.UTC(y, mo - 1, da, h, mi, 0, 0)
  // Двухшаговое уточнение смещения пояса (корректно и на границах перехода на летнее время).
  let guess = targetUtcMs
  for (let i = 0; i < 2; i++) {
    const rendered = isoToTzInput(new Date(guess).toISOString(), tz)
    const rm = rendered.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/)
    if (!rm) break
    const [, ry, rmo, rda, rh, rmi] = rm.map(Number) as [
      number,
      number,
      number,
      number,
      number,
      number,
    ]
    const renderedUtcMs = Date.UTC(ry, rmo - 1, rda, rh, rmi, 0, 0)
    guess += targetUtcMs - renderedUtcMs
  }
  return new Date(guess).toISOString()
}

function defaultTomorrow10(): string {
  const tomorrow = new Date(Date.now() + 24 * 60 * 60 * 1000)
  const datePart = isoToTzInput(tomorrow.toISOString(), props.timezone).slice(0, 10)
  return datePart ? `${datePart}T10:00` : ''
}

watch(
  () => props.reminder,
  (rem) => {
    if (!rem) return
    chatId.value = rem.chat_id ?? props.currentUserId
    text.value = rem.text ?? ''
    const nextRemindAt = rem.remind_at
      ? isoToTzInput(rem.remind_at, props.timezone)
      : defaultTomorrow10()
    remindAtLocal.value = nextRemindAt
    initialRemindAtLocal.value = nextRemindAt
    deliveryMode.value = rem.delivery_mode ?? 'agent'
    mentionUsersRaw.value = (rem.mention_user_ids ?? []).join(', ')
    selectedRoleIds.value = [...(rem.mention_role_ids ?? [])]
    const nextEndAt = isoToTzInput(rem.recurrence_end_at, props.timezone)
    recurrenceEndLocal.value = nextEndAt
    initialRecurrenceEndLocal.value = nextEndAt
    if (rem.recurrence_cron) {
      const matched = RECURRENCE_PRESETS.find((p) => p.cron === rem.recurrence_cron)
      recurrencePreset.value = matched ? matched.id : 'custom'
      recurrenceCron.value = rem.recurrence_cron
      recurrenceLabel.value = rem.recurrence_label ?? ''
    } else {
      recurrencePreset.value = 'none'
      recurrenceCron.value = ''
      recurrenceLabel.value = ''
    }
  },
  { immediate: true },
)

watch(recurrencePreset, (preset) => {
  const found = RECURRENCE_PRESETS.find((p) => p.id === preset)
  if (!found) return
  if (preset === 'none') {
    recurrenceCron.value = ''
    recurrenceLabel.value = ''
    recurrenceEndLocal.value = ''
  } else if (preset !== 'custom') {
    if (recurrenceCron.value === found.cron) return
    recurrenceCron.value = found.cron
    recurrenceLabel.value = found.label
  }
})

function toggleRole(roleId: string) {
  if (selectedRoleIds.value.includes(roleId)) {
    selectedRoleIds.value = selectedRoleIds.value.filter((id) => id !== roleId)
  } else if (selectedRoleIds.value.length < 3) {
    selectedRoleIds.value = [...selectedRoleIds.value, roleId]
  }
}

const canSubmit = computed(() => {
  if (props.pending) return false
  if (!isEdit.value && !chatId.value) return false
  if (recurrencePreset.value !== 'none' && !recurrenceCron.value.trim()) return false
  if (recurrencePreset.value === 'none' && !remindAtLocal.value) return false
  return true
})

function submit() {
  if (!canSubmit.value) return
  const mentionUserIds = mentionUsersRaw.value
    .split(/[,\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  const isRecurring = recurrencePreset.value !== 'none'
  const remindAtIso = remindAtLocal.value
    ? tzInputToIso(remindAtLocal.value, props.timezone)
    : null
  const endAtIso =
    isRecurring && recurrenceEndLocal.value
      ? tzInputToIso(recurrenceEndLocal.value, props.timezone)
      : null
  const cron = isRecurring ? recurrenceCron.value.trim() || null : null
  const label = isRecurring ? recurrenceLabel.value.trim() || null : null

  if (isEdit.value && props.reminder?.id) {
    const payload: ReminderUpdateRequest = {
      text: text.value.trim(),
      mention_user_ids: mentionUserIds,
      mention_role_ids: selectedRoleIds.value,
      recurrence_cron: cron,
      clear_recurrence: !isRecurring,
      recurrence_label: label,
      delivery_mode: deliveryMode.value,
    }
    if (remindAtLocal.value !== initialRemindAtLocal.value) {
      payload.remind_at = remindAtIso
    }
    if (!isRecurring) {
      payload.clear_recurrence_end_at = true
    } else if (recurrenceEndLocal.value !== initialRecurrenceEndLocal.value) {
      payload.recurrence_end_at = endAtIso
      payload.clear_recurrence_end_at = !endAtIso
    }
    emit('update', props.reminder.id, payload)
    return
  }

  emit('create', {
    chat_id: chatId.value,
    text: text.value.trim() || null,
    remind_at: remindAtIso,
    mention_user_ids: mentionUserIds,
    mention_role_ids: selectedRoleIds.value,
    recurrence_cron: cron,
    recurrence_label: label,
    recurrence_end_at: endAtIso,
    delivery_mode: deliveryMode.value,
  })
}
</script>

<template>
  <Dialog :open="reminder !== null" @update:open="emit('close')">
    <DialogContent class="max-h-[90vh] overflow-y-auto sm:max-w-lg">
      <DialogHeader>
        <DialogTitle>
          {{ isEdit ? `Изменить напоминание #${reminder?.id}` : 'Новое напоминание' }}
        </DialogTitle>
        <DialogDescription>
          Единый часовой пояс бота: <span class="font-medium">{{ timezone }}</span>
        </DialogDescription>
      </DialogHeader>

      <div class="space-y-4 py-2">
        <div v-if="!isEdit" class="space-y-1.5">
          <Label for="rem-chat">Чат</Label>
          <Select v-model="chatId">
            <SelectTrigger id="rem-chat">
              <SelectValue placeholder="Выберите чат" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem :value="currentUserId">Личные сообщения (мне)</SelectItem>
              <SelectItem v-for="chat in chats" :key="chat.id" :value="chat.id">
                {{ chat.title || chat.id }}
              </SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div class="space-y-1.5">
          <Label for="rem-text">О чём напомнить (опционально)</Label>
          <Textarea
            id="rem-text"
            v-model="text"
            rows="3"
            placeholder="Можно оставить пустым или описать суть, например: Проверить деплой"
          />
        </div>

        <div class="grid gap-4 sm:grid-cols-2">
          <div class="space-y-1.5">
            <Label for="rem-at">Время срабатывания</Label>
            <Input id="rem-at" v-model="remindAtLocal" type="datetime-local" />
          </div>

          <div class="space-y-1.5">
            <Label for="rem-mode">Режим доставки</Label>
            <Select v-model="deliveryMode">
              <SelectTrigger id="rem-mode">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="agent">ИИ-агент (с контекстом)</SelectItem>
                <SelectItem value="direct">Прямой шаблон</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>

        <div class="space-y-2 rounded-md border p-3">
          <div class="space-y-1.5">
            <Label for="rem-rec">Повторение</Label>
            <Select v-model="recurrencePreset">
              <SelectTrigger id="rem-rec">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem v-for="p in RECURRENCE_PRESETS" :key="p.id" :value="p.id">
                  {{ p.label }}
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          <template v-if="recurrencePreset !== 'none'">
            <div class="grid gap-3 pt-1 sm:grid-cols-2">
              <div class="space-y-1">
                <Label for="rem-cron" class="text-xs">Cron (5 полей, {{ timezone }})</Label>
                <Input
                  id="rem-cron"
                  v-model="recurrenceCron"
                  class="font-mono text-xs"
                  placeholder="0 10 * * 1-5"
                />
              </div>
              <div class="space-y-1">
                <Label for="rem-rec-label" class="text-xs">Подпись расписания</Label>
                <Input
                  id="rem-rec-label"
                  v-model="recurrenceLabel"
                  class="text-xs"
                  placeholder="По будням в 10:00"
                />
              </div>
            </div>
            <div class="space-y-1">
              <Label for="rem-end" class="text-xs">Завершить повторы (опционально)</Label>
              <Input id="rem-end" v-model="recurrenceEndLocal" type="datetime-local" />
            </div>
          </template>
        </div>

        <div class="space-y-1.5">
          <Label for="rem-users">Упомянуть пользователей (user_id через запятую)</Label>
          <Input
            id="rem-users"
            v-model="mentionUsersRaw"
            placeholder="По умолчанию — автор напоминания"
          />
        </div>

        <div v-if="roles.length > 0" class="space-y-1.5">
          <Label>Упомянуть роли (до 3, раскрываются при доставке)</Label>
          <div class="flex flex-wrap gap-1.5">
            <Button
              v-for="role in roles"
              :key="role.id"
              type="button"
              size="sm"
              :variant="selectedRoleIds.includes(role.id) ? 'default' : 'outline'"
              class="h-7 px-2.5 text-xs"
              @click="toggleRole(role.id)"
            >
              #{{ role.name }}
            </Button>
          </div>
        </div>
      </div>

      <DialogFooter>
        <Button variant="outline" :disabled="pending" @click="emit('close')">Отмена</Button>
        <Button :disabled="!canSubmit" @click="submit">
          <Spinner v-if="pending" class="mr-2 size-4" />
          {{ isEdit ? 'Сохранить' : 'Создать' }}
        </Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
