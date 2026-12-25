"""The optional unofficial Instagram, TikTok and X adapters. The libraries are replaced by fakes, so
these tests pass without them installed and never contact any platform."""

from __future__ import annotations

import io
import json
import logging
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.platforms import (
    PLATFORMS, ImageFile, PostExtras, PublishError, VideoFile, build_publisher, set_features, tiktok, unofficial,
)
from backend.app.platforms import instagram_unofficial as ig
from backend.app.platforms import tiktok_unofficial as tt
from backend.app.platforms import tiktok_worker
from backend.app.platforms import x_unofficial as xu
from backend.app.platforms.base import set_token_saver
from backend.app.platforms.connectors import connector_report
from backend.app.timeutil import now_utc

IG = {"INSTAGRAM_UNOFFICIAL": "on", "INSTAGRAM_SESSION_ID": "123%3Asecret"}
TT = {"TIKTOK_UNOFFICIAL": "on", "TIKTOK_SESSION_ID": "tt-secret"}


@pytest.fixture(autouse=True)
def restore():
    yield
    set_features({})
    set_token_saver(lambda values: None)


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "abc123"   # the library stores files without an extension
    path.write_bytes(b"video")
    return VideoFile(str(path), "video/mp4", 5)


class ChallengeRequired(Exception):
    pass


class LoginRequired(Exception):
    pass


class FakeInstagram:
    username, user_id = "spare", 123

    def __init__(self, settings):
        self.settings, self.logins, self.uploads, self.comments = settings, 0, [], []
        self.fail: Exception | None = None

    def login_by_sessionid(self, session_id):
        self.logins += 1
        if self.fail:
            self.handle_exception(self, self.fail)

    def account_info(self):
        if self.settings.get("dead"):
            raise LoginRequired("login_required")

    def get_settings(self):
        return {"uuids": {"phone_id": "p"}, "device_settings": {}, "user_agent": "ua", "cookies": {"sessionid": "secret"}}

    def photo_upload(self, path, caption):
        self.uploads.append(("photo", path.suffix, path.read_bytes()[:2], caption))
        return NS(id="9_123", code="AbC")

    def clip_upload(self, path, caption, thumbnail):
        self.uploads.append(("clip", path.name, thumbnail.name, caption))
        return NS(id="8_123", code="ReEl")

    def user_medias(self, user_id, amount):
        at = datetime(2026, 12, 1, tzinfo=timezone.utc)
        return [NS(id="9_123", code="AbC", caption_text="Hi", taken_at=at, comment_count=1),
                NS(id="7_123", code="Zzz", caption_text="Quiet", taken_at=at, comment_count=0)]

    def media_comments(self, media_id, amount):
        return [NS(pk="55", text="Nice", user=NS(pk="7", username="ann"), created_at_utc=None, replied_to_comment_id=None)]

    def media_comment(self, media_id, text, replied_to_comment_id):
        self.comments.append((media_id, text, replied_to_comment_id))


def instagram(secrets=None):
    made = []

    def new(settings):
        made.append(FakeInstagram(settings))
        return made[-1]
    pub = ig.InstagramUnofficialPublisher(secrets or dict(IG), new_client=new, cover=lambda v, out: out)
    return pub, made


# ---- the switch ----

def test_official_adapters_stay_unless_switched_on():
    official = {"TIKTOK_CLIENT_KEY": "k", "TIKTOK_CLIENT_SECRET": "s", "TIKTOK_REFRESH_TOKEN": "r"}
    assert isinstance(build_publisher("tiktok", {**official, "TIKTOK_SESSION_ID": "x"}), tiktok.TikTokPublisher)
    assert isinstance(build_publisher("tiktok", {**official, **TT}), tt.TikTokUnofficialPublisher)
    assert build_publisher("instagram", {"INSTAGRAM_UNOFFICIAL": "on"}) is None
    assert not unofficial.enabled("linkedin", {"LINKEDIN_UNOFFICIAL": "on"}) and not unofficial.enabled("instagram", {})


def test_instagram_takes_pictures_only_when_unofficial():
    set_features(IG)
    assert "image" in PLATFORMS["instagram"].features and "video_only" not in PLATFORMS["instagram"].features
    set_features({})
    assert PLATFORMS["instagram"].features == ("video", "video_only")


def test_the_card_warns_and_asks_for_the_cookie_not_a_sign_in():
    uris = {"instagram": "http://localhost:8000/api/connect/instagram/callback"}
    card = next(c for c in connector_report(PLATFORMS, {"INSTAGRAM_UNOFFICIAL": "on"}, {}, now_utc(), uris)
                if c["platform"] == "instagram")
    assert card["state"] == "needs_keys" and "banned" in card["note"]
    assert card["sign_in_url"] is None and card["redirect_uri"] is None


