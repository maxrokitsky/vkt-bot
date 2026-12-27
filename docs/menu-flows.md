# Интерактивное меню бота (Inline Keyboard + Callback UI)

Проектирование единого интерактивного меню для `vkt-bot` на базе встраиваемой клавиатуры (`inlineKeyboardMarkup`), `callbackQuery` и перерисовки одного сообщения через `messages/editText`.

## Концепция «одного сообщения-инстанса»

- Меню работает **только в личном чате с ботом** (`Filter.private`). Команды `/menu` и `/start` в группах и обсуждениях полностью игнорируются; `/help` в группах отдаёт обычную текстовую справку без кнопки меню, а в личке — с кнопкой **«Открыть меню»**.
- Пользователь запускает меню в личке командой `/menu` или кнопкой **«Открыть меню»** под ответами `/start` и `/help`.
- Бот отправляет **одно сообщение** (инстанс приложения) и запоминает его `(chat_id, msg_id, user_id)`.
- Любая навигация, переключение тумблеров и подтверждения **заменяют текст и клавиатуру этого же сообщения** (`messages/editText`) и закрывают спиннер нажатия (`messages/answerCallbackQuery`).
- Поскольку меню живёт только в личке, нет конфликта с другими участниками чата и нет ограничений обсуждений (`threads`), а перехват текстового ввода не мешает общению в группах.
- Когда требуется текстовый ввод (название роли, ссылка на чат, `user_id`, имя вебхука), инстанс переходит в состояние `awaiting_input`. Следующее сообщение пользователя в личке перехватывается, обрабатывается, после чего **исходное меню-сообщение** обновляется с результатом.

---

## 1. Общая карта навигации

```mermaid
flowchart TD
    %% Точки входа
    IN_GROUP["Группа / обсуждение:\n/start, /menu"] -.->|"игнорируются (Filter.private)"| IGNORED["∅ Нет ответа"]
    IN_GROUP_HELP["Группа / обсуждение:\n/help"] -->|"текстовая справка\nбез кнопки меню"| HELP_TEXT["Справка в чате"]

    CMD_START["Личка: /start\nПриветствие + кнопка «Открыть меню»"]
    CMD_HELP["Личка: /help\nСправка + кнопка «Открыть меню»"]
    CMD_MENU["Личка: /menu\nЗапуск меню"]

    CMD_START -->|"cb: menu:open"| HOME
    CMD_HELP -->|"cb: menu:open"| HOME
    CMD_MENU -->|"sendText (новый инстанс)"| HOME

    %% Главный экран
    HOME["🏠 Главное меню (только в ЛС)\nПоказ разделов по правам пользователя"]

    HOME -->|"👤 Профиль и настройки"| SEC_ME["👤 Мои настройки"]
    HOME -->|"🏷 Роли"| SEC_ROLES["🏷 Роли"]
    HOME -->|"💬 Чаты"| SEC_CHATS["💬 Управление чатами"]
    HOME -->|"🌐 Веб-панель"| ACT_LOGIN["🔑 Одноразовая ссылка /login"]
    HOME -->|"⚙️ Настройки бота (admin)"| SEC_ADMIN["⚙️ Глобальные настройки"]
    HOME -->|"📖 Команды"| VIEW_HELP["📖 Краткая справка"]
    HOME -->|"✖ Закрыть"| CLOSED["Меню закрыто\n(editText без кнопок)"]

    VIEW_HELP -->|"← Назад"| HOME
    ACT_LOGIN -->|"← Назад"| HOME
    SEC_ME -->|"← Назад"| HOME
    SEC_ROLES -->|"← Назад"| HOME
    SEC_CHATS -->|"← Назад"| HOME
    SEC_ADMIN -->|"← Назад"| HOME
```

---

## 2. Жизненный цикл сообщения-инстанса и текстового ввода

