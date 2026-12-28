<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { CheckCircle2, ChevronsUpDown, PlugZap, XCircle } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type { AgentSettingsResponse, TestAiConnectionResponse } from '@/client'
import {
  getSettingsEndpointApiAiSettingsGetOptions,
  getSettingsEndpointApiAiSettingsGetQueryKey,
  getStatusApiAiStatusGetQueryKey,
  testConnectionEndpointApiAiSettingsTestPostMutation,
  updateSettingsEndpointApiAiSettingsPutMutation,
} from '@/client/@tanstack/vue-query.gen'
import PageSection from '@/components/layout/PageSection.vue'
import FieldRow from '@/components/layout/FieldRow.vue'
import StickySaveBar from '@/components/layout/StickySaveBar.vue'
import AiModelPickerDialog from '@/components/AiModelPickerDialog.vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'

type BoolField =
  | 'enabled'
  | 'reply_on_mention'
  | 'reply_on_reply'
  | 'reply_in_private'
  | 'memory_enabled'
  | 'global_memory_auto_update'

const queryClient = useQueryClient()

const { data: settings, isPending } = useQuery(getSettingsEndpointApiAiSettingsGetOptions())

const form = reactive({
  enabled: false,
  base_url: '',
  api_key: '',
  http_proxy: '',
  model: '',
  triage_model: '',
  memory_model: '',
  custom_system_prompt: '',
  proactive_instructions: '',
  max_output_tokens: 0,
  temperature: '',
  max_steps: 8,
  timeout_seconds: 120,
  max_concurrent: 3,
  reply_on_mention: true,
  reply_on_reply: true,
  reply_in_private: false,
  context_messages: 20,
  context_chars: 8000,
  thread_context_messages: 80,
  thread_context_chars: 16000,
  proactive_debounce_seconds: 15,
  proactive_cooldown_seconds: 180,
  proactive_confidence_threshold: 0.75,
  memory_enabled: true,
  global_memory_auto_update: true,
  memory_update_interval: 5,
  memory_max_chars: 2500,
  retention_days: 30,
})

const initialized = ref(false)
const testResult = ref<TestAiConnectionResponse | null>(null)

type ModelField = 'model' | 'triage_model' | 'memory_model'
const pickerField = ref<ModelField | null>(null)

const pickerMeta = computed(() => {
  if (pickerField.value === 'triage_model') {
    return {
      title: 'Выбор модели проактивного триажа',
      description:
        'Рекомендуется быстрая и дешёвая модель (например Gemini Flash или GPT-4.1-mini)',
      allowEmpty: true,
      emptyLabel: 'Использовать основную модель',
    }
  }
  if (pickerField.value === 'memory_model') {
    return {
      title: 'Выбор модели обновления памяти',
      description: 'Используется фоново каждые N сообщений для сжатия памяти чата',
      allowEmpty: true,
      emptyLabel: 'Использовать модель триажа',
    }
  }
  return {
    title: 'Выбор основной модели',
    description: 'Используется для ответов агента и работы с инструментами',
    allowEmpty: false,
    emptyLabel: '',
  }
})

function onPickModel(modelId: string) {
  if (!pickerField.value) return
  form[pickerField.value] = modelId
}

function syncFromServer(val: AgentSettingsResponse) {
  form.enabled = val.enabled
  form.base_url = val.base_url
  form.api_key = ''
  form.http_proxy = val.http_proxy
  form.model = val.model
  form.triage_model = val.triage_model
  form.memory_model = val.memory_model
  form.custom_system_prompt = val.custom_system_prompt
  form.proactive_instructions = val.proactive_instructions
  form.max_output_tokens = val.max_output_tokens
  form.temperature = val.temperature !== null ? String(val.temperature) : ''
  form.max_steps = val.max_steps
  form.timeout_seconds = val.timeout_seconds
  form.max_concurrent = val.max_concurrent
  form.reply_on_mention = val.reply_on_mention
  form.reply_on_reply = val.reply_on_reply
  form.reply_in_private = val.reply_in_private
  form.context_messages = val.context_messages
  form.context_chars = val.context_chars
  form.thread_context_messages = val.thread_context_messages
  form.thread_context_chars = val.thread_context_chars
  form.proactive_debounce_seconds = val.proactive_debounce_seconds
  form.proactive_cooldown_seconds = val.proactive_cooldown_seconds
  form.proactive_confidence_threshold = val.proactive_confidence_threshold
  form.memory_enabled = val.memory_enabled
  form.global_memory_auto_update = val.global_memory_auto_update
  form.memory_update_interval = val.memory_update_interval
  form.memory_max_chars = val.memory_max_chars
  form.retention_days = val.retention_days
}

