"""One TikTok upload in its own process. Started by tiktok_unofficial.py, never imported by the app.

Reads one JSON job from stdin and prints one "SM-RESULT {...}" line; anything else on stdout is
the library talking. The session ID is removed from error text before it is printed.
"""

import json
import logging
import sys


class LastError(logging.Handler):
    """The library logs why an upload failed instead of raising it."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.text = ""

    def emit(self, record: logging.LogRecord) -> None:
        self.text = record.getMessage()


def session_cookie(session_id: str) -> dict:
    """The library's own `sessionid` option leaves out the site, so the browser refuses the cookie."""
    return {"name": "sessionid", "value": session_id, "domain": ".tiktok.com", "path": "/"}


def main() -> None:
    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    errors = LastError()
    ok, error = False, ""
    try:
        from tiktok_uploader import logger
        from tiktok_uploader.upload import TikTokUploader
        logger.addHandler(errors)
        cookies = [session_cookie(job["session_id"])]
        with TikTokUploader(cookies_list=cookies, browser="chrome", headless=False) as uploader:
            ok = uploader.upload_video(job["path"], description=job["description"], visibility=job["visibility"])
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    error = (error or errors.text or "no reason given").replace(job["session_id"], "***").strip().split("\n")[0][:200]
    print("SM-RESULT " + json.dumps({"ok": bool(ok), "error": "" if ok else error}), flush=True)


if __name__ == "__main__":
    main()
