from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from vkt_bot import setup

from .api import (
    api_logs,
    auth,
    bot_settings,
    chat_users,
    chats,
    events,
    overview,
    reminders,
    roles,
    webhooks,
)
from .middleware import RequestContextMiddleware

STATIC_DIR = "./static"
_RESERVED_PREFIXES = ("api/", "webhooks/")


def create_app(*args, **kwargs) -> FastAPI:  # noqa: ARG001
    app = FastAPI(title="VKT Bot API", version="1.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Добавляется последним — значит, оказывается снаружи CORS: контекст
    # нужен и для ответов, которые CORS формирует сам.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(auth.router)
    app.include_router(chats.router)
    app.include_router(roles.router)
    app.include_router(chat_users.router)
    app.include_router(bot_settings.router)
    app.include_router(events.router)
    app.include_router(api_logs.router)
    app.include_router(overview.router)
    app.include_router(reminders.router)
    app.include_router(webhooks.router)
    app.include_router(webhooks.public_router)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    # Брокер здесь не поднимается: все ручки только читают. Появится
    # ручка, ставящая задачу, — понадобится ``lifespan=`` с
    # ``worker.broker_client()``.
    setup(app)

    static_root = Path(STATIC_DIR).resolve()
    static_root.mkdir(parents=True, exist_ok=True)

    @app.get("/")
    async def root():
        index = static_root / "index.html"
        if index.is_file():
            return FileResponse(index)
        return {"message": "VKT Bot API"}

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path in ("api", "webhooks") or full_path.startswith(_RESERVED_PREFIXES):
            raise HTTPException(status_code=404, detail="Not Found")

        candidate = (static_root / full_path).resolve()
        if candidate.is_relative_to(static_root) and candidate.is_file():
            return FileResponse(candidate)

        index = static_root / "index.html"
        if index.is_file():
            return FileResponse(index)

        raise HTTPException(status_code=404, detail="Not Found")

    return app
