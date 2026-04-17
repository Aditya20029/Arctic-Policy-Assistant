"""Webhook endpoints — CRUD for webhook registrations + event types."""

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


class WebhookRegister(BaseModel):
    url: str
    events: list[str] | None = None
    secret: str | None = None
    description: str = ""


@router.post("/webhooks")
async def register_webhook(req: WebhookRegister):
    """Register a webhook. SSRF / private-IP checks live in
    app.webhooks._validate_webhook_url, which does DNS resolution against
    every A/AAAA record. The router intentionally does NOT pre-validate
    here; an earlier string-prefix check existed and was both redundant
    and weaker (missed DNS rebinding, IPv6 variants, and partial metadata
    endpoints), giving a false sense of security.
    """
    from app.webhooks import register_webhook as _register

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
