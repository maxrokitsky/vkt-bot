<script setup lang="ts">
import { ref, watch } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { Brain, Trash2 } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type { ProactiveChatResponse } from '@/client'
import {
  deleteChatMemoryApiAiMemoriesChatsChatIdDeleteMutation,
  listMemoriesApiAiMemoriesGetOptions,
  listMemoriesApiAiMemoriesGetQueryKey,
  listProactiveChatsApiAiProactiveGetOptions,
  listProactiveChatsApiAiProactiveGetQueryKey,
  updateChatMemoryApiAiMemoriesChatsChatIdPutMutation,
  updateGlobalMemoryApiAiMemoriesGlobalPutMutation,
  updateProactiveChatApiAiProactiveChatsChatIdPutMutation,
} from '@/client/@tanstack/vue-query.gen'
import PageSection from '@/components/layout/PageSection.vue'
import CopyableId from '@/components/data/CopyableId.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { chatTypeLabel } from '@/lib/chats'
import { formatRelative } from '@/lib/format'

const queryClient = useQueryClient()

const { data: memories, isPending: memoriesPending } = useQuery(
  listMemoriesApiAiMemoriesGetOptions(),
)
const { data: chats, isPending: chatsPending } = useQuery(
  listProactiveChatsApiAiProactiveGetOptions(),
)

const globalDraft = ref('')
const globalInitialized = ref(false)
watch(
  () => memories.value?.global_memory.content,
  (val) => {
    if (val === undefined || globalInitialized.value) return
    globalDraft.value = val
    globalInitialized.value = true
  },
  { immediate: true },
)

const editingChat = ref<ProactiveChatResponse | null>(null)
const chatStaticDraft = ref('')
const chatMemoryDraft = ref('')
const initialStatic = ref('')
const initialMemory = ref('')

function openChatMemory(chat: ProactiveChatResponse) {
  editingChat.value = chat
  chatStaticDraft.value = chat.static_context
  chatMemoryDraft.value = chat.memory_content
  initialStatic.value = chat.static_context
  initialMemory.value = chat.memory_content
}

function invalidateAll() {
  queryClient.invalidateQueries({ queryKey: listMemoriesApiAiMemoriesGetQueryKey() })
  queryClient.invalidateQueries({ queryKey: listProactiveChatsApiAiProactiveGetQueryKey() })
}

const saveGlobalMutation = useMutation({
  ...updateGlobalMemoryApiAiMemoriesGlobalPutMutation(),
  onSuccess: () => {
    invalidateAll()
    toast.success('Глобальная память сохранена')
  },
  onError: () => toast.error('Не удалось сохранить глобальную память'),
})

const toggleProactiveMutation = useMutation({
  ...updateProactiveChatApiAiProactiveChatsChatIdPutMutation(),
  onSuccess: () => {
    invalidateAll()
    toast.success('Настройка чата обновлена')
  },
  onError: () => toast.error('Не удалось обновить настройку чата'),
})

const saveChatMemoryMutation = useMutation({
  ...updateChatMemoryApiAiMemoriesChatsChatIdPutMutation(),
  onSuccess: (_data, variables) => {
    invalidateAll()
    if (editingChat.value?.chat_id === variables.path.chat_id) {
      editingChat.value = null
    }
    toast.success('Память чата сохранена')
  },
  onError: () => toast.error('Не удалось сохранить память чата'),
})

const clearChatMemoryMutation = useMutation({
  ...deleteChatMemoryApiAiMemoriesChatsChatIdDeleteMutation(),
  onSuccess: (_data, variables) => {
    invalidateAll()
    if (editingChat.value?.chat_id === variables.path.chat_id) {
      chatMemoryDraft.value = ''
      initialMemory.value = ''
    }
    toast.success('Динамическая память чата очищена')
  },
  onError: () => toast.error('Не удалось очистить память чата'),
})

function saveEditingChat() {
  if (!editingChat.value) return
  const body: { content?: string; static_context?: string } = {}
  if (chatMemoryDraft.value !== initialMemory.value) {
    body.content = chatMemoryDraft.value
  }
  if (chatStaticDraft.value !== initialStatic.value) {
    body.static_context = chatStaticDraft.value
  }
  if (body.content === undefined && body.static_context === undefined) {
    editingChat.value = null
    return
  }
  saveChatMemoryMutation.mutate({
    path: { chat_id: editingChat.value.chat_id },
    body,
  })
}
</script>

