import os
import unittest
from unittest.mock import patch

from scripts.interaction_telegram import BeforeSendError, Telegram

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:
    sync_playwright = None


URL = "https://web.telegram.org/k/" + "#-42"
NAME = "Test group"
MARKER = "[event-abc]"
TEXT = f"新互动\nhttps://example.org/item\n{MARKER}"
HTML = """
<div class="chat">
  <div class="top"><div class="user-title"><span class="peer-title">Test group</span></div></div>
  <div class="bubble" data-peer-id="-42" data-mid="1">Hello</div>
  <div role="textbox" class="input-message-input" contenteditable="true" style="white-space:pre-wrap"></div>
</div>
<script>
const chat = document.querySelector('.chat'), box = document.querySelector('[role=textbox]');
let sends = 0;
function receipt(text) {
    const b = document.createElement('div');
    b.className = 'bubble is-out is-sent';
    b.dataset.peerId = '-42';
    b.dataset.mid = '23';
    b.innerHTML = '<div class="message"></div>';
    chat.append(b);
    b.firstChild.innerText = text;
    b.firstChild.innerHTML = b.firstChild.innerHTML.replace('https://example.org/item',
        '<a href="https://example.org/item">example.org/item</a>') + '<span class="time">09:00</span>';
    return b;
}
box.onkeydown = event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    sends++;
    receipt(box.innerText);
    box.innerText = '';
};
</script>
"""


class TargetTest(unittest.TestCase):
    def test_only_fixed_group(self):
        for url in (URL + "?x", URL[:-3] + "42", URL.replace(".org", ".org.example"), URL + "\n"):
            with self.assertRaises(ValueError):
                Telegram(None, url, NAME)


