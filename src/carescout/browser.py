"""Playwright wrapper: turns the page into a text observation and runs actions.

Each observation tags every visible interactive element with a numbered ref
(a `data-cs-ref` attribute). The model acts on those refs, so it never has to
write CSS selectors.
"""

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from .config import Settings


class ActionError(Exception):
    """An action could not be carried out. The message is shown to the model."""


# Tags each visible interactive element with data-cs-ref and returns a summary.
# Elements inside <main> come first so site chrome doesn't crowd out results.
INDEX_JS = r"""
() => {
  const SEL = 'a[href], button, input:not([type=hidden]), select, textarea, summary,'
    + ' [role=button], [role=link], [role=tab], [role=checkbox], [role=radio]';
  const visible = el => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim().slice(0, 100);
  document.querySelectorAll('[data-cs-ref]').forEach(e => e.removeAttribute('data-cs-ref'));

  const main = document.querySelector('main') || document.body;
  const all = [...document.querySelectorAll(SEL)];
  const ordered = [...all.filter(e => main.contains(e)), ...all.filter(e => !main.contains(e))];

  const out = [];
  let ref = 0;
  for (const el of ordered) {
    if (el.disabled) continue;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const isToggle = tag === 'input' && (type === 'checkbox' || type === 'radio');
    // Styled checkboxes are often hidden behind a visible label: act on the label.
    let target = el;
    if (!visible(el)) {
      if (isToggle && el.labels && el.labels[0] && visible(el.labels[0])) target = el.labels[0];
      else continue;
    }
    ref += 1;
    target.setAttribute('data-cs-ref', String(ref));

    let role = el.getAttribute('role');
    if (!role) {
      if (tag === 'a') role = 'link';
      else if (tag === 'select') role = 'combobox';
      else if (tag === 'textarea') role = 'textbox';
      else if (tag === 'button' || tag === 'summary') role = 'button';
      else if (isToggle) role = type;
      else if (tag === 'input' && ['submit', 'button', 'reset'].includes(type)) role = 'button';
      else role = 'textbox';
    }
    const label = el.labels && el.labels[0] ? el.labels[0].innerText : '';
    const name = clean(el.getAttribute('aria-label') || label || el.innerText || el.value
      || el.getAttribute('placeholder') || el.getAttribute('title'));
    const item = { ref, role, name };
    const placeholder = clean(el.getAttribute('placeholder'));
    if (placeholder && placeholder !== name) item.placeholder = placeholder;
    if (tag === 'a') item.href = (el.getAttribute('href') || '').trim();
    if (tag === 'select') {
      item.value = clean(el.options[el.selectedIndex] && el.options[el.selectedIndex].text);
      item.options = [...el.options].map(o => clean(o.text)).slice(0, 30);
    }
    if (role === 'textbox') item.value = clean(el.value);
    if (isToggle) item.checked = el.checked;
    out.push(item);
  }
  return out;
}
"""

TEXT_JS = r"""
() => {
  const root = document.querySelector('main') || document.body;
  return (root.innerText || '').split('\n').map(l => l.trim()).filter(Boolean).join('\n');
}
"""

# Cookie banners are handled in at most two steps, and never by accepting:
#   1. click a reject / necessary-only button if the banner has one, otherwise
#      open the preferences dialog;
#   2. in the dialog, untick every optional category and save.
# Both steps run one JS function, passed the regex for the button they look for.
COOKIE_JS = r"""
(pattern) => {
  const want = new RegExp(pattern, 'i');
  const boxes = document.querySelectorAll('[id*=cookie i], [class*=cookie i], [id*=consent i],'
    + ' [class*=consent i], [aria-label*=cookie i], [id*=onetrust i]');
  for (const box of boxes) {
    for (const b of box.querySelectorAll('button, a[role=button], input[type=button], input[type=submit]')) {
      const text = (b.innerText || b.value || '').trim();
      const r = b.getBoundingClientRect();
      if (!(want.test(text) && r.width > 0 && r.height > 0)) continue;
      if (/save|confirm/i.test(text)) {
        box.querySelectorAll('input[type=checkbox]:checked:not(:disabled)').forEach(c => c.click());
      }
      b.click();
      return text;
    }
  }
  return null;
}
"""
COOKIE_REJECT = r"reject|decline|refuse|necessary only|only necessary|essential only|only essential"
COOKIE_PREFERENCES = r"preferences|settings|manage|customi[sz]e"
# Banners animate closed; wait so the next observation no longer lists them.
BANNER_CLOSE_MS = 1200
COOKIE_SAVE = r"reject all|confirm my choices|save preferences|save settings|save my choices"


@dataclass
class Observation:
    url: str
    title: str
    elements: list[dict]
    text: str
    notices: list[str] = field(default_factory=list)
    blocked: bool = False

    def render(self, max_elements: int = 150, max_text_chars: int = 12_000) -> str:
        lines = [f"URL: {self.url}", f"TITLE: {self.title}"]
        if self.notices:
            lines.append("NOTICES:")
            lines += [f"- {n}" for n in self.notices]
        lines.append("")
        lines.append(f"INTERACTIVE ELEMENTS ({len(self.elements)}):")
        for el in self.elements[:max_elements]:
            lines.append(_format_element(el))
        if len(self.elements) > max_elements:
            lines.append(f"... {len(self.elements) - max_elements} more not shown")
        lines.append("")
        text = self.text
        if len(text) > max_text_chars:
            text = text[:max_text_chars] + "\n... [page text truncated]"
        lines.append("PAGE TEXT:")
        lines.append(text)
        return "\n".join(lines)


