"""Offline regression tests for the HN Previews content script.

Every request goes through context.route. Unexpected hosts are aborted and fail
the test at teardown. HNP_EXT_DIR points the suite at another copy of the
extension (used for the mutation checks).
"""
import base64
import glob
import json
import os
import pathlib
import struct
import zlib
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import sync_playwright

EXT_DIR = pathlib.Path(os.environ.get("HNP_EXT_DIR") or pathlib.Path(__file__).resolve().parents[1])
LISTING_URL = "https://news.ycombinator.com/news"
API_HOST = "hn.is-ai-good-yet.com"
IMG_HOST = "thumbs.example.test"
HN_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
          "img-src 'self' https://account.ycombinator.com")
CORS = {"Access-Control-Allow-Origin": "*", "content-type": "application/json"}
PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
PNG = base64.b64decode(PNG_B64)


def make_png(width, height, rgb=(200, 80, 40)):
    """A solid-colour RGB PNG of real size, built with zlib (no image library)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


BIG_PNG = make_png(1200, 630)
BIG_IMG = f"https://{IMG_HOST}/big.png"

STORIES = [
    dict(id=1001, kind="story", title="Epoch AI benchmarks open models", url="https://epoch.ai/blog/open",
         site="epoch.ai", image=f"https://{IMG_HOST}/1001.png", desc="Open models close the gap."),
    dict(id=1002, kind="job", title="Hiring Rust engineers", url="https://jobs.example.test/rust",
         site="example.test", image=f"https://{IMG_HOST}/1002.png", desc="Remote, full time."),
    dict(id=1003, kind="text", title="Ask HN: what are you building?", url="item?id=1003",
         site=None, image=None, desc="A short text post."),
]


def row_html(s, rank=1):
    sid = s["id"]
    sitebit = ""
    if s["site"]:
        sitebit = (f" <span class='sitebit comhead'> (<a href='from?site={s['site']}'>"
                   f"<span class=sitestr>{s['site']}</span></a>)</span>")
    if s["kind"] == "job":
        votes = "<td><img src='s.gif' height=1 width=14></td>"
    else:
        votes = f"<td class=votelinks><center><a id='up_{sid}' href='vote?id={sid}'>&#9650;</a></center></td>"
    return (f"<tr class='athing submission' id={sid}><td align=right class=title><span class=rank>{rank}.</span></td>"
            f"{votes}<td class=title><span class=titleline><a href='{s['url']}'>{s['title']}</a>{sitebit}</span></td></tr>"
            "<tr><td colspan=2></td><td class=subtext><span class=subline>5 points by pg 1 hour ago</span></td></tr>"
            "<tr class=spacer style='height:5px'></tr>")


def listing_html(stories):
    rows = "".join(row_html(s, i + 1) for i, s in enumerate(stories))
    return ("<html><head><title>Hacker News</title></head><body><center><table id=hnmain width='85%'><tr><td>"
            f"<table>{rows}<tr><td colspan=2></td><td class=title><a class=morelink href='news?p=2'>More</a></td></tr>"
            "</table></td></tr></table></center></body></html>")


def item_html(s):
    return ("<html><head><title>Item</title></head><body><center><table id=hnmain><tr><td>"
            f"<table class=fatitem>{row_html(s)}</table>"
            "<table class='comment-tree'><tr class='athing comtr' id=2001><td>a comment</td></tr></table>"
            "</td></tr></table></center></body></html>")


class Hn:
    """Server state for one test: what the listing shows, what the API knows, what was requested."""

    def __init__(self):
        self.stories = list(STORIES)
        self.entries = {str(s["id"]): {"image_url": s["image"], "description": s["desc"], "domain": s["site"]}
                        for s in STORIES}
        self.api_status = 200
        self.api_requests = []  # one list of ids per request
        self.aborted = []


def chrome_exe(p):
    exe = p.chromium.executable_path
    if os.path.exists(exe):
        return exe
    roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH"),
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright"),
             os.path.expanduser("~/.cache/ms-playwright")]
    for root in filter(None, roots):
        hits = [h for h in glob.glob(os.path.join(root, "chromium-*", "chrome-*", "chrome*"))
                if os.path.basename(h) in ("chrome", "chrome.exe")]
        if hits:
            return sorted(hits)[-1]
    raise RuntimeError("no Chromium found; run `playwright install chromium`")


def launch(p, profile):
    opts = dict(headless=True, ignore_default_args=["--disable-extensions"],
                args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"])
    try:
        return p.chromium.launch_persistent_context(str(profile), channel="chromium", **opts)
    except Exception:
        return p.chromium.launch_persistent_context(str(profile), executable_path=chrome_exe(p), **opts)


def html(route, body):
    route.fulfill(status=200, body=body,
                  headers={"content-type": "text/html; charset=utf-8", "content-security-policy": HN_CSP})


def make_router(hn):
    def handle(route):
        req = route.request
        u = urlparse(req.url)
        if u.scheme not in ("http", "https"):
            return route.continue_()
        if u.hostname == "news.ycombinator.com":
            if u.path == "/favicon.ico":
                return route.fulfill(status=404)
            if u.path == "/s.gif":
                return route.fulfill(body=PNG, headers={"content-type": "image/png"})
            if u.path == "/item":
                sid = int(parse_qs(u.query)["id"][0])
                return html(route, item_html(next(s for s in STORIES if s["id"] == sid)))
            if u.path in ("/", "/news", "/newest"):
                return html(route, listing_html(hn.stories))
        elif u.hostname == API_HOST and u.path == "/api/story-images":
            ids = parse_qs(u.query).get("ids", [""])[0].split(",")
            hn.api_requests.append(ids)
            if hn.api_status != 200:
                return route.fulfill(status=hn.api_status, headers=CORS, body='{"error":"boom"}')
            images = {i: hn.entries[i] for i in ids if i in hn.entries}
            return route.fulfill(headers=CORS, body=json.dumps({"images": images}))
        elif u.hostname == IMG_HOST:
            if u.path == "/broken.png":
                return route.fulfill(status=404)
            if u.path == "/big.png":
                return route.fulfill(body=BIG_PNG, headers={"content-type": "image/png"})
            return route.fulfill(body=PNG, headers={"content-type": "image/png"})
        hn.aborted.append(req.url)
        return route.abort()
    return handle


@pytest.fixture
def hn():
    return Hn()


@pytest.fixture
def page(hn, tmp_path):
    with sync_playwright() as p:
        ctx = launch(p, tmp_path / "profile")
        ctx.route("**/*", make_router(hn))
        yield ctx.pages[0] if ctx.pages else ctx.new_page()
        ctx.close()
    assert hn.aborted == [], f"unexpected network requests: {hn.aborted}"


def wait_ready(page, n):
    """n descriptions shown and every thumbnail image has finished loading (or failed)."""
    page.wait_for_function(
        "(n) => document.querySelectorAll('.hnp-desc').length === n && "
        "[...document.querySelectorAll('.hnp-thumb img')].every(i => i.complete)",
        arg=n, timeout=10000)


def test_listing_gets_thumbnail_cell_image_and_description(page):
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    rows = page.evaluate("""() => [...document.querySelectorAll('tr.athing')].map(tr => ({
        cells: tr.querySelectorAll('td.hnp-thumb-cell').length,
        left: tr.querySelector('.titleline').closest('td').getBoundingClientRect().left }))""")
    assert len(rows) == len(STORIES) and all(r["cells"] == 1 for r in rows)
    assert len({round(r["left"]) for r in rows}) == 1, "title cells do not share a left edge"
    widths = page.evaluate("() => [...document.querySelectorAll('.hnp-thumb img')].map(i => i.naturalWidth)")
    assert len(widths) == 2 and all(w > 0 for w in widths), "thumbnail images did not paint"
    descs = page.evaluate("() => [...document.querySelectorAll('.hnp-desc')].map(d => d.textContent)")
    assert descs == [s["desc"] for s in STORIES]
    more_span = page.evaluate("""() => { const tr = document.querySelector('a.morelink').closest('tr');
        return tr.lastElementChild.colSpan; }""")
    assert more_span == 2


def test_description_html_is_shown_as_text(page, hn):
    hn.entries["1001"]["description"] = '<img src=x onerror="window.hnpXss=1"><b>bold</b>'
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    shown = page.evaluate("() => document.getElementById('1001').querySelector('.hnp-desc').textContent")
    assert shown == hn.entries["1001"]["description"]
    elements = page.evaluate("() => ({xss: window.hnpXss ?? null, inside: document.querySelectorAll('.hnp-desc *').length})")
    assert elements == {"xss": None, "inside": 0}


def test_unsafe_image_urls_create_no_img(page, hn):
    hn.entries["1001"]["image_url"] = "javascript:alert(1)"
    hn.entries["1002"]["image_url"] = "data:image/png;base64," + PNG_B64
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    assert page.evaluate("() => document.querySelectorAll('.hnp-thumb img').length") == 0
    assert page.evaluate("() => document.querySelectorAll('img[src^=javascript], img[src^=data]').length") == 0


def test_broken_image_is_removed_and_letter_tile_stays(page, hn):
    hn.entries["1001"]["image_url"] = f"https://{IMG_HOST}/broken.png"
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    tile = page.evaluate("""() => { const a = document.getElementById('1001').querySelector('.hnp-thumb');
        const s = a.querySelector('span');
        return {imgs: a.querySelectorAll('img').length, text: s.textContent, color: getComputedStyle(s).color}; }""")
    assert tile == {"imgs": 0, "text": "E", "color": "rgb(130, 130, 130)"}
    assert page.evaluate("() => document.querySelectorAll('.hnp-thumb img').length") == 1  # the good one


def test_api_500_keeps_tiles_and_titles_without_descriptions(page, hn):
    hn.api_status = 500
    page.goto(LISTING_URL)
    page.wait_for_function("() => document.querySelectorAll('.hnp-thumb-cell').length === 3")
    for _ in range(50):
        if hn.api_requests:
            break
        page.wait_for_timeout(100)
    page.wait_for_timeout(300)
    state = page.evaluate("""() => ({
        cells: document.querySelectorAll('.hnp-thumb-cell').length,
        tiles: [...document.querySelectorAll('.hnp-thumb span')].map(s => s.textContent),
        titles: document.querySelectorAll('.titleline > a').length,
        descs: document.querySelectorAll('.hnp-desc').length,
        imgs: document.querySelectorAll('.hnp-thumb img').length })""")
    assert hn.api_requests, "the API was never called"
    assert state == {"cells": 3, "tiles": ["E", "E", "Y"], "titles": 3, "descs": 0, "imgs": 0}


def test_row_added_after_hide_gets_thumb_and_one_request(page, hn):
    new = dict(id=1010, kind="story", title="Fresh story", url="https://example.test/fresh",
               site="example.test", image=None, desc="Added later by HN.")
    hn.entries["1010"] = {"image_url": None, "description": new["desc"]}
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    before = len(hn.api_requests)
    page.evaluate("""() => { const tr = document.getElementById('1001'); const sub = tr.nextElementSibling;
        const sp = sub.nextElementSibling; tr.remove(); sub.remove(); sp.remove(); }""")
    # insertAdjacentHTML is safe here: the HTML is our own fixture markup, not page data.
    page.evaluate("(html) => [...document.querySelectorAll('tr.spacer')].pop().insertAdjacentHTML('afterend', html)",
                  row_html(new, rank=3))
    page.wait_for_function("() => !!document.getElementById('1010')?.querySelector('.hnp-desc')", timeout=10000)
    state = page.evaluate("""() => { const tr = document.getElementById('1010');
        return {cells: tr.querySelectorAll('td.hnp-thumb-cell').length, desc: tr.querySelector('.hnp-desc').textContent}; }""")
    assert state == {"cells": 1, "desc": new["desc"]}
    assert hn.api_requests[before:] == [["1010"]], f"expected one request for 1010 only: {hn.api_requests}"


def test_item_page_is_untouched(page, hn):
    page.goto("https://news.ycombinator.com/item?id=1001")
    page.wait_for_selector("table.fatitem tr.athing")
    page.wait_for_timeout(500)  # no signal to wait on: the script must do nothing here
    assert page.evaluate("() => document.querySelectorAll('[class*=\"hnp-\"]').length") == 0
    assert hn.api_requests == []


CARD_JS = """() => {
    const c = document.querySelector('.hnp-card');
    if (!c) return null;
    const img = c.querySelector('img'), cap = c.querySelector('.hnp-card-domain');
    const r = c.getBoundingClientRect();
    return { open: c.classList.contains('hnp-card-open'), src: img.src, natural: img.naturalWidth,
             domain: cap.textContent, domainHidden: cap.hidden,
             box: { left: r.left, top: r.top, right: r.right, bottom: r.bottom } };
}"""


def hover_thumb(page, story_id):
    """Real mouse movement onto a story's thumbnail: leave the page first, then move in."""
    box = page.locator(f'[id="{story_id}"] .hnp-thumb').bounding_box()
    page.mouse.move(2, 2)
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=5)


