# vkt-bot

Бот для VK Teams с веб-панелью управления («VKWS Бот»), REST API, системой плагинов, ИИ-агентом и фоновой очередью задач.

## Возможности

- **Интерактивное меню (`/menu`)** — управление ботом в личных сообщениях через inline-клавиатуру и перерисовку одного сообщения (`messages/editText`): личный кабинет, роли (создание, назначение/отзыв, менеджеры, удаление), управление чатами (из списка или по ссылке с проверкой прав, тумблеры истории и обсуждений, вебхуки) и глобальные настройки бота для администраторов. Команды `/menu` и `/start` работают только в ЛС и игнорируются в группах и обсуждениях.
- **Роли пользователей (а-ля Discord)** — создание и назначение ролей, делегированное управление конкретными ролями (менеджеры роли могут назначать и снимать её через команды и веб-панель без прав администратора), призыв участников через `#роль` в чатах и обсуждениях с контекстом, цитатой и прямой ссылкой на сообщение (с проверкой членства в чате).
- **Учёт чатов, профилей и обсуждений (threads)** — автоматическая регистрация чатов и состава, обновление профилей и аватаров через `chats/getInfo`, автоподписка на обсуждения (`/subscribethreads`).
- **История сообщений** — запись входящих и исходящих сообщений с отслеживанием правок и удалений, настройка на чат (`/history off`) и автоматическая очистка по сроку и лимиту.
- **Универсальные вебхуки** — приём HTTP-запросов из внешних систем (n8n, CI, скрипты) с отправкой текста и файлов в выбранный чат.
- **Веб-панель управления (Vue 3) и REST API (FastAPI)** — вход по одноразовой ссылке через `/login` в VK Teams (JWT), разделы: Обзор, Чаты, Участники, Роли, Вебхуки, GitLab, Настройки, События, ИИ-агент, Логи API.
- **Плагины** (автообнаружение через entry points `vkt_bot.plugins`):
  - **ИИ-агент (`vkt-ai`)** — `/ai`, упоминание `@бот`, ответ на сообщение бота и продолжение диалога в обсуждении; OpenAI-совместимый шлюз (по умолчанию OpenRouter), read-only инструменты (чаты, участники, роли, история, события), лимиты токенов и шагов, выполнение в отдельном воркере.
  - **GitLab (`vkt-gitlab`)** — уведомления о пайплайнах в чатах через `Pipeline Hook`.
- **Наблюдаемость и эксплуатация** — структурированные логи (`structlog`, маскирование секретов, сквозной `trace_id`), журнал сырых запросов к VK Teams API в админке, интеграция с Sentry, суточные cron-чистки через `taskiq` + Redis.

## Структура проекта

Репозиторий организован как **uv workspace** + SPA-фронтенд:

- `src/vkt_bot/` — ядро приложения: хендлеры, модели БД, репозитории, веб-API (FastAPI) и воркеры (`taskiq`).
- `packages/vkt-dispatcher/` — фреймворк обработки событий: long-polling с повторами, маршрутизация, middleware, комбинируемые фильтры.
- `packages/vkteams-client/` — асинхронный клиент VK Teams Bot API (`aiohttp` + `pydantic`).
- `packages/vkt-agent/` — каркас ИИ-агента поверх `pydantic-ai` (права актора, политика подтверждений, лимиты и шаги).
- `plugins/vkt_ai/` — плагин ИИ-агента.
- `plugins/vkt_gitlab/` — плагин интеграции с GitLab.
- `control-panel-app/` — веб-панель управления («VKWS Бот») на Vue 3 + TypeScript + Tailwind CSS v4 + shadcn-vue с автогенерируемым OpenAPI-клиентом.

## Быстрый старт

### Требования

- Python 3.13+ и [uv](https://docs.astral.sh/uv/)
- Docker и Docker Compose (PostgreSQL, Redis)
- Node.js 22+ и pnpm (для разработки веб-панели)

### Настройка `.env`

Минимальные обязательные переменные:

```env
BOT_TOKEN=<токен бота VK Teams>
DB_URL=postgresql+psycopg://postgres@localhost:16432/postgres
LOGGING=INFO
SECRET_KEY=<секретный ключ для JWT>
```

Часто используемые необязательные переменные:

```env
OWNER_ID=<user_id владельца в VK Teams>
PUBLIC_URL=http://localhost:5173
REDIS_URL=redis://localhost:16379/0

# ИИ-агент (выключен по умолчанию)
AI_ENABLED=true
AI_BASE_URL=https://openrouter.ai/api/v1
AI_API_KEY=<ключ>
AI_MODEL=anthropic/claude-sonnet-5
```

### Локальный запуск

```bash
# Поднять PostgreSQL и Redis, применить миграции и запустить bot, server, worker, scheduler
make start
```

Отдельный запуск веб-панели в режиме разработки:

```bash
cd control-panel-app
pnpm install
pnpm dev
```

Бэкенд и документация OpenAPI доступны на `http://localhost:8765` (`/docs`, `/redoc`), дев-сервер фронтенда — на `http://localhost:5173`.

### Запуск в Docker

`Dockerfile` собирает фронтенд в статику и упаковывает всё в единый образ (FastAPI раздаёт SPA с fallback на `index.html`):

```bash
docker compose up --build
```

## Разработка и проверка

```bash
# Бэкенд: линтинг, форматирование и тесты
uv run ruff check .
uv run ruff format --check .
uv run pytest

# Миграции БД
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "описание"

# Обновить openapi.json и клиент фронтенда после изменения схем API
make generate_client

# Фронтенд: проверка типов, линт и сборка
cd control-panel-app
pnpm type-check
pnpm lint
pnpm build
```

## Документация

- [AGENTS.md](AGENTS.md) — архитектура, соглашения и руководство по работе с репозиторием (и [control-panel-app/AGENTS.md](control-panel-app/AGENTS.md) для фронтенда).
- [docs/features.md](docs/features.md) — подробный обзор функционала.
- [docs/menu-flows.md](docs/menu-flows.md) — карта экранов и переходов интерактивного меню (Mermaid).
- [docs/logging.md](docs/logging.md) — логирование и запросы к Loki.
- [AGENT.md](AGENT.md) — дизайн и детали реализации ИИ-агента.
- [ROADMAP.md](ROADMAP.md) — план развития.
