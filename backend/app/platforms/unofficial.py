"""The switch between a platform's official adapter and an unofficial one.

INSTAGRAM_UNOFFICIAL=on, TIKTOK_UNOFFICIAL=on and X_UNOFFICIAL=on in the env file pick the adapters
that sign in as you with browser cookies. Anything else (or nothing) keeps the official ones. The libraries are
optional (requirements-unofficial.txt; x_worker/package.json for X) and only imported when used.
"""

from __future__ import annotations

from . import instagram_unofficial, tiktok_unofficial, x_unofficial
from .base import Connector, Publisher

SWITCHES = {"instagram": "INSTAGRAM_UNOFFICIAL", "tiktok": "TIKTOK_UNOFFICIAL", "x": "X_UNOFFICIAL"}
ADAPTERS: dict[str, type[Publisher]] = {
    "instagram": instagram_unofficial.InstagramUnofficialPublisher,
    "tiktok": tiktok_unofficial.TikTokUnofficialPublisher,
    "x": x_unofficial.XUnofficialPublisher,
}
CONNECTORS: dict[str, Connector] = {
    "instagram": instagram_unofficial.CONNECTOR, "tiktok": tiktok_unofficial.CONNECTOR,
    "x": x_unofficial.CONNECTOR,
}
# What changes in PlatformInfo.features. "needs_media": every post needs a picture or a video.
FEATURES: dict[str, tuple[str, ...]] = {"instagram": ("image", "video", "needs_media", "delete"), "x": ("image", "delete")}


def enabled(platform: str, secrets: dict[str, str]) -> bool:
    return secrets.get(SWITCHES.get(platform, ""), "").strip().lower() in ("on", "1", "true", "yes")
