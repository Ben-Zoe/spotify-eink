// Gemeinsame Navigation für alle Seiten (eine Stelle statt vieler Kopien)
(function () {
  const RANK = {guest: 1, member: 2, admin: 3};
  const ico = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const tabs = [
    ["/", "Jetzt", '<rect x="3" y="4" width="18" height="14" rx="1.5"/><path d="M9 21h6"/>', "guest"],
    ["/buehne", "Bühne", '<path d="M3 12h2M7 8v8M11 5v14M15 9v6M19 7v10M21 12h0"/>', "guest"],
    ["/musik", "Musik", '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>', "guest"],
    ["/neu", "Neu", '<path d="M12 3l2.6 5.6 6 .7-4.5 4.1 1.2 6L12 16.4 6.7 19.4l1.2-6L3.4 9.3l6-.7z"/>', "member"],
    ["/verlauf", "Verlauf", '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>', "member"],
    ["/statistik", "Statistik", '<path d="M5 20V12M10 20V5M15 20v-9M20 20v-5"/>', "member"],
    ["/layout", "Layout", '<rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M3 9h18M10 9v11"/>', "admin"],
  ];
  const GEAR = '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>';
  const PERSON = '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>';
  const SYS = [["/system", "System"], ["/dns", "DNS"], ["/https", "HTTPS"], ["/fernzugriff", "Fernzugriff"], ["/benutzer", "Benutzer"], ["/konto", "Konto"]];

  const raw = location.pathname.replace(/\/+$/, "") || "/";
  const alias = {"/rueckblick": "/statistik", "/dns": "/system", "/https": "/system", "/fernzugriff": "/system", "/benutzer": "/system"};

  // Abgelaufene Anmeldung: jede API-Antwort 401 führt zur Login-Seite
  const _fetch = window.fetch.bind(window);
  const toLogin = async (r) => {
    let idle = false;
    try { idle = !!(await r.clone().json()).idle; } catch (e) {}
    location.replace("/login?" + (idle ? "idle=1&" : "") + "next=" + encodeURIComponent(location.pathname + location.search));
  };
  window.fetch = async (...args) => {
    const r = await _fetch(...args);
    const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
    if (r.status === 401 && url.startsWith("/api/") && !url.startsWith("/api/auth/")) toLogin(r);
    return r;
  };

  // Automatisch abmelden nach X Minuten ohne Bedienung: Der Pi entscheidet (Sitzung),
  // die Seite meldet echte Bedienung höchstens einmal pro Minute und fragt regelmäßig nach.
  let lastPing = Date.now();
  const touched = () => {
    if (Date.now() - lastPing < 60000) return;
    lastPing = Date.now();
    _fetch("/api/auth/ping", {method: "POST"}).then((r) => { if (r.status === 401) toLogin(r); }).catch(() => {});
  };
  ["pointerdown", "keydown", "wheel", "touchstart"].forEach((ev) => addEventListener(ev, touched, {passive: true, capture: true}));
  setInterval(() => {
    if (document.visibilityState !== "visible") return;
    _fetch("/api/auth/me").then((r) => { if (r.status === 401) toLogin(r); }).catch(() => {});
  }, 60000);

  let cached = null;
  try { cached = JSON.parse(localStorage.getItem("eink_me") || "null"); } catch (e) { cached = null; }
  window.ME = _fetch("/api/auth/me").then((r) => r.ok ? r.json() : Promise.reject(r)).then((me) => {
    try { localStorage.setItem("eink_me", JSON.stringify({role: me.role, name: me.name})); } catch (e) {}
    render(me);
    return me;
  });
  window.ME.catch(() => {});

  const nav = document.getElementById("nav");
  function render(me) {
    if (!nav) return;
    const role = me ? me.role : "member";
    const admin = role === "admin";
    const gear = admin ? ["/system", "System", GEAR] : ["/konto", "Konto", PERSON];
    const here = admin ? (alias[raw] || raw) : (raw === "/konto" ? "/konto" : alias[raw] || raw);
    const link = ([href, label, d], cls) =>
      `<a href="${href}"${cls ? ` class="${cls}"` : ""}${href === here ? ' aria-current="page"' : ""}${cls ? ` aria-label="${label}"` : ""}>${ico(d)}<span>${label}</span></a>`;
    nav.innerHTML = tabs.filter((t) => RANK[role] >= RANK[t[3]]).map((t) => link(t)).join("") + link(gear, "gear");
    // Punkt am Zahnrad: neue Version verfügbar (nur Admin)
    if (admin && me && me.update_available) {
      const g = nav.querySelector("a.gear svg");
      if (g) { const b = document.createElement("b"); b.className = "badge-n badge-up"; b.setAttribute("aria-label", "Update verfügbar"); g.after(b); }
    }
    // Unternavigation im Systembereich (nur Admin)
    const sys = document.getElementById("sysnav");
    if (sys) sys.innerHTML = admin ? `<nav class="pageswitch" aria-label="Systembereich">${SYS.map(([h, l]) =>
      `<a href="${h}"${h === raw ? ' aria-current="page"' : ""}>${l}</a>`).join("")}</nav>` : "";
    // Am Handy passt die Leiste nicht ganz: aktuellen Bereich ins Bild schieben
    const ps = sys && sys.querySelector(".pageswitch"), cur = ps && ps.querySelector('[aria-current="page"]');
    if (cur && ps.scrollWidth > ps.clientWidth) ps.scrollLeft = cur.offsetLeft - ps.offsetLeft - (ps.clientWidth - cur.offsetWidth) / 2;
    // Zähler am Tab "Neu": noch nicht angesehene Releases und Folgen
    if (RANK[role] >= RANK.member && raw !== "/neu") {
      _fetch("/api/neu/unseen").then((r) => r.ok ? r.json() : null).then((d) => {
        const n = d ? d.releases + d.episodes : 0;
        const a = nav.querySelector('a[href="/neu"]');
        if (n && a && !a.querySelector(".badge-n")) {
          const b = document.createElement("b"); b.className = "badge-n"; b.textContent = n > 99 ? "99+" : n;
          b.setAttribute("aria-label", `${n} neu`); a.querySelector("svg").after(b);
        }
      }).catch(() => {});
    }
  }
  render(cached);   // sofort aus dem Zwischenspeicher, dann mit der echten Rolle

  /* ---------- Stil (Papier/Modern, hell/dunkel) ----------
     Der Pi schreibt den Stil schon ins <html>-Tag. Hier nur: live umschalten (Konto-Seite)
     und Regler im Stil „Modern“ bis zur aktuellen Stelle einfärben. */
  const root = document.documentElement;
  window.INKLOOK = {
    get: () => ({theme: root.dataset.theme || "papier", scheme: root.dataset.scheme || "auto"}),
    set(theme, scheme) {
      root.dataset.theme = theme; root.dataset.scheme = scheme;
      const dark = scheme === "dark" || (scheme === "auto" && matchMedia("(prefers-color-scheme: dark)").matches);
      const col = {papier: ["#EDEEEA", "#1D1E1B"], modern: ["#F3F4F8", "#0D0D12"]}[theme] || ["#EDEEEA", "#1D1E1B"];
      document.querySelectorAll('meta[name="theme-color"]').forEach((m) => m.remove());
      const m = document.createElement("meta"); m.name = "theme-color"; m.content = col[dark ? 1 : 0]; document.head.append(m);
      dispatchEvent(new CustomEvent("inklook", {detail: {theme, scheme}}));
    },
  };
  const fillRange = (el) => {
    const min = +el.min || 0, max = el.max === "" ? 100 : +el.max, p = max > min ? ((+el.value - min) / (max - min)) * 100 : 0;
    const v = p.toFixed(1) + "%";
    if (el.style.getPropertyValue("--v") !== v) el.style.setProperty("--v", v);
  };
  const fillAll = () => document.querySelectorAll('input[type="range"]').forEach(fillRange);
  addEventListener("input", (e) => { if (e.target.matches && e.target.matches('input[type="range"]')) fillRange(e.target); }, true);
  setInterval(() => { if (root.dataset.theme === "modern" && document.visibilityState === "visible") fillAll(); }, 500);   // auch wenn die Seite den Wert setzt
  addEventListener("DOMContentLoaded", fillAll);

  /* ---------- Sperrbildschirm bei Update und Neustart ----------
     Während ein Update läuft oder Inklang/der Pi neu startet, funktioniert nichts – darum legt sich
     auf allen offenen Seiten eine Hinweisfläche darüber. Ist der Pi wieder da, lädt die Seite neu. */
  const TEXT = {
    update: ["Update wird installiert", "Bitte nichts antippen, die Seite lädt danach von selbst neu. Dauert meist unter einer Minute."],
    rollback: ["Vorherige Version wird wiederhergestellt", "Bitte nichts antippen, die Seite lädt danach von selbst neu."],
    restart: ["Inklang startet neu", "Einen Moment, die Seite lädt gleich von selbst neu."],
    reboot: ["Der Pi startet neu", "Das dauert etwa eine Minute. Die Seite lädt danach von selbst neu."],
    osupgrade: ["System wird aktualisiert", "Pakete werden installiert, danach startet der Rechner neu. Das kann einige Minuten dauern – bitte nicht den Strom trennen. Die Seite lädt danach von selbst neu."],
    poweroff: ["Der Pi fährt herunter", "Nach etwa 20 Sekunden kannst du den Strom trennen."],
    offline: ["Keine Verbindung zum Pi", "Ist er eingeschaltet und im WLAN? Die Seite versucht es weiter und macht von selbst weiter, sobald er antwortet."],
  };
  const DONE = {osupgrade: "System aktualisiert und neu gestartet", update: "Update installiert", rollback: "Vorherige Version wiederhergestellt", restart: "Inklang läuft wieder", reboot: "Der Pi ist wieder da"};
  const B = {kind: null, down: false, since: 0, version: "", fails: 0, timer: null, box: null};
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  function overlay() {
    if (B.box) return B.box;
    const d = document.createElement("div");
    d.className = "inkbusy"; d.hidden = true; d.setAttribute("role", "alertdialog"); d.setAttribute("aria-modal", "true");
    d.setAttribute("aria-live", "assertive"); d.setAttribute("aria-labelledby", "inkbusyT"); d.tabIndex = -1;
    document.body.append(d); B.box = d; return d;
  }
  function setInert(on) { for (const n of document.body.children) if (n !== B.box) n.inert = on; }
  function show(kind, o = {}) {
    const d = overlay(), [title, text] = TEXT[kind];
    const steps = (o.log || []).map((l) => l.replace(/^\d\d:\d\d:\d\d /, ""));
    const t = o.title || title, x = o.text || text;
    d.innerHTML = `<div class="box"><span class="spin${o.stopped ? " stop" : ""}" aria-hidden="true"></span>
      <h2 id="inkbusyT">${esc(t)}</h2><p>${esc(x)}</p>
      ${steps.length ? `<ol>${steps.map((s, i) => `<li class="${i === steps.length - 1 && !o.stopped ? "cur" : ""}">${esc(s)}</li>`).join("")}</ol>` : ""}
      ${o.hint ? `<p class="hint2">${esc(o.hint)}</p>` : ""}
      ${o.button ? `<button class="btn small secondary" type="button">${esc(o.button)}</button>` : ""}</div>`;
    if (o.button) d.querySelector("button").onclick = o.onButton;
    if (d.hidden) { d.hidden = false; setInert(true); d.focus(); }
  }
  function hide() { if (B.box && !B.box.hidden) { B.box.hidden = true; setInert(false); } B.kind = null; B.down = false; }
  function reload() {
    try { sessionStorage.setItem("inkDone", JSON.stringify({kind: B.kind, from: B.version})); } catch (e) {}
    location.reload();
  }
  async function poll() {
    let d = null;
    try {
      const ctl = new AbortController(), to = setTimeout(() => ctl.abort(), 4000);
      const r = await _fetch("/api/busy", {cache: "no-store", signal: ctl.signal}); clearTimeout(to);
      if (!r.ok) throw new Error(r.status); d = await r.json();
    } catch (e) { d = null; }
    const mins = (Date.now() - B.since) / 60000;
    if (!d) {                                             // Pi antwortet nicht
      B.fails++;
      if (B.kind && B.kind !== "offline") {
        B.down = true;
        if (B.kind === "poweroff") show("poweroff", {title: "Der Pi ist aus", text: "Du kannst jetzt den Strom trennen. Zum Einschalten den Stecker wieder einstecken, die Seite macht dann von selbst weiter.", stopped: true});
        else show(B.kind, {log: B.kind === "update" || B.kind === "rollback"
                              ? [...(B.log || []).filter((l) => !/startet neu/.test(l)), "Inklang startet neu"]
                              : B.kind === "osupgrade" ? [...(B.log || []).filter((l) => !/Neustart/.test(l)), "Rechner startet neu"] : [],
                            hint: mins > (B.kind === "osupgrade" ? 20 : 4) ? "Dauert ungewöhnlich lange. Per SSH nachsehen: journalctl -u spotify-eink -n 50" : ""});
      } else if (B.fails >= 3) {
        if (!B.kind) { B.kind = "offline"; B.since = Date.now(); }
        show("offline", {button: "Ausblenden", onButton: () => { hide(); B.fails = -20; }});   // ~2 Min Ruhe
      }
      return schedule();
    }
    B.fails = 0;
    if (d.busy) {
      if (!B.kind || B.kind === "offline") { B.kind = d.busy.kind; B.since = Date.now(); B.version = B.version || d.version; }
      B.log = d.busy.log;
      show(B.kind, {log: d.busy.log});
    } else if (B.kind === "offline") hide();
    else if (B.kind) {                                    // fertig
      if (B.down || (B.version && d.version !== B.version)) return reload();
      if (d.error) show(B.kind, {title: "Update fehlgeschlagen", text: d.error, stopped: true,
                               button: "Schließen", onButton: () => { hide(); dispatchEvent(new Event("inkbusy-done")); }});
      else { hide(); dispatchEvent(new Event("inkbusy-done")); }
      return schedule(true);
    } else B.version = d.version;
    schedule();
  }
  function schedule(slow) {
    clearTimeout(B.timer);
    const active = B.kind && B.kind !== "offline";
    const ms = slow ? 8000 : !active ? 6000 : B.kind === "poweroff" && B.down ? 10000 : 1500;
    B.timer = setTimeout(() => { if (document.visibilityState === "visible" || active) poll(); else schedule(); }, ms);
  }
  // Von der System-Seite: sofort anzeigen, nicht erst beim nächsten Nachfragen
  window.INKBUSY = {
    start(kind) { B.kind = kind; B.since = Date.now(); B.down = false; B.log = []; show(kind); clearTimeout(B.timer); B.timer = setTimeout(poll, 800); },
  };
  // Nach dem Neuladen: kurz bestätigen, dass alles wieder läuft
  try {
    const done = JSON.parse(sessionStorage.getItem("inkDone") || "null");
    sessionStorage.removeItem("inkDone");
    if (done && DONE[done.kind]) {
      _fetch("/api/busy", {cache: "no-store"}).then((r) => r.json()).then((d) => {
        const n = document.createElement("div"); n.className = "inkdone"; n.setAttribute("role", "status");
        const v = (done.kind === "update" || done.kind === "rollback") && d.version ? ` · jetzt ${d.version}` : "";
        n.innerHTML = `<span aria-hidden="true">✓</span> ${esc(DONE[done.kind] + v)}`;
        document.body.append(n); requestAnimationFrame(() => n.classList.add("show"));
        setTimeout(() => { n.classList.remove("show"); setTimeout(() => n.remove(), 400); }, 6000);
      }).catch(() => {});
    }
  } catch (e) {}
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { clearTimeout(B.timer); poll(); } });
  schedule();
})();
