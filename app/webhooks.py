"""
Webhook / Integration API.

Allows external systems to register webhook URLs that get notified
when analyses complete. Supports configurable event types and
HMAC-SHA256 signature verification for security.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import uuid
from datetime import datetime
from typing import Any

import ipaddress
from urllib.parse import urlparse

import httpx

from app.config import OPS_DB_PATH

log = logging.getLogger(__name__)

# Event types that can trigger webhooks
VALID_EVENTS = frozenset(
    {
        "analysis.complete",
        "analysis.failed",
        "recompose.complete",
        "compare.complete",
        "risk.high",  # Triggered when risk >= 0.7
        "risk.critical",  # Triggered when risk >= 0.9
        "test.ping",  # Used by webhook test endpoint
    }
)

_TABLE_ENSURED = False


def _ensure_table(con: sqlite3.Connection) -> None:
    global _TABLE_ENSURED
    if _TABLE_ENSURED:
        return
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS webhooks(
            webhook_id   TEXT PRIMARY KEY,
            url          TEXT NOT NULL,
            secret       TEXT,
            events       TEXT NOT NULL DEFAULT '["analysis.complete"]',
            active       INTEGER NOT NULL DEFAULT 1,
            description  TEXT DEFAULT '',
            created_at   TEXT NOT NULL,
            last_triggered TEXT,
            trigger_count INTEGER DEFAULT 0,
            last_status  INTEGER
        )
    """
    )
    con.commit()
    _TABLE_ENSURED = True


def _get_con() -> sqlite3.Connection:
    from app.db_pool import get_connection

    con = get_connection(OPS_DB_PATH)
    _ensure_table(con)
    return con


# ── SSRF protection ──────────────────────────────────────────────────


def _validate_webhook_url(url: str) -> None:
    """Block webhook URLs targeting internal/private networks (SSRF protection)."""
    import socket  # noqa: F811 — local import for lazy loading

    parsed = urlparse(url)
    hostname = parsed.hostname or ""

    if not hostname:
        raise ValueError("Webhook URL must include a hostname")

    # Block common internal hostnames
    blocked_hosts = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]"}
    if hostname.lower() in blocked_hosts:
        raise ValueError(
            "Webhook URL must not point to localhost or loopback addresses"
        )

    # Block AWS/GCP metadata endpoints
    if hostname in ("169.254.169.254", "metadata.google.internal"):
        raise ValueError("Webhook URL must not target cloud metadata endpoints")

    # Resolve hostname to IP and validate all results against private ranges.
    # This prevents DNS rebinding / SSRF via hostnames that resolve to internal IPs.
    try:
        addrinfos = socket.getaddrinfo(
            hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM
        )
    except socket.gaierror:
        raise ValueError(f"Webhook URL hostname could not be resolved: {hostname}")

    for family, _type, _proto, _canon, sockaddr in addrinfos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError(
                f"Webhook URL must not resolve to private/internal IP: {hostname} -> {ip}"
            )


# ── CRUD ─────────────────────────────────────────────────────────────


def register_webhook(
    url: str,
    events: list[str] | None = None,
    secret: str | None = None,
    description: str = "",
) -> dict:
    """Register a new webhook. Returns the webhook record."""
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    _validate_webhook_url(url)

    valid_events = [e for e in (events or ["analysis.complete"]) if e in VALID_EVENTS]
    if not valid_events:
        valid_events = ["analysis.complete"]

    webhook_id = uuid.uuid4().hex[:12]
    # Auto-generate secret if not provided
    if not secret:
        secret = uuid.uuid4().hex

    con = _get_con()
    con.execute(
        """INSERT INTO webhooks(webhook_id, url, secret, events, active, description, created_at)
           VALUES(?, ?, ?, ?, 1, ?, ?)""",
        (
            webhook_id,
            url,
            secret,
            json.dumps(valid_events),
            description,
            datetime.now().isoformat()[:19],
        ),
    )
    con.commit()

    log.info("webhook: registered %s -> %s events=%s", webhook_id, url, valid_events)
    return {
        "webhook_id": webhook_id,
        "url": url,
        "secret": secret,
        "events": valid_events,
        "active": True,
        "description": description,
    }


