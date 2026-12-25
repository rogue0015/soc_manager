"""X through `rettiwt-api`, an unofficial Node library. Off unless X_UNOFFICIAL=on.

It signs in as you with three browser cookies instead of X's API, so it needs no developer app,
Project or credit. The price: it breaks X's terms, and X can lock or suspend the account.

- Each request runs in its own Node process (x_worker/worker.mjs). Cookies go in through stdin,
  because command lines are visible to other programs.
- Text and pictures only: the library can't wait for X to process a video.
- Nothing runs in the background: replies are only read when the Replies tab asks.
See docs/decisions/0016-unofficial-x.md.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .base import (
    AccountProfile, AccountStatus, Comment, Connector, Conversation, Credential, PostExtras, PublishError,
    PublishResult, Publisher, save_tokens,
)

FOLDER = Path(__file__).with_name("x_worker")
MARK = "SM-RESULT "
TIMEOUT = 120
RAW_LIMIT = 280
COOKIES = {"auth_token": "X_COOKIE_AUTH_TOKEN", "ct0": "X_COOKIE_CT0", "twid": "X_COOKIE_TWID"}
INSTALL = ("The unofficial X library isn't installed. It needs Node.js 22.21 or newer; then run: "
           "npm ci --ignore-scripts --prefix backend/app/platforms/x_worker")
LOOK_FIRST = "Check your X profile before retrying: the post may have gone out."
CONNECTOR = Connector(
    auth="Unofficial: signs in as you with browser cookies",
    portal_url="https://x.com/",
    credentials=(
        Credential("X_COOKIE_AUTH_TOKEN", "auth_token cookie"),
        Credential("X_COOKIE_CT0", "ct0 cookie"),
        Credential("X_COOKIE_TWID", "twid cookie"),
    ),
    built=True,
    note="Not X's official API: it breaks their terms and the account can be locked or suspended. "
         "Use a spare account.",
)


def find_node() -> str | None:
    """Node from the PATH, or from its usual folders on Windows when it isn't on the PATH."""
    if found := shutil.which("node"):
        return found
    for base in (os.environ.get("LOCALAPPDATA", "") + r"\Programs\nodejs", os.environ.get("PROGRAMFILES", "") + r"\nodejs"):
        if (path := Path(base) / "node.exe").is_file():
            return str(path)
    return None


def installed() -> bool:
    return find_node() is not None and (FOLDER / "node_modules" / "rettiwt-api").is_dir()


def _web_url(tweet_id: str) -> str:
    return f"https://x.com/i/web/status/{tweet_id}"


class XUnofficialPublisher(Publisher):
    reads_comments = True
    can_reply = True

    def __init__(self, secrets: dict[str, str], run: Callable[..., Any] = subprocess.run,
                 installed: Callable[[], bool] = installed):
        missing = [key for key in COOKIES.values() if not secrets.get(key)]
        if missing:
            raise ValueError(f"Missing X cookies: {', '.join(missing)}")
        self._secrets = secrets
        self._run = run
        self._installed = installed
        self._me: dict[str, Any] | None = None
        self._lock = threading.Lock()   # one request at a time, like a person

    def _ask(self, action: str, sends: bool = False, **job: Any) -> Any:
        """Run one action in the worker. `sends`: it posts something, so an unclear end needs a look first."""
        if not self._installed():
            raise PublishError(INSTALL)
        look = f" {LOOK_FIRST}" if sends else ""
        job = {"action": action, "cookies": {name: self._secrets[key] for name, key in COOKIES.items()}, **job}
        with self._lock:
            try:
                done = self._run([find_node() or "node", str(FOLDER / "worker.mjs")], input=json.dumps(job),
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired as exc:
                raise PublishError(f"X took too long to answer.{look}") from exc
            except OSError as exc:
                raise PublishError(f"Couldn't start the X connection ({type(exc).__name__}).") from exc
        line = next((l for l in reversed((done.stdout or "").splitlines()) if l.startswith(MARK)), None)
        if line is None:
            raise PublishError(f"The X connection stopped early.{look}")
        result = json.loads(line[len(MARK):])
        if not result["ok"]:
            raise PublishError(self._explain(result, look))
        if result.get("ct0"):
            values = {COOKIES["ct0"]: result["ct0"]}
            self._secrets.update(values)
            save_tokens(values)
        return result["value"]

    def _explain(self, result: dict[str, Any], look: str) -> str:
        status, error = result.get("status"), result.get("error") or "no reason given"
        if status in (401, 403):
            self._me = None
            return (f"X refused the cookies or this action ({error}). Open x.com and clear any security check. If you "
                    "were signed out, sign in and copy new cookies into the env file, then restart the app.")
        if status == 429:
            return "X is limiting this account. Leave it alone for a few hours before trying again."
        return f"X refused this: {error}.{look if status is None else ''}"

    def _send(self, text: str, **job: Any) -> dict[str, Any]:
        # X counts a link as 23 characters, but the library switches to X's paid long posts by raw length.
        if len(text.encode("utf-16-le")) // 2 > RAW_LIMIT:
            raise PublishError(f"The unofficial X connection takes up to {RAW_LIMIT} characters with links counted "
                               "in full. Shorten the text or the link.")
        sent = self._ask("post", sends=True, text=text, **job)
        if not sent["id"]:
            raise PublishError(f"X didn't confirm the post. {LOOK_FIRST}")
        return sent

    def publish(self, text: str, extras: PostExtras | None = None) -> PublishResult:
        image = extras.image if extras else None
        if image is None:
            sent = self._send(text)
        else:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                picture = Path(folder) / f"picture.{image.mime.split('/')[1]}"
                picture.write_bytes(image.data)
                sent = self._send(text, picture=str(picture), alt=image.alt)
        return PublishResult(external_id=sent["id"], external_url=_web_url(sent["id"]), warning=sent["warning"])

    def delete(self, external_id: str) -> None:
        if not self._ask("delete", id=external_id)["deleted"]:
            raise PublishError("X didn't delete the post.")

    def check(self) -> AccountStatus:
        """Asks X once; later checks reuse the answer, to keep requests few."""
        try:
            self._me = self._me or self._ask("me")
        except PublishError as exc:
            return AccountStatus(False, False, None, str(exc))
        return AccountStatus(True, True, f"@{self._me['username']}",
                             "Connected (unofficial). Text and pictures can be posted.")

    def profile(self) -> AccountProfile:
        self._me = me = self._ask("me")
        return AccountProfile(name=me["name"] or me["username"], handle=f"@{me['username']}",
                              url=f"https://x.com/{me['username']}", avatar=me["avatar"], followers=me["followers"],
                              following=me["following"], posts=me["posts"], bio=me["bio"])

    def conversations(self, limit: int = 10) -> list[Conversation]:
        return [
            Conversation(post_id=p["id"], text=p["text"], url=_web_url(p["id"]), at=p["at"], comments=tuple(
                Comment(id=c["id"], author=f"@{c['author']}", text=c["text"], at=c["at"], url=_web_url(c["id"]),
                        mine=c["mine"], reply_to=c["reply_to"] if c["reply_to"] != p["id"] else None)
                for c in p["comments"]))
            for p in self._ask("conversations", limit=limit) if p["comments"]]

    def reply(self, post_id: str, comment_id: str, text: str) -> None:
        self._send(text, reply_to=comment_id)
