"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Runtime configuration sourced from the environment."""

    stripe_webhook_secret: str
    discord_webhook_url: str
    database_path: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            stripe_webhook_secret=os.getenv("STRIPE_WEBHOOK_SECRET", ""),
            discord_webhook_url=os.getenv("DISCORD_WEBHOOK_URL", ""),
            database_path=os.getenv("DATABASE_PATH", "stripe_events.db"),
        )


def get_settings() -> Settings:
    """Return settings read fresh from the environment.

    Read at call time (rather than import time) so tests can patch the
    environment before the app starts.
    """

    return Settings.from_env()