@unittest.skipUnless(sync_playwright, "Playwright is optional outside the monitor environment")
class TelegramTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(executable_path=os.environ.get("TEST_CHROMIUM"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        context = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(context.close)
        context.route("**/*", lambda route: route.fulfill(content_type="text/html", body=HTML))
        self.tg = Telegram(context, URL, NAME)
        self.assertTrue(self.tg.ready())
        self.page = self.tg.page

    def test_send_once_even_after_reopening(self):
        self.assertIsNone(self.tg.deliver(TEXT, MARKER, reconcile_only=True))
        self.assertEqual(self.tg.deliver(TEXT, MARKER), "23")
        reopened = Telegram(self.tg.context, URL, NAME)
        self.assertEqual(reopened.deliver(TEXT, MARKER, reconcile_only=True), "23")
        self.assertEqual(reopened.deliver(TEXT, MARKER), "23")
        self.assertEqual(self.page.evaluate("sends"), 1)
        self.assertEqual(self.page.evaluate("box.innerText"), "")

    def test_idle_reply_toolbar_and_own_draft(self):
        self.page.evaluate("""box.insertAdjacentHTML('beforebegin',
            '<div class="reply-wrapper rows-wrapper-row"><div class="reply-wrapper-content">' +
            '<button class="reply-cancel">x</button></div></div>')""")
        self.assertTrue(self.tg.ready())
        with self.assertRaises(BeforeSendError):
            self.tg.deliver(TEXT, MARKER, before_enter=lambda: False)
        self.assertEqual(self.page.evaluate("sends"), 0)
        pending = {"text": TEXT, "marker": MARKER}
        self.assertFalse(self.tg.ready())
        self.assertTrue(self.tg.ready(pending))
        self.assertEqual(self.tg.deliver(TEXT, MARKER, before_enter=lambda: True), "23")
        self.assertEqual(self.page.evaluate("sends"), 1)
        self.page.evaluate("document.querySelector('.reply-wrapper-content').append('real reply')")
        self.assertFalse(self.tg.ready())

    def test_recover_closed_page(self):
        self.page.close()
        self.assertTrue(self.tg.ready())
        self.assertEqual(self.tg.page.url, URL)

    def test_duplicate_room_pages(self):
        other = self.tg.context.new_page()
        other.goto(URL)
        self.assertFalse(self.tg.ready())
        with self.assertRaises(BeforeSendError):
            self.tg.deliver(TEXT, MARKER)
        self.assertEqual(self.page.evaluate("sends"), 0)
        self.assertEqual(other.evaluate("sends"), 0)

    def test_room_or_composer_conflict(self):
        for change in (
            "chat.querySelector('.peer-title').innerText += ' extra'",
            "chat.querySelector('.bubble').dataset.peerId = '-13'",
            "chat.append(box.cloneNode(true))",
            "chat.append(chat.firstElementChild.cloneNode(true))",
            "box.innerText = 'keep me'",
            "box.insertAdjacentHTML('beforebegin','<div class=reply-wrapper>Reply</div>')",
            "box.insertAdjacentHTML('beforebegin','<div class=send-as>Other</div>')",
        ):
            with self.subTest(change=change):
                self.page.reload()
                self.page.evaluate(change)
                draft = self.page.evaluate("box.innerText")
                self.assertFalse(self.tg.ready())
                with self.assertRaises(BeforeSendError):
                    self.tg.deliver(TEXT, MARKER)
                self.assertEqual(self.page.evaluate("sends"), 0)
                self.assertEqual(self.page.evaluate("box.innerText"), draft)

    def test_recheck_after_fill(self):
        for change in ("location.hash = '-11'", "box.innerText += 'extra'"):
            self.page.reload()
            self.page.evaluate(f"() => {{box.oninput = () => {{ {change} }} }}")
            with self.assertRaises(BeforeSendError):
                self.tg.deliver(TEXT, MARKER)
            self.assertEqual(self.page.evaluate("sends"), 0)

    def test_ambiguous_receipt_never_resends(self):
        for change in (
            "b.classList.remove('is-out')", "b.classList.remove('is-sent')",
            "b.dataset.mid = '-1'", "b.firstChild.prepend('unexpected')",
            "b.hidden = true", "b.removeAttribute('data-mid')",
            "b.dataset.peerId = '-11'; chat.append(chat.querySelector('.bubble').cloneNode(true))",
            "chat.append(b.cloneNode(true))",
        ):
            with self.subTest(change=change):
                self.page.reload()
                self.page.evaluate(f"text => {{const b = receipt(text); {change} }}", TEXT)
                with self.assertRaises(RuntimeError) as err:
                    self.tg.deliver(TEXT, MARKER)
                self.assertNotIsInstance(err.exception, BeforeSendError)
                self.assertEqual(self.page.evaluate("sends"), 0)

    def test_delayed_receipt_with_link_preview(self):
        self.page.evaluate("""() => {
            box.onkeydown = e => {
                e.preventDefault();
                sends++;
                const b = receipt(box.innerText);
                b.classList.replace('is-sent','is-sending');
                b.firstChild.insertAdjacentHTML('beforeend','<div class="webpage">Preview</div>');
                setTimeout(() => b.classList.replace('is-sending','is-read'), 80);
                setTimeout(() => box.innerText = '', 220);
            };
        }""")
        self.assertEqual(self.tg.deliver(TEXT, MARKER), "23")
        self.assertEqual(self.page.evaluate("box.innerText"), "")
        self.assertEqual(self.page.evaluate("sends"), 1)

    def test_missing_ack_only_reconciles(self):
        self.page.evaluate("() => {box.onkeydown = e => {e.preventDefault(); sends++; box.innerText = ''}}")
        with patch("scripts.interaction_telegram._TIMEOUT", 500):
            with self.assertRaises(RuntimeError) as err:
                self.tg.deliver(TEXT, MARKER)
        self.assertNotIsInstance(err.exception, BeforeSendError)
        self.assertIsNone(self.tg.deliver(TEXT, MARKER, reconcile_only=True))
        with self.assertRaises(RuntimeError):
            self.tg.deliver(TEXT, MARKER)
        self.assertEqual(self.page.evaluate("sends"), 1)
        self.page.evaluate("text => receipt(text).classList.replace('is-sent','is-read')", TEXT)
        self.assertEqual(self.tg.deliver(TEXT, MARKER, reconcile_only=True), "23")
