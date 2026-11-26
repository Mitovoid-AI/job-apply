"""Type prepared answers into a live form. Never clicks Submit."""

import difflib
import re

from playwright.sync_api import Page

from .answers import _norm, best_option


def closest(value: str, options: list[str], cutoff: float = 0.55) -> str | None:
    """Exact/prefix/word match first, then the most similar option (for spelling differences)."""
    pick = best_option(value, options)
    if pick:
        return pick
    v = _norm(value)
    scored = [(difflib.SequenceMatcher(None, v, _norm(o)).ratio(), o) for o in options]
    scored.sort(reverse=True)
    return scored[0][1] if scored and scored[0][0] >= cutoff else None


def _combobox(page: Page, selector: str, value: str, search: bool) -> bool:
    box = page.locator(selector).first
    box.scroll_into_view_if_needed(timeout=5000)
    words = re.findall(r"[A-Za-z0-9+]+", value.split(",")[0])
    last = re.findall(r"[A-Za-z0-9+]+", value.split(",")[-1]) if "," in value else []
    # Short queries: long ones with apostrophes or other spellings filter everything out. Then the last
    # comma part: "Gurugram, India" in a country list is found as "India".
    for query in dict.fromkeys([" ".join(words[:2]), " ".join(words[:1]), " ".join(last[:2])]):
        if not query:
            continue
        box.click(timeout=5000)
        box.fill("")
        box.type(query, delay=30)
        listbox = box.get_attribute("aria-controls") or box.get_attribute("aria-owns")
        opts = page.locator(f'[id="{listbox}"] [role="option"]') if listbox else page.locator('[role="option"]:visible')
        texts: list[str] = []
        for _ in range(15 if search else 8):  # wait until options show (search lists load from a server)
            page.wait_for_timeout(200)
            texts = [t.strip() for t in opts.all_inner_texts()]
            if texts and not _norm(texts[0]).startswith(("loading", "no options", "type to search")):
                break
        texts = [t for t in texts if not _norm(t).startswith(("loading", "no options", "type to search"))]
        pick = closest(value, texts) or (texts[0] if len(texts) == 1 else None)
        if pick:
            opts.nth(texts.index(pick)).click(timeout=5000)
            page.wait_for_timeout(200)
            return True
        page.keyboard.press("Escape")
    return False


_IS_LOCATION_TYPEAHEAD = ("el => el.classList.contains('location-input') "
                          "|| !!el.parentElement?.querySelector('input[name=\"selectedLocation\"]')")


def _location_typeahead(page: Page, selector: str, value: str) -> bool:
    """Lever's "Current location": typing alone is cleared on blur; a suggestion must be clicked (that
    also fills the hidden selectedLocation)."""
    box = page.locator(selector).first
    box.scroll_into_view_if_needed(timeout=5000)
    city = value.split(",")[0].strip()
    box.click(timeout=5000)
    box.fill("")
    box.type(city, delay=40)
    opts = page.locator(".dropdown-results .dropdown-location")
    texts: list[str] = []
    for _ in range(25):  # suggestions load from a server
        page.wait_for_timeout(200)
        texts = [t.strip() for t in opts.all_inner_texts() if t.strip()]
        if texts:
            break
    if not texts:
        return False
    pick = closest(value, texts) or next((t for t in texts if _norm(city) in _norm(t)), None)
    if not pick:
        return False
    opts.nth(texts.index(pick)).click(timeout=5000)
    page.wait_for_timeout(200)
    return True


def _radio(page: Page, selector: str, value: str) -> bool:
    inputs = page.locator(selector)
    labels = [inputs.nth(i).evaluate(
        "el => (el.id && document.querySelector(`label[for=\"${CSS.escape(el.id)}\"]`)?.innerText) "
        "|| el.closest('label')?.innerText || el.value") for i in range(inputs.count())]
    pick = best_option(value, [l.strip() for l in labels])
    if pick is None:
        return False
    inputs.nth([l.strip() for l in labels].index(pick)).check(timeout=5000)
    return True