watch(
  settings,
  (val) => {
    if (!val || initialized.value) return
    syncFromServer(val)
    initialized.value = true
  },
  { immediate: true },
)

function parsedTemperature(): number | null {
  const raw = String(form.temperature).trim()
  if (!raw) return null
  const num = Number(raw)
  return Number.isNaN(num) ? null : num
}

const dirty = computed(() => {
  const s = settings.value
  if (!s) return false
  return (
    form.api_key.trim().length > 0 ||
    form.base_url.trim() !== s.base_url ||
    form.http_proxy.trim() !== s.http_proxy ||
    form.model.trim() !== s.model ||
    form.triage_model.trim() !== s.triage_model ||
    form.memory_model.trim() !== s.memory_model ||
    form.custom_system_prompt.trim() !== s.custom_system_prompt ||
    form.proactive_instructions.trim() !== s.proactive_instructions ||
    Number(form.max_output_tokens) !== s.max_output_tokens ||
    parsedTemperature() !== s.temperature ||
    Number(form.max_steps) !== s.max_steps ||
    Number(form.timeout_seconds) !== s.timeout_seconds ||
    Number(form.max_concurrent) !== s.max_concurrent ||
    Number(form.context_messages) !== s.context_messages ||
    Number(form.context_chars) !== s.context_chars ||
    Number(form.thread_context_messages) !== s.thread_context_messages ||
    Number(form.thread_context_chars) !== s.thread_context_chars ||
    Number(form.proactive_debounce_seconds) !== s.proactive_debounce_seconds ||
    Number(form.proactive_cooldown_seconds) !== s.proactive_cooldown_seconds ||
    Number(form.proactive_confidence_threshold) !== s.proactive_confidence_threshold ||
    Number(form.memory_update_interval) !== s.memory_update_interval ||
    Number(form.memory_max_chars) !== s.memory_max_chars ||
    Number(form.retention_days) !== s.retention_days
  )
})

const saveMutation = useMutation({
  ...updateSettingsEndpointApiAiSettingsPutMutation(),
  onSuccess: (data) => {
    queryClient.setQueryData(getSettingsEndpointApiAiSettingsGetQueryKey(), data)
    queryClient.invalidateQueries({ queryKey: getStatusApiAiStatusGetQueryKey() })
    syncFromServer(data)
    toast.success('Настройки ИИ-агента сохранены')
  },
  onError: () => {
    toast.error('Не удалось сохранить настройки')
  },
})

const toggleMutation = useMutation({
  ...updateSettingsEndpointApiAiSettingsPutMutation(),
  onSuccess: (data, variables) => {
    queryClient.setQueryData(getSettingsEndpointApiAiSettingsGetQueryKey(), data)
    queryClient.invalidateQueries({ queryKey: getStatusApiAiStatusGetQueryKey() })
    // Обновляем только переключённый флаг, не трогая остальные черновики формы.
    const body = variables.body
    if (body.enabled !== undefined && body.enabled !== null) form.enabled = data.enabled
    if (body.reply_on_mention !== undefined && body.reply_on_mention !== null)
      form.reply_on_mention = data.reply_on_mention
    if (body.reply_on_reply !== undefined && body.reply_on_reply !== null)
      form.reply_on_reply = data.reply_on_reply
    if (body.reply_in_private !== undefined && body.reply_in_private !== null)
      form.reply_in_private = data.reply_in_private
    if (body.memory_enabled !== undefined && body.memory_enabled !== null)
      form.memory_enabled = data.memory_enabled
    if (body.global_memory_auto_update !== undefined && body.global_memory_auto_update !== null)
      form.global_memory_auto_update = data.global_memory_auto_update
    toast.success('Настройка сохранена')
  },
  onError: (_err, variables) => {
    const s = settings.value
    const body = variables.body
    if (s) {
      if (body.enabled !== undefined) form.enabled = s.enabled
      if (body.reply_on_mention !== undefined) form.reply_on_mention = s.reply_on_mention
      if (body.reply_on_reply !== undefined) form.reply_on_reply = s.reply_on_reply
      if (body.reply_in_private !== undefined) form.reply_in_private = s.reply_in_private
      if (body.memory_enabled !== undefined) form.memory_enabled = s.memory_enabled
      if (body.global_memory_auto_update !== undefined)
        form.global_memory_auto_update = s.global_memory_auto_update
    }
    toast.error('Не удалось сохранить настройку')
  },
})