def test_a_post_without_media_is_refused_when_planned(app, tmp_path):
    settings = replace(app.state.settings, db_path=tmp_path / "u.db", secrets=dict(IG))
    with TestClient(create_app(settings, publishers={})) as c:
        r = c.post("/api/posts", json={"body": "hi", "scheduled_at": "2030-01-01T09:00:00Z", "platforms": ["instagram"]})
    assert r.status_code == 422 and "needs a picture or a video" in r.json()["detail"]


# ---- Instagram ----

def test_instagram_signs_in_once_and_remembers_the_device_without_the_cookie():
    saved = {}
    set_token_saver(saved.update)
    pub, made = instagram()
    assert made == []                       # nothing contacts Instagram when the app starts
    assert pub.check().account == "@spare" and pub.check().can_post
    assert len(made) == 1 and made[0].logins == 1
    assert json.loads(saved["INSTAGRAM_DEVICE"])["user_agent"] == "ua" and "secret" not in saved["INSTAGRAM_DEVICE"]
    again, clients = instagram({**IG, **saved})
    again.check()
    assert clients[0].settings["uuids"] == {"phone_id": "p"}


def test_instagram_posts_pictures_and_reels(video):
    Image = pytest.importorskip("PIL.Image")
    import io
    png = io.BytesIO()
    Image.new("RGBA", (4, 4)).save(png, "PNG")
    pub, made = instagram()
    photo = pub.publish("Hi", PostExtras(image=ImageFile(png.getvalue(), "image/png")))
    assert photo.external_url == "https://www.instagram.com/p/AbC/"
    reel = pub.publish("Clip", PostExtras(video=video))
    assert reel.external_url == "https://www.instagram.com/reel/ReEl/"
    assert made[0].uploads == [("photo", ".jpg", b"\xff\xd8", "Hi"), ("clip", "video.mp4", "picture.jpg", "Clip")]
    with pytest.raises(PublishError, match="picture or a video"):
        pub.publish("text only")


def test_instagram_comments_and_reply():
    pub, made = instagram()
    [talk] = pub.conversations()
    assert talk.post_id == "9_123" and talk.comments[0].author == "@ann" and not talk.comments[0].mine
    pub.reply("9_123", "55", "Thanks")
    assert made[0].comments == [("9_123", "Thanks", 55)]


def test_instagram_security_check_stops_and_explains():
    pub, _ = instagram()

    def new(settings):
        client = FakeInstagram(settings)
        client.fail = ChallengeRequired("challenge")
        return client
    pub._new_client = new
    status = pub.check()
    assert not status.connected and "security check" in status.message


def test_instagram_dead_session_is_noticed_even_when_the_name_lookup_works():
    pub, _ = instagram({**IG, "INSTAGRAM_DEVICE": json.dumps({"dead": True})})
    status = pub.check()
    assert not status.connected and "didn't accept the session ID" in status.message


# ---- TikTok ----

def tiktok_pub(result, seen):
    def run(cmd, **kwargs):
        seen.update(cmd=cmd, job=json.loads(kwargs["input"]))
        if isinstance(result, Exception):
            raise result
        return NS(stdout=f"library noise\n{result}\n")
    return tt.TikTokUnofficialPublisher(dict(TT), run=run, installed=lambda: True)


def test_tiktok_upload_keeps_the_cookie_off_the_command_line(video):
    seen = {}
    result = tiktok_pub('SM-RESULT {"ok": true, "error": ""}', seen).publish("Hi", PostExtras(video=video, privacy="private"))
    assert result.external_url is None and result.warning
    assert not any("tt-secret" in part for part in seen["cmd"])
    assert seen["job"]["visibility"] == "only_you" and seen["job"]["path"].endswith("video.mp4")


@pytest.mark.parametrize("result", ['SM-RESULT {"ok": false, "error": "no button"}', "crashed",
                                    subprocess.TimeoutExpired("x", 1)])
def test_tiktok_uncertain_uploads_say_to_look_first(video, result):
    with pytest.raises(PublishError, match="before retrying"):
        tiktok_pub(result, {}).publish("Hi", PostExtras(video=video))


def test_tiktok_cookie_names_its_site_or_the_browser_refuses_it(monkeypatch, capsys):
    seen = {}

    class FakeUploader:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def upload_video(self, path, description, visibility):
            return True

    monkeypatch.setitem(sys.modules, "tiktok_uploader", NS(logger=logging.getLogger("fake-tiktok")))
    monkeypatch.setitem(sys.modules, "tiktok_uploader.upload", NS(TikTokUploader=FakeUploader))
    job = {"path": "v.mp4", "description": "Hi", "session_id": "tt-secret", "visibility": "everyone"}
    monkeypatch.setattr(sys, "stdin", NS(buffer=io.BytesIO(json.dumps(job).encode())))
    tiktok_worker.main()
    [cookie] = seen["cookies_list"]
    assert cookie == {"name": "sessionid", "value": "tt-secret", "domain": ".tiktok.com", "path": "/"}
    assert "sessionid" not in seen
    out = capsys.readouterr().out
    assert 'SM-RESULT {"ok": true' in out and "tt-secret" not in out


