// Gemeinsame Navigation für alle Seiten (eine Stelle statt vieler Kopien)
(function () {
  const RANK = {guest: 1, member: 2, admin: 3};
  const ico = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const tabs = [
    ["/", "Jetzt", '<rect x="3" y="4" width="18" height="14" rx="1.5"/><path d="M9 21h6"/>', "guest"],
    ["/musik", "Musik", '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>', "guest"],
    ["/neu", "Neu", '<path d="M12 3l2.6 5.6 6 .7-4.5 4.1 1.2 6L12 16.4 6.7 19.4l1.2-6L3.4 9.3l6-.7z"/>', "member"],
    ["/verlauf", "Verlauf", '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>', "member"],
    ["/statistik", "Statistik", '<path d="M5 20V12M10 20V5M15 20v-9M20 20v-5"/>', "member"],
  ];
  const GEAR = '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>';
  const PERSON = '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>';
  const SYS = [["/system", "System"], ["/dns", "DNS"], ["/https", "HTTPS"], ["/benutzer", "Benutzer"], ["/konto", "Konto"]];

  const raw = location.pathname.replace(/\/+$/, "") || "/";
  const alias = {"/rueckblick": "/statistik", "/dns": "/system", "/https": "/system", "/benutzer": "/system"};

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
})();