def list_webhooks() -> list[dict]:
    """List all registered webhooks."""
    if not os.path.exists(OPS_DB_PATH):
        return []
    try:
        con = _get_con()
        rows = con.execute(
            "SELECT webhook_id, url, events, active, description, created_at, last_triggered, trigger_count, last_status FROM webhooks"
        ).fetchall()
        return [
            {
                "webhook_id": r["webhook_id"],
                "url": r["url"],
                "events": json.loads(r["events"]) if r["events"] else [],
                "active": bool(r["active"]),
                "description": r["description"],
                "created_at": r["created_at"],
                "last_triggered": r["last_triggered"],
                "trigger_count": r["trigger_count"],
                "last_status": r["last_status"],
            }
            for r in rows
        ]
    except (sqlite3.Error, json.JSONDecodeError) as e:
        log.exception("webhook: list failed")
        return []


def get_webhook(webhook_id: str, *, include_secret: bool = False) -> dict | None:
    """Get a single webhook by ID. Secret is excluded by default."""
    if not os.path.exists(OPS_DB_PATH):
        return None
    try:
        con = _get_con()
        row = con.execute(
            "SELECT webhook_id, url, secret, events, active, description, created_at, last_triggered, trigger_count, last_status FROM webhooks WHERE webhook_id = ?",
            (webhook_id,),
        ).fetchone()
        if not row:
            return None
        result = {
            "webhook_id": row["webhook_id"],
            "url": row["url"],
            "events": json.loads(row["events"]) if row["events"] else [],
            "active": bool(row["active"]),
            "description": row["description"],
            "created_at": row["created_at"],
            "last_triggered": row["last_triggered"],
            "trigger_count": row["trigger_count"],
            "last_status": row["last_status"],
        }
        if include_secret:
            result["secret"] = row["secret"]
        return result
    except (sqlite3.Error, json.JSONDecodeError) as e:
        log.exception("webhook: get failed for %s", webhook_id)
        return None


def update_webhook(
    webhook_id: str,
    active: bool | None = None,
    events: list[str] | None = None,
    url: str | None = None,
) -> bool:
    """Update webhook settings."""
    if not os.path.exists(OPS_DB_PATH):
        return False
    try:
        con = _get_con()
        updates: list[str] = []
        params: list[Any] = []
        if active is not None:
            updates.append("active = ?")
            params.append(1 if active else 0)
        if events is not None:
            valid = [e for e in events if e in VALID_EVENTS]
            updates.append("events = ?")
            params.append(json.dumps(valid))
        if url is not None:
            if not url.startswith(("http://", "https://")):
                raise ValueError("URL must start with http:// or https://")
            _validate_webhook_url(url)
            updates.append("url = ?")
            params.append(url)
        if not updates:
            return False
        # Build query from static column names only (no user input in SQL structure)
        set_clause = ", ".join(updates)
        params.append(webhook_id)
        cur = con.execute(
            f"UPDATE webhooks SET {set_clause} WHERE webhook_id = ?", params
        )
        con.commit()
        return cur.rowcount > 0
    except (sqlite3.Error, ValueError) as e:
        log.exception("webhook: update failed for %s", webhook_id)
        return False


def delete_webhook(webhook_id: str) -> bool:
    """Delete a webhook."""
    if not os.path.exists(OPS_DB_PATH):
        return False
    try:
        con = _get_con()
        cur = con.execute("DELETE FROM webhooks WHERE webhook_id = ?", (webhook_id,))
        con.commit()
        return cur.rowcount > 0
    except sqlite3.Error as e:
        log.exception("webhook: delete failed for %s", webhook_id)
        return False


# ── Dispatch ─────────────────────────────────────────────────────────


def _sign_payload(payload: bytes, secret: str) -> str:
    """Compute HMAC-SHA256 signature for webhook payload."""
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


