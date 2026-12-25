"""TikTok through `tiktok-uploader`, an unofficial library. Off unless TIKTOK_UNOFFICIAL=on.

It opens Google Chrome on this computer, signed in with your session cookie
(TIKTOK_SESSION_ID), and fills in TikTok's own upload page. That needs no TikTok developer app
or audit, but it breaks TikTok's terms and the account can be locked or banned.

- Each upload runs in its own process (tiktok_worker.py): the browser driver can't be started
  twice in one process, and a stuck browser can be stopped without touching the app.
- It only uploads. TikTok doesn't report the new video's link or let this library read comments.
- If the upload page doesn't confirm, the video may still have gone out, so the message says to look first.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .base import AccountStatus, Connector, Credential, PostExtras, PublishError, PublishResult, Publisher

INSTALL = "The TikTok library isn't installed. Run: pip install -r requirements-unofficial.txt"
WORKER = Path(__file__).with_name("tiktok_worker.py")
MARK = "SM-RESULT "
UPLOAD_TIMEOUT = 15 * 60
PRIVACY = {"unlisted": "friends", "friends": "friends", "private": "only_you"}
LOOK_FIRST = "Check your TikTok profile before retrying: the video may have gone out."
CONNECTOR = Connector(
    auth="Unofficial: posts through Chrome on this computer with a browser session cookie",
    portal_url="https://www.tiktok.com/",
    credentials=(Credential("TIKTOK_SESSION_ID", "Session ID (sessionid cookie)"),),
    built=True,
    note="Not TikTok's official API: it breaks their terms and the account can be locked or banned. "
         "Use a spare account. A Chrome window opens for each upload; leave it alone until it closes.",
)


def installed() -> bool:
    return importlib.util.find_spec("tiktok_uploader") is not None


class TikTokUnofficialPublisher(Publisher):
    def __init__(self, secrets: dict[str, str], run: Callable[..., Any] = subprocess.run,
                 installed: Callable[[], bool] = installed):
        if not secrets.get("TIKTOK_SESSION_ID"):
            raise ValueError("Missing TIKTOK_SESSION_ID")
        self._secrets = secrets
        self._run = run
        self._installed = installed

    def publish(self, text: str, extras: PostExtras | None = None) -> PublishResult:
        video = extras.video if extras else None
        if video is None:
            raise PublishError("TikTok only posts videos. Attach a video to this post.")
        if not self._installed():
            raise PublishError(INSTALL)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            self._upload(video.named_copy(Path(folder)), text, PRIVACY.get(extras.privacy, "everyone"))
        return PublishResult(external_id="", external_url=None,
                             warning="Posted through TikTok's website, which doesn't give the app a link to the video.")

    def _upload(self, path: Path, text: str, visibility: str) -> None:
        # The session ID goes through stdin: command lines are visible to other programs.
        job = {"path": str(path), "description": text, "session_id": self._secrets["TIKTOK_SESSION_ID"],
               "visibility": visibility}
        try:
            done = self._run([sys.executable, str(WORKER)], input=json.dumps(job), capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=UPLOAD_TIMEOUT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise PublishError(f"The TikTok upload took too long and was stopped. {LOOK_FIRST}") from exc
        except OSError as exc:
            raise PublishError(f"Couldn't start the TikTok upload ({type(exc).__name__}).") from exc
        line = next((l for l in reversed((done.stdout or "").splitlines()) if l.startswith(MARK)), None)
        result = json.loads(line[len(MARK):]) if line else {"ok": False, "error": "the uploader stopped early"}
        if not result["ok"]:
            raise PublishError(f"TikTok's upload page didn't confirm the post ({result['error']}). {LOOK_FIRST}")

    def check(self) -> AccountStatus:
        """No request to TikTok: the session can only be tried by uploading."""
        if not self._installed():
            return AccountStatus(False, False, None, INSTALL)
        return AccountStatus(True, True, None, "Session ID saved (unofficial). It's only tested when you post a video.")
