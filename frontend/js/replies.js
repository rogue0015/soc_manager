// Replies tab: comments on your recent posts, per platform, with a reply box.
// Comments are read when the tab opens (the backend keeps them 5 minutes) or on Refresh;
// a reply is public, so it asks first.

import { api } from './api.js';
import { confirmAction } from './modal.js';
import { state } from './state.js';
import { onShow } from './tabs.js';
import { fmt, h, textLength, toast } from './util.js';

const $ = (id) => document.getElementById(id);

const safeUrl = (url) => (/^https:\/\//.test(url ?? '') ? url : null);
const link = (url, text) => (safeUrl(url) ? h('a', { href: url, target: '_blank', rel: 'noopener' }, text) : null);
const shorten = (text, n = 140) => (text.length > n ? `${text.slice(0, n - 1).trimEnd()}…` : text);
const when = (at) => (at ? h('time', { datetime: at, title: fmt.dateTime(new Date(at)) }, fmt.ago(new Date(at))) : null);

function replyForm(source, conversation, comment) {
  const p = state.byId[source.platform];
  const box = h('textarea', { rows: '2', 'aria-label': `Reply to ${comment.author} on ${p.name}` });
  const counter = h('span', { class: 'counter' }, `0/${p.char_limit}`);
  const error = h('p', { class: 'form-error', role: 'alert' });
  const send = h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, 'Reply');
  box.addEventListener('input', () => {
    const n = textLength(p, box.value);
    counter.textContent = `${n}/${p.char_limit}`;
    counter.classList.toggle('over', n > p.char_limit);
  });
  const form = h('form', { class: 'reply-form', hidden: true }, box, h('div', { class: 'row between' }, counter, send), error);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = box.value.trim();
    if (!text) return;
    if (!await confirmAction({
      title: `Reply on ${p.name} now?`, confirm: 'Reply',
      message: [`This answers ${comment.author} publicly, right away:`, h('blockquote', { class: 'ask-quote' }, text)],
    })) return;
    send.disabled = true;
    error.textContent = '';
    try {
      await api.sendReply(source.platform, { post_id: conversation.post_id, comment_id: comment.id, text });
      toast(`Reply sent on ${p.name}`);
      form.closest('.replies-platform').dispatchEvent(new Event('sm:reload'));
    } catch (ex) {
      error.textContent = ex.message;
      send.disabled = false;
    }
  });
  const toggle = h('button', {
    class: 'btn btn-ghost btn-sm', type: 'button', 'aria-expanded': 'false',
    onclick: () => {
      form.hidden = !form.hidden;
      toggle.setAttribute('aria-expanded', String(!form.hidden));
      if (!form.hidden) box.focus();
    },
  }, 'Reply');
  return [toggle, form];
}

function commentItem(source, conversation, comment) {
  const [toggle, form] = source.can_reply && !comment.mine ? replyForm(source, conversation, comment) : [];
  return h('li', { class: `reply-item${comment.reply_to ? ' nested' : ''}` },
    h('div', { class: 'reply-head' }, h('strong', {}, comment.mine ? `${comment.author} (you)` : comment.author),
      when(comment.at), link(comment.url, 'Open')),
    h('p', { class: 'reply-text' }, comment.text),
    toggle, form);
}

function conversationCard(source, conversation) {
  return h('article', { class: 'reply-post' },
    h('p', { class: 'reply-post-text' }, shorten(conversation.text) || 'Your post'),
    h('p', { class: 'muted small reply-head' }, when(conversation.at), link(conversation.url, 'Open post')),
    h('ul', { class: 'reply-list' }, conversation.comments.map((c) => commentItem(source, conversation, c))));
}

function platformCard(source) {
  const p = state.byId[source.platform];
  const body = h('div', { 'aria-live': 'polite' });
  const refresh = h('button', { class: 'btn btn-ghost btn-sm push-right', type: 'button', 'aria-label': `Refresh ${p.name}` }, 'Refresh');
  const card = h('section', { class: 'card replies-platform', 'aria-label': `${p.name} replies` },
    h('div', { class: 'section-head' },
      h('span', { class: 'swatch', style: { background: p.color }, 'aria-hidden': 'true' }),
      h('h2', {}, p.name), source.reads ? refresh : null),
    body);
  if (!source.reads) {
    body.append(h('p', { class: 'muted small' }, source.reason, ' ', link(source.open_url, `Read them on ${p.name} ↗`)));
    return card;
  }
  const load = async (fresh) => {
    refresh.disabled = true;
    if (!body.childElementCount) body.replaceChildren(h('p', { class: 'muted small' }, 'Loading…'));
    try {
      const found = await api.replies(source.platform, fresh);
      body.replaceChildren(...(found.length ? found.map((c) => conversationCard(source, c))
        : [h('p', { class: 'muted small' }, 'No comments from other people on your recent posts.')]));
      if (found.length && !source.can_reply) {
        body.prepend(h('p', { class: 'muted small' }, `${p.name} doesn’t let apps answer comments. Use Open to answer there.`));
      }
    } catch (e) {
      body.replaceChildren(h('p', { class: 'form-error' }, e.message));
    } finally {
      refresh.disabled = false;
    }
  };
  refresh.addEventListener('click', () => load(true));
  card.addEventListener('sm:reload', () => load(true));
  load(false);
  return card;
}

/** Don't redraw over a reply someone is writing. */
const writing = () => [...document.querySelectorAll('.reply-form:not([hidden]) textarea')].some((t) => t.value.trim());

async function show() {
  if (writing()) return;
  try {
    const sources = await api.replySources();
    $('replies-list').replaceChildren(...(sources.length ? sources.map(platformCard)
      : [h('p', { class: 'muted' }, 'Connect an account on the Status tab first.')]));
  } catch (e) {
    $('replies-list').replaceChildren(h('p', { class: 'form-error', role: 'alert' }, e.message));
  }
}

export function initReplies() {
  onShow('replies', show);
}