```mermaid
sequenceDiagram
    actor U as Пользователь
    participant VKT as VK Teams API
    participant Bot as MenuRouter (vkt-bot)
    participant State as MenuSession (DB / Redis)

    U->>VKT: /start или /help (в личке)
    VKT->>Bot: NewMessageEvent (ChatType.PRIVATE)
    Bot->>VKT: sendText(текст + кнопка «Открыть меню»)

    U->>VKT: Нажимает «Открыть меню»
    VKT->>Bot: CallbackQueryEvent(menu:open)
    Bot->>State: Создать инстанс (user_id, msg_id, screen=home)
    Bot->>VKT: sendText(Главное меню + inline-кнопки)
    Bot->>VKT: answerCallbackQuery(queryId)

    Note over U,State: Навигация внутри одного сообщения
    U->>VKT: Нажимает кнопку (например, «Роли»)
    VKT->>Bot: CallbackQueryEvent(menu:roles:list:p=1)
    Bot->>State: Загрузить инстанс и проверить права пользователя
    alt Сессия истекла (TTL)
        Bot->>VKT: editText(chat_id, msg_id, "Сессия меню истекла" + кнопка «Открыть заново»)
        Bot->>VKT: answerCallbackQuery(queryId)
    else Активный инстанс
        Bot->>State: Обновить screen=roles_list
        Bot->>VKT: editText(chat_id, msg_id, список ролей + кнопки)
        Bot->>VKT: answerCallbackQuery(queryId)
    end

    Note over U,State: Шаг с текстовым вводом (например, ссылка на чат или имя роли)
    U->>VKT: Нажимает «+ Создать роль» / «Найти чат по ссылке»
    VKT->>Bot: CallbackQueryEvent
    Bot->>State: awaiting_input = "role_create" (TTL 5 мин)
    Bot->>VKT: editText(chat_id, msg_id, "Введите название роли" + кнопка «Отмена»)
    Bot->>VKT: answerCallbackQuery(queryId)

    U->>VKT: Отправляет текстовое сообщение ("backend")
    VKT->>Bot: NewMessageEvent (ChatType.PRIVATE)
    Bot->>State: Есть активный awaiting_input для user_id?
    Bot->>Bot: Валидация + проверка прав + запись в БД + emit Event
    Bot->>State: Сбросить awaiting_input, screen=role_card
    Bot->>VKT: editText(chat_id, menu_msg_id, "✅ Роль backend создана" + карточка роли)
```

---

## 3. Ветка «Роли»

Учитывает существующую модель прав (`core/roles.py`):
- **Обычный пользователь** — просмотр списка ролей, участников и менеджеров.
- **Менеджер роли** (`role_managers`) — дополнительно назначает и отзывает свои (не системные) роли.
- **Администратор** (`admin` / `is_superuser` / `OWNER_ID`) — создаёт и удаляет роли, управляет менеджерами, назначает и отзывает любые роли кроме `botowner`.