def test_tiktok_missing_library_is_explained(video):
    pub = tt.TikTokUnofficialPublisher(dict(TT), installed=lambda: False)
    assert "requirements-unofficial.txt" in pub.check().message
    with pytest.raises(PublishError, match="requirements-unofficial.txt"):
        pub.publish("Hi", PostExtras(video=video))


# ---- X ----

XC = {"X_UNOFFICIAL": "on", "X_COOKIE_AUTH_TOKEN": "auth-secret", "X_COOKIE_CT0": "ct0-secret", "X_COOKIE_TWID": "u%3D1"}


def x_pub(answer, seen, secrets=None):
    def run(cmd, **kwargs):
        seen.append((cmd, json.loads(kwargs["input"])))
        if isinstance(answer, Exception):
            raise answer
        return NS(stdout=answer if isinstance(answer, str) else "SM-RESULT " + json.dumps(answer))
    return xu.XUnofficialPublisher(secrets if secrets is not None else dict(XC), run=run, installed=lambda: True)


def test_x_switch_needs_every_cookie_and_adds_pictures():
    assert isinstance(build_publisher("x", XC), xu.XUnofficialPublisher)
    assert build_publisher("x", {**XC, "X_COOKIE_CT0": ""}) is None
    set_features(XC)
    assert PLATFORMS["x"].features == ("image", "delete")


def test_x_posts_and_keeps_cookies_off_the_command_line():
    seen = []
    pub = x_pub({"ok": True, "value": {"id": "9", "warning": None}, "ct0": None}, seen)
    assert pub.publish("Hi").external_url == "https://x.com/i/web/status/9"
    pub.publish("Pic", PostExtras(image=ImageFile(b"png", "image/png", "A cat")))
    pub.reply("1", "5", "Thanks")
    assert not any("secret" in part for cmd, _ in seen for part in cmd)
    assert seen[1][1]["picture"].endswith("picture.png") and seen[1][1]["alt"] == "A cat"
    assert seen[2][1]["reply_to"] == "5"


def test_x_saves_a_renewed_cookie():
    saved, secrets = {}, dict(XC)
    set_token_saver(saved.update)
    x_pub({"ok": True, "value": {"deleted": True}, "ct0": "new"}, [], secrets).delete("9")
    assert saved == {"X_COOKIE_CT0": "new"} and secrets["X_COOKIE_CT0"] == "new"


def test_x_long_raw_text_is_refused_before_sending():
    seen = []
    with pytest.raises(PublishError, match="280"):
        x_pub({}, seen).publish("https://a.test/" + "a" * 280)
    assert seen == []


@pytest.mark.parametrize("answer", ["crashed", subprocess.TimeoutExpired("x", 1),
                                    {"ok": True, "value": {"id": None, "warning": None}},
                                    {"ok": False, "status": None, "error": "socket hang up"}])
def test_x_uncertain_posts_say_to_look_first(answer):
    with pytest.raises(PublishError, match="before retrying"):
        x_pub(answer, []).publish("Hi")


def test_x_refused_cookies_and_limits_are_explained():
    assert "new cookies" in x_pub({"ok": False, "status": 401, "error": "no"}, []).check().message
    assert "limiting" in x_pub({"ok": False, "status": 429, "error": "no"}, []).check().message


def test_x_check_asks_once():
    seen = []
    me = {"username": "spare", "name": "S", "bio": "", "avatar": None, "followers": 1, "following": 2, "posts": 3}
    pub = x_pub({"ok": True, "value": me, "ct0": None}, seen)
    assert pub.check().account == "@spare" and pub.check().can_post and len(seen) == 1


def test_x_conversations():
    post = {"id": "1", "text": "Post", "at": None, "comments": [
        {"id": "2", "author": "ann", "text": "Hi", "at": None, "mine": False, "reply_to": "1"},
        {"id": "3", "author": "spare", "text": "Thanks", "at": None, "mine": True, "reply_to": "2"}]}
    [talk] = x_pub({"ok": True, "value": [post, {**post, "id": "8", "comments": []}], "ct0": None}, []).conversations()
    assert [(c.author, c.mine, c.reply_to) for c in talk.comments] == [("@ann", False, None), ("@spare", True, "2")]