<template>
  <div class="space-y-8">
    <PageSection
      title="Глобальная память"
      description="Общие неконфиденциальные факты о проектах, процессах и ролях — доступны агенту во всех чатах"
    >
      <Skeleton v-if="memoriesPending" class="h-40 w-full" />
      <div v-else class="space-y-3">
        <Textarea
          v-model="globalDraft"
          rows="8"
          placeholder="Например:&#10;- Основной проект называется ...&#10;- Дежурный по релизу отвечает за ..."
          class="font-mono text-sm"
        />
        <div class="flex items-center justify-between gap-4">
          <span class="text-xs text-muted-foreground">
            <template v-if="memories?.global_memory.updated_at">
              Обновлено {{ formatRelative(memories.global_memory.updated_at) }}
              <template v-if="memories.global_memory.updated_by">
                ({{ memories.global_memory.updated_by }})
              </template>
            </template>
            <template v-else>Глобальная память пока пуста</template>
          </span>
          <Button
            size="sm"
            :disabled="saveGlobalMutation.isPending.value"
            @click="saveGlobalMutation.mutate({ body: { content: globalDraft } })"
          >
            {{ saveGlobalMutation.isPending.value ? 'Сохраняю…' : 'Сохранить' }}
          </Button>
        </div>
      </div>
    </PageSection>

    <PageSection
      title="Чаты: проактивный режим и память"
      description="Проактивный режим включается отдельно для каждого чата. Память чата обновляется автоматически каждые 5 сообщений"
    >
      <Skeleton v-if="chatsPending" class="h-48 w-full" />
      <div
        v-else-if="!chats?.length"
        class="rounded-lg border p-6 text-center text-sm text-muted-foreground"
      >
        Чатов пока нет
      </div>
      <div v-else class="divide-y rounded-lg border">
        <div
          v-for="chat in chats"
          :key="chat.chat_id"
          class="flex flex-wrap items-center justify-between gap-4 px-4 py-3"
        >
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2">
              <RouterLink
                :to="`/chats/${chat.chat_id}`"
                class="truncate font-medium hover:underline"
              >
                {{ chat.chat_title || chat.chat_id }}
              </RouterLink>
              <Badge variant="outline">{{ chatTypeLabel(chat.chat_type) }}</Badge>
              <Badge v-if="chat.proactive_enabled" variant="secondary">Проактивный</Badge>
              <Badge v-if="chat.static_context" variant="outline">Контекст</Badge>
              <Badge v-if="chat.memory_content" variant="outline">Память</Badge>
            </div>
            <div class="mt-0.5 flex items-center gap-3 text-xs text-muted-foreground">
              <CopyableId :value="chat.chat_id" :max="24" />
              <span v-if="chat.memory_updated_at">
                Память обновлена {{ formatRelative(chat.memory_updated_at) }}
              </span>
              <span v-if="chat.pending_messages > 0">
                Накоплено сообщений: {{ chat.pending_messages }}
              </span>
            </div>
          </div>

          <div class="flex shrink-0 items-center gap-4">
            <Button variant="outline" size="sm" @click="openChatMemory(chat)">
              <Brain class="size-4" />
              Память
            </Button>
            <div class="flex items-center gap-2">
              <span class="text-xs text-muted-foreground">Проактивный</span>
              <Switch
                :model-value="chat.proactive_enabled"
                @update:model-value="
                  toggleProactiveMutation.mutate({
                    path: { chat_id: chat.chat_id },
                    body: { enabled: Boolean($event) },
                  })
                "
              />
            </div>
          </div>
        </div>
      </div>
    </PageSection>

    <Sheet :open="editingChat !== null" @update:open="editingChat = null">
      <SheetContent class="w-full gap-0 sm:max-w-xl">
        <SheetHeader>
          <SheetTitle>
            Контекст и память: {{ editingChat?.chat_title || editingChat?.chat_id }}
          </SheetTitle>
          <SheetDescription>
            Статический контекст задаётся админом и не меняется ботом; динамическая память
            обновляется автоматически
          </SheetDescription>
        </SheetHeader>
        <div v-if="editingChat" class="space-y-4 overflow-y-auto px-4 pb-6">
          <div class="space-y-1.5">
            <label class="text-sm font-medium">Статический контекст</label>
            <p class="text-xs text-muted-foreground">
              Постоянные правила, описание проекта, ссылки — бот никогда не перезаписывает этот блок
            </p>
            <Textarea
              v-model="chatStaticDraft"
              rows="6"
              placeholder="Например: чат команды биллинга, продовые релизы по вторникам..."
              class="font-mono text-sm"
            />
          </div>

          <div class="space-y-1.5">
            <label class="text-sm font-medium">Динамическая память</label>
            <p class="text-xs text-muted-foreground">
              Накапливается автоматически из переписки каждые 5 сообщений
            </p>
            <Textarea
              v-model="chatMemoryDraft"
              rows="8"
              placeholder="Динамическая память пока пуста"
              class="font-mono text-sm"
            />
          </div>

          <div class="flex items-center justify-between gap-2">
            <Button
              variant="outline"
              size="sm"
              :disabled="clearChatMemoryMutation.isPending.value"
              @click="clearChatMemoryMutation.mutate({ path: { chat_id: editingChat.chat_id } })"
            >
              <Trash2 class="size-4" />
              Очистить динамическую
            </Button>
            <Button
              size="sm"
              :disabled="saveChatMemoryMutation.isPending.value"
              @click="saveEditingChat"
            >
              {{ saveChatMemoryMutation.isPending.value ? 'Сохраняю…' : 'Сохранить' }}
            </Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  </div>
</template>
