"""End-to-end tests for the Stripe → Discord webhook service."""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import time
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

WEBHOOK_SECRET = "whsec_test_secret"
DISCORD_URL = "https://discord.test/webhook"


def _sign(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    """Build a valid Stripe-Signature header for a payload."""

    timestamp = timestamp or int(time.time())
    signed_payload = f"{timestamp}.{payload.decode()}".encode()
    signature = hmac.new(
        secret.encode(), signed_payload, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={signature}"


def _event(event_id: str = "evt_123", event_type: str = "payment_intent.succeeded") -> Dict[str, Any]:
    return {
        "id": event_id,
        "object": "event",
        "type": event_type,
        "created": 1700000000,
        "data": {
            "object": {
                "id": "pi_123",
                "object": "payment_intent",
                "amount": 1999,
                "currency": "usd",
                "customer": "cus_123",
                "status": "succeeded",
            }
        },
    }


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", DISCORD_URL)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "events.db"))

    # Import after env is set so the app picks up test config on startup.
    import importlib

    import app.main as main

    importlib.reload(main)

    sent: list[Dict[str, Any]] = []

    def fake_send(url: str, event: Dict[str, Any], **kwargs: Any) -> None:
        sent.append({"url": url, "event": event})

    monkeypatch.setattr(main, "send_notification", fake_send)

    with TestClient(main.app) as c:
        c.sent = sent  # type: ignore[attr-defined]
        c.db_path = str(tmp_path / "events.db")  # type: ignore[attr-defined]
        c.main = main  # type: ignore[attr-defined]
        yield c


def _rows(db_path: str) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM events").fetchall()
    finally:
        conn.close()


def test_missing_signature_rejected(client):
    resp = client.post("/stripe/webhook", content=json.dumps(_event()).encode())
    assert resp.status_code == 400


def test_invalid_signature_rejected(client):
    payload = json.dumps(_event()).encode()
    resp = client.post(
        "/stripe/webhook",
        content=payload,
        headers={"stripe-signature": "t=1,v1=deadbeef"},
    )
    assert resp.status_code == 400
    assert _rows(client.db_path) == []


def test_malformed_payload_rejected(client):
    payload = b"not-json"
    resp = client.post(
        "/stripe/webhook",
        content=payload,
        headers={"stripe-signature": _sign(payload, WEBHOOK_SECRET)},
    )
    assert resp.status_code == 400


def test_valid_event_saved_and_forwarded(client):
    payload = json.dumps(_event()).encode()
    resp = client.post(
        "/stripe/webhook",
        content=payload,
        headers={"stripe-signature": _sign(payload, WEBHOOK_SECRET)},
    )
    assert resp.status_code == 200

    rows = _rows(client.db_path)
    assert len(rows) == 1
    assert rows[0]["stripe_event_id"] == "evt_123"
    assert rows[0]["event_type"] == "payment_intent.succeeded"
    assert rows[0]["object_type"] == "payment_intent"
    assert rows[0]["discord_status"] == "sent"

    assert len(client.sent) == 1
    assert client.sent[0]["url"] == DISCORD_URL


def test_duplicate_event_not_duplicated(client):
    payload = json.dumps(_event()).encode()
    headers = {"stripe-signature": _sign(payload, WEBHOOK_SECRET)}

    first = client.post("/stripe/webhook", content=payload, headers=headers)
    # Re-sign to mimic a genuine Stripe retry (new timestamp/signature).
    headers2 = {"stripe-signature": _sign(payload, WEBHOOK_SECRET)}
    second = client.post("/stripe/webhook", content=payload, headers=headers2)

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(_rows(client.db_path)) == 1
    # Discord notified only once, on first delivery.
    assert len(client.sent) == 1


def test_discord_failure_recorded_but_event_saved(client, monkeypatch):
    import httpx

    def boom(url: str, event: Dict[str, Any], **kwargs: Any) -> None:
        raise httpx.ConnectError("discord down")

    monkeypatch.setattr(client.main, "send_notification", boom)

    payload = json.dumps(_event(event_id="evt_fail")).encode()
    resp = client.post(
        "/stripe/webhook",
        content=payload,
        headers={"stripe-signature": _sign(payload, WEBHOOK_SECRET)},
    )

    # Stripe still gets a 200 so it stops retrying.
    assert resp.status_code == 200
    rows = _rows(client.db_path)
    assert len(rows) == 1
    assert rows[0]["discord_status"] == "failed"
    assert "discord down" in rows[0]["discord_error"]