const testMutation = useMutation({
  ...testConnectionEndpointApiAiSettingsTestPostMutation(),
  onSuccess: (data) => {
    testResult.value = data
    if (data.ok) {
      toast.success(`Подключение работает (${data.latency_ms} мс)`)
    } else {
      toast.error(data.error || 'Не удалось подключиться к модели')
    }
  },
  onError: () => toast.error('Ошибка проверки подключения'),
})

function toggleSwitch(field: BoolField, value: boolean) {
  form[field] = value
  toggleMutation.mutate({ body: { [field]: value } })
}

function testConnection() {
  testResult.value = null
  testMutation.mutate({
    body: {
      base_url: form.base_url.trim() || undefined,
      api_key: form.api_key.trim() || undefined,
      http_proxy: form.http_proxy.trim(),
      model: form.model.trim() || undefined,
    },
  })
}

function save() {
  const newKey = form.api_key.trim()
  saveMutation.mutate({
    body: {
      enabled: form.enabled,
      base_url: form.base_url.trim(),
      api_key: newKey.length > 0 ? newKey : undefined,
      http_proxy: form.http_proxy.trim(),
      model: form.model.trim(),
      triage_model: form.triage_model.trim(),
      memory_model: form.memory_model.trim(),
      custom_system_prompt: form.custom_system_prompt.trim(),
      proactive_instructions: form.proactive_instructions.trim(),
      max_output_tokens: Number(form.max_output_tokens),
      temperature: parsedTemperature(),
      max_steps: Number(form.max_steps),
      timeout_seconds: Number(form.timeout_seconds),
      max_concurrent: Number(form.max_concurrent),
      reply_on_mention: form.reply_on_mention,
      reply_on_reply: form.reply_on_reply,
      reply_in_private: form.reply_in_private,
      context_messages: Number(form.context_messages),
      context_chars: Number(form.context_chars),
      thread_context_messages: Number(form.thread_context_messages),
      thread_context_chars: Number(form.thread_context_chars),
      proactive_debounce_seconds: Number(form.proactive_debounce_seconds),
      proactive_cooldown_seconds: Number(form.proactive_cooldown_seconds),
      proactive_confidence_threshold: Number(form.proactive_confidence_threshold),
      memory_enabled: form.memory_enabled,
      global_memory_auto_update: form.global_memory_auto_update,
      memory_update_interval: Number(form.memory_update_interval),
      memory_max_chars: Number(form.memory_max_chars),
      retention_days: Number(form.retention_days),
    },
  })
}

function reset() {
  if (settings.value) syncFromServer(settings.value)
}
</script>

