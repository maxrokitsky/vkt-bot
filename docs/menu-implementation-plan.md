# План реализации интерактивного меню (`vkt-bot`)

План разбит на независимые этапы: после каждого этапа проект собирается, проходит `ruff` и `pytest`, а готовый функционал можно проверять в живом чате.

Дизайн экранов и переходов описан в [menu-flows.md](menu-flows.md).

---

## Ключевые архитектурные решения

1. **Фильтр личных чатов в `vkt-dispatcher`**: в `packages/vkt-dispatcher/src/vkt_dispatcher/filters.py` сейчас нет `Filter.private` — добавим `ChatTypeFilter` (`Filter.private`, `Filter.group`, `Filter.channel`). Это позволит декларативно повесить `filters = Filter.private` на `/start`, `/menu` и перехватчик ввода.
2. **Хранение состояния инстансов (`menu_sessions`) в БД**: таблица в PostgreSQL (миграция Alembic) вместо обязательного Redis. Плюсы: работает одинаково в проде, локально без Redis и в SQLite-тестах с автоматическим откатом транзакций; чистка просроченных сессий легко добавляется в существующий `worker/retention.py`.
   - Поля: `id` (UUID), `chat_id` (строка, в ЛС совпадает с `user_id`), `user_id`, `msg_id`, `screen` (строка), `state` (JSON-словарь: текущая страница, выбранный `role_id` / `chat_id` / `webhook_id`), `awaiting_input` (строка или `None`), `input_expires_at`, `expires_at`, `updated_at`.
   - Уникальный индекс по `(chat_id, msg_id)` и индекс по `(user_id, awaiting_input)` для мгновенной проверки активного ввода.
3. **Изоляция текстового ввода от ИИ-агента и прочих хендлеров**: `Dispatcher.trigger()` запускает подходящие хендлеры параллельно в `TaskGroup`, поэтому в личке `AgentConversationHandler` (при `AI_REPLY_IN_PRIVATE=True`) сработал бы одновременно с вводом названия роли или ссылки на чат.
   - Решение: `MenuInputMiddleware` в `dispatcher.event_middlewares` (сразу после `CreateChatMiddleware`). Если пришло `NewMessageEvent` в ЛС, это не команда (`/`, `.`, `!`) и у `user_id` есть активный (не просроченный) `awaiting_input`, middleware передаёт сообщение в обработчик формы меню и **не вызывает `call_next()`** — ни ИИ-агент, ни `#роль`-хендлер на него не реагируют.
   - При командах `/menu`, `/start`, `/cancel` ожидание ввода сбрасывается.
4. **Компактный `callbackData`**: префиксный формат `m:<screen_or_action>[:<arg1>[:<arg2>]]` (например `m:home`, `m:r:l:2`, `m:r:v:<short_or_uuid>`, `m:c:link`, `m:close`), чтобы не упереться в лимит длины `callbackData` в VK Teams. Отдельный `BotButtonCommandHandler` с `CallbackDataRegexpFilter(r"^m:")` не конфликтует со старыми JSON-колбэками (`DeleteRoleCallbackData`, `WebhookCallbackData`, `ShowCommandsCallbackData`).
5. **Единый билдер клавиатур**: небольшой хелпер `src/vkt_bot/core/menu/keyboard.py` для сборки рядов кнопок (`button(text, callback_data, style="base")`, `url_button(text, url)`, `pagination_row(...)`, `back_row(...)`) вместо ручного `json.dumps` в каждом хендлере.

---

## Этап 1. Инфраструктура и каркас меню

**Цель:** фундамент для «одного сообщения-инстанса», `Filter.private`, БД-сессии и базовый главный экран.

### Задачи
1. **`packages/vkt-dispatcher/src/vkt_dispatcher/filters.py`**:
   - Добавить `ChatTypeFilter(ChatType)` (работает и для `NewMessageEvent`, и для `CallbackQueryEvent` по `chat.type`).
   - Добавить в `Filter`: `private`, `group`, `channel`.
   - Покрыть unit-тестами в `tests/dispatcher/test_filters.py`.
