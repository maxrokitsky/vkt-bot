<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { Bot, Pencil, Plus, ShieldCheck, Trash2, UserMinus, Users } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import {
  addRoleManagerApiRolesRoleIdManagersPostMutation,
  addRoleMemberApiRolesRoleIdMembersPostMutation,
  deleteRoleApiRolesRoleIdDeleteMutation,
  getRoleApiRolesRoleIdGetOptions,
  getRoleApiRolesRoleIdGetQueryKey,
  listChatUsersApiChatUsersGetOptions,
  removeRoleManagerApiRolesRoleIdManagersUserIdDeleteMutation,
  removeRoleMemberApiRolesRoleIdMembersUserIdDeleteMutation,
  updateRoleApiRolesRoleIdPatchMutation,
} from '@/client/@tanstack/vue-query.gen'
import { useAuthStore } from '@/stores/auth'
import PageHeader from '@/components/layout/PageHeader.vue'
import PageSection from '@/components/layout/PageSection.vue'
import CopyableId from '@/components/data/CopyableId.vue'
import UserAvatar from '@/components/data/UserAvatar.vue'
import EmptyState from '@/components/data/EmptyState.vue'
import RoleFormDialog from '@/components/RoleFormDialog.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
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
import {
  Command,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { useConfirm } from '@/composables/useConfirm'
import { useListQuery } from '@/composables/useListQuery'
import { plural } from '@/lib/plural'

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const authStore = useAuthStore()

const roleId = computed(() => route.params.id as string)
const isAdmin = computed(() => authStore.isAdmin)

const addOpen = ref(false)
const addManagerOpen = ref(false)
const renaming = ref<{ id: string; name: string } | null>(null)
const confirmDelete = ref(false)
const {
  target: memberToRemove,
  open: removeMemberOpen,
  ask: askRemoveMember,
} = useConfirm<{ user_id: string; display_name: string }>()
const {
  target: managerToRemove,
  open: removeManagerOpen,
  ask: askRemoveManager,
} = useConfirm<{ user_id: string; display_name: string }>()

/**
 * Поиск участника идёт на сервер — список может быть большим, а поиск
 * работает и по нику, которого нет в тексте элемента. Локальный фильтр
 * `Command` отключён (`:should-filter="false"`), иначе он конфликтует
 * с асинхронно приходящими результатами и может отбрасывать найденное.
 */
const { searchInput, search } = useListQuery({ debounce: 250 })

watch([addOpen, addManagerOpen], ([membersOpen, managersOpen]) => {
  if (!membersOpen && !managersOpen) searchInput.value = ''
})

const { data: role, isPending } = useQuery(
  computed(() => getRoleApiRolesRoleIdGetOptions({ path: { role_id: roleId.value } })),
)

const canManage = computed(() => role.value?.can_manage ?? false)
const canManageManagers = computed(() => role.value?.can_manage_managers ?? false)

const { data: candidates, isFetching: candidatesFetching } = useQuery(
  computed(() => ({
    ...listChatUsersApiChatUsersGetOptions({
      query: { page: 1, size: 20, search: search.value || undefined },
    }),
    enabled:
      (addOpen.value && canManage.value) || (addManagerOpen.value && canManageManagers.value),
  })),
)

const available = computed(() => {
  const members = new Set((role.value?.members ?? []).map((member) => member.user_id))
  return (candidates.value?.items ?? []).filter((user) => !members.has(user.id))
})

const availableManagers = computed(() => {
  const managers = new Set((role.value?.managers ?? []).map((manager) => manager.user_id))
  return (candidates.value?.items ?? []).filter((user) => !managers.has(user.id))
})

function invalidateRole() {
  queryClient.invalidateQueries({
    queryKey: getRoleApiRolesRoleIdGetQueryKey({ path: { role_id: roleId.value } }),
  })
}

const addMember = useMutation({
  ...addRoleMemberApiRolesRoleIdMembersPostMutation(),
  onSuccess: (member) => {
    invalidateRole()
    searchInput.value = ''
    toast.success(`${member.display_name} добавлен в роль`)
  },
  onError: () => toast.error('Не удалось добавить участника'),
})

const removeMember = useMutation({
  ...removeRoleMemberApiRolesRoleIdMembersUserIdDeleteMutation(),
  onSuccess: () => {
    invalidateRole()
    toast.success(`${memberToRemove.value?.display_name} убран из роли`)
  },
  onError: () => toast.error('Не удалось убрать участника'),
})

const addManager = useMutation({
  ...addRoleManagerApiRolesRoleIdManagersPostMutation(),
  onSuccess: (manager) => {
    invalidateRole()
    searchInput.value = ''
    toast.success(`${manager.display_name} назначен менеджером роли`)
  },
  onError: () => toast.error('Не удалось добавить менеджера'),
})

const removeManager = useMutation({
  ...removeRoleManagerApiRolesRoleIdManagersUserIdDeleteMutation(),
  onSuccess: () => {
    invalidateRole()
    toast.success(`${managerToRemove.value?.display_name} снят с управления ролью`)
  },
  onError: () => toast.error('Не удалось убрать менеджера'),
})

const renameRole = useMutation({
  ...updateRoleApiRolesRoleIdPatchMutation(),
  onSuccess: (updated) => {
    invalidateRole()
    renaming.value = null
    toast.success(`Роль переименована в «${updated.name}»`)
  },
  onError: () => toast.error('Роль с таким названием уже есть'),
})

const deleteRole = useMutation({
  ...deleteRoleApiRolesRoleIdDeleteMutation(),
  onSuccess: () => {
    toast.success(`Роль «${role.value?.name}» удалена`)
    router.push('/roles')
  },
  onError: () => toast.error('Не удалось удалить роль'),
})
</script>

<template>
  <div class="space-y-8">
    <PageHeader
      :title="role?.name ?? 'Роль'"
      :description="
        role
          ? `Призыв #${role.name} в чате упомянет ${role.members.length} ${plural(role.members.length, 'участника', 'участников', 'участников')}`
          : null
      "
    >
      <template v-if="isAdmin && role && !role.is_system" #actions>
        <Button variant="outline" size="sm" @click="renaming = { id: role.id, name: role.name }">
          <Pencil class="size-4" />
          Переименовать
        </Button>
        <Button variant="outline" size="sm" @click="confirmDelete = true">
          <Trash2 class="size-4" />
          Удалить
        </Button>
      </template>
    </PageHeader>

    <div v-if="isPending" class="space-y-3">
      <Skeleton class="h-5 w-40" />
      <Skeleton class="h-32 w-full" />
    </div>

    <template v-else-if="role">
      <PageSection title="Участники">
        <template v-if="canManage" #actions>
          <Popover v-model:open="addOpen">
            <PopoverTrigger as-child>
              <Button variant="outline" size="sm">
                <Plus class="size-4" />
                Добавить
              </Button>
            </PopoverTrigger>
            <PopoverContent class="w-80 p-0" align="end">
              <Command :should-filter="false">
                <CommandInput v-model="searchInput" placeholder="Имя, ник или id" />
                <CommandList>
                  <div v-if="!available.length" class="py-6 text-center text-sm">
                    {{
                      candidatesFetching || searchInput !== search ? 'Ищем…' : 'Никого не нашлось'
                    }}
                  </div>
                  <CommandGroup v-else>
                    <CommandItem
                      v-for="user in available"
                      :key="user.id"
                      :value="`${user.display_name} ${user.id}`"
                      @select="
                        addMember.mutate({
                          path: { role_id: roleId },
                          body: { user_id: user.id },
                        })
                      "
                    >
                      <div class="min-w-0">
                        <div class="truncate">{{ user.display_name }}</div>
                        <div
                          v-if="user.display_name !== user.id"
                          class="truncate font-mono text-xs text-muted-foreground"
                        >
                          {{ user.id }}
                        </div>
                      </div>
                    </CommandItem>
                  </CommandGroup>
                </CommandList>
              </Command>
            </PopoverContent>
          </Popover>
        </template>

        <ul v-if="role.members.length" class="divide-y rounded-lg border">
          <li
            v-for="member in role.members"
            :key="member.user_id"
            class="flex items-center justify-between gap-3 px-4 py-2.5"
          >
            <RouterLink
              :to="`/chat-users/${member.user_id}`"
              class="flex min-w-0 items-center gap-3 hover:underline"
            >
              <UserAvatar :name="member.display_name" :src="member.photo_url" />
              <div class="min-w-0">
                <div class="truncate text-sm font-medium">{{ member.display_name }}</div>
                <CopyableId v-if="member.display_name !== member.user_id" :value="member.user_id" />
              </div>
            </RouterLink>
            <div class="flex shrink-0 items-center gap-2">
              <Badge v-if="member.is_bot" variant="outline">
                <Bot />
                Бот
              </Badge>
              <Button
                v-if="canManage"
                variant="ghost"
                size="icon"
                class="size-8 text-muted-foreground"
                :aria-label="`Убрать ${member.display_name} из роли`"
                @click="askRemoveMember(member)"
              >
                <UserMinus class="size-4" />
              </Button>
            </div>
          </li>
        </ul>

        <EmptyState
          v-else
          :icon="Users"
          title="В роли никого нет"
          description="Пока роль пуста, призыв в чате ничего не сделает."
        >
          <Button v-if="canManage" @click="addOpen = true">
            <Plus class="size-4" />
            Добавить участника
          </Button>
        </EmptyState>
      </PageSection>

      <PageSection
        v-if="!role.is_system"
        title="Менеджеры"
        description="Могут назначать и снимать эту роль без прав администратора"
      >
        <template v-if="canManageManagers" #actions>
          <Popover v-model:open="addManagerOpen">
            <PopoverTrigger as-child>
              <Button variant="outline" size="sm">
                <Plus class="size-4" />
                Добавить
              </Button>
            </PopoverTrigger>
            <PopoverContent class="w-80 p-0" align="end">
              <Command :should-filter="false">
                <CommandInput v-model="searchInput" placeholder="Имя, ник или id" />
                <CommandList>
                  <div v-if="!availableManagers.length" class="py-6 text-center text-sm">
                    {{
                      candidatesFetching || searchInput !== search ? 'Ищем…' : 'Никого не нашлось'
                    }}
                  </div>
                  <CommandGroup v-else>
                    <CommandItem
                      v-for="user in availableManagers"
                      :key="user.id"
                      :value="`${user.display_name} ${user.id}`"
                      @select="
                        addManager.mutate({
                          path: { role_id: roleId },
                          body: { user_id: user.id },
                        })
                      "
                    >
                      <div class="min-w-0">
                        <div class="truncate">{{ user.display_name }}</div>
                        <div
                          v-if="user.display_name !== user.id"
                          class="truncate font-mono text-xs text-muted-foreground"
                        >
                          {{ user.id }}
                        </div>
                      </div>
                    </CommandItem>
                  </CommandGroup>
                </CommandList>
              </Command>
            </PopoverContent>
          </Popover>
        </template>

        <ul v-if="role.managers.length" class="divide-y rounded-lg border">
          <li
            v-for="manager in role.managers"
            :key="manager.user_id"
            class="flex items-center justify-between gap-3 px-4 py-2.5"
          >
            <RouterLink
              :to="`/chat-users/${manager.user_id}`"
              class="flex min-w-0 items-center gap-3 hover:underline"
            >
              <UserAvatar :name="manager.display_name" :src="manager.photo_url" />
              <div class="min-w-0">
                <div class="truncate text-sm font-medium">{{ manager.display_name }}</div>
                <CopyableId
                  v-if="manager.display_name !== manager.user_id"
                  :value="manager.user_id"
                />
              </div>
            </RouterLink>
            <div class="flex shrink-0 items-center gap-2">
              <Badge v-if="manager.is_bot" variant="outline">
                <Bot />
                Бот
              </Badge>
              <Button
                v-if="canManageManagers"
                variant="ghost"
                size="icon"
                class="size-8 text-muted-foreground"
                :aria-label="`Снять ${manager.display_name} с управления ролью`"
                @click="askRemoveManager(manager)"
              >
                <UserMinus class="size-4" />
              </Button>
            </div>
          </li>
        </ul>

        <EmptyState
          v-else
          :icon="ShieldCheck"
          title="Менеджеров нет"
          description="Пока управлять этой ролью могут только администраторы."
        >
          <Button v-if="canManageManagers" @click="addManagerOpen = true">
            <Plus class="size-4" />
            Назначить менеджера
          </Button>
        </EmptyState>
      </PageSection>
    </template>

    <RoleFormDialog
      :role="renaming"
      :pending="renameRole.isPending.value"
      @submit="
        (name) => renaming && renameRole.mutate({ path: { role_id: renaming.id }, body: { name } })
      "
      @close="renaming = null"
    />

    <AlertDialog v-model:open="confirmDelete">
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Удалить роль «{{ role?.name }}»?</AlertDialogTitle>
          <AlertDialogDescription>
            Роль исчезнет у всех участников, и призыв #{{ role?.name }} перестанет работать.
            Отменить нельзя.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Отмена</AlertDialogCancel>
          <AlertDialogAction @click="deleteRole.mutate({ path: { role_id: roleId } })">
            Удалить роль
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <AlertDialog v-model:open="removeMemberOpen">
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle> Убрать {{ memberToRemove?.display_name }} из роли? </AlertDialogTitle>
          <AlertDialogDescription>
            Участник перестанет получать призывы по этой роли.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Отмена</AlertDialogCancel>
          <AlertDialogAction
            @click="
              memberToRemove &&
              removeMember.mutate({
                path: { role_id: roleId, user_id: memberToRemove.user_id },
              })
            "
          >
            Убрать
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>

    <AlertDialog v-model:open="removeManagerOpen">
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Снять {{ managerToRemove?.display_name }} с управления ролью?
          </AlertDialogTitle>
          <AlertDialogDescription>
            Пользователь больше не сможет назначать и снимать эту роль.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Отмена</AlertDialogCancel>
          <AlertDialogAction
            @click="
              managerToRemove &&
              removeManager.mutate({
                path: { role_id: roleId, user_id: managerToRemove.user_id },
              })
            "
          >
            Снять
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </div>
</template>