```mermaid
flowchart TD
    HOME["🏠 Главное меню"] -->|"🏷 Роли"| R_LIST

    R_LIST["🏷 Список ролей (пагинация)\nКнопки ролей + «◀ / ▶»"]
    R_LIST -->|"Клик по роли"| R_CARD
    R_LIST -->|"+ Создать роль (admin)"| R_CREATE_WAIT
    R_LIST -->|"← Главное меню"| HOME

    %% Создание роли (FSM)
    R_CREATE_WAIT["✏️ Ввод названия новой роли\n(awaiting_input = role_create)"]
    R_CREATE_WAIT -->|"Сообщение пользователя"| R_CREATE_VAL{"Проверка:\nуникально и валидно?"}
    R_CREATE_WAIT -->|"✖ Отмена"| R_LIST
    R_CREATE_VAL -->|"Ошибка"| R_CREATE_ERR["⚠️ Роль уже существует / неверное имя\nПовторить ввод или Отмена"]
    R_CREATE_ERR -->|"Новое сообщение"| R_CREATE_VAL
    R_CREATE_ERR -->|"✖ Отмена"| R_LIST
    R_CREATE_VAL -->|"OK → создать в БД"| R_CARD

    %% Карточка роли
    R_CARD["🏷 Карточка роли: #name\nУчастников: N | Менеджеров: M\nСистемная: да/нет"]
    R_CARD -->|"👥 Участники"| R_MEMBERS
    R_CARD -->|"🛡 Менеджеры"| R_MANAGERS
    R_CARD -->|"+ Назначить (admin / manager)"| R_ASSIGN_WAIT
    R_CARD -->|"🗑 Удалить роль (admin, не системная)"| R_DEL_CONFIRM
    R_CARD -->|"← К списку ролей"| R_LIST

    %% Участники роли
    R_MEMBERS["👥 Участники роли (пагинация)\nКнопка «✖ Снять» у каждого (если есть права)"]
    R_MEMBERS -->|"✖ Снять у user_id"| R_REVOKE_DO["Отозвать роль + уведомить в ЛС"]
    R_REVOKE_DO --> R_MEMBERS
    R_MEMBERS -->|"+ Назначить"| R_ASSIGN_WAIT
    R_MEMBERS -->|"← К роли"| R_CARD

    %% Назначение роли (FSM)
    R_ASSIGN_WAIT["✏️ Пришлите user_id или @упоминание\n(awaiting_input = role_assign)"]
    R_ASSIGN_WAIT -->|"Сообщение пользователя"| R_ASSIGN_VAL{"Проверка прав\ncan_manage_role и наличия"}
    R_ASSIGN_WAIT -->|"✖ Отмена"| R_CARD
    R_ASSIGN_VAL -->|"Ошибка"| R_ASSIGN_ERR["⚠️ Нет прав / уже назначена / не найден"]
    R_ASSIGN_ERR -->|"Повторить / Отмена"| R_CARD
    R_ASSIGN_VAL -->|"OK → назначить + ЛС"| R_MEMBERS

    %% Менеджеры роли
    R_MANAGERS["🛡 Менеджеры роли\nКнопка «✖ Снять» (только admin)"]
    R_MANAGERS -->|"+ Добавить менеджера (admin)"| R_MGR_WAIT["✏️ Пришлите user_id / @упоминание\n(awaiting_input = role_mgr_add)"]
    R_MGR_WAIT -->|"Сообщение → добавить + ЛС"| R_MANAGERS
    R_MGR_WAIT -->|"✖ Отмена"| R_MANAGERS
    R_MANAGERS -->|"✖ Снять менеджера (admin)"| R_MGR_DEL["Снять менеджера"] --> R_MANAGERS
    R_MANAGERS -->|"← К роли"| R_CARD

    %% Удаление роли
    R_DEL_CONFIRM["⚠️ Подтверждение удаления роли\nНазначена N пользователям\n[Удалить (attention)] [Отмена]"]
    R_DEL_CONFIRM -->|"Подтвердить"| R_DEL_DO["Удалить роль и назначения"] --> R_LIST
    R_DEL_CONFIRM -->|"Отмена"| R_CARD
```

---

## 4. Ветка «Управление чатами и вебхуками»

Поддерживает выбор чата двумя способами (меню работает в личке):
1. **Из списка чатов** (обычный пользователь видит чаты, где он состоит; админ — все чаты бота).
2. **По ссылке на чат** — пользователь отправляет `invite_link` (включая legacy `icq.com`, парсится через `utils/links.py:extract_chat_stamp`) или `chatId`. Бот находит чат в БД и проверяет права.