2. **Модель и репозиторий сессий**:
   - `src/vkt_bot/core/models/menu_session.py` — модель `MenuSession`.
   - Зарегистрировать модель в `src/vkt_bot/core/models/__init__.py`.
   - Сгенерировать миграцию Alembic (`uv run alembic revision --autogenerate -m "add menu_sessions table"`).
   - `src/vkt_bot/core/repositories/menu_session.py` — `MenuSessionRepository`: `create`, `get_by_message(chat_id, msg_id)`, `get_active_input(user_id)`, `clear_active_input(user_id)`, `delete_expired()`.
   - Добавить чистку просроченных сессий в `src/vkt_bot/worker/retention.py`.
3. **Каркас пакета `src/vkt_bot/core/menu/`**:
   - `keyboard.py` — конструктор `inlineKeyboardMarkup` (стили `primary`, `base`, `attention`, URL-кнопки, пагинация).
   - `types.py` — dataclass `Screen(text, keyboard, parse_mode="HTML")` и `MenuContext(bot, session, user_id, chat_id, msg_id, menu_session, is_admin)`.
   - `router.py` — маршрутизация `m:*` колбэков, проверка TTL сессии (при истечении — сообщение + кнопка «Открыть заново»), перерисовка через `bot.edit_text(...)`, гарантированный `bot.answer_callback_query(...)`.
   - `input.py` — `MenuInputMiddleware` + реестр обработчиков `awaiting_input`.
4. **Точки входа (`src/vkt_bot/core/handlers/help.py`, `src/vkt_bot/core/handlers/menu.py`)**:
   - `StartHandler`: добавить `filters = Filter.private` (в группах и тредах игнорируется), в личке прикреплять кнопку **«Открыть меню»** (`m:open`, `style="primary"`) вместо или рядом со старой кнопкой.
   - `HelpHandler`: в группах/тредах отдаёт текст без кнопок; в личке прикрепляет кнопку **«Открыть меню»** (`m:open`, `style="primary"`). Обновить `help_msg` (добавить `/menu`).
   - `MenuHandler`: `/menu` с `filters = Filter.private` — сбрасывает старый `awaiting_input`, отправляет сообщение главного меню, сохраняет `MenuSession`.
   - `MenuCallbackHandler`: `BotButtonCommandHandler` с `CallbackDataRegexpFilter(r"^m:")` + `Filter.private`.
   - Подключить `MenuInputMiddleware` в `src/vkt_bot/bootstrap.py` и импорт `menu` в `src/vkt_bot/core/handlers/__init__.py`.
5. **Главный экран (`src/vkt_bot/core/menu/screens/home.py`)**:
   - Кнопки: «👤 Мои настройки», «🏷 Роли», «💬 Чаты», «🌐 Веб-панель», «⚙️ Настройки бота» (только админ), «📖 Команды», «✖ Закрыть».
   - Экран «📖 Команды» и действие «✖ Закрыть» (`edit_text` без клавиатуры + удаление `MenuSession`).

### Проверка этапа
- Тесты на `Filter.private`, `MenuSessionRepository`, `/start` и `/menu` в группе (игнор) и в личке (открытие меню), `/help` в группе vs личке, переходы `home ↔ help ↔ close`, истечение TTL.

---

## Этап 2. Ветка «Мои настройки» и «Глобальные настройки бота»

**Цель:** личный кабинет пользователя, быстрый `/login` и админские переключатели `bot_settings`.

### Задачи
1. **`src/vkt_bot/core/menu/screens/profile.py`**:
   - Главный экран профиля: имя (`display_name`), `user_id`, статус (участник / менеджер ролей / админ), список своих ролей и управляемых ролей, остаток суточного бюджета ИИ-агента (через запрос к `plugins/vkt_ai` или общий сервис, с мягким фолбэком если плагин не активен).
   - Подэкран «Мои роли и чаты».
   - Подэкран «Статус ИИ-агента».
   - Кнопка **«🔑 Вход в веб-панель»**: переиспользовать логику `LoginHandler` (вынести генерацию токена и URL в общую функцию в `src/vkt_bot/core/auth.py` или `handlers/auth.py`) и отдать URL-кнопку «Открыть панель» (если задан `PUBLIC_URL`) + текст с токеном.
   - Кнопка **«🔄 Обновить профиль»**: `enrich_members(bot, [user_id])` + перерисовка экрана.
