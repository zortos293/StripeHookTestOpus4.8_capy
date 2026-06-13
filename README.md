# Stripe → Discord Webhook Service

A small [FastAPI](https://fastapi.tiangolo.com/) service that receives Stripe
webhook events, verifies Stripe's signature, persists every event to SQLite, and
forwards a readable notification to a Discord webhook.

## Features

- Single endpoint: `POST /stripe/webhook`
- Verifies the `Stripe-Signature` header using the official Stripe Python SDK
  before doing anything else.
- Persists every verified event to SQLite (event id, type, created timestamp,
  full JSON payload, Discord delivery status, processing timestamps).
- Idempotent: the Stripe event id is the primary key, so retries never create
  duplicate rows.
- Forwards each event to Discord as a compact embed (event type, event id,
  object type, created time, and key amount/customer/payment fields when
  present).
- If Discord is down the Stripe event is still saved and the endpoint returns
  `200` so Stripe stops retrying — the failure is recorded on the row.

## Configuration

The service is configured entirely through environment variables:

| Variable                | Required | Default            | Description                                   |
| ----------------------- | -------- | ------------------ | --------------------------------------------- |
| `STRIPE_WEBHOOK_SECRET` | yes      | —                  | Signing secret from the Stripe dashboard/CLI. |
| `DISCORD_WEBHOOK_URL`   | yes      | —                  | Discord channel webhook URL.                  |
| `DATABASE_PATH`         | no       | `stripe_events.db` | Path to the SQLite database file.             |

Copy `.env.example` to `.env` and fill in the values, or export them in your
shell.

## Running locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export STRIPE_WEBHOOK_SECRET=whsec_...
export DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...

uvicorn app.main:app --reload --port 8000
```

## Testing with the Stripe CLI

```bash
# Forward live test events to the local server. The CLI prints a whsec_...
# signing secret — use it as STRIPE_WEBHOOK_SECRET.
stripe listen --forward-to localhost:8000/stripe/webhook

# In another terminal:
stripe trigger payment_intent.succeeded
stripe trigger payment_intent.payment_failed
```

Then verify:

- Invalid Stripe signatures are rejected with `400`.
- Valid events are saved to SQLite (`sqlite3 stripe_events.db 'select * from events;'`).
- Duplicate Stripe event ids do not create duplicate rows.
- Discord receives a message for each valid event.
- A Discord failure is recorded (`discord_status = failed`) without losing the
  Stripe event.

## Automated tests

```bash
pip install -r requirements-dev.txt
pytest
```