```mermaid
flowchart TD
    HOME["🏠 Главное меню"] -->|"💬 Чаты"| C_ENTRY

    C_ENTRY["💬 Управление чатами\n• Мои / все чаты (пагинация)\n• 🔗 Открыть чат по ссылке"]
    C_ENTRY -->|"Клик по чату"| C_AUTH
    C_ENTRY -->|"🔗 Открыть по ссылке"| C_LINK_WAIT
    C_ENTRY -->|"← Главное меню"| HOME

    %% Ввод ссылки на чат (FSM)
    C_LINK_WAIT["✏️ Пришлите ссылку на чат или chatId\nПример: https://myteam.mail.ru/profile/...\n(awaiting_input = chat_by_link)"]
    C_LINK_WAIT -->|"Сообщение пользователя"| C_LINK_PARSE["Извлечь stamp (extract_chat_stamp)\nили chatId → поиск в таблице chats"]
    C_LINK_WAIT -->|"✖ Отмена"| C_ENTRY
    C_LINK_PARSE -->|"Чат не найден"| C_LINK_NF["⚠️ Чат не найден\nУбедитесь, что бот добавлен в этот чат"]
    C_LINK_NF -->|"Повторить ввод"| C_LINK_PARSE
    C_LINK_NF -->|"← Назад"| C_ENTRY
    C_LINK_PARSE -->|"Чат найден"| C_AUTH

    %% Проверка прав доступа к чату
    C_AUTH{"Проверка доступа:\nadmin ИЛИ участник чата?"}
    C_AUTH -->|"Нет доступа"| C_DENY["⛔ Нет прав на просмотр/управление\nэтим чатом"]
    C_DENY -->|"← К чатам"| C_ENTRY
    C_AUTH -->|"Доступ есть"| C_CARD

    %% Карточка чата
    C_CARD["💬 Карточка чата: Название\nУчастников: N | История: вкл/выкл\nОбсуждения: автоподписка\nВебхуков: K"]
    C_CARD -->|"👥 Участники чата"| C_MEMBERS["👥 Список участников (пагинация)"] -->|"← К чату"| C_CARD
    C_CARD -->|"📜 История: вкл/выкл (admin)"| C_TOGGLE_HIST["set_chat_history()"] --> C_CARD
    C_CARD -->|"🧵 Обсуждения: вкл/выкл (admin)"| C_TOGGLE_THR["set_thread_autosubscribe()"] --> C_CARD
    C_CARD -->|"🔄 Обновить инфо (admin)"| C_REFRESH["enrich_chat(force=True)"] --> C_CARD
    C_CARD -->|"🔗 Вебхуки чата"| W_LIST
    C_CARD -->|"🦊 GitLab-вебхуки"| GL_LIST
    C_CARD -->|"← К чатам"| C_ENTRY

    %% Вебхуки чата
    W_LIST["🔗 Вебхуки чата (пагинация)\nСтатус ✅/❌ у каждого"]
    W_LIST -->|"Клик по вебхуку"| W_CARD
    W_LIST -->|"+ Создать вебхук (admin)"| W_CREATE_WAIT["✏️ Введите название вебхука\n(awaiting_input = wh_create)"]
    W_CREATE_WAIT -->|"Сообщение → создать + показать ключ"| W_CARD
    W_CREATE_WAIT -->|"✖ Отмена"| W_LIST
    W_LIST -->|"← К чату"| C_CARD

    W_CARD["🔗 Карточка вебхука\nURL, статус, создатель"]
    W_CARD -->|"⚡ Вкл / Выкл (admin)"| W_TOGGLE["Переключить is_active"] --> W_CARD
    W_CARD -->|"🔑 Перегенерировать ключ (admin)"| W_REGEN_C["⚠️ Подтвердить сброс ключа?\n[Сбросить (attention)] [Отмена]"]
    W_REGEN_C -->|"Подтвердить"| W_REGEN_DO["Показать новый API ключ"] --> W_CARD
    W_REGEN_C -->|"Отмена"| W_CARD
    W_CARD -->|"🗑 Удалить (admin)"| W_DEL_C["⚠️ Подтвердить удаление?\n[Удалить (attention)] [Отмена]"]
    W_DEL_C -->|"Подтвердить"| W_DEL_DO["Удалить вебхук"] --> W_LIST
    W_DEL_C -->|"Отмена"| W_CARD
    W_CARD -->|"← К вебхукам"| W_LIST

    %% GitLab вебхуки
    GL_LIST["🦊 GitLab-вебхуки чата"]
    GL_LIST -->|"+ Добавить (admin)"| GL_ADD["✏️ Ввести название → создать + показать URL/secret"] --> GL_LIST
    GL_LIST -->|"🗑 Удалить (admin)"| GL_DEL["⚠️ Подтвердить → удалить"] --> GL_LIST
    GL_LIST -->|"← К чату"| C_CARD
```

---

## 5. Ветка «Мои настройки» и «Глобальные настройки бота»