2. **`src/vkt_bot/core/menu/screens/admin_settings.py`** (проверка `is_global_admin` на каждый клик):
   - Тумблеры для `bot_settings`: `threads_autosubscribe`, `messages_history`, `ai_enabled`.
   - Изменение `start_message` через `awaiting_input = "admin:start_message"` (с кнопкой «Отмена» и обновлением исходного сообщения меню после сохранения).
   - Запись событий аудита через `emit(...)` при изменениях.

### Проверка этапа
- Тесты на отображение профиля (обычный пользователь / менеджер / админ), генерацию токена входа, недоступность админ-настроек обычному пользователю (`show_alert=True`), переключение тумблеров и смену `start_message` через текстовый ввод (включая проверку, что ИИ-агент не перехватывает ввод).

---

## Этап 3. Ветка «Роли»

**Цель:** полный цикл просмотра и управления ролями через кнопки и текстовый ввод с соблюдением прав `core/roles.py`.

### Задачи
1. **Вынести переиспользуемые операции** (при необходимости) в `src/vkt_bot/core/roles.py`, чтобы команды `/createrole`, `/assignrole` и меню не дублировали бизнес-логику и аудит `emit(...)`.
2. **`src/vkt_bot/core/menu/screens/roles.py`**:
   - Список ролей с пагинацией (например, по 6–8 ролей на страницу) + кнопка «+ Создать роль» (только админ).
   - Создание роли (`awaiting_input = "role:create"`): валидация имени (без пробелов/спецсимволов, уникальность), создание, `emit(EventType.ROLE_CREATED)`, переход в карточку новой роли.
   - Карточка роли: название, количество участников и менеджеров, системный статус, кнопки действий по правам (`can_manage_role` / `is_global_admin`).
   - Список участников роли (пагинация) + кнопка «✖ Снять» у каждого (для админа и менеджера роли) с уведомлением пользователя в ЛС и `emit(EventType.ROLE_UNASSIGNED)`.
   - Назначение роли (`awaiting_input = "role:assign"`): парсинг `user_id` из текста или `mentions` в `event.payload.parts`, проверка `can_manage_role` и `is_unassignable_role`, уведомление в ЛС, `emit(EventType.ROLE_ASSIGNED)`.
   - Список менеджеров роли + «+ Добавить менеджера» (`awaiting_input = "role:mgr_add"`) и «✖ Снять» (только админ, не для системных ролей).
   - Удаление роли (только админ, не системная): экран подтверждения с числом назначений и кнопкой `style="attention"`.

### Проверка этапа
- Тесты на права: обычный пользователь (только чтение), менеджер роли (назначает/снимает только свою роль, не может удалять и управлять менеджерами), админ (полный CRUD, защита `admin`/`botowner`), пагинация, отмена ввода.

---

## Этап 4. Ветка «Управление чатами и вебхуками»

**Цель:** выбор чата из списка или по ссылке с проверкой прав, управление настройками чата и вебхуками.

### Задачи
1. **Поиск чата по ссылке (`src/vkt_bot/core/chats.py`)**:
   - Добавить хелпер `find_chat_by_ref(session, raw_input)`:
     - Если строка похожа на URL (`extract_chat_stamp(raw_input)` вернул `stamp`) — искать в `chats` по совпадению `stamp` в `invite_link` (с учётом legacy `icq.com` и `myteam.mail.ru`).
     - Иначе — искать по точному `Chat.id == raw_input.strip()`.
   - Добавить проверку прав: `can_view_chat(session, user_id, chat_id)` (админ или участник `chat_memberships`) и `can_manage_chat(session, user_id, chat_id)` (админ).
