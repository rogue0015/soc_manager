"""Instagram through `instagrapi`, an unofficial library. Off unless INSTAGRAM_UNOFFICIAL=on.

It signs in as you with your browser's session cookie (INSTAGRAM_SESSION_ID) instead of using
Meta's API, so it needs no Meta app or review, and can post pictures and read comments. The
price: it breaks Instagram's terms, and Instagram can lock or ban the account. Use a spare one.

- Nothing runs in the background: it signs in on first use, and comments are only read when
  you open or refresh the Replies tab.
- The device details instagrapi makes up are kept (INSTAGRAM_DEVICE), so a restart isn't a
  "new phone" to Instagram.
- If Instagram asks for a security check, the app stops and says so. It never answers one.
"""

from __future__ import annotations

import io
import json
import logging
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .base import (
    AccountProfile, AccountStatus, Comment, Connector, Conversation, Credential, ImageFile, PostExtras, PublishError,
    PublishResult, Publisher, save_tokens,
)

log = logging.getLogger(__name__)
INSTALL = "The Instagram library isn't installed. Run: pip install -r requirements-unofficial.txt"
COMMENTS_PER_POST = 20
DEVICE_KEYS = ("uuids", "device_settings", "user_agent")
CONNECTOR = Connector(
    auth="Unofficial: signs in as you with a browser session cookie",
    portal_url="https://www.instagram.com/",
    credentials=(Credential("INSTAGRAM_SESSION_ID", "Session ID (sessionid cookie)"),),
    built=True,
    note="Not Instagram's official API: it breaks their terms and the account can be locked or banned. "
         "Use a spare account.",
)
# instagrapi exception names that mean "this session is no use until you act in Instagram itself"
SIGN_IN_PROBLEMS = {"LoginRequired", "ClientLoginRequired", "ClientUnauthorizedError", "ReloginAttemptExceeded"}
CHECK_PROBLEMS = {"ChallengeRequired", "ChallengeError", "CaptchaChallengeRequired", "CheckpointRequired",
                  "SelectContactPointRecoveryForm", "RecaptchaChallengeForm", "ConsentRequired"}
SLOW_DOWN = {"PleaseWaitFewMinutes", "FeedbackRequired", "RateLimitError", "ClientThrottledError", "SentryBlock"}


def _new_client(settings: dict[str, Any]) -> Any:
    try:
        from instagrapi import Client
    except ImportError as exc:
        raise PublishError(INSTALL) from exc
    return Client(settings=settings)


def _explain(exc: Exception) -> str:
    name = type(exc).__name__
    if name in CHECK_PROBLEMS:
        return ("Instagram wants a security check. Open Instagram in your browser, finish the check, "
                "then copy the new session ID into the env file and restart the app.")
    if name in SIGN_IN_PROBLEMS or isinstance(exc, AssertionError):
        return ("Instagram didn't accept the session ID. Sign in to Instagram in your browser, copy the "
                "sessionid cookie into the env file as INSTAGRAM_SESSION_ID, then restart the app.")
    if name in SLOW_DOWN:
        return "Instagram is limiting this account. Leave it alone for a few hours before trying again."
    return f"Instagram refused this ({name}): {str(exc)[:200] or 'no reason given'}"


def video_cover(video_path: str, out: Path) -> Path:
    """The video's first clear frame as a JPEG: Instagram needs a cover with every Reel."""
    try:
        import imageio_ffmpeg
    except ImportError as exc:
        raise PublishError(INSTALL) from exc
    for at in ("0.5", "0"):   # very short videos have no frame at half a second
        try:
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", at, "-i", video_path,
                            "-frames:v", "1", "-q:v", "2", str(out)], capture_output=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PublishError(f"Couldn't make a cover picture for the video ({type(exc).__name__}).") from exc
        if out.exists() and out.stat().st_size:
            return out
    raise PublishError("Couldn't make a cover picture for the video. Check that it plays.")


def save_jpeg(image: ImageFile, out: Path) -> Path:
    from PIL import Image   # comes with instagrapi
    with Image.open(io.BytesIO(image.data)) as picture:
        picture.convert("RGB").save(out, "JPEG", quality=95)
    return out