```mermaid
flowchart TD
    HOME["🏠 Главное меню"] -->|"👤 Мои настройки"| ME_MAIN
    HOME -->|"⚙️ Настройки бота (admin)"| ADM_MAIN

    %% Личный кабинет пользователя
    ME_MAIN["👤 Мои настройки и профиль\nИмя, user_id, статус (участник / менеджер / admin)\nМои роли: #dev, #oncall\nУправляю ролями: #dev\nИИ-агент: остаток суточного бюджета токенов"]
    ME_MAIN -->|"🏷 Мои роли (подробнее)"| ME_ROLES["Список моих ролей и чатов"] -->|"← Назад"| ME_MAIN
    ME_MAIN -->|"🤖 Статус ИИ-агента"| ME_AI["Потрачено токенов за сутки\nЛимит и подсказка по /ai"] -->|"← Назад"| ME_MAIN
    ME_MAIN -->|"🔑 Вход в веб-панель"| ME_LOGIN["Генерация токена /login (5 мин)\nКнопка-ссылка «Открыть панель»"] -->|"← Назад"| ME_MAIN
    ME_MAIN -->|"🔄 Обновить профиль"| ME_SYNC["enrich_members(user_id)"] --> ME_MAIN
    ME_MAIN -->|"← Главное меню"| HOME

    %% Глобальные настройки (admin, таблица bot_settings)
    ADM_MAIN["⚙️ Глобальные настройки (bot_settings)\n• Автоподписка на обсуждения: вкл/выкл\n• Запись истории сообщений: вкл/выкл\n• ИИ-агент: вкл/выкл\n• Приветствие /start"]
    ADM_MAIN -->|"🧵 Автоподписка: тумблер"| ADM_T1["Обновить threads_autosubscribe"] --> ADM_MAIN
    ADM_MAIN -->|"📜 История: тумблер"| ADM_T2["Обновить messages_history"] --> ADM_MAIN
    ADM_MAIN -->|"🤖 ИИ-агент: тумблер"| ADM_T3["Обновить ai_enabled"] --> ADM_MAIN
    ADM_MAIN -->|"✏️ Изменить /start"| ADM_START_WAIT["✏️ Пришлите новый текст приветствия\n(awaiting_input = start_msg)"]
    ADM_START_WAIT -->|"Сообщение → сохранить start_message"| ADM_MAIN
    ADM_START_WAIT -->|"✖ Отмена"| ADM_MAIN
    ADM_MAIN -->|"← Главное меню"| HOME
```

---

## 6. Матрица прав доступа

| Раздел / действие | Участник | Менеджер роли | Админ (`admin` / `superuser` / `OWNER_ID`) |
| --- | :---: | :---: | :---: |
| Открыть `/menu`, «Мои настройки», `/login` | ✅ | ✅ | ✅ |
| Просмотр ролей, участников, менеджеров | ✅ | ✅ | ✅ |
| Назначить / отозвать роль | ❌ | ✅ (только свои) | ✅ (кроме `botowner`) |
| Создать / удалить роль, управлять менеджерами | ❌ | ❌ | ✅ |
| Просмотр чата (из списка или по ссылке) и вебхуков | ✅ (только свои чаты) | ✅ (только свои чаты) | ✅ (все чаты) |
| Настройки чата (история, обсуждения, вебхуки CRUD) | ❌ | ❌ | ✅ |
| Глобальные настройки бота (`bot_settings`) | ❌ | ❌ | ✅ |

---

## 7. Технические заметки по реализации в `vkt-bot`

1. **Компактный `callbackData`**: вместо длинного JSON с полными именами и UUID в каждой кнопке лучше использовать короткий префиксный формат `m:<action>:<arg>` (например `m:r:c:<short_id>` для карточки роли, `m:c:p:2` для 2-й страницы чатов) — меньше риск упереться в лимит длины `callbackData` в VK Teams, а контекст экрана хранить в состоянии инстанса.
2. **Хранение состояния инстанса (`MenuSession`)**:
   - Ключ: `(user_id, msg_id)` для кликов по кнопкам + индекс активного ожидания по `user_id` для перехвата текстового ввода (`awaiting_input`).
   - Поля: `user_id`, `msg_id`, `screen`, `params` (JSON), `awaiting_input` (тип ожидания + контекст), `expires_at` (TTL, например 15–30 минут для меню и 5 минут для `awaiting_input`).
   - Хранилище: Redis (когда задан `REDIS_URL`) с фолбэком в таблицу БД или in-memory в тестах — по тому же принципу, что и брокер `taskiq`.
3. **Изоляция от групп и обсуждений**:
   - На `StartHandler` и `MenuHandler` вешается `Filter.private` — в группах и тредах они вообще не срабатывают.
   - `HelpHandler` работает везде, но кнопку **«Открыть меню»** прикрепляет только при `event.payload.chat.type == ChatType.PRIVATE`.
   - Перехватчик текстового ввода (`awaiting_input`) тоже работает строго по `Filter.private` и проверяется до ИИ-агента (в личке обычный текст без `awaiting_input` по-прежнему уходит ИИ-агенту, а при активном `awaiting_input` — в форму меню; `/menu` или `/cancel` сбрасывают ожидание).
4. **Стили кнопок VK Teams**: API поддерживает `style`: `"primary"` (основное действие / «Открыть меню»), `"base"` (обычная навигация и «Назад»), `"attention"` (удаление и сброс ключей).
