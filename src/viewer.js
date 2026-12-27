// HN Previews: full-screen pan-and-zoom viewer for a story image.
// Loaded before content.js (manifest order). Content scripts of one extension share a
// global scope, so this IIFE publishes its entry point as globalThis.hnpOpenViewer.
(() => {
  "use strict";

  const MIN_SCALE = 0.05;
  const MAX_SCALE = 8;
  const FIT_SHARE = 0.92; // a fitted picture leaves a margin inside the window
  const EASE = 0.18;
  const WHEEL_RATE = 0.0015;
  const DRAG_SLOP = 4; // px of total movement from the press point before it counts as a drag

  let dialog = null;
  let stage = null;
  let img = null;
  let frame = 0; // requestAnimationFrame id, 0 when idle

  // target: where the view is heading. shown: what is painted now, eased towards target.
  const target = { x: 0, y: 0, scale: 1 };
  const shown = { x: 0, y: 0, scale: 1 };
  const pointers = new Map(); // pointerId -> { x, y }
  let press = null; // { x, y, moved, onImage } for the gesture in progress

  function clamp(v, lo, hi) {
    return Math.min(Math.max(v, lo), hi);
  }

  // Scales the view so the picture point under (px, py), measured from the stage centre, stays put.
  function zoomAt(view, px, py, scale) {
    const next = clamp(scale, MIN_SCALE, MAX_SCALE);
    const ratio = next / view.scale;
    return { x: px - (px - view.x) * ratio, y: py - (py - view.y) * ratio, scale: next };
  }

  function fitScale() {
    const box = stage.getBoundingClientRect();
    const fit = Math.min(box.width / img.naturalWidth, box.height / img.naturalHeight) * FIT_SHARE;
    return clamp(fit, MIN_SCALE, MAX_SCALE);
  }

  // A window point, measured from the stage centre.
  function stagePoint(clientX, clientY) {
    const box = stage.getBoundingClientRect();
    return [clientX - box.left - box.width / 2, clientY - box.top - box.height / 2];
  }

  function paint() {
    img.style.transform = `translate(${shown.x}px, ${shown.y}px) scale(${shown.scale})`;
  }

  function animate() {
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const ease = reduced ? 1 : EASE;
    let moving = false;
    for (const [key, near] of [["x", 0.05], ["y", 0.05], ["scale", 0.001]]) {
      const gap = target[key] - shown[key];
      if (Math.abs(gap) > near) {
        shown[key] += gap * ease;
        moving = true;
      } else {
        shown[key] = target[key];
      }
    }
    paint();
    frame = moving ? requestAnimationFrame(animate) : 0;
  }

  function go(view) {
    Object.assign(target, view);
    if (!frame) frame = requestAnimationFrame(animate);
  }

  function zoomBy(factor, px = 0, py = 0) {
    go(zoomAt(target, px, py, target.scale * factor));
  }

  function fit() {
    if (img.naturalWidth) go({ x: 0, y: 0, scale: fitScale() });
  }

  function actualSize() {
    go({ x: 0, y: 0, scale: 1 });
  }

  // Midpoint and spacing of the active pointers (one pointer: gap 0).
  function middle() {
    const [a, b = a] = pointers.values();
    return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, gap: Math.hypot(b.x - a.x, b.y - a.y) };
  }

  function onPointerDown(e) {
    if (e.button !== 0) return;
    e.preventDefault();
    stage.setPointerCapture(e.pointerId);
    if (pointers.size === 0) {
      const r = img.getBoundingClientRect();
      press = {
        x: e.clientX,
        y: e.clientY,
        moved: false,
        onImage: e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom,
      };
    } else {
      press.moved = true; // a second finger is a pinch, never a click
    }
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
  }

  function onPointerMove(e) {
    if (!pointers.has(e.pointerId)) return;
    const before = middle();
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const after = middle();
    if (Math.hypot(e.clientX - press.x, e.clientY - press.y) > DRAG_SLOP) press.moved = true;

    let view = target;
    if (before.gap > 0 && after.gap > 0) {
      const [px, py] = stagePoint(before.x, before.y);
      view = zoomAt(target, px, py, target.scale * after.gap / before.gap);
    }
    go({ x: view.x + after.x - before.x, y: view.y + after.y - before.y, scale: view.scale });
  }

  // A press that ends without a drag, away from the picture, closes the viewer.
  function onPointerUp(e) {
    if (!pointers.delete(e.pointerId) || pointers.size > 0) return;
    const gesture = press;
    press = null;
    if (e.type === "pointerup" && !gesture.moved && !gesture.onImage) close();
  }

  // Attached to the whole dialog: the page behind must never scroll. The bar scrolls nothing and does not zoom.
  function onWheel(e) {
    e.preventDefault();
    if (e.target.closest(".hnp-viewer-bar")) return;
    const [px, py] = stagePoint(e.clientX, e.clientY);
    zoomBy(Math.exp(-e.deltaY * WHEEL_RATE), px, py);
  }

  // Toggles: at fit it goes to 2x at the click point, anywhere else it goes back to fit.
  function onDoubleClick(e) {
    if (!img.naturalWidth) return;
    if (Math.abs(target.scale - fitScale()) < 0.01) {
      const [px, py] = stagePoint(e.clientX, e.clientY);
      go(zoomAt(target, px, py, 2));
    } else {
      fit();
    }
  }

  function onKeyDown(e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return; // leave browser zoom shortcuts alone
    if (e.key === "+" || e.key === "=") zoomBy(1.25);
    else if (e.key === "-") zoomBy(0.8);
    else if (e.key === "0") fit();
    else return;
    e.preventDefault();
  }

  const ZOOM_ACTIONS = {
    in: () => zoomBy(1.25),
    out: () => zoomBy(0.8),
    actual: actualSize,
    fit,
  };

  // Snaps the picture to fit once it has decoded. The dialog is already open here, so the stage has a size.
  function onImageLoad() {
    if (!img.naturalWidth) return;
    const view = { x: 0, y: 0, scale: fitScale() };
    Object.assign(target, view);
    Object.assign(shown, view);
    paint();
    img.classList.add("hnp-viewer-ready");
  }

  function stopGesture() {
    pointers.clear();
    press = null;
    if (frame) {
      cancelAnimationFrame(frame);
      frame = 0;
    }
  }

  function close() {
    dialog.close();
  }

  // Static markup only. Page data (title, description, domain, URL) goes in through textContent.
  const TEMPLATE =
    '<button type="button" class="hnp-viewer-close" aria-label="Close picture" title="Close picture">&#x2715;</button>' +
    '<div class="hnp-viewer-stage"><img class="hnp-viewer-img" alt="" draggable="false"></div>' +
    '<div class="hnp-viewer-bar">' +
    '<div class="hnp-viewer-info">' +
    '<div class="hnp-viewer-head"><a class="hnp-viewer-title" target="_blank" rel="noopener noreferrer"></a>' +
    '<span class="hnp-viewer-domain"></span></div>' +
    '<div class="hnp-viewer-desc"></div>' +
    "</div>" +
    '<div class="hnp-viewer-keys">' +
    '<button type="button" class="hnp-viewer-zoom" data-zoom="in" aria-label="Zoom in" title="Zoom in">+</button>' +
    '<button type="button" class="hnp-viewer-zoom" data-zoom="out" aria-label="Zoom out" title="Zoom out">&minus;</button>' +
    '<button type="button" class="hnp-viewer-zoom" data-zoom="actual" aria-label="Actual size (1:1)" title="Actual size (1:1)">1:1</button>' +
    '<button type="button" class="hnp-viewer-zoom" data-zoom="fit" aria-label="Fit to screen" title="Fit to screen">Fit</button>' +
    "</div>" +
    "</div>";

  function ensureDialog() {
    if (dialog) return;
    dialog = document.createElement("dialog");
    dialog.className = "hnp-viewer";
    dialog.innerHTML = TEMPLATE;
    stage = dialog.querySelector(".hnp-viewer-stage");
    img = dialog.querySelector(".hnp-viewer-img");

    dialog.querySelector(".hnp-viewer-close").addEventListener("click", close);
    for (const btn of dialog.querySelectorAll("[data-zoom]")) {
      btn.addEventListener("click", () => ZOOM_ACTIONS[btn.dataset.zoom]());
    }
    stage.addEventListener("pointerdown", onPointerDown);
    stage.addEventListener("pointermove", onPointerMove);
    stage.addEventListener("pointerup", onPointerUp);
    stage.addEventListener("pointercancel", onPointerUp);
    stage.addEventListener("dblclick", onDoubleClick);
    dialog.addEventListener("wheel", onWheel, { passive: false });
    dialog.addEventListener("keydown", onKeyDown);
    dialog.addEventListener("close", stopGesture);
    img.addEventListener("load", onImageLoad);
    addEventListener("resize", () => {
      if (dialog.open) fit();
    });

    document.body.append(dialog);
  }

  // Opens the viewer on the given picture. Native dialog focus handling returns focus to the element that was focused before.
  function openViewer({ src, title, url, description, domain }) {
    ensureDialog();
    if (dialog.open) return;
    dialog.setAttribute("aria-label", title || "Picture viewer");
    const link = dialog.querySelector(".hnp-viewer-title");
    link.textContent = title || "";
    link.href = url || "#";
    dialog.querySelector(".hnp-viewer-domain").textContent = domain || "";
    dialog.querySelector(".hnp-viewer-desc").textContent = description || "";
    img.alt = title || "";

    img.classList.remove("hnp-viewer-ready");
    stopGesture();
    Object.assign(target, { x: 0, y: 0, scale: 1 });
    Object.assign(shown, { x: 0, y: 0, scale: 1 });
    paint();

    dialog.showModal(); // before src: the fit needs the stage laid out when the image decodes
    img.referrerPolicy = "no-referrer"; // before src; no loading="lazy" (HN's CSP)
    img.src = src;
    if (img.complete) onImageLoad();
  }

  globalThis.hnpOpenViewer = openViewer;
})();