def add_spacers(page, above=400, below=2000):
    """Makes the page scrollable enough to bring the first story down to the window's bottom edge."""
    page.evaluate("([above, below]) => { const mk = (px) => { const d = document.createElement('div');"
                  " d.style.height = px + 'px'; return d; };"
                  " document.body.prepend(mk(above)); document.body.append(mk(below)); }", [above, below])


def test_hover_shows_card_for_loaded_thumbnail(page, hn):
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    assert page.evaluate("() => matchMedia('(hover: hover)').matches"), "headless browser reports no mouse hover"
    before = len(hn.api_requests)
    hover_thumb(page, 1001)
    page.wait_for_function("() => document.querySelector('.hnp-card')?.classList.contains('hnp-card-open')"
                           " && document.querySelector('.hnp-card img').naturalWidth > 0", timeout=5000)
    state = page.evaluate(CARD_JS)
    thumb_src = page.evaluate("() => document.getElementById('1001').querySelector('.hnp-thumb img').src")
    assert state["src"] == thumb_src and state["natural"] > 0
    assert state["domain"] == "epoch.ai" and state["domainHidden"] is False
    # the thumbnail zooms on hover (CSS transition 0.2s)
    page.wait_for_function("() => getComputedStyle(document.getElementById('1001').querySelector('.hnp-thumb img')).transform"
                           ".startsWith('matrix(1.1,')", timeout=2000)
    assert len(hn.api_requests) == before, "opening the card must not call the API"
    page.mouse.move(2, 2)
    page.wait_for_function("() => !document.querySelector('.hnp-card').classList.contains('hnp-card-open')",
                           timeout=2000)


