"""Build and send compact Discord notifications for Stripe events."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

# Discord rejects requests that take too long; keep the timeout short so a slow
# Discord never blocks the webhook response to Stripe for long.
_TIMEOUT = httpx.Timeout(10.0)

# A small set of currencies whose amounts are NOT in minor units (no cents).
# Stripe reports these "zero-decimal" currencies as whole units.
_ZERO_DECIMAL_CURRENCIES = {
    "bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf",
    "ugx", "vnd", "vuv", "xaf", "xof", "xpf",
}


def _format_amount(amount: Optional[int], currency: Optional[str]) -> Optional[str]:
    if amount is None or currency is None:
        return None
    cur = currency.lower()
    if cur in _ZERO_DECIMAL_CURRENCIES:
        value = f"{amount:,}"
    else:
        value = f"{amount / 100:,.2f}"
    return f"{value} {currency.upper()}"


def _format_created(created: Optional[int]) -> Optional[str]:
    if created is None:
        return None
    return datetime.fromtimestamp(created, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def _add_field(fields: List[Dict[str, Any]], name: str, value: Any) -> None:
    if value in (None, ""):
        return
    fields.append({"name": name, "value": str(value), "inline": True})


def build_embed(event: Dict[str, Any]) -> Dict[str, Any]:
    """Build a compact Discord embed describing a Stripe event."""

    data_object: Dict[str, Any] = (
        event.get("data", {}).get("object", {}) if isinstance(event.get("data"), dict) else {}
    )
    object_type = data_object.get("object")

    fields: List[Dict[str, Any]] = []
    _add_field(fields, "Event ID", event.get("id"))
    _add_field(fields, "Object", object_type)
    _add_field(fields, "Created", _format_created(event.get("created")))

    amount = (
        data_object.get("amount")
        or data_object.get("amount_paid")
        or data_object.get("amount_total")
        or data_object.get("amount_due")
    )
    _add_field(fields, "Amount", _format_amount(amount, data_object.get("currency")))

    _add_field(
        fields,
        "Customer",
        data_object.get("customer") or data_object.get("customer_email"),
    )
    _add_field(fields, "Status", data_object.get("status"))
    _add_field(fields, "Payment Method", data_object.get("payment_method"))

    event_type = event.get("type", "stripe.event")
    return {
        "title": f"Stripe: {event_type}",
        "fields": fields,
    }


def build_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    """Build the full Discord webhook JSON payload for an event."""

    return {
        "content": f"Stripe event `{event.get('type', 'unknown')}`",
        "embeds": [build_embed(event)],
    }


def send_notification(
    webhook_url: str,
    event: Dict[str, Any],
    *,
    client: Optional[httpx.Client] = None,
) -> None:
    """Send a Discord notification for a Stripe event.

    Raises ``httpx.HTTPError`` (or subclasses) on transport failure or a
    non-2xx response so the caller can record the failure.
    """

    payload = build_payload(event)
    owns_client = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        resp = client.post(webhook_url, json=payload)
        resp.raise_for_status()
    finally:
        if owns_client:
            client.close()
