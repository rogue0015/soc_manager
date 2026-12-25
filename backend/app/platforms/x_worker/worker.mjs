// One X request in its own process, through the unofficial `rettiwt-api`. Started by x_unofficial.py.
// Reads one JSON job from stdin, prints one "SM-RESULT {...}" line. Cookies are never printed,
// except a renewed ct0 (X replaces it now and then), which goes back to the app to be saved.

import { readFileSync } from 'node:fs';
import { Rettiwt } from 'rettiwt-api';

const job = JSON.parse(readFileSync(0, 'utf8'));
const { auth_token: authToken, ct0 } = job.cookies;
const userId = (/(\d+)\D*$/.exec(job.cookies.twid) ?? [])[1] ?? '';
const encode = (c) => Buffer.from(c).toString('base64');
const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const clean = (text) => [authToken, ct0].filter(Boolean).reduce((t, secret) => t.replaceAll(secret, '***'), String(text));

function comment(t) {
  return { id: t.id, author: t.tweetBy.userName, text: t.fullText, at: t.createdAt, mine: t.tweetBy.id === userId, reply_to: t.replyTo ?? null };
}

const actions = {
  async me(x) {
    const u = await x.user.details();
    if (!u) throw new Error('X did not say who is signed in');
    return {
      username: u.userName, name: u.fullName, bio: u.description ?? '', avatar: u.profileImage ?? null,
      followers: u.followersCount ?? null, following: u.followingsCount ?? null, posts: u.statusesCount ?? null,
    };
  },

  async post(x) {
    const media = [];
    const warnings = [];
    if (job.picture) {
      const id = await x.tweet.upload(job.picture);
      media.push({ id });
      if (job.alt) {
        await x.tweet.setMediaMetadata(id, { altText: job.alt }).catch(() => warnings.push('The picture description wasn’t added.'));
      }
    }
    const id = await x.tweet.post({ text: job.text, ...(media.length && { media }), ...(job.reply_to && { replyTo: job.reply_to }) });
    return { id: id ?? null, warning: warnings.join(' ') || null };
  },

  async delete(x) {
    return { deleted: await x.tweet.unpost(job.id) };
  },

  // Your recent posts that have replies, then the replies to each, one request at a time.
  async conversations(x) {
    const mine = (await x.user.timeline(userId, 20)).list
      .filter((t) => t.tweetBy.id === userId && !t.retweetedTweet && t.replyCount > 0).slice(0, job.limit);
    const out = [];
    for (const t of mine) {
      if (out.length) await pause(1000);
      const found = (await x.tweet.replies(t.id)).list.filter((r) => r.id !== t.id && r.conversationId === t.conversationId);
      out.push({ id: t.id, text: t.fullText, at: t.createdAt, comments: found.map(comment) });
    }
    return out;
  },
};

let result;
try {
  if (!userId) throw new Error('the twid cookie has no account number in it');
  const x = new Rettiwt({ apiKey: encode(`auth_token=${authToken};ct0=${ct0};twid=u%3D${userId};`) });
  const value = await actions[job.action](x);
  const cookies = Buffer.from(x.apiKey ?? '', 'base64').toString();
  const renewed = (/(?:^|;)\s*ct0=([^;]+)/.exec(cookies) ?? [])[1];
  result = { ok: true, value, ct0: renewed && renewed !== ct0 ? renewed : null };
} catch (e) {
  const details = Array.isArray(e?.details) ? e.details.map((d) => d.message).filter(Boolean).join('; ') : '';
  result = { ok: false, status: e?.status ?? null, error: clean(details || e?.message || e).split('\n')[0].slice(0, 200) };
}
process.stdout.write(`SM-RESULT ${JSON.stringify(result)}\n`, () => process.exit(0));
