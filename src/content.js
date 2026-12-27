// HN Previews: a thumbnail and a description for each story on news.ycombinator.com.
// Plain content script, no permissions: the API answers with Access-Control-Allow-Origin: *.
(() => {
  "use strict";

  const API = "https://hn.is-ai-good-yet.com/api/story-images";
  const MAX_IDS_PER_REQUEST = 60;
  const handled = new WeakSet(); // story rows already processed
  const observer = new MutationObserver(() => scan());

  // Adds a thumbnail cell to each new story row, then fills in what the API knows.
  // Idempotent: handled rows are skipped, so repeated scans make no changes or requests.
  async function scan() {
    const stories = [];
    const tables = new Set();
    for (const tr of document.querySelectorAll("tr.athing.submission")) {
      if (handled.has(tr) || tr.closest("table.fatitem") || !/^\d+$/.test(tr.id)) continue;
      handled.add(tr);
      tables.add(tr.closest("table"));
      const story = addThumbCell(tr);
      if (story) stories.push(story);
    }
    if (stories.length === 0) return;

    // HN has no class on the story table and re-renders rows in place ('hide' link),
    // so watch the table itself. Our own writes do not add story rows, so this is quiet.
    for (const table of tables) {
      observer.observe(table, { childList: true, subtree: true });
      spanOtherRows(table);
    }

    const images = await fetchImages(stories.map((s) => s.id));
    for (const story of stories) {
      const entry = images.get(story.id);
      if (entry) applyEntry(story, entry);
    }
  }

  // Inserts the thumbnail cell directly before the title cell (works for stories and
  // job rows alike). Returns the handles applyEntry needs, or null when the row lacks
  // the usual parts.
  function addThumbCell(tr) {
    const titleLink = tr.querySelector(".titleline > a");
    const subtextRow = tr.nextElementSibling;
    if (!titleLink || !subtextRow) return null;
    const titleCell = titleLink.closest("td");

    const site = tr.querySelector(".sitestr")?.textContent.trim() || "Y";
    const tile = document.createElement("span");
    tile.textContent = site.charAt(0).toUpperCase();
    const link = document.createElement("a");
    link.className = "hnp-thumb";
    link.href = titleLink.href;
    link.setAttribute("aria-hidden", "true"); // decorative until its image loads, see makeViewable
    link.tabIndex = -1;
    link.append(tile);

    const cell = document.createElement("td");
    cell.className = "hnp-thumb-cell";
    cell.rowSpan = 2; // spans the title row and its subtext row
    cell.append(link);
    titleCell.before(cell);

    const story = { id: tr.id, link, titleLink, titleCell, view: null }; // view is set once the image loads
    // Plain clicks and Enter/Space open the viewer once the image has loaded; modified clicks follow the link.
    link.addEventListener("click", (e) => {
      if (!story.view || e.button !== 0 || hasModifier(e)) return;
      e.preventDefault();
      openViewer(story);
    });
    link.addEventListener("keydown", (e) => {
      if (!story.view || (e.key !== "Enter" && e.key !== " ") || hasModifier(e)) return;
      e.preventDefault(); // Space would scroll the page, and Enter would follow the link
      openViewer(story);
    });
    return story;
  }

  function hasModifier(e) {
    return e.ctrlKey || e.metaKey || e.shiftKey || e.altKey;
  }

  function openViewer(story) {
    hideCard();
    viewerOpenedAt = performance.now();
    story.link.focus({ preventScroll: true }); // the viewer returns focus here when it closes
    hnpOpenViewer({
      src: story.view.src,
      title: story.titleLink.textContent.trim(),
      url: story.titleLink.href,
      description: story.view.description,
      domain: story.view.domain,
    });
  }

  // A loaded thumbnail becomes a button: focusable, named after its story, and opens the viewer.
  function makeViewable(story, view) {
    story.view = view;
    story.link.classList.add("hnp-viewable");
    story.link.removeAttribute("aria-hidden");
    story.link.tabIndex = 0;
    story.link.setAttribute("role", "button");
    story.link.setAttribute("aria-label", `View image: ${story.titleLink.textContent.trim()}`);
  }

  // Other rows (More link, /show intro) get their last cell spanning the thumbnail
  // column too, so their text cannot widen it. Story rows, subtext rows and spacers
  // are left alone.
  function spanOtherRows(table) {
    for (const row of table.rows) {
      if (row.classList.contains("athing") || row.classList.contains("spacer")) continue;
      if (row.querySelector("td.subtext")) continue;
      const last = row.cells[row.cells.length - 1];
      if (last) last.colSpan = 2;
    }
  }

  // Returns Map<id, entry> for ids the API has data for. On failure, warns and
  // returns what it has; the tiles stay in place.
  async function fetchImages(ids) {
    const found = new Map();
    for (let i = 0; i < ids.length; i += MAX_IDS_PER_REQUEST) {
      const chunk = ids.slice(i, i + MAX_IDS_PER_REQUEST);
      try {
        const res = await fetch(`${API}?ids=${chunk.join(",")}`, { credentials: "omit" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const { images = {} } = await res.json();
        for (const id of chunk) {
          if (images[id]) found.set(id, images[id]);
        }
      } catch (err) {
        console.warn("[HN Previews] image lookup failed:", err);
      }
    }
    return found;
  }

  function applyEntry(story, entry) {
    const src = safeHttpUrl(entry.image_url);
    const domain = typeof entry.domain === "string" ? entry.domain.trim() : "";
    const description = typeof entry.description === "string" ? entry.description.trim() : "";
    if (src) {
      const img = document.createElement("img");
      // Do NOT use loading="lazy": HN's CSP is img-src 'self', and on Chrome 160 eager
      // images created by this content script loaded while lazy ones were all blocked.
      img.referrerPolicy = "no-referrer";
      img.decoding = "async";
      img.alt = "";
      img.addEventListener("error", () => img.remove()); // tile shows again
      img.addEventListener("load", () => makeViewable(story, { src, domain, description }));
      img.src = src;
      story.link.append(img);
      if (canHover) attachHover(story.link, img, domain);
    }
    if (description) {
      const desc = document.createElement("div");
      desc.className = "hnp-desc";
      desc.textContent = description; // textContent only, never innerHTML
      story.titleCell.append(desc);
    }
  }

  // ----- Hover preview: a shared card beside a loaded thumbnail, closed on leave or scroll. -----
  const canHover = matchMedia("(hover: hover)").matches; // mouse only, never touch
  const CARD_GAP = 8;
  let lastPointerMoveAt = 0; // pointer moves outside the viewer only
  let viewerOpenedAt = 0;
  let card = null; // built on first use, appended to body, shared by every thumbnail
  let cardImg = null;
  let cardCaption = null;
  let anchor = null; // the thumbnail the card is showing for
  if (canHover) {
    document.addEventListener("pointermove", () => {
      if (!document.querySelector("dialog.hnp-viewer")?.open) lastPointerMoveAt = performance.now();
    }, { passive: true });
    addEventListener("scroll", hideCard, { passive: true, capture: true });
  }

  // Opens the card only for a thumbnail whose image has loaded, and only after the pointer
  // has moved since the thumbnail appeared: a row that materializes under a still cursor stays closed.
  // Closing the viewer with the cursor over a thumbnail makes the browser re-enter it without a move,
  // so a move must come after the viewer opened, and it is not counted while the viewer is open.
  function attachHover(link, img, domain) {
    const createdAt = performance.now();
    link.addEventListener("mouseenter", () => {
      const current = link.querySelector("img");
      const moved = lastPointerMoveAt > Math.max(createdAt, viewerOpenedAt);
      if (current?.complete && current.naturalWidth > 0 && moved) {
        showCard(link, current.src, domain);
      }
    });
    link.addEventListener("mouseleave", hideCard);
  }

  function showCard(thumb, src, domain) {
    if (!card) buildCard();
    anchor = thumb;
    if (cardImg.src !== src) cardImg.src = src; // same URL as the thumbnail, so it comes from cache
    cardCaption.textContent = domain;
    cardCaption.hidden = !domain;
    card.classList.add("hnp-card-open");
    placeCard();
  }

  function hideCard() {
    anchor = null;
    card?.classList.remove("hnp-card-open");
  }

  function buildCard() {
    card = document.createElement("div");
    card.className = "hnp-card";
    card.setAttribute("aria-hidden", "true");
    cardImg = document.createElement("img");
    cardImg.referrerPolicy = "no-referrer"; // before src; no loading="lazy" (HN's CSP)
    cardImg.decoding = "async";
    cardImg.alt = "";
    cardImg.addEventListener("load", () => placeCard()); // real size is known only now
    cardCaption = document.createElement("div");
    cardCaption.className = "hnp-card-domain";
    card.append(cardImg, cardCaption);
    document.body.append(card);
  }

  // Right of the thumbnail with tops aligned. Flips to the left when the right side has no
  // room, then clamps inside the window; a card taller than the window pins to the top.
  function placeCard() {
    if (!anchor) return;
    const r = anchor.getBoundingClientRect();
    const { width: w, height: h } = card.getBoundingClientRect();
    let left = r.right + CARD_GAP;
    if (left + w > innerWidth) left = r.left - CARD_GAP - w;
    left = Math.max(0, Math.min(left, innerWidth - w));
    const top = Math.max(0, Math.min(r.top, innerHeight - h));
    card.style.left = `${left}px`;
    card.style.top = `${top}px`;
  }

  function safeHttpUrl(value) {
    try {
      const url = new URL(value);
      return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
    } catch {
      return null;
    }
  }

  scan();
})();
