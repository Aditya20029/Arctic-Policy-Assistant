"""Webhook endpoints — CRUD for webhook registrations + event types."""

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

_PRIVATE_IP_PREFIXES = (
    "127.",
    "10.",
    "192.168.",
    "172.16.",
    "172.17.",
    "172.18.",
    "172.19.",
    "172.20.",
    "172.21.",
    "172.22.",
    "172.23.",
    "172.24.",
    "172.25.",
    "172.26.",
    "172.27.",
    "172.28.",
    "172.29.",
    "172.30.",
    "172.31.",
    "169.254.",
    "0.",
    "localhost",
    "[::1]",
)


class WebhookRegister(BaseModel):
    url: str
    events: list[str] | None = None
    secret: str | None = None
    description: str = ""


@router.post("/webhooks")
async def register_webhook(req: WebhookRegister):
    from app.webhooks import register_webhook as _register
    from urllib.parse import urlparse

    # Validate webhook URL to prevent SSRF
    parsed = urlparse(req.url)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(400, "Webhook URL must use http or https scheme.")
    host = (parsed.hostname or "").lower()
    if any(host.startswith(p) for p in _PRIVATE_IP_PREFIXES):
        raise HTTPException(
            400, "Webhook URL must not point to private/internal addresses."
        )

    try:
        result = await asyncio.to_thread(
            _register,
            url=req.url,
            events=req.events,
            secret=req.secret,
            description=req.description,
        )
        return result
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/webhooks/events")
async def webhook_events():
    # get_event_types() is pure static data, no DB access — safe to call directly
    from app.webhooks import get_event_types

    return {"events": get_event_types()}


@router.get("/webhooks")
async def list_webhooks():
    from app.webhooks import list_webhooks as _list

    hooks = await asyncio.to_thread(_list)
    return {"webhooks": hooks, "count": len(hooks)}


@router.get("/webhooks/{webhook_id}")
async def get_webhook(webhook_id: str):
    from app.webhooks import get_webhook as _get

    result = await asyncio.to_thread(_get, webhook_id)
    if result is None:
        raise HTTPException(404, "Webhook not found")
    return result


@router.delete("/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: str):
    from app.webhooks import delete_webhook as _delete

    deleted = await asyncio.to_thread(_delete, webhook_id)
    if not deleted:
        raise HTTPException(404, "Webhook not found")
    return {"status": "ok"}
