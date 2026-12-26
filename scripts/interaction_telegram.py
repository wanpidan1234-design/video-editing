"""Send one marked notification through a dedicated Telegram Web K context."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page


class BeforeSendError(RuntimeError):
    """No Enter was attempted and no conflicting notification was observed."""


_TIMEOUT = 15_000
_INPUT = '[role="textbox"].input-message-input[contenteditable="true"]'

# Read the room, composer and receipts in one DOM snapshot. Only a missing
# element during load or a pending acknowledgement should keep polling.
_CHECK = r"""
({url, name, input, text, marker, phase}) => {
    const visible = node => node.getClientRects().length &&
        node.checkVisibility({visibilityProperty: true, opacityProperty: true});
    const all = (root, selector) => [...root.querySelectorAll(selector)].filter(visible);
    if (location.href !== url) return 'wrong room';
    const titles = all(document, '.chat .top .user-title .peer-title');
    const boxes = all(document, '.chat ' + input);
    if (titles.length > 1 || boxes.length > 1) return 'ambiguous room';
    if (!titles.length || !boxes.length) return phase === 'start' ? false : 'room lost';
    const chat = titles[0].closest('.chat'), box = boxes[0];
    const bubbles = all(document, '.chat .bubble[data-mid]');
    if (!bubbles.length) return phase === 'start' ? false : 'room lost';
    const peer = location.hash.slice(1);
    if (titles[0].innerText.trim() !== name || box.closest('.chat') !== chat ||
        bubbles.at(-1).closest('.chat') !== chat ||
        bubbles.at(-1).dataset.peerId !== peer) return 'wrong room';
    const unsafe = '.send-as, .send-as-peer, .btn-send-as, .chat-input-send-as, ' +
        '.reply-wrapper, .reply-to, .is-replying, .is-editing, .is-forwarding, ' +
        '.chat-input-reply, .chat-input-helper.is-active, .chat-input .reply';
    function idleReply(n) {
        if (!n.matches('.reply-wrapper.rows-wrapper-row') || !n.querySelector('.reply-cancel')) return false;
        const content = n.cloneNode(true);
        content.querySelectorAll('button').forEach(b=>b.remove());
        return !content.textContent.trim() && !content.querySelector('img,video,canvas,.reply,[data-mid]');
    }
    if (all(chat, unsafe).some(n => !n.closest('.bubble') && !idleReply(n) &&
        !n.matches('.is-webpage') && !n.querySelector('.webpage'))) return 'unsafe composer';

    const plain = s => s.replace(/\u00a0/g, ' ').replace(/\r?\n+/g, '\n').trim();
    const draft = plain(box.innerText);
    const empty = (!draft || draft === '\n') && !box.querySelector('img,video,canvas');
    const matches = marker ? [...chat.querySelectorAll('.bubble')]
        .filter(b => b.textContent.includes(marker)) : [];
    if (matches.length > 1) return 'conflict';
    if (matches.length) {
        const b = matches[0], mid = b.dataset.mid;
        if (!visible(b) || b.dataset.peerId !== peer || !b.matches('.is-out')) return 'conflict';
        if (!b.matches('.is-read, .is-sent') || !/^[1-9]\d*$/.test(mid) ||
            b.matches('.is-error, .is-sending, .is-failed') || !empty)
            return phase === 'receipt' ? false : 'conflict';
        const body = (b.querySelector('.message') || b).cloneNode(true);
        body.querySelectorAll('.time, time, .webpage, .reactions, .reply, .message-status')
            .forEach(n => n.remove());
        body.querySelectorAll('img[alt]').forEach(n => n.replaceWith(n.alt));
        body.querySelectorAll('div').forEach(n => {
            if (n.previousSibling) n.prepend('\n');
            if (n.lastChild?.nodeName === 'BR') n.lastChild.remove();
        });
        body.querySelectorAll('br').forEach(n => n.replaceWith('\n'));
        if (plain(body.textContent) !== plain(text)) {
            // Web K may shorten the displayed URL while retaining the destination.
            body.querySelectorAll('a[href]').forEach(a => {
                if (a.protocol === 'https:' && text.includes(a.href)) a.replaceWith(a.href);
            });
        }
        return plain(body.textContent) === plain(text) ? mid : 'conflict';
    }
    if (phase === 'receipt') return false;
    if (phase === 'filled')
        return draft === plain(text) && document.activeElement === box ? 'ok' : 'draft changed';
    if (marker && draft === plain(text)) return 'own draft';
    return empty ? 'ok' : 'occupied draft';
}
"""


class Telegram:
    def __init__(self, context: BrowserContext, url: str, name: str):
        if not re.fullmatch(r"https://web\.telegram\.org/k/#-[1-9][0-9]*", url) or not name.strip():
            raise ValueError("Invalid Telegram group configuration")
        self.context = context
        self.url = url
        self.name = name
        self.page: Page | None = None
        self._uncertain: set[str] = set()

    def _check(self, phase: str, text: str = "", marker: str = "") -> str:
        if phase == "start":
            pages = [p for p in self.context.pages if p.url == self.url]
            if len(pages) > 1:
                raise BeforeSendError("Multiple Telegram group pages")
            if pages:
                self.page = pages[0]
            elif self.page is None or self.page.is_closed():
                self.page = self.context.new_page()
            if self.page.url != self.url:
                self.page.goto(self.url, wait_until="domcontentloaded", timeout=_TIMEOUT)
        args = dict(url=self.url, name=self.name, input=_INPUT, text=text, marker=marker, phase=phase)
        result = self.page.wait_for_function(_CHECK, arg=args, timeout=_TIMEOUT, polling=150)
        try:
            return result.json_value()
        finally:
            result.dispose()

    def ready(self, pending=None) -> bool:
        try:
            result = self._check("start")
            if result == "occupied draft" and pending:
                return self._check("start", pending["text"], pending["marker"]) == "own draft"
            return result == "ok"
        except Exception:
            return False

    def deliver(self, text: str, marker: str, *, reconcile_only: bool = False,
                before_enter=None) -> str | None:
        """After an uncertain attempt, callers must persist and use reconcile_only."""
        if not marker.strip() or text.count(marker) != 1:
            raise BeforeSendError("Expected one notification marker")
        try:
            state = self._check("start", text, marker)
            if state.isdigit():
                self._uncertain.discard(marker)
                return state
            if state == "conflict":
                self._uncertain.add(marker)
                raise RuntimeError("Unconfirmed or conflicting Telegram receipt")
            if state not in ("ok", "own draft"):
                raise BeforeSendError(state)
            if reconcile_only:
                return None
            if marker in self._uncertain:
                raise RuntimeError("Telegram delivery requires reconciliation")
            box = self.page.locator(".chat " + _INPUT + ":visible").element_handle(timeout=_TIMEOUT)
            if state == "own draft":
                box.focus()
            else:
                box.fill(text, timeout=_TIMEOUT)
            state = self._check("filled", text, marker)
            if state == "conflict" or state.isdigit():
                self._uncertain.add(marker)
                raise RuntimeError("Telegram receipt appeared while composing")
            if state != "ok":
                raise BeforeSendError(state)
            if before_enter and not before_enter():
                raise BeforeSendError("Activity no longer pending")
            self._uncertain.add(marker)
            box.press("Enter", timeout=_TIMEOUT)
            state = self._check("receipt", text, marker)
            if not state.isdigit():
                raise RuntimeError("Unconfirmed Telegram delivery")
            self._uncertain.discard(marker)
            return state
        except Exception as exc:
            if marker in self._uncertain:
                raise RuntimeError("Telegram delivery requires reconciliation") from exc
            if isinstance(exc, BeforeSendError):
                raise
            raise BeforeSendError("Telegram composer unavailable") from exc
