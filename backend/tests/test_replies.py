"""The Replies tab: reading comments and answering them. Fake platforms only; nothing is sent."""

from __future__ import annotations

import pytest

from backend.app.platforms import Comment, Conversation, PublishError, bluesky, devto, x, youtube
from backend.tests.conftest import FakePublisher


class Resp:
    def __init__(self, body, status=200):
        self._body, self.status_code, self.ok = body, status, status < 400
        self.text, self.content, self.headers = str(body), b"x", {}

    def json(self):
        return self._body


class Http:
    """Answers by the first URL fragment that matches, and keeps every call."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _answer(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        for fragment, body in self.routes:
            if fragment in url:
                return body if isinstance(body, Resp) else Resp(body)
        raise AssertionError(f"unexpected {method} {url}")

    def get(self, url, **kwargs):
        return self._answer("get", url, **kwargs)

    def post(self, url, **kwargs):
        return self._answer("post", url, **kwargs)


class Talker(FakePublisher):
    reads_comments = True
    can_reply = True

    def __init__(self):
        super().__init__()
        self.reads, self.replied = 0, []

    def conversations(self, limit=10):
        self.reads += 1
        if self.fail_with:
            raise PublishError(self.fail_with)
        return [Conversation("p1", "My post", "https://x.test/p1", None, (Comment("c1", "@ann", "Nice"),))]

    def reply(self, post_id, comment_id, text):
        self.replied.append((post_id, comment_id, text))


# ---- the service and its routes ----

def test_comments_are_kept_until_refreshed_or_answered(app, client):
    talker = app.state.publishers["x"] = Talker()
    first = client.get("/api/replies/x").json()
    assert first[0]["comments"][0]["text"] == "Nice"
    client.get("/api/replies/x")
    assert talker.reads == 1
    client.get("/api/replies/x?refresh=true")
    assert talker.reads == 2

    r = client.post("/api/replies/x", json={"post_id": "p1", "comment_id": "c1", "text": "  Thanks!  "})
    assert r.status_code == 204 and talker.replied == [("p1", "c1", "Thanks!")]
    client.get("/api/replies/x")
    assert talker.reads == 3
    assert client.get("/api/activity").json()[0]["kind"] == "replied"


def test_bad_replies_are_never_sent(app, client):
    talker = app.state.publishers["x"] = Talker()
    for text in ("   ", "a" * 281):
        assert client.post("/api/replies/x", json={"post_id": "p", "comment_id": "c", "text": text}).status_code == 422
    talker.can_reply = False
    assert client.post("/api/replies/x", json={"post_id": "p", "comment_id": "c", "text": "hi"}).status_code == 422
    assert talker.replied == []


def test_platforms_without_comments_say_where_to_read_them(app, client):
    app.state.publishers["linkedin"] = FakePublisher()
    source = next(s for s in client.get("/api/replies").json() if s["platform"] == "linkedin")
    assert not source["reads"] and source["open_url"].startswith("https://www.linkedin.com/")
    assert client.get("/api/replies/linkedin").status_code == 422
    assert client.get("/api/replies/youtube").status_code == 422   # not connected
    assert client.get("/api/replies/nope").status_code == 404


def test_platform_problems_are_explained_not_crashes(app, client):
    talker = app.state.publishers["x"] = Talker()
    talker.fail_with = "X is down."
    assert client.get("/api/replies/x").json()["detail"] == "X is down."
    talker.conversations = lambda limit=10: {}["surprise"]
    r = client.get("/api/replies/x")
    assert r.status_code == 422 and "didn't expect" in r.json()["detail"]


def test_posts_with_only_your_own_comments_are_left_out(app, client):
    talker = app.state.publishers["x"] = Talker()
    talker.conversations = lambda limit=10: [Conversation("p", "Post", comments=(Comment("c", "@me", "link", mine=True),))]
    assert client.get("/api/replies/x").json() == []


# ---- YouTube ----

YT = {"YOUTUBE_CLIENT_ID": "i", "YOUTUBE_CLIENT_SECRET": "s", "YOUTUBE_REFRESH_TOKEN": "r"}


def yt_comment(cid, author, text):
    return {"id": cid, "snippet": {"authorDisplayName": author, "authorChannelId": {"value": author},
                                   "textDisplay": text, "publishedAt": f"2026-12-0{len(cid)}T00:00:00Z"}}


def test_youtube_threads_and_reply():
    http = Http([
        ("oauth2", {"access_token": "t", "expires_in": 3600}),
        ("/channels", {"items": [{"id": "ME", "snippet": {}}]}),
        ("/commentThreads", {"items": [
            {"snippet": {"videoId": "V1", "topLevelComment": yt_comment("A", "ann", "Great")},
             "replies": {"comments": [yt_comment("A.1", "ME", "Thanks")]}}]}),
        ("/videos", {"items": [{"id": "V1", "snippet": {"title": "My video"}}]}),
        ("/comments?", {"id": "A.2"}),
    ])
    pub = youtube.YouTubePublisher(YT, http=http)
    [talk] = pub.conversations()
    assert (talk.post_id, talk.text) == ("V1", "My video")
    assert [(c.id, c.mine, c.reply_to) for c in talk.comments] == [("A", False, None), ("A.1", True, "A")]
    pub.reply("V1", "A.1", "You're welcome")
    assert http.calls[-1][2]["json"] == {"snippet": {"parentId": "A", "textOriginal": "You're welcome"}}
    assert "youtube.force-ssl" in youtube.sign_in_url(YT, "http://localhost/cb", "st")


def test_youtube_old_sign_in_is_told_to_sign_in_again():
    denied = Resp({"error": {"message": "no", "errors": [{"reason": "insufficientPermissions"}]}}, 403)
    http = Http([("oauth2", {"access_token": "t"}), ("/channels", {"items": [{"id": "ME", "snippet": {}}]}),
                 ("/commentThreads", denied)])
    with pytest.raises(PublishError, match="Sign in with YouTube again"):
        youtube.YouTubePublisher(YT, http=http).conversations()


# ---- X ----

X = {"X_API_KEY": "1", "X_API_SECRET": "2", "X_ACCESS_TOKEN": "3", "X_ACCESS_TOKEN_SECRET": "4"}


def test_x_groups_replies_and_skips_plain_mentions(monkeypatch):
    http = Http([
        ("/users/me", {"data": {"id": "1"}}),
        ("/mentions", {
            "data": [
                {"id": "12", "author_id": "7", "text": "Agreed", "conversation_id": "10", "in_reply_to_user_id": "1",
                 "referenced_tweets": [{"type": "replied_to", "id": "10"}]},
                {"id": "13", "author_id": "7", "text": "hey @me", "conversation_id": "13"}],
            "includes": {"users": [{"id": "7", "username": "bob"}], "tweets": [{"id": "10", "text": "My post"}]}}),
    ])
    monkeypatch.setattr(x.requests, "get", http.get)
    [talk] = x.XPublisher(X).conversations()
    assert (talk.post_id, talk.text) == ("10", "My post")
    assert [(c.id, c.author, c.reply_to) for c in talk.comments] == [("12", "@bob", None)]


def test_x_reply_and_the_project_problem(monkeypatch):
    http = Http([("/2/tweets", Resp({"data": {"id": "99"}}, 201)),
                 ("/users/me", Resp({"detail": "must be attached to a Project"}, 403))])
    monkeypatch.setattr(x.requests, "get", http.get)
    monkeypatch.setattr(x.requests, "post", http.post)
    pub = x.XPublisher(X)
    pub.reply("10", "12", "Thanks")
    assert http.calls[-1][2]["json"] == {"text": "Thanks", "reply": {"in_reply_to_tweet_id": "12"}}
    with pytest.raises(PublishError, match="attached to a Project"):
        pub.conversations()


# ---- Bluesky ----

def bsky(name, did, text, **extra):
    return {"uri": f"at://{did}/app.bsky.feed.post/{name}", "cid": f"cid-{name}",
            "author": {"did": did, "handle": f"{did}.test"}, "record": {"text": text}, **extra}


def test_bluesky_threads_and_reply():
    post, answer, mine = bsky("p", "me", "Hello", replyCount=1), bsky("a", "ann", "Hi"), bsky("m", "me", "Thanks")
    http = Http([
        ("getAuthorFeed", {"feed": [{"post": post}, {"post": bsky("q", "me", "Quiet", replyCount=0)},
                                    {"post": post, "reason": {"$type": "repost"}}]}),
        ("getPostThread", {"thread": {"post": post, "replies": [
            {"post": answer, "replies": [{"post": mine}]}, {"notFound": True}]}}),
        ("getPosts", {"posts": [post, answer]}),
        ("createSession", {"did": "me", "accessJwt": "j"}),
        ("createRecord", {"uri": "at://me/x/r", "cid": "c"}),
    ])
    pub = bluesky.BlueskyPublisher({"BLUESKY_HANDLE": "me", "BLUESKY_APP_PASSWORD": "p"}, http=http)
    [talk] = pub.conversations()
    assert [(c.text, c.mine, c.reply_to) for c in talk.comments] == [("Hi", False, None), ("Thanks", True, answer["uri"])]
    pub.reply(post["uri"], answer["uri"], "See https://a.test")
    record = http.calls[-1][2]["json"]["record"]
    assert record["reply"] == {"root": {"uri": post["uri"], "cid": "cid-p"}, "parent": {"uri": answer["uri"], "cid": "cid-a"}}
    assert record["facets"]
    with pytest.raises(PublishError, match="any more"):
        pub.reply(post["uri"], "at://gone/x/y", "hi")


# ---- dev.to ----

def test_devto_comments_are_plain_text_and_read_only():
    http = Http([
        ("/articles/me/all", [
            {"id": 5, "title": "Post", "url": "https://dev.to/me/post", "published": True, "comments_count": 2,
             "user": {"username": "me"}},
            {"id": 6, "title": "Draft", "published": False, "comments_count": 1}]),
        ("/comments", [{"id_code": "a1", "body_html": "<p>Nice &amp; <b>clear</b></p>", "user": {"username": "ann"},
                        "children": [{"id_code": "a2", "body_html": "<p>Thanks</p>", "user": {"username": "me"}},
                                     {"id_code": "a3", "body_html": "", "user": {}}]}]),
    ])
    pub = devto.DevtoPublisher({"DEVTO_API_KEY": "k"}, http=http)
    [talk] = pub.conversations()
    assert [(c.text, c.mine, c.reply_to) for c in talk.comments] == [("Nice & clear", False, None), ("Thanks", True, "a1")]
    assert not pub.can_reply
    with pytest.raises(PublishError):
        pub.reply("5", "a1", "hi")