async def dispatch_event(event_type: str, payload: dict[str, Any]) -> list[dict]:
    """Dispatch a webhook event to all matching registered webhooks.

    Returns list of delivery results: [{webhook_id, status_code, error}]
    """
    if not os.path.exists(OPS_DB_PATH):
        return []

    results: list[dict] = []

    try:
        hooks = await asyncio.to_thread(list_webhooks)
    except (OSError, RuntimeError):
        return []

    matching = [h for h in hooks if h["active"] and event_type in h.get("events", [])]
    if not matching:
        return []

    body = json.dumps(
        {
            "event": event_type,
            "timestamp": datetime.now().isoformat()[:19],
            "payload": payload,
        },
        default=str,
    ).encode()

    def _sync_update_trigger(wid: str, status_code: int) -> None:
        try:
            con = _get_con()
            con.execute(
                "UPDATE webhooks SET last_triggered = ?, trigger_count = trigger_count + 1, last_status = ? WHERE webhook_id = ?",
                (datetime.now().isoformat()[:19], status_code, wid),
            )
            con.commit()
        except sqlite3.Error:
            log.debug("webhook: failed to update trigger stats for %s", wid)

    async with httpx.AsyncClient(timeout=10.0) as client:
        for hook in matching:
            webhook_id = hook["webhook_id"]
            try:
                # Look up secret (include_secret=True needed for HMAC signing)
                full_hook = await asyncio.to_thread(
                    get_webhook, webhook_id, include_secret=True
                )
                secret = full_hook.get("secret", "") if full_hook else ""

                headers = {
                    "Content-Type": "application/json",
                    "X-Webhook-Event": event_type,
                    "X-Webhook-Id": webhook_id,
                }
                if secret:
                    headers["X-Webhook-Signature"] = (
                        f"sha256={_sign_payload(body, secret)}"
                    )

                resp = await client.post(hook["url"], content=body, headers=headers)

                # Update trigger stats
                await asyncio.to_thread(
                    _sync_update_trigger, webhook_id, resp.status_code
                )

                results.append(
                    {
                        "webhook_id": webhook_id,
                        "status_code": resp.status_code,
                        "error": None,
                    }
                )
                log.info(
                    "webhook: dispatched %s to %s -> %d",
                    event_type,
                    hook["url"],
                    resp.status_code,
                )

            except (httpx.HTTPError, OSError, asyncio.TimeoutError) as e:
                results.append(
                    {"webhook_id": webhook_id, "status_code": None, "error": str(e)}
                )
                log.exception("webhook: dispatch failed for %s", webhook_id)

    return results


async def send_test(webhook_id: str) -> dict:
    """Send a test.ping directly to a specific webhook, bypassing event-type filtering."""
    hook = await asyncio.to_thread(get_webhook, webhook_id, include_secret=True)
    if not hook:
        return {
            "webhook_id": webhook_id,
            "status_code": None,
            "error": "Webhook not found",
        }

    body = json.dumps(
        {
            "event": "test.ping",
            "timestamp": datetime.now().isoformat()[:19],
            "payload": {
                "message": "Test webhook delivery from Arctic Policy Intelligence Engine",
                "webhook_id": webhook_id,
            },
        },
        default=str,
    ).encode()

    secret = hook.get("secret", "")
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-Webhook-Event": "test.ping",
        "X-Webhook-Id": webhook_id,
    }
    if secret:
        headers["X-Webhook-Signature"] = f"sha256={_sign_payload(body, secret)}"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(hook["url"], content=body, headers=headers)
        return {
            "webhook_id": webhook_id,
            "status_code": resp.status_code,
            "error": None,
        }
    except (httpx.HTTPError, OSError, asyncio.TimeoutError) as e:
        return {"webhook_id": webhook_id, "status_code": None, "error": str(e)}


def get_event_types() -> list[dict]:
    """Return all available webhook event types with descriptions."""
    return [
        {
            "event": "analysis.complete",
            "description": "Fired when a scenario analysis completes successfully",
        },
        {
            "event": "analysis.failed",
            "description": "Fired when a scenario analysis fails",
        },
        {
            "event": "recompose.complete",
            "description": "Fired when a persona recompose completes",
        },
        {
            "event": "compare.complete",
            "description": "Fired when a scenario comparison completes",
        },
        {"event": "risk.high", "description": "Fired when analysis risk score >= 0.7"},
        {
            "event": "risk.critical",
            "description": "Fired when analysis risk score >= 0.9",
        },
        {
            "event": "test.ping",
            "description": "Used by the webhook test endpoint to verify delivery",
        },
    ]