2. **`src/vkt_bot/core/menu/screens/chats.py`**:
   - Главный экран чатов: список доступных пользователю групповых чатов с пагинацией + кнопка «🔗 Открыть чат по ссылке».
   - Поиск по ссылке (`awaiting_input = "chat:by_link"`): парсинг ссылки/`chatId`, проверка существования и прав; при отказе — понятное сообщение и возврат/повтор.
   - Карточка чата: название, кол-во участников, статус истории (`history_enabled`), автоподписка на обсуждения, кол-во вебхуков.
   - Подэкран участников чата (пагинация).
   - Админ-действия в карточке чата:
     - тумблер записи истории (`set_chat_history`);
     - тумблер автоподписки на обсуждения (`set_thread_autosubscribe` + `emit`);
     - «🔄 Обновить инфо» (`enrich_chat(bot, chat_id, force=True)`).
3. **`src/vkt_bot/core/menu/screens/webhooks.py`**:
   - Универсальные вебхуки чата: список с пагинацией, карточка вебхука (URL, статус, создатель), создание (`awaiting_input = "wh:create"` — одноразовый показ API-ключа), вкл/выкл, перегенерация ключа с подтверждением (`style="attention"`), удаление с подтверждением (`style="attention"`).
   - GitLab-вебхуки чата (если плагин подключён): список, добавление (`awaiting_input = "glwh:create"`), удаление с подтверждением.

### Проверка этапа
- Тесты на поиск чата по `myteam.mail.ru`, legacy `icq.com` и `chatId`; отказ постороннему пользователю; просмотр участником без админ-кнопок; переключение истории/обсуждений и CRUD вебхуков админом.

---

## Этап 5. Полировка, документация и регрессия

### Задачи
1. Проверить совместимость со старыми тестами `tests/handlers/test_help.py` (если `/start` раньше тестировался в групповом чате — обновить или добавить раздельные тесты на `private` vs `group`).
2. Запустить полный прогон:
   - `uv run ruff check .` и `uv run ruff format --check .`
   - `uv run pytest` (проверить покрытие и отсутствие регрессий, в т.ч. `tests/db/test_migrations.py` на PostgreSQL при наличии контейнера).
3. Обновить [docs/features.md](features.md) и `README.md` (описание `/menu` и нового поведения `/start` и `/help`).

---

## Ориентировочная структура новых файлов

```text
packages/vkt-dispatcher/src/vkt_dispatcher/
└── filters.py                        # + ChatTypeFilter, Filter.private / group / channel

src/vkt_bot/core/
├── models/menu_session.py            # Модель MenuSession
├── repositories/menu_session.py      # CRUD и TTL-поиск сессий
├── handlers/menu.py                  # /menu и MenuCallbackHandler (m:*)
└── menu/
    ├── __init__.py
    ├── keyboard.py                   # Сборка inlineKeyboardMarkup и пагинации
    ├── types.py                      # Screen, MenuContext
    ├── router.py                     # Диспетчеризация m:* колбэков и editText
    ├── input.py                      # MenuInputMiddleware и обработка awaiting_input
    └── screens/
        ├── home.py                   # Главное меню, справка, закрытие
        ├── profile.py                # Мои настройки, роли, ИИ-лимит, /login
        ├── admin_settings.py         # Глобальные bot_settings
        ├── roles.py                  # Роли, участники, менеджеры, CRUD
        ├── chats.py                  # Чаты, поиск по ссылке, настройки чата
        └── webhooks.py               # Универсальные и GitLab вебхуки

tests/
├── dispatcher/test_filters.py        # Тесты Filter.private
└── handlers/
    ├── test_menu_core.py             # Этап 1: вход, игнор в группах, TTL, навигация
    ├── test_menu_profile.py          # Этап 2: профиль, /login, админ-настройки
    ├── test_menu_roles.py            # Этап 3: роли и права менеджера/админа
    └── test_menu_chats.py            # Этап 4: чаты по ссылке, настройки, вебхуки
```
