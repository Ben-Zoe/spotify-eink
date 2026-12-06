/* core-ui · kleine Helfer ohne Abhängigkeiten. Stellt window.CoreUI bereit.
   Einbinden: <script src="core-ui.js" defer></script> */
(function () {
  "use strict";
  const doc = document, root = doc.documentElement;

  /* ---------- DOM ---------- */
  const el = (tag, cls, text) => { const e = doc.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const SVGNS = "http://www.w3.org/2000/svg";
  const sv = (tag, attrs) => { const e = doc.createElementNS(SVGNS, tag); for (const k in attrs || {}) e.setAttribute(k, attrs[k]); return e; };
  /* Wert einer Variable. Farben in light-dark() werden zur tatsächlichen Farbe aufgelöst (für SVG, Canvas …) */
  let probe;
  const css = (name, from) => {
    const raw = getComputedStyle(from || root).getPropertyValue(name).trim();
    if (!raw.includes("light-dark(")) return raw;
    if (!probe) { probe = doc.createElement("i"); probe.style.display = "none"; }
    (from || doc.body || root).append(probe);
    probe.style.color = `var(${name})`;
    const c = getComputedStyle(probe).color; probe.remove(); return c || raw;
  };

  /* ---------- Theme ---------- */
  const KEY = "coreui-look";
  const listeners = [];
  const theme = {
    list: ["papier", "modern"],
    get() { return {theme: root.dataset.theme || "papier", scheme: root.dataset.scheme || "auto"}; },
    /** Aktiver Modus nach Auflösung von "auto": "light" oder "dark" */
    resolved() {
      const s = root.dataset.scheme || "auto";
      return s === "auto" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : s;
    },
    /** set({theme, scheme}, {persist=true}) – setzt die Attribute am <html>, merkt sich die Wahl */
    set(look, opts) {
      look = Object.assign(theme.get(), look || {});
      root.dataset.theme = look.theme;
      root.dataset.scheme = look.scheme;
      if (!opts || opts.persist !== false) { try { localStorage.setItem(KEY, JSON.stringify(look)); } catch (e) {} }
      syncMeta();
      listeners.forEach((f) => f(look));
      return look;
    },
    onChange(fn) { listeners.push(fn); },
  };
  function syncMeta() {   // Browserleiste in Hintergrundfarbe
    let m = doc.querySelector('meta[name="theme-color"]');
    if (!m) { m = el("meta"); m.name = "theme-color"; doc.head.append(m); }
    requestAnimationFrame(() => { const c = getComputedStyle(doc.body || root).backgroundColor; if (c) m.content = c; });
  }
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { syncMeta(); listeners.forEach((f) => f(theme.get())); });

  /* ---------- Regler: Füllstand als --v ---------- */
  const fill = (r) => { const min = +r.min || 0, max = r.max === "" ? 100 : +r.max; r.style.setProperty("--v", ((r.value - min) / (max - min || 1)) * 100 + "%"); };
  doc.addEventListener("input", (e) => { if (e.target.matches && e.target.matches('input[type="range"]')) fill(e.target); }, true);
  const fillAll = () => doc.querySelectorAll('input[type="range"]').forEach(fill);

  /* ---------- Toast ---------- */
  let toastEl, toastTimer;
  function toast(msg, ms) {
    if (!toastEl) { toastEl = el("div", "ui-toast"); toastEl.setAttribute("role", "status"); doc.body.append(toastEl); }
    toastEl.textContent = msg; toastEl.classList.add("show");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => toastEl.classList.remove("show"), ms || 2600);
  }

  /* ---------- Tooltip: CoreUI.tip.show(anker, (box) => {...}, event) ---------- */
  let tipEl;
  const tip = {
    show(anchor, fillFn, ev) {
      if (!tipEl) { tipEl = el("div", "ui-tip"); tipEl.setAttribute("role", "tooltip"); doc.body.append(tipEl); }
      tipEl.replaceChildren(); fillFn(tipEl); tipEl.classList.add("show");
      const r = anchor.getBoundingClientRect(), t = tipEl.getBoundingClientRect();
      let x = ev && ev.clientX != null ? ev.clientX + 14 : r.left + r.width / 2 - t.width / 2;
      let y = ev && ev.clientY != null ? ev.clientY - t.height - 12 : r.top - t.height - 8;
      x = Math.max(8, Math.min(innerWidth - t.width - 8, x)); if (y < 8) y = (ev && ev.clientY != null ? ev.clientY : r.bottom) + 16;
      tipEl.style.left = x + "px"; tipEl.style.top = y + "px";
    },
    row(box, color, value, label) {
      const d = el("div"); const k = el("span", "key"); k.style.background = color;
      d.append(k, el("b", null, value), doc.createTextNode(" " + label)); box.append(d);
    },
    hide() { if (tipEl) tipEl.classList.remove("show"); },
  };

  /* ---------- Sperrbildschirm für lange Vorgänge ---------- */
  let busyEl;
  const busy = {
    /** show({title, text, steps: [..], current: index, hint}) */
    show(o) {
      if (!busyEl) {
        busyEl = el("div", "ui-busy"); busyEl.setAttribute("role", "alertdialog"); busyEl.setAttribute("aria-modal", "true"); busyEl.tabIndex = -1;
        busyEl.innerHTML = '<div class="box"><span class="spin"></span><h2></h2><p></p><ol></ol><p class="muted hint2"></p></div>';
        doc.body.append(busyEl);
      }
      busy.update(o); busyEl.hidden = false; busyEl.focus();
    },
    update(o) {
      if (!busyEl) return busy.show(o);
      const q = (s) => busyEl.querySelector(s);
      if (o.title != null) q("h2").textContent = o.title;
      if (o.text != null) q("p").textContent = o.text;
      q(".hint2").textContent = o.hint || ""; q(".hint2").hidden = !o.hint;
      q(".spin").classList.toggle("stop", !!o.stopped);
      if (o.steps) {
        const cur = o.current == null ? -1 : o.current;
        q("ol").replaceChildren(...o.steps.map((s, i) => el("li", i < cur ? "" : i === cur ? "cur" : "todo", s)));
      }
      q("ol").hidden = !o.steps;
    },
    hide() { if (busyEl) busyEl.hidden = true; },
    done(msg) { busy.hide(); if (msg) toast(msg); },
  };

  /* ---------- Glatte Kurve durch Punkte (monoton, keine Überschwinger) ---------- */
  function smooth(p, yMax) {
    if (p.length < 2) return p.length ? `M${p[0][0]},${p[0][1]}` : "";
    const n = p.length, d = [], m = [];
    for (let i = 0; i < n - 1; i++) d.push((p[i + 1][1] - p[i][1]) / (p[i + 1][0] - p[i][0] || 1));
    m[0] = d[0]; m[n - 1] = d[n - 2];
    for (let i = 1; i < n - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
    for (let i = 0; i < n - 1; i++) {
      if (d[i] === 0) { m[i] = m[i + 1] = 0; continue; }
      const a = m[i] / d[i], b = m[i + 1] / d[i], h = a * a + b * b;
      if (h > 9) { const t = 3 / Math.sqrt(h); m[i] = t * a * d[i]; m[i + 1] = t * b * d[i]; }
    }
    let s = `M${p[0][0]},${p[0][1]}`;
    for (let i = 0; i < n - 1; i++) {
      const dx = (p[i + 1][0] - p[i][0]) / 3;
      let y1 = p[i][1] + m[i] * dx, y2 = p[i + 1][1] - m[i + 1] * dx;
      if (yMax != null) { y1 = Math.min(y1, yMax); y2 = Math.min(y2, yMax); }
      s += `C${p[i][0] + dx},${y1} ${p[i + 1][0] - dx},${y2} ${p[i + 1][0]},${p[i + 1][1]}`;
    }
    return s;
  }

  /* ---------- Icons (24er Raster, Strich) ---------- */
  const P = {
    home: '<path d="M4 11l8-7 8 7v9H4z"/><path d="M10 20v-6h4v6"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
    star: '<path d="M12 3l2.6 5.6 6 .7-4.5 4.1 1.2 6L12 16.4 6.7 19.4l1.2-6L3.4 9.3l6-.7z"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    chart: '<path d="M5 20V12M10 20V5M15 20v-9M20 20v-5"/>',
    layout: '<rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M3 9h18M10 9v11"/>',
    screen: '<rect x="3" y="4" width="18" height="14" rx="1.5"/><path d="M9 21h6"/>',
    person: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M5.5 18.5l1.7-1.7M16.8 7.2l1.7-1.7"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
  };
  const icon = (name, extra) =>
    `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"${extra || ""}>${P[name] || name}</svg>`;

  /* ---------- Navigation: CoreUI.nav(element, [{href, label, icon, badge, end}], {current}) ---------- */
  function nav(host, items, opts) {
    const here = (opts && opts.current) || (location.pathname.replace(/\/+$/, "") || "/");
    host.classList.add("tabs");
    host.replaceChildren(...items.map((it) => {
      const a = el("a"); a.href = it.href; if (it.end) a.className = "end";
      if (it.href === here) a.setAttribute("aria-current", "page");
      a.innerHTML = icon(it.icon || "home"); a.append(el("span", null, it.label));
      if (it.badge != null) { const b = el("span", it.badge === true ? "badge dot" : "badge"); if (it.badge !== true) b.textContent = it.badge; a.append(b); }
      return a;
    }));
    return host;
  }

  window.CoreUI = {el, sv, css, theme, toast, tip, busy, smooth, icon, icons: P, nav, fillRanges: fillAll, version: "0.1.0"};
  // Gespeicherte Wahl sofort anwenden (Script im <head> ohne defer: kein Aufblitzen), Rest nach dem Laden
  if (!root.hasAttribute("data-theme")) {
    try { const l = JSON.parse(localStorage.getItem(KEY) || "null"); if (l) { root.dataset.theme = l.theme; root.dataset.scheme = l.scheme; } } catch (e) {}
  }
  const ready = () => { syncMeta(); fillAll(); };
  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", ready); else ready();
})();