def fill(page: Page, fields: list[dict]) -> dict:
    """Fill every field that has a value. Returns {filled, problems}."""
    filled, problems = [], []
    for f in fields:
        v, t = f.get("value"), f["type"]
        if v in (None, "") or not f.get("selector"):
            continue
        try:
            loc = page.locator(f["selector"]).first
            ok = True
            if t == "file":
                loc.set_input_files(v, timeout=10000)
                for _ in range(30):  # Greenhouse uploads the file first, then shows its name
                    if page.evaluate(_READBACK, f["selector"]):
                        break
                    page.wait_for_timeout(500)
            elif t == "text" and loc.evaluate(_IS_LOCATION_TYPEAHEAD):
                ok = _location_typeahead(page, f["selector"], str(v))
            elif t in ("text", "textarea"):
                loc.scroll_into_view_if_needed(timeout=5000)
                loc.fill(str(v), timeout=5000)
            elif t == "select":
                loc.select_option(label=best_option(v, f.get("options") or []) or str(v), timeout=5000)
            elif t == "checkbox" and len(f.get("options") or []) > 1:  # a group: tick the box whose label is the answer
                ok = _radio(page, f["selector"], str(v))
            elif t == "checkbox":
                loc.check(timeout=5000)
            elif t == "radio":
                ok = _radio(page, f["selector"], str(v))
            elif t == "combobox":
                ok = _combobox(page, f["selector"], str(v), bool(f.get("search")))
                if not ok and re.search(r"school|university|college", f.get("label", ""), re.I):
                    # A school missing from the form's own list: these lists offer "Other" for that.
                    ok = _combobox(page, f["selector"], "Other", bool(f.get("search")))
                if not ok and re.search(r"\bdegree\b", f.get("label", ""), re.I) \
                        and re.search(r"b\.?\s?tech|bachelor|\bb\.?e\b|b\.?sc", str(v), re.I):
                    # "B.Tech (Hons) in …" isn't an option; the degree level is.
                    ok = _combobox(page, f["selector"], "Bachelor's Degree", bool(f.get("search")))
            if ok:
                filled.append(f["key"])
            else:
                problems.append({"label": f["label"], "error": f"no option matched “{v}”"})
        except Exception as e:  # one stubborn field shouldn't stop the rest
            problems.append({"label": f["label"], "error": str(e).splitlines()[0][:140]})
    return {"filled": filled, "problems": problems}


_READBACK = r"""
(sel) => {
  const el = document.querySelector(sel);
  if (!el) {  // Greenhouse swaps an upload's input for the attached file's name
    const id = sel.startsWith('#') ? sel.slice(1).replace(/\\(.)/g, '$1') : '';
    const g = id && [...document.querySelectorAll('[aria-labelledby]')].find(x => x.getAttribute('aria-labelledby') === 'upload-label-' + id);
    const shown = g && g.querySelector('.file-upload__filename');
    return shown ? shown.innerText.trim() : null;
  }
  if (el.type === 'file') return el.files && el.files.length ? el.files[0].name : '';
  if (el.type === 'checkbox') return el.checked ? 'yes' : '';
  if (el.getAttribute('role') === 'combobox') {
    let n = el; for (let i = 0; i < 6 && n; i++) { n = n.parentElement; if (n && n.querySelector('label')) break; }
    const label = n?.querySelector('label')?.innerText || '';
    return (n?.innerText || '').replace(label, '').replace(/\s+/g, ' ').trim();
  }
  if (el.tagName === 'SELECT') return el.options[el.selectedIndex]?.text || '';
  return el.value;
}
"""


def unfilled_required(page: Page, fields: list[dict]) -> list[str]:
    """Labels of required fields that are still empty on the page."""
    missing = []
    for f in fields:
        if not f.get("required") or not f.get("selector"):
            continue
        if f["type"] == "radio" or (f["type"] == "checkbox" and len(f.get("options") or []) > 1):
            # a required choice question (radio or checkbox group): one of its options must be picked
            try:
                picked = page.locator(f["selector"]).evaluate_all("els => els.some(e => e.checked)")
            except Exception:
                picked = False
            if not picked:
                missing.append(f["label"])
            continue
        try:
            got = page.evaluate(_READBACK, f["selector"])
        except Exception:
            got = None
        if not got or re.fullmatch(r"select\.*", _norm(got)):
            missing.append(f["label"])
    return missing
