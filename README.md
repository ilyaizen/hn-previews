# HN Previews

![HN Previews on the Hacker News front page](docs/screenshots/01-front-page.png)

A Chrome/Edge extension that adds a 112×63 thumbnail and a short description to each story on [news.ycombinator.com](https://news.ycombinator.com/), and a full-screen viewer for the thumbnail's picture. Listing pages only (`/news`, `/show`, `/ask`, etc.); item pages are left unchanged.

Not affiliated with Y Combinator.

## Install (load unpacked)

1. Open `chrome://extensions` (or `edge://extensions`).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select this folder.
4. Open https://news.ycombinator.com/.

## How it works

- Each story row gets a thumbnail cell after the vote arrows. Until data arrives it shows a grey tile with the first letter of the site name (or `Y`).
- One request per page scan to `https://hn.is-ai-good-yet.com/api/story-images`, in chunks of 60 story IDs. Stories the API has no data for keep the tile.
- A description, when the API returns one, is shown below the title (two lines max). It is inserted as text, never as HTML.
- Under 750px wide the thumbnail is 72×41.
- Hover (mouse only): a loaded thumbnail zooms slightly, and one shared card opens beside it with a larger copy of the image and the site's domain. The card is placed inside the window, closes on mouse-leave or scroll, and reuses the thumbnail's cached image. It does not open for a letter tile, nor for a thumbnail that appears under a cursor that has not moved, nor when the viewer closes over a thumbnail until the pointer moves again. The card has no favicon, so no domain is sent to a third party.
- Viewer: a plain click on a loaded thumbnail, or Enter/Space when it has keyboard focus, opens the picture full-screen. Ctrl, Shift, Alt, middle-click, and the letter tile follow the story link as usual.
  - Wheel zooms at the cursor. Drag pans. Two-finger pinch zooms (not tested on a touch device). Double-click toggles between fit and 2×.
  - Keys: `+` / `=` zoom in, `-` zooms out, `0` fits, `Esc` closes. A click beside the picture closes it too (a press that moves more than 4 px is a drag, not a close).
  - Bottom bar: the title (opens the story in a new tab), the site's domain, the description, and `+`, `−`, `1:1`, `Fit` buttons. The `✕` button closes. Closing returns focus to the thumbnail.
- Respects `prefers-reduced-motion`: the zoom, the fade and the viewer's easing are not animated.
- Rows added later by HN (for example after clicking "hide") are picked up automatically.

## Privacy

- The extension has no permissions, no storage and no options page.
- The story IDs on the page are sent to `hn.is-ai-good-yet.com`. The request has no cookies (`credentials: omit`). Your browser's default referrer policy applies, so the API sees the page origin.
- Thumbnail images are loaded from the image hosts the API returns, with no referrer. Those hosts see your IP address.
- The viewer shows the same image that the thumbnail already loaded, so it sends nothing new. Opening the story (title link or Ctrl+click) is an ordinary link navigation to the story's own URL.

See [PRIVACY.md](PRIVACY.md) for the full statement.

## Known limits

- Depends on HN's current markup (`tr.athing.submission`, `.titleline`, the subtext row after each story). A markup change breaks the feature silently.
- If the API request fails, a warning goes to the console and the tiles stay. Rows already handled are not retried until the page is reloaded.
- HN sends `img-src 'self'`, yet on Chrome 160 eager images created by the content script loaded anyway, while `loading="lazy"` images were blocked. The script therefore sets no `loading` attribute.
- Coverage depends on the API. Many stories will keep the letter tile.

## Development

Offline regression tests (pytest + Playwright, Chromium with the extension loaded). No network access: all requests are served or aborted by the test.

From the repository root:

```
uv run --no-project --with pytest --with playwright python -m pytest tests -q
```

Set `HNP_EXT_DIR` to a copy of the extension folder to run the suite against that copy instead.
