# Локальный запуск: honcho поднимает все четыре процесса разом (make start).
# Инфраструктуру — PostgreSQL и Redis — поднимает docker compose, её тут нет.
#
# Без REDIS_URL воркер и планировщик работать не могут: у брокера в памяти
# нечего слушать. `make start` подставляет адрес проброшенного порта, если в
# `.env` своего нет.
bot: uv run bot --reload
server: uv run server
worker: uv run watchfiles --filter python --target-type command "taskiq worker vkt_bot.worker.app:broker --workers 1 --max-async-tasks 3" src packages plugins
scheduler: uv run watchfiles --filter python --target-type command "taskiq scheduler vkt_bot.worker.app:scheduler" src packages plugins
