"""FastAPI app: receive Stripe webhooks, persist them, forward to Discord."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict

import httpx
import stripe
from fastapi import FastAPI, Request, Response

from . import db
from .config import Settings, get_settings
from .discord import send_notification

logger = logging.getLogger("stripe_discord_webhook")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    conn = db.connect(settings.database_path)
    db.init_db(conn)
    app.state.settings = settings
    app.state.db = conn
    try:
        yield
    finally:
        conn.close()


app = FastAPI(title="Stripe → Discord Webhook", lifespan=lifespan)


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/stripe/webhook")
async def stripe_webhook(request: Request) -> Response:
    settings: Settings = request.app.state.settings
    conn = request.app.state.db

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")

    # 1 & 2: verify the signature before doing anything else.
    if not sig_header:
        return Response(content="Missing Stripe-Signature header", status_code=400)

    try:
        event = stripe.Webhook.construct_event(
            payload=payload,
            sig_header=sig_header,
            secret=settings.stripe_webhook_secret,
        )
    except ValueError:
        # Malformed payload.
        return Response(content="Invalid payload", status_code=400)
    except stripe.error.SignatureVerificationError:
        return Response(content="Invalid signature", status_code=400)

    # stripe>=8 returns an Event object; normalise to a plain dict.
    event_dict: Dict[str, Any] = (
        event.to_dict() if hasattr(event, "to_dict") else dict(event)
    )

    stripe_event_id = event_dict.get("id")
    if not stripe_event_id:
        return Response(content="Event missing id", status_code=400)

    event_type = event_dict.get("type", "unknown")
    data_object = (
        event_dict.get("data", {}).get("object", {})
        if isinstance(event_dict.get("data"), dict)
        else {}
    )
    object_type = data_object.get("object") if isinstance(data_object, dict) else None

    # 3 & 4: persist the event, ignoring duplicates (idempotent on event id).
    inserted = db.insert_event(
        conn,
        stripe_event_id=stripe_event_id,
        event_type=event_type,
        object_type=object_type,
        created=event_dict.get("created"),
        payload=json.dumps(event_dict, default=str),
    )

    if not inserted:
        # Duplicate delivery (Stripe retry). Acknowledge without re-notifying.
        logger.info("Duplicate Stripe event %s ignored", stripe_event_id)
        return Response(content="ok (duplicate)", status_code=200)

    # 5 & 6: forward to Discord and record the outcome. A Discord failure must
    # not lose the Stripe event nor cause Stripe to retry forever.
    try:
        send_notification(settings.discord_webhook_url, event_dict)
        db.mark_discord_result(conn, stripe_event_id=stripe_event_id, success=True)
    except httpx.HTTPError as exc:
        logger.warning("Discord delivery failed for %s: %s", stripe_event_id, exc)
        db.mark_discord_result(
            conn,
            stripe_event_id=stripe_event_id,
            success=False,
            error=str(exc),
        )

    # 7: always acknowledge verified events.
    return Response(content="ok", status_code=200)
