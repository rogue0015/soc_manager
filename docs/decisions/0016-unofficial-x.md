# 0016: Optional unofficial X connection through a Node worker

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

X's official API refuses every v2 request until the developer app is attached to a Project, and reads may
cost extra. ADR 0015 dropped `twikit` because it no longer works. An unofficial connection was still wanted.

## Options considered

1. **`tweety-ns` (Python):** maintained and can post, but installs paid captcha-solving clients. Rejected.
2. **`rettiwt-api` (Node):** maintained, needs only cookies, and read a live X profile when tried without a
   login. Needs Node next to Python.

## Decision

`X_UNOFFICIAL=on` swaps in an adapter that runs `x_worker/worker.mjs` once per request, with the cookies
passed over stdin. The official adapter stays the default.

## Consequences

- No long-running second service: each request starts Node, works, and exits (2-minute limit).
- Text and pictures only. The library uploads media without X's processing step, which videos need.
- Raw text over 280 characters is refused: the library would use X's paid long posts, even when X itself
  would count the links as shorter.
- When X replaces the `ct0` cookie, the new one is saved to the env file.
- `npm audit` reports slow-parsing problems in the library's HTML parser, with no compatible fix yet. It
  only parses X's own pages, in a process with a time limit. Check again when updating.
- Not in the Docker image, which has no Node.