<template>
  <div v-if="isPending" class="space-y-4">
    <Skeleton class="h-32 w-full" />
    <Skeleton class="h-32 w-full" />
  </div>

  <div v-else class="space-y-8">
    <PageSection
      title="Подключение и модели"
      description="Изменения применяются сразу, перезапуск бота не требуется"
    >
      <template #actions>
        <Button
          variant="outline"
          size="sm"
          :disabled="testMutation.isPending.value"
          @click="testConnection"
        >
          <PlugZap class="size-4" />
          {{ testMutation.isPending.value ? 'Проверяю…' : 'Проверить подключение' }}
        </Button>
      </template>

      <div
        v-if="testResult"
        class="mb-4 flex items-start gap-2.5 rounded-lg border px-4 py-3 text-sm"
        :class="
          testResult.ok
            ? 'border-emerald-500/40 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300'
            : 'border-destructive/40 bg-destructive/5 text-destructive'
        "
      >
        <CheckCircle2 v-if="testResult.ok" class="mt-0.5 size-4 shrink-0" />
        <XCircle v-else class="mt-0.5 size-4 shrink-0" />
        <div class="min-w-0">
          <div class="font-medium">
            {{
              testResult.ok
                ? `Модель ${testResult.model} ответила за ${testResult.latency_ms} мс`
                : `Ошибка подключения к ${testResult.model}`
            }}
          </div>
          <div v-if="testResult.reply" class="mt-0.5 text-xs opacity-80">
            Ответ: {{ testResult.reply }}
          </div>
          <div v-if="testResult.error" class="mt-0.5 font-mono text-xs break-all">
            {{ testResult.error }}
          </div>
        </div>
      </div>

      <div class="divide-y rounded-lg border px-4">
        <FieldRow label="Агент включён" description="Общий выключатель ИИ-агента во всех чатах">
          <Switch
            :model-value="form.enabled"
            :disabled="saveMutation.isPending.value"
            @update:model-value="toggleSwitch('enabled', Boolean($event))"
          />
        </FieldRow>

        <FieldRow
          label="URL шлюза (Base URL)"
          description="OpenAI-совместимый API (например OpenRouter)"
        >
          <Input v-model="form.base_url" class="max-w-md font-mono text-sm" />
        </FieldRow>

        <FieldRow
          label="API-ключ"
          :description="
            settings?.api_key_set
              ? 'Ключ задан. Оставьте пустым, чтобы не менять'
              : 'Ключ не задан — агент не сможет обращаться к модели'
          "
        >
          <Input
            v-model="form.api_key"
            type="password"
            autocomplete="new-password"
            :placeholder="settings?.api_key_set ? '•••••••• (задан)' : 'sk-...'"
            class="max-w-md font-mono text-sm"
          />
        </FieldRow>

        <FieldRow
          label="HTTP-прокси"
          description="Прокси для запросов к провайдеру (http:// или https://; пусто = напрямую)"
        >
          <Input
            v-model="form.http_proxy"
            placeholder="http://user:pass@proxy.example.com:8080"
            class="max-w-md font-mono text-sm"
          />
        </FieldRow>

        <FieldRow
          label="Основная модель"
          description="Используется для ответов и работы с инструментами"
        >
          <Button
            type="button"
            variant="outline"
            class="w-full max-w-md justify-between gap-2 font-mono text-sm font-normal"
            @click="pickerField = 'model'"
          >
            <span class="truncate">{{ form.model || 'Выбрать модель…' }}</span>
            <ChevronsUpDown class="size-4 shrink-0 opacity-50" />
          </Button>
        </FieldRow>

        <FieldRow
          label="Модель проактивного триажа"
          description="Дешёвая модель для оценки сообщений (пусто = основная)"
        >
          <Button
            type="button"
            variant="outline"
            class="w-full max-w-md justify-between gap-2 font-mono text-sm font-normal"
            @click="pickerField = 'triage_model'"
          >
            <span class="truncate" :class="!form.triage_model ? 'text-muted-foreground' : ''">
              {{ form.triage_model || 'По умолчанию (основная модель)' }}
            </span>
            <ChevronsUpDown class="size-4 shrink-0 opacity-50" />
          </Button>
        </FieldRow>

        <FieldRow
          label="Модель обновления памяти"
          description="Отдельная модель для сжатия памяти чатов (пусто = модель триажа)"
        >
          <Button
            type="button"
            variant="outline"
            class="w-full max-w-md justify-between gap-2 font-mono text-sm font-normal"
            @click="pickerField = 'memory_model'"
          >
            <span class="truncate" :class="!form.memory_model ? 'text-muted-foreground' : ''">
              {{ form.memory_model || 'По умолчанию (модель триажа)' }}
            </span>
            <ChevronsUpDown class="size-4 shrink-0 opacity-50" />
          </Button>
        </FieldRow>
      </div>
    </PageSection>

    <PageSection
      title="Инструкции и параметры генерации"
      description="Характер агента, правила проактивности, температура и длина ответа"
    >
      <div class="divide-y rounded-lg border px-4">
        <FieldRow
          label="Дополнительная системная инструкция"
          description="Добавляется к базовому системному промпту: стиль общения, терминология, ограничения"
          stacked
        >
          <Textarea
            v-model="form.custom_system_prompt"
            rows="4"
            placeholder="Например: Общайся на «ты», отвечай максимально лаконично..."
            class="font-mono text-sm"
          />
        </FieldRow>

        <FieldRow
          label="Правила проактивности"
          description="Уточнения для триажа: в каких темах помогать, а в какие не вмешиваться"
          stacked
        >
          <Textarea
            v-model="form.proactive_instructions"
            rows="3"
            placeholder="Например: Подсказывай по релизам и ролям, но не влезай в обсуждения дизайна..."
            class="font-mono text-sm"
          />
        </FieldRow>

        <FieldRow
          label="Макс. токенов в ответе"
          description="Ограничивает длину одного сообщения агента (0 = по умолчанию модели)"
        >
          <Input
            v-model.number="form.max_output_tokens"
            type="number"
            min="0"
            max="32000"
            step="100"
            class="w-32"
          />
        </FieldRow>

        <FieldRow
          label="Температура (0–2)"
          description="Ниже — строже и точнее, выше — свободнее (пусто = по умолчанию модели)"
        >
          <Input
            v-model="form.temperature"
            type="number"
            min="0"
            max="2"
            step="0.1"
            placeholder="авто"
            class="w-32"
          />
        </FieldRow>
      </div>
    </PageSection>

    <PageSection
      title="Способы обращения"
      description="На какие сообщения агент реагирует напрямую"
    >
      <div class="divide-y rounded-lg border px-4">
        <FieldRow
          label="Упоминания @бот"
          description="Отвечать при упоминании бота в групповом чате"
        >
          <Switch
            :model-value="form.reply_on_mention"
            :disabled="saveMutation.isPending.value"
            @update:model-value="toggleSwitch('reply_on_mention', Boolean($event))"
          />
        </FieldRow>

        <FieldRow label="Ответ на сообщение бота" description="Отвечать при реплае на реплику бота">
          <Switch
            :model-value="form.reply_on_reply"
            :disabled="saveMutation.isPending.value"
            @update:model-value="toggleSwitch('reply_on_reply', Boolean($event))"
          />
        </FieldRow>

        <FieldRow
          label="Все сообщения в личке"
          description="Отвечать на любые реплики в личном чате"
        >
          <Switch
            :model-value="form.reply_in_private"
            :disabled="saveMutation.isPending.value"
            @update:model-value="toggleSwitch('reply_in_private', Boolean($event))"
          />
        </FieldRow>
      </div>
    </PageSection>

    <PageSection
      title="Проактивный режим и память"
      description="Тонкая настройка частоты проверок и обновления досье чатов"
    >
      <div class="divide-y rounded-lg border px-4">
        <FieldRow
          label="Автообновление памяти чатов"
          description="Фоновое накопление динамической памяти из переписки"
        >
          <Switch
            :model-value="form.memory_enabled"
            :disabled="saveMutation.isPending.value"
            @update:model-value="toggleSwitch('memory_enabled', Boolean($event))"
          />
        </FieldRow>

        <FieldRow
          label="Автопополнение глобальной памяти"
          description="Разрешить боту добавлять общие неконфиденциальные факты в глобальную память"
        >
          <Switch
            :model-value="form.global_memory_auto_update"
            :disabled="saveMutation.isPending.value"
            @update:model-value="toggleSwitch('global_memory_auto_update', Boolean($event))"
          />
        </FieldRow>

        <FieldRow
          label="Дебаунс проактивности (сек)"
          description="Пауза тишины для склейки серии сообщений в одну проверку"
        >
          <Input
            v-model.number="form.proactive_debounce_seconds"
            type="number"
            min="0"
            max="300"
            step="1"
            class="w-32"
          />
        </FieldRow>

        <FieldRow
          label="Cooldown после ответа (сек)"
          description="Пауза, пока бот не вмешивается сам повторно в том же чате"
        >
          <Input
            v-model.number="form.proactive_cooldown_seconds"
            type="number"
            min="0"
            max="3600"
            step="10"
            class="w-32"
          />
        </FieldRow>

        <FieldRow
          label="Порог уверенности (0–1)"
          description="Минимальная уверенность триажа для самостоятельного ответа"
        >
          <Input
            v-model.number="form.proactive_confidence_threshold"
            type="number"
            min="0"
            max="1"
            step="0.05"
            class="w-32"
          />
        </FieldRow>

        <FieldRow
          label="Интервал обновления памяти"
          description="Обновлять память чата каждые N новых сообщений"
        >
          <Input
            v-model.number="form.memory_update_interval"
            type="number"
            min="1"
            max="100"
            class="w-32"
          />
        </FieldRow>

        <FieldRow
          label="Лимит памяти (символов)"
          description="Максимальный размер одного досье (глобального или чата)"
        >
          <Input
            v-model.number="form.memory_max_chars"
            type="number"
            min="200"
            max="20000"
            step="100"
            class="w-32"
          />
        </FieldRow>
      </div>
    </PageSection>

    <PageSection title="Контекст, лимиты и хранение">
      <div class="divide-y rounded-lg border px-4">
        <FieldRow
          label="Сообщений чата в контексте"
          description="Сколько последних реплик чата передавать"
        >
          <Input
            v-model.number="form.context_messages"
            type="number"
            min="0"
            max="200"
            class="w-32"
          />
        </FieldRow>

        <FieldRow label="Макс. символов контекста чата">
          <Input
            v-model.number="form.context_chars"
            type="number"
            min="0"
            max="100000"
            step="500"
            class="w-32"
          />
        </FieldRow>

        <FieldRow
          label="Сообщений обсуждения в контексте"
          description="Потолок чтения треда целиком"
        >
          <Input
            v-model.number="form.thread_context_messages"
            type="number"
            min="1"
            max="300"
            class="w-32"
          />
        </FieldRow>

        <FieldRow label="Макс. символов контекста обсуждения">
          <Input
            v-model.number="form.thread_context_chars"
            type="number"
            min="500"
            max="100000"
            step="1000"
            class="w-32"
          />
        </FieldRow>

        <FieldRow
          label="Макс. шагов инструментов"
          description="Потолок вызовов инструментов за одну сессию"
        >
          <Input v-model.number="form.max_steps" type="number" min="1" max="50" class="w-32" />
        </FieldRow>

        <FieldRow label="Таймаут сессии (сек)">
          <Input
            v-model.number="form.timeout_seconds"
            type="number"
            min="5"
            max="600"
            class="w-32"
          />
        </FieldRow>

        <FieldRow label="Одновременных сессий">
          <Input v-model.number="form.max_concurrent" type="number" min="1" max="20" class="w-32" />
        </FieldRow>

        <FieldRow label="Хранить диалоги (дней)" description="0 — не удалять автоматически">
          <Input
            v-model.number="form.retention_days"
            type="number"
            min="0"
            max="365"
            class="w-32"
          />
        </FieldRow>
      </div>
    </PageSection>

    <div class="flex justify-end">
      <Button :disabled="saveMutation.isPending.value" @click="save">
        {{ saveMutation.isPending.value ? 'Сохраняю…' : 'Сохранить настройки' }}
      </Button>
    </div>

    <StickySaveBar
      :dirty="dirty"
      :pending="saveMutation.isPending.value"
      @save="save"
      @reset="reset"
    />

    <AiModelPickerDialog
      :open="pickerField !== null"
      :title="pickerMeta.title"
      :description="pickerMeta.description"
      :model-value="pickerField ? form[pickerField] : ''"
      :allow-empty="pickerMeta.allowEmpty"
      :empty-label="pickerMeta.emptyLabel"
      @update:open="pickerField = $event ? pickerField : null"
      @select="onPickModel"
    />
  </div>
</template>
