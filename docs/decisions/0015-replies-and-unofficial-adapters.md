# 0015: Replies tab, and optional unofficial Instagram and TikTok adapters

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

Posting worked, but reading and answering comments meant opening every platform. Instagram and TikTok
were also stuck: their official APIs need an app review or audit and an https redirect URL.

## Options considered

1. **Official APIs only:** safe, but Instagram and TikTok stay unusable for now.
2. **Unofficial libraries everywhere:** covers more, but they sign in as the user, break the platforms'
   terms and can get accounts banned. Not worth it where an official API already works.
3. **Official by default, unofficial as an opt-in** for the two platforms that are stuck.

For X, `twikit` 2.3.3 was tried and dropped: it fails on X's current site before signing in
("Couldn't get KEY_BYTE indices"), and pulls in a JavaScript interpreter with a known sandbox escape.

## Decision

- Adapters can offer `conversations()` and `reply()`. YouTube, X and Bluesky do both through their
  official APIs; dev.to can only be read. The Replies tab shows them; LinkedIn and TikTok get a link.
- `INSTAGRAM_UNOFFICIAL=on` (`instagrapi`) and `TIKTOK_UNOFFICIAL=on` (`tiktok-uploader`) swap in
  unofficial adapters. The libraries are in `requirements-unofficial.txt`, not in the Docker image.

## Consequences

- Comments are read when the tab asks, kept in memory for 5 minutes and never stored. Replies are only
  sent by a person pressing Reply. There is no background reading or automatic answering.
- The unofficial adapters hold a session cookie, which gives full access to the account. It lives only
  in the env file, is passed to the TikTok process over stdin, and never appears in API responses.
- A security check from Instagram stops the adapter; it never tries to answer one.
- TikTok uploads need Google Chrome and a desktop, return no link, and can be uncertain: the error says
  to check the profile before retrying.
- `tiktok-uploader` 1.2.0's own `sessionid` option leaves out the cookie's site, so the browser refuses
  it and the upload runs signed out. The worker passes the full cookie instead.
- Either library can stop working whenever its platform changes something.
- YouTube now asks for the `youtube.force-ssl` scope, so earlier sign-ins must be repeated for comments.