class InstagramUnofficialPublisher(Publisher):
    reads_comments = True
    can_reply = True

    def __init__(self, secrets: dict[str, str], new_client: Callable[[dict[str, Any]], Any] = _new_client,
                 cover: Callable[[str, Path], Path] = video_cover):
        if not secrets.get("INSTAGRAM_SESSION_ID"):
            raise ValueError("Missing INSTAGRAM_SESSION_ID")
        self._secrets = secrets
        self._new_client = new_client
        self._cover = cover
        self._client: Any = None
        self._lock = threading.RLock()   # the library's client isn't safe to share between threads

    def _device(self) -> dict[str, Any]:
        try:
            saved = json.loads(self._secrets.get("INSTAGRAM_DEVICE") or "{}")
        except ValueError:
            return {}
        return saved if isinstance(saved, dict) else {}

    def _signed_in(self) -> Any:
        if self._client is None:
            device = self._device()
            client = self._new_client(device)
            client.delay_range = [1, 3]

            def stop(_client: Any, exc: Exception) -> None:
                raise exc   # otherwise the library tries to answer security checks, and waits for typed codes
            client.handle_exception = stop
            client.with_challenge_flow = False
            client.login_by_sessionid(self._secrets["INSTAGRAM_SESSION_ID"])
            client.account_info()   # owner only: the call above can pass on a public lookup with a dead session
            if not device:
                settings = client.get_settings()
                save_tokens({"INSTAGRAM_DEVICE": json.dumps({k: settings.get(k) for k in DEVICE_KEYS})})
            self._client = client
        return self._client

    def _do(self, action: Callable[[Any], Any]) -> Any:
        """Run `action(client)` signed in, turning the library's many errors into one kind."""
        with self._lock:
            try:
                return action(self._signed_in())
            except PublishError:
                raise
            except Exception as exc:
                log.warning("Instagram (unofficial) failed: %s", type(exc).__name__)
                if type(exc).__name__ in SIGN_IN_PROBLEMS | CHECK_PROBLEMS:
                    self._client = None
                raise PublishError(_explain(exc)) from exc

    def publish(self, text: str, extras: PostExtras | None = None) -> PublishResult:
        video, image = (extras.video, extras.image) if extras else (None, None)
        if video is None and image is None:
            raise PublishError("Instagram posts need a picture or a video. Attach one to this post.")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            picture = Path(folder) / "picture.jpg"
            if video:
                clip = video.named_copy(Path(folder))
                self._cover(str(clip), picture)
                media = self._do(lambda c: c.clip_upload(clip, text, thumbnail=picture))
            else:
                save_jpeg(image, picture)
                media = self._do(lambda c: c.photo_upload(picture, text))
        return PublishResult(external_id=str(media.id),
                             external_url=f"https://www.instagram.com/{'reel' if video else 'p'}/{media.code}/")

    def delete(self, external_id: str) -> None:
        if not self._do(lambda c: c.media_delete(external_id)):
            raise PublishError("Instagram didn't delete the post.")

    def check(self) -> AccountStatus:
        """Signs in once; later checks reuse that, to keep requests to Instagram few."""
        try:
            username = self._do(lambda c: c.username)
        except PublishError as exc:
            return AccountStatus(False, False, None, str(exc))
        return AccountStatus(True, True, f"@{username}", "Connected (unofficial). Pictures and Reels can be posted.")

    def profile(self) -> AccountProfile:
        me = self._do(lambda c: c.user_info(str(c.user_id)))
        return AccountProfile(name=me.full_name or me.username, handle=f"@{me.username}",
                              url=f"https://www.instagram.com/{me.username}/", followers=me.follower_count,
                              following=me.following_count, posts=me.media_count, bio=me.biography or "",
                              avatar=str(me.profile_pic_url) if me.profile_pic_url else None)

    def conversations(self, limit: int = 10) -> list[Conversation]:
        def read(c: Any) -> list[Conversation]:
            mine = str(c.user_id)
            out = []
            for m in c.user_medias(mine, amount=limit):
                if not m.comment_count:
                    continue
                url = f"https://www.instagram.com/p/{m.code}/"
                comments = tuple(
                    Comment(id=str(k.pk), author=f"@{k.user.username}", text=k.text, url=url,
                            at=k.created_at_utc.isoformat() if k.created_at_utc else None,
                            mine=str(k.user.pk) == mine,
                            reply_to=str(k.replied_to_comment_id) if k.replied_to_comment_id else None)
                    for k in c.media_comments(m.id, amount=COMMENTS_PER_POST))
                if comments:
                    out.append(Conversation(post_id=str(m.id), text=m.caption_text or "", url=url,
                                            at=m.taken_at.isoformat() if m.taken_at else None, comments=comments))
            return out
        return self._do(read)

    def reply(self, post_id: str, comment_id: str, text: str) -> None:
        self._do(lambda c: c.media_comment(post_id, text, replied_to_comment_id=int(comment_id)))
