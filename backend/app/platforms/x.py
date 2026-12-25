"""X (Twitter) adapter.

Posts as the account that owns X_ACCESS_TOKEN using OAuth 1.0a user
context, via POST /2/tweets. Replies to you are read from your mentions, only
when the Replies tab asks: X may charge for reads (see README "X API access").
"""

from __future__ import annotations

import requests
from requests_oauthlib import OAuth1

from .base import (
    AccountProfile, AccountStatus, Comment, Connector, Conversation, Credential, PostExtras, PublishError, PublishResult, Publisher,
)

API = "https://api.x.com"
CONNECTOR = Connector(
    auth="API keys (OAuth 1.0a), with “Read and write” permission",
    portal_url="https://developer.x.com/en/portal/dashboard",
    credentials=(
        Credential("X_API_KEY", "API key"),
        Credential("X_API_SECRET", "API key secret"),
        Credential("X_ACCESS_TOKEN", "Access token"),
        Credential("X_ACCESS_TOKEN_SECRET", "Access token secret"),
    ),
    built=True,
    note="Keys are under your app → Keys and tokens. The app must be attached to a Project to post.",
)
REQUIRED_KEYS = tuple(c.key for c in CONNECTOR.credentials)
TIMEOUT = 20


def _explain(resp: requests.Response) -> str:
    """Turn an X error response into one readable sentence."""
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}: {resp.text[:200]}"
    detail = body.get("detail") or body.get("title")
    if not detail and body.get("errors"):
        detail = "; ".join(e.get("message", str(e)) for e in body["errors"])
    return f"HTTP {resp.status_code}: {detail or body}"


class XPublisher(Publisher):
    def __init__(self, secrets: dict[str, str]):
        missing = [k for k in REQUIRED_KEYS if not secrets.get(k)]
        if missing:
            raise ValueError(f"Missing X credentials: {', '.join(missing)}")
        self._auth = OAuth1(
            secrets["X_API_KEY"],
            secrets["X_API_SECRET"],
            secrets["X_ACCESS_TOKEN"],
            secrets["X_ACCESS_TOKEN_SECRET"],
        )

    def publish(self, text: str, extras: PostExtras | None = None) -> PublishResult:
        # Text only for now: images on X need its media upload API (planned).
        tweet_id = self._send({"text": text})
        return PublishResult(external_id=tweet_id, external_url=f"https://x.com/i/web/status/{tweet_id}")

    def _send(self, payload: dict) -> str:
        try:
            resp = requests.post(f"{API}/2/tweets", json=payload, auth=self._auth, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise PublishError(f"Network error talking to X: {exc}") from exc
        if resp.status_code != 201:
            raise PublishError(_explain(resp))
        return resp.json()["data"]["id"]

    reads_comments = True
    can_reply = True

    def _read(self, path: str, **params: str) -> dict:
        try:
            resp = requests.get(f"{API}/2/{path}", params=params, auth=self._auth, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise PublishError(f"Network error talking to X: {exc}") from exc
        if not resp.ok:
            if "attached to a Project" in resp.text:
                raise PublishError("X blocks this until the developer app is attached to a Project. "
                                   "Fix it at developer.x.com → Projects & Apps.")
            raise PublishError(_explain(resp))
        return resp.json()

    def conversations(self, limit: int = 10) -> list[Conversation]:
        """Recent replies to you, grouped by the conversation they're in."""
        me = self._read("users/me")["data"]["id"]
        body = self._read(f"users/{me}/mentions", max_results="50", expansions="author_id,referenced_tweets.id",
                          **{"tweet.fields": "author_id,conversation_id,created_at,in_reply_to_user_id,referenced_tweets",
                             "user.fields": "username"})
        names = {u["id"]: u["username"] for u in body.get("includes", {}).get("users", [])}
        known = {t["id"]: t for t in body.get("includes", {}).get("tweets", [])}
        grouped: dict[str, list[Comment]] = {}
        for t in body.get("data") or []:
            if t.get("in_reply_to_user_id") != me:
                continue   # a mention, not a reply to you
            root = t["conversation_id"]
            parent = next((r["id"] for r in t.get("referenced_tweets", []) if r["type"] == "replied_to"), None)
            grouped.setdefault(root, []).append(Comment(
                id=t["id"], author=f"@{names.get(t['author_id'], '?')}", text=t["text"], at=t.get("created_at"),
                url=f"https://x.com/i/web/status/{t['id']}", mine=t["author_id"] == me,
                reply_to=parent if parent != root else None))
        return [Conversation(post_id=root, text=known.get(root, {}).get("text", ""), at=known.get(root, {}).get("created_at"),
                             url=f"https://x.com/i/web/status/{root}", comments=tuple(reversed(comments)))
                for root, comments in list(grouped.items())[:limit]]

    def reply(self, post_id: str, comment_id: str, text: str) -> None:
        self._send({"text": text, "reply": {"in_reply_to_tweet_id": comment_id}})

    def profile(self) -> AccountProfile:
        """Name, handle, picture and counts from v1.1 verify_credentials (open on the current access level)."""
        try:
            who = requests.get(f"{API}/1.1/account/verify_credentials.json", auth=self._auth, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise PublishError(f"Network error talking to X: {exc}") from exc
        if not who.ok:
            raise PublishError(f"Credentials rejected. {_explain(who)}")
        u = who.json()
        screen = u.get("screen_name", "")
        avatar = (u.get("profile_image_url_https") or "").replace("_normal.", "_200x200.")  # bigger picture
        return AccountProfile(name=u.get("name") or screen, handle=f"@{screen}", url=f"https://x.com/{screen}",
                              avatar=avatar or None, followers=u.get("followers_count"),
                              following=u.get("friends_count"), posts=u.get("statuses_count"),
                              bio=u.get("description") or "")

    def check(self) -> AccountStatus:
        """Confirm the credentials, then whether the v2 API (used for posting) is open."""
        try:
            who = requests.get(f"{API}/1.1/account/verify_credentials.json", auth=self._auth, timeout=TIMEOUT)
            if not who.ok:
                return AccountStatus(False, False, None, f"Credentials rejected. {_explain(who)}")
            account = "@" + who.json().get("screen_name", "?")
            v2 = requests.get(f"{API}/2/users/me", auth=self._auth, timeout=TIMEOUT)
        except requests.RequestException as exc:
            return AccountStatus(False, False, None, f"Network error talking to X: {exc}")

        if v2.ok:
            return AccountStatus(True, True, account, "Connected. Posting is available.")
        if "attached to a Project" in v2.text:
            return AccountStatus(
                True, False, account,
                "Signed in, but X blocks posting: the developer app is not attached to a Project. "
                "Fix it at developer.x.com → Projects & Apps.",
            )
        return AccountStatus(True, False, account, f"Signed in, but the posting API is unavailable. {_explain(v2)}")