def _format_element(el: dict) -> str:
    parts = [f'[{el["ref"]}] {el["role"]} "{el.get("name", "")}"']
    if el.get("href"):
        parts.append(f"-> {el['href']}")
    if "checked" in el:
        parts.append("(checked)" if el["checked"] else "(unchecked)")
    if el.get("placeholder"):
        parts.append(f'placeholder="{el["placeholder"]}"')
    if el.get("value"):
        parts.append(f'value="{el["value"]}"')
    if el.get("options"):
        parts.append("options=" + " | ".join(el["options"]))
    return " ".join(parts)


class Browser:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pw = None
        self._browser = None
        self.page = None
        self._cookie_handled = False

    def __enter__(self) -> Self:
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.settings.headless)
        context = self._browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-GB")
        self.page = context.new_page()
        self.page.set_default_timeout(10_000)
        return self

    def __exit__(self, *exc) -> None:
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    # ---- observing -------------------------------------------------------

    def observe(self) -> Observation:
        notices = []
        if not self._cookie_handled:
            notice = self._dismiss_cookie_banner()
            if notice:
                notices.append(notice)
        elements = self.page.evaluate(INDEX_JS)
        text = self.page.evaluate(TEXT_JS)
        title = self.page.title()
        blocked = title.strip().startswith("403") or text.startswith("403 Forbidden")
        if blocked:
            notices.append("The site returned 403 Forbidden for this page (access blocked).")
        return Observation(
            url=self.page.url,
            title=title,
            elements=elements,
            text=text,
            notices=notices,
            blocked=blocked,
        )

    def screenshot(self, path: Path) -> bytes:
        """Save a JPEG of the viewport and return its bytes."""
        return self.page.screenshot(path=str(path), type="jpeg", quality=70)

    # ---- actions ---------------------------------------------------------

    def goto(self, url: str) -> str:
        self._check_host(url)
        try:
            self.page.goto(url, wait_until="domcontentloaded")
        except PlaywrightError as e:
            raise ActionError(f"Could not load {url}: {e.message.splitlines()[0]}") from e
        self._settle()
        return f"Navigated to {self.page.url}"

    def click(self, ref: int) -> str:
        loc = self._locate(ref)
        try:
            loc.click(timeout=5_000)
        except PlaywrightTimeout as e:
            raise ActionError(f"Element [{ref}] could not be clicked (hidden or covered).") from e
        self._settle()
        self._enforce_host()
        return f"Clicked [{ref}]. Now on {self.page.url}"

    def type(self, ref: int, text: str, submit: bool) -> str:
        loc = self._locate(ref)
        try:
            loc.fill(text, timeout=5_000)
            if submit:
                loc.press("Enter")
        except (PlaywrightTimeout, PlaywrightError) as e:
            raise ActionError(f"Could not type into [{ref}]: it is not a text field.") from e
        self._settle()
        self._enforce_host()
        return f'Typed "{text}" into [{ref}]' + (" and pressed Enter." if submit else ".")

    def select(self, ref: int, option: str) -> str:
        loc = self._locate(ref)
        try:
            try:
                loc.select_option(label=option, timeout=3_000)
            except PlaywrightError:
                loc.select_option(value=option, timeout=3_000)
        except (PlaywrightTimeout, PlaywrightError) as e:
            raise ActionError(f'Could not select "{option}" in [{ref}].') from e
        self._settle()
        return f'Selected "{option}" in [{ref}].'

    def scroll(self, direction: str) -> str:
        dy = 800 if direction == "down" else -800
        self.page.mouse.wheel(0, dy)
        self._settle(short=True)
        return f"Scrolled {direction}."

    def back(self) -> str:
        self.page.go_back(wait_until="domcontentloaded")
        self._settle()
        return f"Went back. Now on {self.page.url}"

    # ---- helpers ---------------------------------------------------------

    def _dismiss_cookie_banner(self) -> str | None:
        clicked = self.page.evaluate(COOKIE_JS, COOKIE_REJECT)
        if clicked:
            self._cookie_handled = True
            self.page.wait_for_timeout(BANNER_CLOSE_MS)
            return f'Cookie banner dismissed by clicking "{clicked}".'
        if not self.page.evaluate(COOKIE_JS, COOKIE_PREFERENCES):
            return None
        self.page.wait_for_timeout(800)
        saved = self.page.evaluate(COOKIE_JS, COOKIE_SAVE)
        # Only try once, so a dialog we can't close doesn't get reopened every step.
        self._cookie_handled = True
        if not saved:
            return "Cookie dialog has no reject or save option; left open."
        self.page.wait_for_timeout(BANNER_CLOSE_MS)
        return f'Cookie banner dismissed: optional cookies turned off, then "{saved}".'

    def _locate(self, ref: int):
        loc = self.page.locator(f'[data-cs-ref="{int(ref)}"]')
        if loc.count() == 0:
            raise ActionError(f"Element [{ref}] is not on the current page.")
        return loc.first

    def _settle(self, short: bool = False) -> None:
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=10_000)
        except PlaywrightTimeout:
            pass
        time.sleep(0.3 if short else self.settings.action_delay_s)

    def _check_host(self, url: str) -> None:
        allowed = self.settings.allowed_hosts
        if allowed is None:
            return
        host = urlparse(url).hostname or ""
        if host not in allowed:
            raise ActionError(
                f"Navigation to {host or url} is not allowed. Stay on the CQC website."
            )

    def _enforce_host(self) -> None:
        try:
            self._check_host(self.page.url)
        except ActionError:
            self.page.go_back(wait_until="domcontentloaded")
            raise ActionError("That action left the CQC website, so the agent went back.")
