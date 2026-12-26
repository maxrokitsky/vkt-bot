from typing import Any

import sqlalchemy as sa

from vkt_bot.core.models.api_log import ApiLog
from vkt_bot.db.repository import AsyncRepository


class ApiLogRepository(AsyncRepository[ApiLog, int, Any, Any]):
    """Репозиторий журнала запросов к VK Teams API."""

    async def distinct_paths(self) -> list[str]:
        """Уникальные пути API, встречающиеся в журнале."""
        result = await self.session.scalars(
            sa.select(ApiLog.path).distinct().order_by(ApiLog.path)
        )
        return list(result.all())
