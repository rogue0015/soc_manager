"""The Replies tab: comments on your recent posts, one platform at a time, and answering them.

Comments are read from the platform when the tab asks, whether or not the post was made with this
app, and kept in memory for 5 minutes. Nothing is stored in the database, nothing is read in the
background, and a reply is only sent when you press Reply. Platforms whose API doesn't share
comments get a link to the place where you can read them.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from ..platforms import PLATFORMS, PublishError, Publisher
from .activity import ActivityLog, snippet
from .errors import InvalidInput, NotFound

log = logging.getLogger(__name__)
KEEP = 300
ELSEWHERE = {
    "linkedin": ("https://www.linkedin.com/in/me/recent-activity/all/",
                 "LinkedIn doesn't let apps read comments on personal profiles."),
    "tiktok": ("https://www.tiktok.com/tiktokstudio/comment", "TikTok doesn't share comments with this app."),
    "instagram": ("https://www.instagram.com/", "This Instagram connection can't read comments."),
}


class ReplyService:
    def __init__(self, publishers: dict[str, Publisher], activity: ActivityLog,
                 clock: Callable[[], float] = time.monotonic):
        self.publishers = publishers   # the shared dict: a sign-in can replace an adapter
        self.activity = activity
        self.clock = clock
        self._cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    def sources(self) -> list[dict[str, Any]]:
        """Every connected platform: can its comments be read here, or where to read them instead."""
        out = []
        for pid in PLATFORMS:
            pub = self.publishers.get(pid)
            if pub is None:
                continue
            url, reason = (None, "") if pub.reads_comments else ELSEWHERE.get(pid, (None, "Comments aren't available."))
            out.append({"platform": pid, "reads": pub.reads_comments, "can_reply": pub.can_reply,
                        "open_url": url, "reason": reason})
        return out

    def _publisher(self, platform: str) -> Publisher:
        if platform not in PLATFORMS:
            raise NotFound(f"Unknown platform: {platform}")
        pub = self.publishers.get(platform)
        if pub is None:
            raise InvalidInput(f"{PLATFORMS[platform].name} isn't connected.")
        return pub

    def _ask(self, platform: str, action: Callable[[], Any]) -> Any:
        try:
            return action()
        except PublishError as exc:
            raise InvalidInput(str(exc)) from exc
        except Exception as exc:   # an unexpected answer from a platform is not a server crash
            log.exception("Replies on %s failed", platform)
            raise InvalidInput(f"{PLATFORMS[platform].name} sent something the app didn't expect. "
                               "Try again later.") from exc

    def conversations(self, platform: str, refresh: bool = False) -> list[dict[str, Any]]:
        """Your recent posts that other people commented on. Your own first comments alone do not count."""
        pub = self._publisher(platform)
        if not pub.reads_comments:
            raise InvalidInput(ELSEWHERE.get(platform, ("", "Comments aren't available."))[1])
        now = self.clock()
        with self._lock:
            cached = self._cache.get(platform)
        if cached and not refresh and now - cached[0] < KEEP:
            return cached[1]
        found = [asdict(c) for c in self._ask(platform, pub.conversations) if any(not k.mine for k in c.comments)]
        with self._lock:
            self._cache[platform] = (now, found)
        return found

    def reply(self, platform: str, post_id: str, comment_id: str, text: str) -> None:
        """Answer a comment. Public, right away."""
        pub, info = self._publisher(platform), PLATFORMS[platform]
        text = text.strip()
        if not text:
            raise InvalidInput("Write a reply first.")
        if not pub.can_reply:
            raise InvalidInput(f"{info.name} doesn't let apps answer comments.")
        if info.text_length(text) > info.char_limit:
            raise InvalidInput(f"{info.name} takes up to {info.char_limit} characters.")
        self._ask(platform, lambda: pub.reply(post_id, comment_id, text))
        with self._lock:
            self._cache.pop(platform, None)
        self.activity.record("replied", f"Replied {snippet(text)} on {info.name}.", platform=platform)
