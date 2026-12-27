"""Как с агентом общаются: упоминание, ответ, тред и проактивный режим.

Команда ``/ai`` удалена: агент работает естественно — отвечает на упоминания
``@бот``, ответы на свои сообщения, продолжения в обсуждении, личку (если
включено) и сам включается в переписку в чатах с проактивным режимом.

Также на каждом обычном сообщении чата (не в треде) обновляется счётчик
памяти: каждые ``memory_update_interval`` сообщений ставится фоновая задача
консолидации памяти.
"""

from __future__ import annotations

from typing import Any

import structlog

from vkteams_client.enums import ChatType
from vkteams_client.types import Bot, Event, GetSelfResponse, NewMessageEvent

from vkt_bot.app import dispatcher
from vkt_bot.core.messages import history_enabled
from vkt_bot.core.repositories.thread import ThreadRepository
from vkt_bot.db.session import async_session
from vkt_dispatcher import Dispatcher
from vkt_dispatcher.handlers import MessageHandler

from .agent import configured
from .config import RuntimeAiConfig, load_ai_config, proactive_enabled_for_chat
from .jobs import enqueue_memory_update, enqueue_proactive_check, enqueue_session
from .memory import is_known_thread, record_chat_message_for_memory
from .mentions import mentions_bot, spans_of, strip_mention
from .proactive import (
    ProactiveRequest,
    cancel_proactive_debounce,
    new_nonce,
    schedule_proactive_check,
    set_debounce_nonce,
)
from .quotes import quote_line, quoted, replies_to
from .repositories import AgentSessionRepository
from .session import SessionRequest

logger = structlog.get_logger("vkt_ai.handlers")

HELP = """
Спроси меня о том, что бот знает: роли, состав чатов, журнал событий,
переписка этого чата.

Упомяни меня (`@бот вопрос`) или ответь на моё сообщение. Если при этом
ответить на чужую реплику, я её прочитаю — `@бот, о чём это?` работает.
Если в чате включены обсуждения, отвечаю прямо в обсуждении под твоим
сообщением, там же можно продолжить разговор.
""".strip()


@dispatcher.register_handler
class AgentConversationHandler(MessageHandler):
    """Единый обработчик общения с агентом, памяти и проактивного режима."""

    async def handle(self, event: Event, dispatcher: Dispatcher) -> None:
        if not isinstance(event, NewMessageEvent):
            return
        payload = event.payload
        text = (payload.text or "").strip()
        # Команды разбирают свои обработчики; пустое сообщение — вложение.
        if not text or text.startswith("/"):
            return
        # Своим и чужим ботам не отвечаем: два бота устроят бесконечную
        # переписку за наш счёт.
        if isinstance(payload.sender, Bot):
            return

        bot = dispatcher.bot
        me = dispatcher.info
        chat_id = payload.chat.chatId
        reply = quoted(payload)

        should_update_memory = False
        should_proactive = False
        proactive_debounce = 0.0
        session_id = None
        in_thread = False
        known_thread_row = None

        async with async_session() as db:
            config = await load_ai_config(db)
            if not config.active:
                return

            known_thread_row = await ThreadRepository(db).get_by_thread_id(chat_id)
            sessions = AgentSessionRepository(db)
            session_row = await sessions.active_by_thread(chat_id)

            to_us = config.reply_on_reply and replies_to(
                payload, me.userId if me else None
            )
            if session_row is None and to_us and reply and reply.msgId:
                session_row = await sessions.active_by_anchor(chat_id, reply.msgId)

            is_thread_chat = bool(
                known_thread_row is not None
                or (session_row is not None and session_row.thread_id == chat_id)
                or await is_known_thread(db, chat_id)
            )

            # Обсуждения не запоминаются — память ведётся только для обычных чатов.
            if (
                config.memory_enabled
                and not is_thread_chat
                and await history_enabled(db, chat_id)
            ):
                should_update_memory = await record_chat_message_for_memory(
                    db, chat_id, threshold=config.memory_update_interval
                )
                await db.commit()

            is_addressed = session_row is not None or self.addressed(
                event, me, config, replied=to_us
            )
            if is_addressed:
                session_id = session_row.id if session_row else None
                in_thread = is_thread_chat
            else:
                # Проактивный режим (opt-in на чат; для треда — по родителю).
                # Короткие реплики («да», «ок», «давай») не отбрасываются.
                proactive_chat_id = (
                    known_thread_row.parent_chat_id
                    if known_thread_row is not None
                    else chat_id
                )
                if await proactive_enabled_for_chat(db, proactive_chat_id):
                    should_proactive = True
                    proactive_debounce = config.proactive_debounce_seconds
                    in_thread = is_thread_chat

        if should_update_memory:
            await enqueue_memory_update(chat_id)

        trace_id = structlog.contextvars.get_contextvars().get("trace_id")

        if should_proactive:
            nonce = new_nonce()
            await set_debounce_nonce(chat_id, nonce, proactive_debounce)
            await schedule_proactive_check(
                ProactiveRequest(
                    chat_id=chat_id,
                    trigger_user_id=payload.sender.userId,
                    trigger_msg_id=payload.msgId,
                    nonce=nonce,
                    chat_is_thread=in_thread,
                    trace_id=trace_id,
                ),
                proactive_debounce,
                enqueue_proactive_check,
            )
            return

        if session_id is None and not is_addressed:
            return

        # Прямое обращение к боту отменяет ожидающую проактивную проверку этого чата.
        await cancel_proactive_debounce(chat_id)

        question = (
            strip_mention(text, **self.identity(event, me))
            if session_id is None
            else text
        )
        if not question:
            await bot.send_text(chat_id, HELP, parse_mode="MarkdownV2")
            return

        await enqueue_session(
            bot,
            SessionRequest(
                chat_id=chat_id,
                user_id=payload.sender.userId,
                question=question,
                question_msg_id=payload.msgId,
                quoted=quote_line(reply) if reply and session_id is None else None,
                chat_is_thread=in_thread,
                session_id=session_id,
                trace_id=trace_id,
            ),
        )

    def identity(
        self, event: NewMessageEvent, me: GetSelfResponse | None
    ) -> dict[str, Any]:
        """По чему бот узнаёт обращение к себе."""
        return {
            "user_id": me.userId if me else None,
            "nick": me.nick if me else None,
            "first_name": me.firstName if me else None,
            "spans": spans_of(event.payload.format),
            "mentioned_ids": [m.userId for m in event.payload.mentions],
        }

    def addressed(
        self,
        event: NewMessageEvent,
        me: GetSelfResponse | None,
        config: RuntimeAiConfig,
        *,
        replied: bool = False,
    ) -> bool:
        """Обращаются ли к боту напрямую."""
        if replied:
            return True
        if config.reply_in_private and event.payload.chat.type is ChatType.PRIVATE:
            return True
        if not config.reply_on_mention or me is None:
            return False
        return mentions_bot(event.payload.text or "", **self.identity(event, me))


def install_handlers() -> None:
    """Заглушка для симметрии с остальными частями плагина."""
    if not configured():
        logger.info("agent.not_configured")
