"""Ссылки VK Teams: нормализация legacy-домена ``icq.com`` и диплинки в сообщения."""

from __future__ import annotations

import base64
from urllib.parse import urlparse

#: Домен веб-клиента VK Teams по умолчанию (в ``inviteLink`` API часто отдаёт legacy ``icq.com``).
DEFAULT_WEB_BASE_URL = "https://myteam.mail.ru"
LEGACY_DOMAINS = frozenset({"icq.com", "www.icq.com", "u.icq.com"})


def extract_chat_stamp(invite_link: str | None) -> str | None:
    """Достать stamp чата (последний сегмент пути) из ``inviteLink``."""
    if not invite_link:
        return None
    parsed = urlparse(invite_link.strip())
    if not parsed.scheme or not parsed.netloc:
        return None
    segments = [part for part in parsed.path.split("/") if part]
    return segments[-1] if segments else None


def normalize_invite_link(
    invite_link: str | None,
    *,
    base_url: str = DEFAULT_WEB_BASE_URL,
) -> str | None:
    """Привести legacy-ссылку ``icq.com`` к ``https://myteam.mail.ru/profile/<stamp>``."""
    if not invite_link:
        return None
    parsed = urlparse(invite_link.strip())
    if not parsed.scheme or not parsed.netloc:
        return invite_link
    if parsed.netloc.lower() in LEGACY_DOMAINS:
        stamp = extract_chat_stamp(invite_link)
        if not stamp:
            return invite_link
        return f"{base_url.rstrip('/')}/profile/{stamp}"
    return invite_link


def _build_v1_url(
    invite_link: str | None,
    suffix: str,
    *,
    base_url: str = DEFAULT_WEB_BASE_URL,
) -> str | None:
    stamp = extract_chat_stamp(invite_link)
    if not stamp:
        return None
    parsed = urlparse((invite_link or "").strip())
    origin = (
        f"{parsed.scheme}://{parsed.netloc}"
        if parsed.scheme
        and parsed.netloc
        and parsed.netloc.lower() not in LEGACY_DOMAINS
        else base_url.rstrip("/")
    )
    raw = f"{stamp}/{suffix}".encode()
    encoded = base64.b64encode(raw).decode("ascii")
    return f"{origin}/message/v1/{encoded}"


def build_message_url(
    invite_link: str | None,
    msg_id: str,
    *,
    base_url: str = DEFAULT_WEB_BASE_URL,
) -> str | None:
    """Собрать прямую ссылку VK Teams на сообщение в чате."""
    return _build_v1_url(invite_link, msg_id, base_url=base_url)


def build_thread_message_url(
    invite_link: str | None,
    root_msg_id: str,
    msg_id: str,
    *,
    base_url: str = DEFAULT_WEB_BASE_URL,
) -> str | None:
    """Собрать прямую ссылку VK Teams на сообщение внутри обсуждения.

    Формат клиента: ``https://<host>/message/v1/<base64(stamp/root_msg_id/msg_id)>``,
    где ``stamp`` — последний сегмент ``inviteLink`` родительского чата.
    Legacy-домен ``icq.com`` заменяется на ``base_url`` (``https://myteam.mail.ru``).
    """
    return _build_v1_url(invite_link, f"{root_msg_id}/{msg_id}", base_url=base_url)