def test_hover_on_letter_tile_shows_no_card(page):
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    hover_thumb(page, 1003)  # Ask HN: no image, only the letter tile
    page.wait_for_timeout(300)
    assert page.evaluate("() => !!document.querySelector('.hnp-card-open')") is False


def test_card_stays_inside_window_near_bottom(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size({"width": 900, "height": 420})
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    add_spacers(page)
    page.evaluate("() => { const t = document.getElementById('1001').querySelector('.hnp-thumb').getBoundingClientRect();"
                  " window.scrollBy(0, t.top - (innerHeight - 100)); }")
    hover_thumb(page, 1001)
    page.wait_for_function("() => document.querySelector('.hnp-card')?.classList.contains('hnp-card-open')"
                           " && document.querySelector('.hnp-card img').naturalWidth > 0", timeout=5000)
    state = page.evaluate("""() => { const t = document.getElementById('1001').querySelector('.hnp-thumb').getBoundingClientRect();
        return { thumbTop: t.top, vw: innerWidth, vh: innerHeight }; }""")
    box = page.evaluate(CARD_JS)["box"]
    assert box["left"] >= 0 and box["top"] >= 0, box
    assert box["right"] <= state["vw"] and box["bottom"] <= state["vh"], (box, state)
    assert box["top"] < state["thumbTop"], "card should have moved up to fit"


def test_scroll_closes_card(page):
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    add_spacers(page)
    hover_thumb(page, 1001)
    page.wait_for_function("() => document.querySelector('.hnp-card')?.classList.contains('hnp-card-open')",
                           timeout=5000)
    # Scroll a little so the cursor stays on the thumbnail: only the scroll itself may close the card.
    box = page.locator('[id="1001"] .hnp-thumb').bounding_box()
    cy = box["y"] + box["height"] / 2
    page.mouse.wheel(0, 20)
    page.wait_for_function("() => window.scrollY > 0", timeout=2000)
    still = page.evaluate("([cy]) => { const r = document.getElementById('1001').querySelector('.hnp-thumb')"
                          ".getBoundingClientRect(); return r.top <= cy && cy <= r.bottom; }", [cy])
    assert still, "cursor left the thumbnail; the test would not isolate scrolling"
    page.wait_for_function("() => !document.querySelector('.hnp-card').classList.contains('hnp-card-open')",
                           timeout=2000)


# ----- full-screen viewer -----

VIEWPORT = {"width": 1280, "height": 800}
FIT_WIDTH = 1200 * min(1280 / 1200, 800 / 630) * 0.92  # what the viewer's Fit gives for BIG_PNG in VIEWPORT

VIEWER_JS = """() => {
    const d = document.querySelector('dialog.hnp-viewer');
    const img = d?.querySelector('.hnp-viewer-img');
    if (!img) return { open: false };
    const r = img.getBoundingClientRect();
    const link = d.querySelector('.hnp-viewer-title');
    const desc = d.querySelector('.hnp-viewer-desc');
    return {
        open: d.open, src: img.getAttribute('src'), loading: img.getAttribute('loading'),
        natural: img.naturalWidth, vw: innerWidth, vh: innerHeight,
        rect: { left: r.left, top: r.top, width: r.width, height: r.height, right: r.right, bottom: r.bottom },
        title: link.textContent, href: link.getAttribute('href'), target: link.target, rel: link.rel,
        domain: d.querySelector('.hnp-viewer-domain').textContent,
        desc: desc.textContent, descChildren: desc.children.length, xss: window.hnpXss ?? null,
        cardOpen: !!document.querySelector('.hnp-card')?.classList.contains('hnp-card-open'),
    };
}"""

# Resolves once the picture's box has not changed for 10 frames (the eased animation has stopped).
SETTLE_JS = """() => new Promise((resolve) => {
    let last = '', same = 0;
    const tick = () => {
        const r = document.querySelector('.hnp-viewer-img').getBoundingClientRect();
        const key = [r.left, r.top, r.width, r.height].join(',');
        same = key === last ? same + 1 : 0;
        last = key;
        if (same >= 10) resolve(key); else requestAnimationFrame(tick);
    };
    tick();
})"""


def viewer(page):
    return page.evaluate(VIEWER_JS)


def settle(page):
    page.evaluate(SETTLE_JS)


def wait_viewer(page):
    page.wait_for_function("() => { const d = document.querySelector('dialog.hnp-viewer');"
                           " return !!d?.open && d.querySelector('.hnp-viewer-img').classList.contains('hnp-viewer-ready'); }",
                           timeout=5000)
    settle(page)


def wait_viewer_closed(page):
    page.wait_for_function("() => !document.querySelector('dialog.hnp-viewer')?.open", timeout=3000)


def open_viewer(page, story_id=1001):
    """Real mouse: hover the thumbnail, then click its centre."""
    hover_thumb(page, story_id)
    box = page.locator(f'[id="{story_id}"] .hnp-thumb').bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    wait_viewer(page)


def focused_story_id(page):
    return page.evaluate("() => { const a = document.activeElement;"
                         " return a.classList.contains('hnp-thumb') ? a.closest('tr.athing').id : null; }")


def centre_of(rect):
    return (rect["left"] + rect["right"]) / 2, (rect["top"] + rect["bottom"]) / 2


def test_click_opens_viewer_with_story_details(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    hn.entries["1001"]["description"] = '<img src=x onerror="window.hnpXss=1"><b>bold</b>'
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    hover_thumb(page, 1001)
    page.wait_for_function("() => document.querySelector('.hnp-card')?.classList.contains('hnp-card-open')"
                           " && document.querySelector('.hnp-card img').naturalWidth > 0", timeout=5000)
    box = page.locator('[id="1001"] .hnp-thumb').bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    wait_viewer(page)
    state = viewer(page)
    assert state["open"] and state["natural"] == 1200, state
    assert state["loading"] is None, "viewer image must not be lazy: HN's CSP blocks lazy images"
    assert state["src"] == BIG_IMG
    r = state["rect"]
    assert r["left"] >= 0 and r["top"] >= 0 and r["right"] <= state["vw"] and r["bottom"] <= state["vh"], r
    assert page.url == LISTING_URL
    assert (state["title"], state["href"]) == (STORIES[0]["title"], STORIES[0]["url"])
    assert (state["target"], state["rel"]) == ("_blank", "noopener noreferrer")
    assert state["domain"] == "epoch.ai"
    assert state["desc"] == hn.entries["1001"]["description"] and state["descChildren"] == 0
    assert state["xss"] is None
    assert state["cardOpen"] is False, "the hover card must close when the viewer opens"


def test_wheel_zooms_at_cursor_and_page_does_not_scroll(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    add_spacers(page)
    page.evaluate("() => window.scrollTo(0, 100)")
    open_viewer(page)
    y0 = page.evaluate("() => window.scrollY")
    assert y0 > 0, "the page must be scrollable for this test to mean anything"
    before = viewer(page)["rect"]
    px, py = 640 + 250, 400 - 150  # off-centre, on the picture
    fx, fy = (px - before["left"]) / before["width"], (py - before["top"]) / before["height"]
    page.mouse.move(px, py)
    page.mouse.wheel(0, -300)
    settle(page)
    after = viewer(page)["rect"]
    assert after["width"] > before["width"] * 1.5, "wheel up did not zoom in"
    assert abs(after["left"] + fx * after["width"] - px) <= 2, "picture point moved away from the cursor (x)"
    assert abs(after["top"] + fy * after["height"] - py) <= 2, "picture point moved away from the cursor (y)"
    assert page.evaluate("() => window.scrollY") == y0, "the page scrolled behind the viewer"


def test_drag_pans_then_fit_and_actual_size_controls(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    open_viewer(page)
    start = viewer(page)["rect"]
    page.mouse.move(400, 300)
    page.mouse.down()
    page.mouse.move(460, 330, steps=6)
    page.mouse.up()
    settle(page)
    panned = viewer(page)["rect"]
    assert abs((panned["left"] - start["left"]) - 60) < 1 and abs((panned["top"] - start["top"]) - 30) < 1, panned
    assert viewer(page)["open"], "a drag must not close the viewer"

    page.click('[data-zoom="fit"]')
    settle(page)
    fitted = viewer(page)["rect"]
    assert abs(fitted["width"] - FIT_WIDTH) < 1, fitted
    assert all(abs(c - t) < 1 for c, t in zip(centre_of(fitted), (640, 400))), fitted

    page.click('[data-zoom="actual"]')
    settle(page)
    actual = viewer(page)["rect"]
    assert abs(actual["width"] - 1200) < 0.5 and abs(actual["height"] - 630) < 0.5, actual

    page.click('[data-zoom="fit"]')
    page.keyboard.press("+")
    settle(page)
    assert abs(viewer(page)["rect"]["width"] - FIT_WIDTH * 1.25) < 1, "+ key"
    page.keyboard.press("0")
    settle(page)
    assert abs(viewer(page)["rect"]["width"] - FIT_WIDTH) < 1, "0 key"


def test_double_click_toggles_between_fit_and_2x(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    open_viewer(page)
    page.mouse.dblclick(640, 400)
    settle(page)
    assert abs(viewer(page)["rect"]["width"] - 2400) < 1, "double-click did not zoom to 2x"
    assert viewer(page)["open"]
    page.mouse.dblclick(640, 400)
    settle(page)
    assert abs(viewer(page)["rect"]["width"] - FIT_WIDTH) < 1, "second double-click did not return to fit"


def test_escape_closes_and_returns_focus_to_thumbnail(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    open_viewer(page)
    page.keyboard.press("Escape")
    wait_viewer_closed(page)
    assert focused_story_id(page) == "1001"
    page.wait_for_timeout(300)  # the browser re-enters the thumbnail under the still cursor; the card must stay shut
    assert page.evaluate("() => document.querySelector('.hnp-card')?.classList.contains('hnp-card-open') ?? false") is False


def test_click_beside_picture_closes_but_drag_does_not(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    open_viewer(page)
    page.mouse.click(20, 20)  # beside the picture (fit leaves a 52 px margin at the top left)
    wait_viewer_closed(page)
    assert focused_story_id(page) == "1001"

    open_viewer(page)
    page.mouse.move(20, 20)
    page.mouse.down()
    page.mouse.move(22, 21)  # 2.2 px of hand jitter
    page.mouse.up()
    wait_viewer_closed(page)

    open_viewer(page)
    page.mouse.move(20, 20)
    page.mouse.down()
    page.mouse.move(30, 20, steps=4)  # a real 10 px drag
    page.mouse.up()
    settle(page)
    assert viewer(page)["open"], "a 10 px drag beside the picture must not close the viewer"


def test_close_button_closes_viewer(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    open_viewer(page)
    page.click(".hnp-viewer-close")
    wait_viewer_closed(page)
    assert focused_story_id(page) == "1001"


def test_ctrl_click_follows_story_link_instead_of_opening_viewer(page, hn):
    hn.entries["1003"]["image_url"] = BIG_IMG
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    # A popup opened by Ctrl+click is not routed (its document would load from the network), so the
    # default action is cancelled after the page's own handlers ran: defaultPrevented shows what the viewer code did.
    page.evaluate("() => document.addEventListener('click', (e) => {"
                  " window.hnpClick = [e.ctrlKey, e.defaultPrevented]; e.preventDefault(); }, { once: true })")
    page.click('[id="1003"] .hnp-thumb', modifiers=["Control"])
    assert page.evaluate("() => window.hnpClick") == [True, False], "Ctrl+click must keep the link's default action"
    assert viewer(page)["open"] is False
    assert page.url == LISTING_URL


def test_letter_tile_click_goes_to_story(page, hn):
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    attrs = page.evaluate("() => { const a = document.querySelector('[id=\"1003\"] .hnp-thumb');"
                          " return [a.getAttribute('aria-hidden'), a.tabIndex]; }")
    assert attrs == ["true", -1], "a letter tile stays a decorative link"
    page.click('[id="1003"] .hnp-thumb')
    page.wait_for_url("https://news.ycombinator.com/item?id=1003", timeout=5000)


def test_keyboard_enter_and_space_open_viewer(page, hn):
    hn.entries["1001"]["image_url"] = BIG_IMG
    page.set_viewport_size(VIEWPORT)
    page.goto(LISTING_URL)
    wait_ready(page, len(STORIES))
    link = page.locator('[id="1001"] .hnp-thumb')
    info = link.evaluate("a => ({ role: a.getAttribute('role'), label: a.getAttribute('aria-label'),"
                         " hidden: a.getAttribute('aria-hidden'), tab: a.tabIndex })")
    assert info == {"role": "button", "label": f"View image: {STORIES[0]['title']}", "hidden": None, "tab": 0}, info

    link.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    ring = link.evaluate("a => a.matches(':focus-visible') && getComputedStyle(a).outlineStyle")
    assert ring == "solid", "focused thumbnail must show an outline"

    page.keyboard.press("Enter")
    wait_viewer(page)
    assert page.url == LISTING_URL
    page.keyboard.press("Escape")
    wait_viewer_closed(page)
    assert focused_story_id(page) == "1001"

    page.keyboard.press("Space")
    wait_viewer(page)
    page.keyboard.press("Escape")
    wait_viewer_closed(page)
