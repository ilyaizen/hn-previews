# Privacy

HN Previews is a browser extension that adds thumbnails and short descriptions to news.ycombinator.com listing pages. This page says what leaves your browser and what happens to it.

## Summary

- The extension has no permissions, no storage, no options page, no accounts, no analytics and no cookies.
- Story IDs from the listing page are sent to `hn.is-ai-good-yet.com`, which returns public Hacker News story data.
- Thumbnail images are loaded from third-party image hosts, which see your IP address.
- The API is served behind Cloudflare. The app keeps no per-visitor request logs, but Cloudflare processes standard request data under its own privacy policy.

## What is sent

**To the API.** On listing pages the extension reads the story IDs already on the page and sends them in GET requests to `https://hn.is-ai-good-yet.com/api/story-images?ids=<comma-separated ids>`, 60 IDs per request at most. The requests carry no cookies (`credentials: omit`). The browser's default referrer policy applies, so the API sees the page origin, `https://news.ycombinator.com/`.

**To image hosts.** Thumbnails, the hover card image and the viewer image are loaded from the image hosts the API returns, with no referrer. Those hosts see your IP address, as with any image on a web page. The extension does not send story IDs to them.

**Elsewhere.** Nothing extra. The viewer reuses the image the thumbnail already loaded. Opening a story is an ordinary link navigation to the story's own URL.

## What the server keeps

- The API returns public Hacker News data: the image URL, a short description, the domain, and the story's HN score, position and trend.
- The app keeps no per-visitor request logs; its uvicorn access log is set to WARNING.
- Rate-limit counters are kept per IP in memory only, for about one minute. They reset on restart.
- Responses from the story-images endpoint are cached at Cloudflare for up to 5 minutes, so some requests never reach the app.

Cloudflare, as CDN and proxy, processes standard request data such as IP address and headers under its [privacy policy](https://www.cloudflare.com/privacypolicy/). This statement covers the project's own code and server; it does not claim that nothing is logged anywhere.

## Affiliation

HN Previews is not affiliated with Y Combinator or Hacker News.

## Contact

Open an issue at https://github.com/ilyaizen/hn-previews/issues
