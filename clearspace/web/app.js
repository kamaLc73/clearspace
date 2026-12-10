"use strict";
const TOKEN = document.querySelector('meta[name="token"]').content;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

// ================================================================== helpers
async function api(path, body) {
  const opts = { headers: { "X-Token": TOKEN } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  if (opts.method) busy.start();
  try {
    const res = await fetch("/api/" + path, opts);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || res.statusText);
    return data;
  } finally {
    if (opts.method) busy.end();
  }
}

// Activity shown while an action (clean, remove, uninstall...) waits for the server: a sliding line at
// the top, a spinner in the button that started it and the elapsed time in the status bar.
// Quick requests (under 250 ms) show nothing, so the screen doesn't flicker.
const busy = {
  count: 0, timer: null, tick: null, since: 0, btn: null, clicked: null, clickedAt: 0,
  start() { if (this.count++ === 0) this.timer = setTimeout(() => this.show(), 250); },
  end() { if (--this.count === 0) this.hide(); },
  show() {
    this.since = Date.now();
    document.body.classList.add("busy");
    // the button that started it: clicked last (dialog buttons aside) and disabled by its handler
    const b = this.clicked;
    if (b && b.disabled && Date.now() - this.clickedAt < 120000) (this.btn = b).classList.add("working");
    const draw = () => { $("#sb-time").textContent = `${Math.floor((Date.now() - this.since) / 1000)} s`; };
    draw();
    this.tick = setInterval(draw, 1000);
  },
  hide() {
    clearTimeout(this.timer);
    clearInterval(this.tick);
    document.body.classList.remove("busy");
    this.btn?.classList.remove("working");
    this.btn = null;
  },
};
document.addEventListener("click", e => {
  const b = e.target.closest(".btn");
  if (b && !b.closest(".modal")) { busy.clicked = b; busy.clickedAt = Date.now(); }
}, true);
function fmt(bytes) {
  if (!bytes) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), u.length - 1);
  const v = bytes / 1024 ** i;
  return (i === 0 ? v.toFixed(0) : v >= 100 ? v.toFixed(0) : v.toFixed(1)) + " " + u[i];
}
const num = n => (n || 0).toLocaleString("en-US");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pad = n => String(n).padStart(2, "0");
function date(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}
const secs = x => x < 1 ? "under 1 s" : `${x} s`;
const plural = (n, word, many = word + "s") => `${num(n)} ${n === 1 ? word : many}`;
const parentOf = p => { const i = p.replace(/\\$/, "").lastIndexOf("\\"); return i > 2 ? p.slice(0, i) : p.slice(0, 3); };
const copyText = t => navigator.clipboard.writeText(t).then(() => status("Copied: " + t));

function status(msg, kind = "") {
  const el = $("#sb-msg");
  el.textContent = msg;
  el.className = "grow" + (kind === "err" ? " err" : "");
}

// ---------------------------------------------------------------- dialog
let dialogResolve = null;
function dialog({ title, body, ok = "OK", cancel = "Cancel", danger = false }) {
  return new Promise(resolve => {
    $("#modal-title").textContent = title;
    $("#modal-body").innerHTML = body;
    const okBtn = $("#modal-ok"), cancelBtn = $("#modal-cancel");
    okBtn.textContent = ok;
    okBtn.className = "btn primary" + (danger ? " danger" : "");
    cancelBtn.textContent = cancel || "";
    cancelBtn.classList.toggle("hidden", !cancel);
    $("#modal").classList.remove("hidden");
    dialogResolve = v => { $("#modal").classList.add("hidden"); dialogResolve = null; resolve(v); };
    okBtn.onclick = () => dialogResolve(true);
    cancelBtn.onclick = () => dialogResolve(false);
    (cancel ? cancelBtn : okBtn).focus();
  });
}
const message = (title, body) => dialog({ title, body, cancel: null });
const fail = (what, e) => { status(`${what}: ${e.message}`, "err"); return message(what, `<p>${esc(e.message)}</p>`); };

// ---------------------------------------------------------------- context menu
function contextMenu(e, entries) {
  e.preventDefault();
  const m = $("#ctx");
  m.innerHTML = entries.map((x, i) => x === "-" ? "<hr>"
    : `<button data-i="${i}" ${x.disabled ? "disabled" : ""}>${esc(x.label)}</button>`).join("");
  m.classList.remove("hidden");
  m.style.left = Math.min(e.clientX, innerWidth - m.offsetWidth - 4) + "px";
  m.style.top = Math.min(e.clientY, innerHeight - m.offsetHeight - 4) + "px";
  $$("button", m).forEach(b => b.onclick = () => { closeMenus(); entries[+b.dataset.i].fn(); });
}
function closeMenus() {
  $("#ctx").classList.add("hidden");
  $$(".menu.open").forEach(m => m.classList.remove("open"));
}
document.addEventListener("mousedown", e => {
  if (!e.target.closest("#ctx")) $("#ctx").classList.add("hidden");
  if (!e.target.closest(".menu")) $$(".menu.open").forEach(m => m.classList.remove("open"));
});
document.addEventListener("contextmenu", e => { if (!e.target.closest("input")) e.preventDefault(); });
addEventListener("blur", closeMenus);

// ---------------------------------------------------------------- menu bar
$$(".menu").forEach(menu => {
  const btn = $(".menu-btn", menu);
  btn.onclick = () => { const open = menu.classList.contains("open"); closeMenus(); if (!open) menu.classList.add("open"); };
  btn.onmouseenter = () => { if ($(".menu.open") && !menu.classList.contains("open")) { closeMenus(); menu.classList.add("open"); } };
});
document.addEventListener("click", e => {
  const cmd = e.target.closest("[data-cmd]");
  const tool = e.target.closest("[data-tool]");
  const goto = e.target.closest("[data-goto]");
  if (cmd || tool) closeMenus();
  if (cmd) command(cmd.dataset.cmd);
  if (tool) runTool(tool.dataset.tool, tool.textContent);
  if (goto) go(goto.dataset.goto);
});

async function command(cmd) {
  if (cmd === "refresh") return refresh();
  if (cmd === "theme-dark") return applyTheme("dark");
  if (cmd === "theme-light") return applyTheme("light");
  if (cmd === "admin") return restartAdmin();
  if (cmd === "exit") return quit();
  if (cmd === "monitor") return toggleMonitor();
  if (cmd === "empty-bin") return emptyRecycleBin();
  if (cmd === "monitor-auto") return toggleMonitorAuto();
  if (cmd === "update-check") return checkUpdate();
  if (cmd === "about") {
    const s = sys || {};
    return message("About Clearspace", `<p><b>Clearspace ${esc(s.version || "")}</b><br>Disk usage analyzer and cleaner for Windows.</p>
      <p>Runs locally. The only network request asks GitHub for the latest version; nothing about this PC is sent.</p>
      <p class="muted">Activity log: ${esc(s.log_file || "")}</p>`);
  }
}
async function runTool(id, label) {
  try {
    const r = await api("tool", { id });
    status(r.ok ? `Started ${label.trim()}` : `${label.trim()} was not started`, r.ok ? "" : "err");
  } catch (e) { fail("Could not start the tool", e); }
}
async function restartAdmin() {
  const ok = await dialog({
    title: "Restart as administrator",
    body: "<p>Clearspace will restart with administrator rights. Windows will ask for permission.</p><p>Searches and scans in progress are stopped.</p>",
    ok: "Restart",
  });
  if (!ok) return;
  try {
    const r = await api("restart_admin", {});
    if (!r.ok) return status("Restart as administrator was cancelled", "err");
    status("Starting the administrator instance");
    setTimeout(quit, 800);
  } catch (e) { fail("Restart failed", e); }
}
async function quit() {
  try { await api("quit", {}); } catch { /* already stopped */ }
  window.close();
  setTimeout(() => {
    document.body.innerHTML = '<p style="padding:24px">Clearspace has stopped. You can close this window.</p>';
  }, 300);
}

// ---------------------------------------------------------------- theme
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  $("#m-dark").classList.toggle("on", t === "dark");
  $("#m-light").classList.toggle("on", t === "light");
  localStorage.setItem("theme", t);
  renderTreemap();
}
applyTheme(localStorage.getItem("theme") || "dark");

// ---------------------------------------------------------------- navigation
let current = "drives";
function go(view) {
  current = view;
  $$(".nav [data-view]").forEach(b => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + view));
  if (view === "usage") renderTreemap();
  if (view === "log") loadLog();
  if (view === "vdisks" && !vd.info && !vd.running) loadVdisks();
  if (view === "apps" && !progs.polling) pollApps();
  if (view === "browsers" && !br.data) loadBrowsers();
  if (view === "startup" && !su.data) loadStartup();
  if (view === "winupdate" && !wu.polling) loadWinupdate();
  if (view === "sysfiles" && !sf.polling) loadSysfiles();
  onView[view]?.();
}
const onView = {}, onRefresh = {};  // filled by maint.js
$$(".nav [data-view]").forEach(b => b.onclick = () => go(b.dataset.view));

function refresh() {
  if (current === "drives") { loadSystem(); loadJunk(true); }
  else if (current === "junk") loadJunk(true);
  else if (current === "usage" && usage.folder) openFolder(usage.folder.path);
  else if (current === "vdisks" && !vd.running) loadVdisks();
  else if (current === "apps") refreshApps();
  else if (current === "browsers") loadBrowsers();
  else if (current === "startup") loadStartup();
  else if (current === "winupdate" && !wu.polling) loadWinupdate();
  else if (current === "sysfiles" && !sf.polling) { sf.hibTouched = sf.pfTouched = false; loadSysfiles(); }
  else if (current === "log") loadLog();
  else onRefresh[current]?.();
}

// ---------------------------------------------------------------- list behaviour
// Click a row to focus it, use its checkbox (or Space, or double-click) to mark it,
// right-click for a menu. Arrow keys move the focus. Several at once: the checkbox in the header
// marks every row, Shift+click marks from the last checkbox clicked, Ctrl+A marks all (again: none).
const lists = {};
function rowFor(tbody, k) { return $$("tr[data-k]", tbody).find(r => r.dataset.k === k); }
const markBoxes = L => $$("tr[data-k]", L.tbody).map(tr => [tr, $('td.cb input[type="checkbox"]', tr)]).filter(([, cb]) => cb && !cb.disabled);
function setMark(L, tr, cb, on) {
  if (cb.checked === on) return;
  cb.checked = on;
  L.toggle?.(tr.dataset.k, on, cb);
}
function markAll(L, on) {
  for (const [tr, cb] of markBoxes(L)) setMark(L, tr, cb, on);
  syncMarkAll(L);
}
function syncMarkAll(L) {
  if (!L.all) return;
  const boxes = markBoxes(L), n = boxes.filter(([, cb]) => cb.checked).length;
  L.all.disabled = !boxes.length;
  L.all.checked = !!boxes.length && n === boxes.length;
  L.all.indeterminate = n > 0 && n < boxes.length;
}
function bindList(view, tbody, h) {
  const L = lists[view] = { view, tbody, focusKey: null, anchor: null, ...h };
  const th = $("thead th.cb", tbody.closest("table"));
  if (th && !th.querySelector("input") && !h.noAll) {  // lists with their own header checkbox keep it
    th.innerHTML = '<input type="checkbox" title="Mark all (Ctrl+A)">';
    L.all = $("input", th);
    L.all.onchange = () => markAll(L, L.all.checked);
    new MutationObserver(() => syncMarkAll(L)).observe(tbody, { childList: true });
  }
  tbody.addEventListener("click", e => {
    const tr = e.target.closest("tr[data-k]");
    if (!tr) return;
    if (e.target.matches('input[type="checkbox"]')) {
      const k = tr.dataset.k, on = e.target.checked;
      h.toggle?.(k, on, e.target);
      if (e.shiftKey && L.anchor != null && L.anchor !== k) {  // the rows between the two clicks
        const boxes = markBoxes(L), keys = boxes.map(([r]) => r.dataset.k);
        const a = keys.indexOf(L.anchor), b = keys.indexOf(k);
        if (a >= 0 && b >= 0) boxes.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(([r, cb]) => setMark(L, r, cb, on));
      }
      L.anchor = k;
      syncMarkAll(L);
    }
    if (e.target.closest("a, button")) return;
    setFocus(view, tr.dataset.k, false);
  });
  tbody.addEventListener("dblclick", e => {
    const tr = e.target.closest("tr[data-k]");
    if (!tr || e.target.closest("input, a, button")) return;
    if (h.open) h.open(tr.dataset.k); else toggleRow(view, tr);
  });
  tbody.addEventListener("contextmenu", e => {
    const tr = e.target.closest("tr[data-k]");
    if (!tr || !h.menu) return;
    setFocus(view, tr.dataset.k, false);
    contextMenu(e, h.menu(tr.dataset.k));
  });
  return L;
}
function setFocus(view, k, scroll = true) {
  const L = lists[view];
  L.focusKey = k;
  $$("tr.focus", L.tbody).forEach(r => r.classList.remove("focus"));
  const tr = k != null && rowFor(L.tbody, k);
  if (tr) { tr.classList.add("focus"); if (scroll) tr.scrollIntoView({ block: "nearest" }); }
  L.focus?.(tr ? k : null);
}
function restoreFocus(view) {
  const L = typeof view === "string" ? lists[view] : view;
  const tr = L.focusKey != null && rowFor(L.tbody, L.focusKey);
  if (tr) tr.classList.add("focus"); else { L.focusKey = null; L.focus?.(null); }
}
function toggleRow(view, tr) {
  const cb = tr && $('input[type="checkbox"]', tr);
  if (!cb || cb.disabled) return;
  cb.checked = !cb.checked;
  lists[view].toggle?.(tr.dataset.k, cb.checked, cb);
  lists[view].anchor = tr.dataset.k;
  syncMarkAll(lists[view]);
}

document.addEventListener("keydown", e => {
  if (e.key === "F5") { e.preventDefault(); return refresh(); }
  if (dialogResolve) {
    if (e.key === "Escape") dialogResolve(false);
    if (e.key === "Enter" && document.activeElement?.id !== "modal-cancel") { e.preventDefault(); dialogResolve(true); }
    return;
  }
  if (e.key === "Escape") return closeMenus();
  if (e.target.closest("input, select")) return;
  let L = lists[current];
  if (L && !L.tbody.offsetParent) L = Object.values(lists).find(x => x.tbody.offsetParent && x.tbody.closest(".view.active"));  // a view's other tab
  if (!L) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a" && !L.noAll) {
    const boxes = markBoxes(L);
    if (!boxes.length) return;
    e.preventDefault();
    return markAll(L, !boxes.every(([, cb]) => cb.checked));
  }
  const rows = $$("tr[data-k]", L.tbody);
  const i = rows.findIndex(r => r.dataset.k === L.focusKey);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const next = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)))];
    if (next) setFocus(L.view, next.dataset.k);
  } else if (e.key === " " && i >= 0) { e.preventDefault(); toggleRow(L.view, rows[i]); }
  else if (e.key === "Enter" && i >= 0 && L.open) L.open(rows[i].dataset.k);
  else if (e.key === "Delete" && i >= 0 && L.del) L.del(rows[i].dataset.k);
  else if (e.key === "Backspace" && L.back) { e.preventDefault(); L.back(); }
});

// sortable flat tables
function sortable(table, st, render) {
  $$("th[data-key]", table).forEach(th => th.onclick = () => {
    const k = th.dataset.key;
    if (st.key === k) st.desc = !st.desc;
    else { st.key = k; st.desc = ["size", "mtime", "used", "files"].includes(k); }
    render();
  });
}
function sortRows(arr, st) {
  const dir = st.desc ? -1 : 1;
  return [...arr].sort((a, b) => {
    const x = a[st.key], y = b[st.key];
    const r = typeof x === "string" ? x.localeCompare(y, undefined, { sensitivity: "base", numeric: true }) : (x || 0) - (y || 0);
    return r * dir;
  });
}
function markSorted(table, st) {
  $$("th[data-key]", table).forEach(th => {
    th.classList.toggle("sorted", th.dataset.key === st.key);
    th.classList.toggle("desc", th.dataset.key === st.key && st.desc);
  });
}
// A program's icon in front of its name (from /api/icon); blank space keeps the names lined up
const iconUrl = src => `/api/icon?s=32&t=${encodeURIComponent(TOKEN)}&src=${encodeURIComponent(src)}`;
const GENERIC_ICON = "%SystemRoot%\\System32\\imageres.dll,-15";  // Windows' plain program icon
const ico = src => `<img class="ico" src="${iconUrl(src || GENERIC_ICON)}" alt="" loading="lazy" onerror="this.className='ico none';this.removeAttribute('src')">`;
let progIcons = [];  // name and icon of each installed program (registry only: quick)
api("apps/icons").then(r => { progIcons = r; }).catch(() => {});
const appIcon = name => {  // a program's icon by its name
  const n = (name || "").toLowerCase();
  const a = n && [...progs.items, ...progIcons].find(x => x.icon && (x.name.toLowerCase() === n || x.name.toLowerCase().startsWith(n + " ")));
  return a ? a.icon : "";
};
const storeIcon = fam => (progs.items.find(x => x.family && x.family.toLowerCase() === (fam || "").toLowerCase()) || {}).icon || "";
const placeholder = (tbody, cols, text) => { tbody.innerHTML = `<tr class="placeholder"><td colspan="${cols}">${text}</td></tr>`; };
const pcell = (pct, cls = "") => `<div class="pcell"><div class="pbar ${cls}"><i style="width:${Math.min(100, Math.max(pct, 0)).toFixed(1)}%"></i></div><span>${pct.toFixed(1)}%</span></div>`;

// ================================================================== drives
let sys = null;
async function emptyRecycleBin() {
  let bin;
  try { bin = (await api("system")).recycle; } catch (e) { return fail("Cannot read the Recycle Bin", e); }
  if (!bin.count) return message("Empty Recycle Bin", "<p>The Recycle Bin is already empty.</p>");
  const ok = await dialog({
    title: "Empty Recycle Bin",
    body: `<p>${plural(bin.count, "item")}, ${fmt(bin.size)}, on every drive.</p>
      <p class="warn">They are deleted for good and can't be restored.</p>`,
    ok: "Empty Recycle Bin", danger: true,
  });
  if (!ok) return;
  try {
    const r = await api("recycle/empty", {});
    if (!r.ok) return message("Recycle Bin not emptied", "<p>Windows could not empty it. Some items may be in use; try again later.</p>");
    status(`Recycle Bin emptied: ${fmt(r.freed)} freed`);
  } catch (e) { return fail("Cannot empty the Recycle Bin", e); }
  loadSystem();
}
async function loadSystem() {
  sys = await api("system");
  const tb = $("#drives-table tbody");
  tb.innerHTML = sys.drives.map(d => {
    const pct = d.used / d.total * 100;
    return `<tr data-k="${esc(d.root)}">
      <td>${esc(d.root.slice(0, 2))}</td><td>${esc(d.label)}</td><td>${esc(d.fs)}</td>
      <td class="num">${fmt(d.total)}</td><td class="num">${fmt(d.used)}</td><td class="num">${fmt(d.free)}</td>
      <td>${pcell(pct, pct > 90 ? "bad" : pct > 80 ? "warn" : "")}</td>
      <td><button class="btn small" data-analyze="${esc(d.root)}">Analyze</button></td></tr>`;
  }).join("");
  $$("[data-analyze]", tb).forEach(b => b.onclick = () => analyze(b.dataset.analyze));
  $("#sum-bin").textContent = `${fmt(sys.recycle.size)} in ${plural(sys.recycle.count, "item")}`;
  $("#empty-bin").disabled = !sys.recycle.count;

  const sysDrive = sys.drives.find(d => d.root.toUpperCase().startsWith((sys.system_drive || "C:").toUpperCase())) || sys.drives[0];
  $("#sb-drive").textContent = sysDrive ? `${sysDrive.root.slice(0, 2)} ${fmt(sysDrive.free)} free of ${fmt(sysDrive.total)}` : "";
  $("#sb-bin").textContent = `Recycle Bin ${fmt(sys.recycle.size)}`;
  $("#sb-admin").textContent = sys.admin ? "Administrator" : "Standard user";
  $("#m-admin").disabled = sys.admin;

  const home = sys.home;
  const places = [...sys.drives.map(d => d.root), home, ...["Desktop", "Documents", "Downloads", "Pictures", "Videos", "AppData"].map(f => home + "\\" + f)];
  $("#places").innerHTML = places.map(p => `<option value="${esc(p)}">`).join("");
  const def = (id, v) => { if (!$(id).value) $(id).value = v; };
  def("#scan-path", sysDrive?.root || "C:\\");
  def("#dupe-path", home);
  def("#stale-path", home);
  def("#proj-path", home + "\\Desktop");
  $("#fast-note").innerHTML = sys.admin
    ? "Whole NTFS drives are read from the file table."
    : 'Whole-drive scans are much faster as administrator. <button class="btn small" data-cmd="admin">Restart as administrator</button>';
}
$("#drives-table tbody").addEventListener("dblclick", e => { const tr = e.target.closest("tr[data-k]"); if (tr && !e.target.closest("button")) analyze(tr.dataset.k); });
function analyze(root) { go("usage"); startScan(root); }

// ================================================================== junk files
const junk = { data: null, selected: new Set(), touched: new Set() };
async function loadJunk(force = false) {
  try {
    if (force) await api("junk/refresh", {});
    placeholder($("#junk-table tbody"), 6, "Measuring…");
    $("#clean-btn").disabled = true;
    status("Measuring junk files");
    for (;;) {
      const r = await api("junk");
      if (!r.running && r.data) { junk.data = r.data; break; }
      await new Promise(ok => setTimeout(ok, 700));
    }
    status("Ready");
    renderJunk();
  } catch (e) { fail("Could not measure junk files", e); }
}
const cleanable = it => it.level !== "info" && it.size > 0 && (!it.admin || junk.data.admin);
function renderJunk() {
  const { items, admin } = junk.data;
  for (const it of items) {
    if (!junk.touched.has(it.id)) { if (it.level === "safe" && cleanable(it)) junk.selected.add(it.id); else junk.selected.delete(it.id); }
    if (!cleanable(it)) junk.selected.delete(it.id);
  }
  const groups = {};
  for (const it of items) (groups[it.group] ||= []).push(it);
  const order = Object.keys(groups).sort((a, b) => (a === "Info") - (b === "Info"));
  $("#junk-table tbody").innerHTML = order.map(g => {
    const total = groups[g].filter(i => i.level !== "info").reduce((s, i) => s + i.size, 0);
    return `<tr class="grp"><td></td><td>${esc(g === "Info" ? "For information (not cleaned here)" : g)}</td><td></td>
      <td class="num">${g === "Info" ? "" : fmt(total)}</td><td colspan="2"></td></tr>` +
      groups[g].map(it => {
        const ok = cleanable(it);
        const needsAdmin = it.admin && !admin;
        const size = needsAdmin ? "Needs admin" : fmt(it.size);
        const removal = it.level === "info" ? "" : it.delete === "recycle" ? "Recycle Bin" : "Delete";
        const rating = { safe: "Safe", review: "Review", info: "Info" }[it.level];
        return `<tr data-k="${esc(it.id)}" class="${ok || it.level === "info" ? "" : "disabled"}">
          <td class="cb">${it.level === "info" ? "" : `<input type="checkbox" ${junk.selected.has(it.id) ? "checked" : ""} ${ok ? "" : "disabled"}>`}</td>
          <td class="indent">${esc(it.name)}</td>
          <td class="num">${it.count ? num(it.count) : ""}</td>
          <td class="num">${size}</td><td>${removal}</td><td class="rate-${it.level}">${rating}</td></tr>`;
      }).join("");
  }).join("");
  $("#admin-note").classList.toggle("hidden", admin || !items.some(i => i.admin));
  restoreFocus("junk");
  updateJunkSel();
  const safe = items.filter(i => i.level === "safe").reduce((s, i) => s + i.size, 0);
  const review = items.filter(i => i.level === "review").reduce((s, i) => s + i.size, 0);
  $("#sum-safe").textContent = fmt(safe);
  $("#sum-review").textContent = fmt(review);
}
function updateJunkSel() {
  const items = junk.data.items;
  const sel = items.filter(i => junk.selected.has(i.id));
  $("#junk-sel").textContent = sel.length ? `${plural(sel.length, "item")} marked, ${fmt(sel.reduce((s, i) => s + i.size, 0))}` : "Nothing marked";
  $("#clean-btn").disabled = !sel.length;
  const avail = items.filter(cleanable);
  $("#junk-all").checked = avail.length > 0 && avail.every(i => junk.selected.has(i.id));
  $("#junk-all").indeterminate = sel.length > 0 && !$("#junk-all").checked;
}
bindList("junk", $("#junk-table tbody"), {
  toggle(id, on) { junk.touched.add(id); on ? junk.selected.add(id) : junk.selected.delete(id); updateJunkSel(); },
  focus(id) {
    const it = id && junk.data?.items.find(i => i.id === id);
    $("#junk-details").innerHTML = it
      ? `<b>${esc(it.name)}</b>: ${esc(it.description)}${it.locations?.length ? "\nLocation: " + esc(it.locations.slice(0, 4).join("; ")) + (it.locations.length > 4 ? ` and ${it.locations.length - 4} more` : "") : ""}`
      : "Select an item to see what it contains.";
  },
});
$("#junk-all").onchange = e => {
  for (const it of junk.data.items.filter(cleanable)) { junk.touched.add(it.id); e.target.checked ? junk.selected.add(it.id) : junk.selected.delete(it.id); }
  renderJunk();
};
$("#junk-refresh").onclick = () => loadJunk(true);
$("#clean-btn").onclick = async () => {
  const sel = junk.data.items.filter(i => junk.selected.has(i.id));
  const total = sel.reduce((s, i) => s + i.size, 0);
  const permanent = sel.filter(i => i.delete !== "recycle");
  const ok = await dialog({
    title: "Clean junk files",
    body: `<p>Clean ${plural(sel.length, "item")}, ${fmt(total)}:</p>
      <ul>${sel.map(i => `<li>${esc(i.name)}: ${fmt(i.size)}${i.delete === "recycle" ? " (to Recycle Bin)" : ""}</li>`).join("")}</ul>
      ${permanent.length ? "<p>Cache and temporary files are deleted permanently. Files in use are skipped.</p>" : ""}`,
    ok: "Clean",
  });
  if (!ok) return;
  $("#clean-btn").disabled = true;
  status("Cleaning");
  try {
    const { results } = await api("clean", { ids: sel.map(i => i.id) });
    const freed = results.reduce((s, r) => s + r.freed, 0);
    const failed = results.reduce((s, r) => s + r.failed, 0);
    status(`Cleaned ${fmt(freed)}${failed ? `, ${plural(failed, "file")} in use skipped` : ""}`);
    await message("Cleaning finished", `<p>Freed ${fmt(freed)}.</p>
      <ul>${results.map(r => `<li>${esc(r.name)}: ${fmt(r.freed)}${r.failed ? `, ${plural(r.failed, "file")} skipped` : ""}</li>`).join("")}</ul>
      ${failed ? "<p>Skipped files were in use. Close the apps that use them and clean again.</p>" : ""}`);
    junk.touched.clear();
    loadJunk();
    loadSystem();
  } catch (e) { fail("Cleaning failed", e); updateJunkSel(); }
};

// ================================================================== disk usage
const usage = { folder: null, items: [], sort: { key: "size", desc: true }, largest: [], lsort: { key: "size", desc: true }, sel: null, polling: false,
  marked: new Map() };  // path -> item, kept while you move between folders and tabs
// The checkbox cell of a disk usage row.
const usageCb = it => `<td class="cb">${it.type === "rest" ? "" : `<input type="checkbox" ${usage.marked.has(it.path) ? "checked" : ""}>`}</td>`;
function toggleUsage(k, on) {
  const it = usageItem(k);
  if (!it) return;
  on ? usage.marked.set(it.path, it) : usage.marked.delete(it.path);
  // the same item in the other tabs (Folders, Largest files, Search)
  $$("#view-usage tr[data-k]").forEach(r => { if (r.dataset.k === it.path) { const c = $("td.cb input", r); if (c) c.checked = on; } });
  [itemsList, largestList, lists["usage-search"]].forEach(L => L && syncMarkAll(L));  // lists.usage is the open tab's
  updateUsageSel();
}
function updateUsageSel() {
  const m = [...usage.marked.values()];
  $("#usage-unmark").classList.toggle("hidden", !m.length);
  const rec = $("#usage-recycle");
  if (!m.length) {
    const it = usage.sel;
    $("#usage-sel").textContent = it ? `${it.path}   ${fmt(it.size)}` : "No item selected";
    rec.textContent = "Move to Recycle Bin";
    rec.disabled = !it || it.new === null;
    return;
  }
  $("#usage-sel").textContent = `${plural(m.length, "item")} marked, ${fmt(m.reduce((s, i) => s + (i.size || 0), 0))}`;
  rec.textContent = `Move ${m.length} marked to Recycle Bin`;
  rec.disabled = false;
}
function clearUsageMarks() {
  usage.marked.clear();
  $$('#view-usage td.cb input[type="checkbox"]').forEach(cb => cb.checked = false);
  $$('#view-usage th.cb input[type="checkbox"]').forEach(cb => { cb.checked = cb.indeterminate = false; });
  updateUsageSel();
}
// A marked folder holds what is marked inside it: act on the folder only.
const outermost = items => items.filter(i => !items.some(o => o !== i && i.path.toLowerCase().startsWith(o.path.toLowerCase().replace(/\\$/, "") + "\\")));
async function startScan(path) {
  path = (path || $("#scan-path").value).trim();
  if (!path) return;
  $("#scan-path").value = path;
  try { await api("scan", { path }); } catch (e) { return fail("Cannot scan", e); }
  clearUsageMarks();
  $("#scan-btn").disabled = true;
  $("#scan-cancel").disabled = false;
  $("#scan-progress").classList.remove("hidden");
  pollScan();
}
async function pollScan() {
  let s;
  try { s = await api("scan/status"); } catch (e) { return fail("Lost connection", e); }
  const fast = s.method === "mft";
  const reading = fast && s.stage.startsWith("Reading");
  $("#sp-bar").parentElement.classList.toggle("hidden", !reading);
  $("#sp-bar").style.width = (s.progress * 100).toFixed(1) + "%";
  $("#sp-text").textContent = reading
    ? `Reading the file table: ${Math.round(s.progress * 100)}%, ${s.elapsed} s`
    : fast ? `${s.stage}, ${s.elapsed} s`
    : `${num(s.files)} files, ${fmt(s.bytes)}, ${s.elapsed} s   ${s.current || ""}`;
  status(fast ? "Scanning (file table)" : "Scanning");
  if (s.state === "scanning") return setTimeout(pollScan, 300);
  $("#scan-btn").disabled = false;
  $("#scan-cancel").disabled = true;
  $("#scan-progress").classList.add("hidden");
  if (s.state === "cancelled") return status("Scan stopped");
  usage.root = s.root;
  $("#scan-export").disabled = false;
  usageSearch.reset();
  if ($('.tab[data-tab="changes"]').classList.contains("active")) loadHistory();
  status(`Scanned ${s.root} in ${secs(s.elapsed)}: ${num(s.files)} files, ${fmt(s.bytes)}${fast ? " (file table)" : ""}` +
    `${s.skipped ? `, ${plural(s.skipped, "folder")} not accessible` : ""}${s.note ? ". " + s.note : ""}`);
  await openFolder(s.root);
  loadLargest();
  loadTypes();
}
$("#scan-btn").onclick = () => startScan();
$("#scan-path").onkeydown = e => { if (e.key === "Enter") startScan(); };
$("#scan-cancel").onclick = () => api("scan/cancel", {});

$$("#view-usage .tab").forEach(t => t.onclick = () => {
  $$("#view-usage .tab").forEach(x => x.classList.toggle("active", x === t));
  $$("#view-usage .tab-panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + t.dataset.tab));
  lists.usage = { folders: itemsList, largest: largestList, changes: changesList, search: lists["usage-search"] }[t.dataset.tab];
  if (t.dataset.tab === "search") $("#us-q").focus();
  if (t.dataset.tab === "folders") renderTreemap();
  if (t.dataset.tab === "changes") loadHistory();
});

async function openFolder(path) {
  let info;
  try { info = await api("tree?path=" + encodeURIComponent(path)); } catch (e) { return fail("Cannot open folder", e); }
  usage.folder = info;
  usage.items = info.items;
  $("#crumbs").innerHTML = info.crumbs.map((c, i) =>
    `${i ? '<span class="sep">\\</span>' : ""}<button data-path="${esc(c.path)}">${esc(i === 0 ? c.path.replace(/\\$/, "") : c.name)}</button>`).join("");
  $$("#crumbs button").forEach(b => b.onclick = () => openFolder(b.dataset.path));
  $("#folder-meta").textContent = `${fmt(info.size)}, ${plural(info.files, "file")}, ${plural(info.dirs, "folder")}`;
  $("#up-btn").disabled = info.crumbs.length < 2;
  itemsList.focusKey = null;
  selectUsage(null);
  renderItems();
  renderTreemap();
}
$("#up-btn").onclick = () => { const c = usage.folder?.crumbs; if (c?.length > 1) openFolder(c[c.length - 2].path); };

function renderItems() {
  const tb = $("#items-table tbody");
  if (!usage.folder) return;
  if (!usage.items.length) return placeholder(tb, 6, "This folder is empty.");
  const rest = usage.items.filter(i => i.type === "rest");
  const rows = [...sortRows(usage.items.filter(i => i.type !== "rest"), usage.sort), ...rest];
  const total = usage.folder.size || 1;
  tb.innerHTML = rows.map((it, idx) => {
    const name = it.type === "dir" ? esc(it.name) + "\\" : it.type === "rest" ? `<span class="muted">${esc(it.name)}</span>` : esc(it.name);
    return `<tr data-k="${it.type === "rest" ? "rest" : esc(it.path)}">${usageCb(it)}
      <td class="ellipsis" title="${esc(it.path)}">${name}${it.error ? ' <span class="muted">(not accessible)</span>' : ""}</td>
      <td class="num">${fmt(it.size)}</td>
      <td>${pcell(it.size / total * 100)}</td>
      <td class="num">${it.type === "dir" ? num(it.files) : ""}</td>
      <td class="num">${it.type === "rest" ? "" : date(it.mtime)}</td></tr>`;
  }).join("");
  markSorted($("#items-table"), usage.sort);
  restoreFocus(itemsList);
}
sortable($("#items-table"), usage.sort, renderItems);

function usageItem(k) {
  if (!k || k === "rest") return null;
  return usage.items.find(i => i.path === k) || usage.largest.find(i => i.path === k) || hist.cmp?.changes.find(i => i.path === k)
    || usageSearch.items.find(i => i.path === k);
}
function selectUsage(k) {
  const it = usageItem(k);
  usage.sel = it || null;
  $("#usage-reveal").disabled = !it || it.new === null;
  updateUsageSel();
}
function usageMenu(k) {
  const it = usageItem(k);
  if (!it) return [];
  return [
    ...(it.type === "dir" ? [{ label: "Open", fn: () => openFolder(it.path) }] : []),
    { label: "Show in Explorer", fn: () => api("reveal", { path: it.path }) },
    { label: "Copy path", fn: () => copyText(it.path) },
    "-",
    ...usageDeleteMenu(it),
  ];
}
// Delete entries of a row's menu: on the marked items when the row is one of them.
function usageDeleteMenu(it) {
  const m = usage.marked.has(it.path) && usage.marked.size > 1 ? [...usage.marked.values()] : null;
  return m
    ? [{ label: `Move ${m.length} marked to Recycle Bin`, fn: () => recycleItems(m) },
       { label: `Shred ${m.length} marked (delete for good)…`, fn: () => shredItems(outermost(m)) }]
    : [{ label: "Move to Recycle Bin", fn: () => recycleItem(it) },
       { label: "Shred (delete for good)…", fn: () => shredItems([it]) }];
}
const itemsList = bindList("usage", $("#items-table tbody"), {
  toggle: toggleUsage,
  focus: selectUsage,
  open(k) { const it = usageItem(k); if (it?.type === "dir") openFolder(it.path); },
  del(k) { const it = usageItem(k); if (it) recycleItem(it); },
  back() { $("#up-btn").click(); },
  menu: usageMenu,
});
const largestList = bindList("usage-largest", $("#largest-table tbody"), {
  toggle: toggleUsage,
  focus: selectUsage,
  open(k) { api("reveal", { path: k }); },
  del(k) { const it = usageItem(k); if (it) recycleItem(it); },
  menu: usageMenu,
});
lists.usage = itemsList;

// ---------------------------------------------------------------- changes between scans (scan history)
const hist = { scans: [], cmp: null, sort: { key: "change", desc: true }, root: "" };
const signed = d => (d > 0 ? "+" : d < 0 ? "−" : "") + fmt(Math.abs(d));
const stamp = t => `${date(t)} ${new Date(t * 1000).toTimeString().slice(0, 5)}`;
async function loadHistory() {
  hist.root = usage.root || $("#scan-path").value.trim();
  const tb = $("#changes-table tbody");
  if (!hist.root) { $("#hist-sum").textContent = ""; return placeholder(tb, 4, "Scan a location to start its history."); }
  try { hist.scans = await api("history?root=" + encodeURIComponent(hist.root)); } catch (e) { return fail("Cannot read scan history", e); }
  const opts = hist.scans.map(s => `<option value="${s.id}">${stamp(s.time)}, ${fmt(s.size)}</option>`).join("");
  $("#hist-old").innerHTML = opts;
  $("#hist-new").innerHTML = opts;
  $("#hist-old").disabled = $("#hist-new").disabled = hist.scans.length < 2;
  if (hist.scans.length < 2) {
    hist.cmp = null;
    $("#hist-sum").textContent = "";
    return placeholder(tb, 4, hist.scans.length
      ? `One scan of ${hist.root} is saved (${stamp(hist.scans[0].time)}). Scan it again later to see what changed.`
      : `No saved scans of ${hist.root} yet. Each finished scan is saved here.`);
  }
  $("#hist-new").value = hist.scans[0].id;
  $("#hist-old").value = hist.scans[1].id;
  compareScans();
}
async function compareScans() {
  const a = $("#hist-old").value, b = $("#hist-new").value;
  const tb = $("#changes-table tbody");
  if (a === b) { hist.cmp = null; $("#hist-sum").textContent = ""; return placeholder(tb, 4, "Choose two different scans."); }
  try { hist.cmp = await api(`history/compare?old=${a}&new=${b}`); } catch (e) { return fail("Cannot compare the scans", e); }
  const c = hist.cmp;
  c.changes.forEach(x => { x.type = "dir"; x.name = x.path; x.size = x.new || 0; x.change = Math.abs(x.delta); x.folder = x.rel; });
  const days = (c.new.time - c.old.time) / 86400;
  $("#hist-sum").textContent = `${fmt(c.old.size)} → ${fmt(c.new.size)} (${signed(c.delta)}) in ${days < 1 / 24 ? Math.max(1, Math.round(days * 1440)) + " min" : days < 1 ? Math.round(days * 24) + " h" : plural(Math.round(days), "day")}`;
  renderChanges();
}
function renderChanges() {
  const c = hist.cmp, tb = $("#changes-table tbody");
  if (!c) return;
  if (!c.changes.length) return placeholder(tb, 4, `No folder changed by ${fmt(c.list_min)} or more between these scans.`);
  const under = `<span class="muted">under ${fmt(c.min_size)}</span>`;
  tb.innerHTML = sortRows(c.changes, hist.sort).map(x => `<tr data-k="${esc(x.path)}">
    <td class="tail" title="${esc(x.path)}"><bdi>${esc(x.rel || "Files directly in " + x.path)}</bdi></td>
    <td class="num">${x.old === null ? under : fmt(x.old)}</td>
    <td class="num">${x.new === null ? under : fmt(x.new)}</td>
    <td class="num ${x.delta > 0 ? "grew" : "shrank"}">${signed(x.delta)}</td></tr>`).join("");
  markSorted($("#changes-table"), hist.sort);
  restoreFocus("usage-changes");
}
sortable($("#changes-table"), hist.sort, renderChanges);
$("#hist-old").onchange = compareScans;
$("#hist-new").onchange = compareScans;
const changesList = bindList("usage-changes", $("#changes-table tbody"), {
  focus: selectUsage,
  open(k) { const it = usageItem(k); if (it && it.new !== null) showInFolders(it.path); },
  menu: k => {
    const it = usageItem(k);
    if (!it) return [];
    return [
      { label: "Open in Folders", fn: () => showInFolders(it.path), disabled: it.new === null || !usage.folder },
      { label: "Show in Explorer", fn: () => api("reveal", { path: it.path }), disabled: it.new === null },
      { label: "Copy path", fn: () => copyText(it.path) },
    ];
  },
});
function showInFolders(path) {
  if (!usage.folder) return message("Open in Folders", "<p>Scan this location first; the Folders tab shows the latest scan.</p>");
  $('.tab[data-tab="folders"]').click();
  openFolder(path);
}

$("#usage-reveal").onclick = () => usage.sel && api("reveal", { path: usage.sel.path });
$("#usage-recycle").onclick = () => usage.marked.size ? recycleItems([...usage.marked.values()]) : usage.sel && recycleItem(usage.sel);
$("#usage-unmark").onclick = clearUsageMarks;

function dropUsageItem(path) {
  usage.items = usage.items.filter(i => i.path !== path);
  usage.largest = usage.largest.filter(i => i.path !== path);
  usageSearch.drop(path);
  for (const k of [...usage.marked.keys()]) if (k === path || k.startsWith(path + "\\")) usage.marked.delete(k);
  selectUsage(null);
  renderItems(); renderLargest(); renderTreemap();
}
async function recycleItem(it) {
  const ok = await dialog({
    title: "Move to Recycle Bin",
    body: `<p>${esc(it.path)}</p><p>${fmt(it.size)}${it.type === "dir" ? `, ${plural(it.files, "file")}` : ""}</p>
      <p>You can restore it from the Recycle Bin until it is emptied.</p>`,
    ok: "Move to Recycle Bin",
  });
  if (!ok) return;
  try {
    const r = (await api("recycle", { paths: [it.path] })).results[0];
    if (!r.ok) return message("Not moved", `<p>${esc(r.reason)}</p>`);
    dropUsageItem(it.path);
    status(`Moved to Recycle Bin: ${it.path}`);
    loadSystem();
  } catch (e) { fail("Could not move to Recycle Bin", e); }
}

async function recycleItems(marked) {
  const items = outermost(marked);
  const ok = await dialog({
    title: "Move to Recycle Bin",
    body: `${listOf(items, i => i.path)}<p>${plural(items.length, "item")}, ${fmt(items.reduce((s, i) => s + (i.size || 0), 0))}</p>
      <p>You can restore them from the Recycle Bin until it is emptied.</p>`,
    ok: "Move to Recycle Bin",
  });
  if (!ok) return;
  let results;
  try { results = (await api("recycle", { paths: items.map(i => i.path) })).results; } catch (e) { return fail("Could not move to Recycle Bin", e); }
  const moved = results.filter(r => r.ok), failed = results.filter(r => !r.ok);
  moved.forEach(r => dropUsageItem(r.path));
  status(`Moved ${plural(moved.length, "item")} to Recycle Bin`);
  loadSystem();
  if (failed.length) {
    await message("Some items were not moved", `<ul>${failed.slice(0, 30).map(r => `<li>${esc(r.path)}: ${esc(r.reason)}</li>`).join("")}</ul>`);
  }
}

// squarified treemap
const HUES = [210, 28, 150, 265, 350, 190, 95, 45, 300, 0];
function squarify(values, x, y, w, h) {
  const out = [];
  let rect = { x, y, w, h }, row = [], i = 0;
  const worst = (r, side) => {
    const s = r.reduce((a, b) => a + b, 0), mx = Math.max(...r), mn = Math.min(...r);
    return Math.max(side * side * mx / (s * s), (s * s) / (side * side * mn));
  };
  const place = r => {
    const s = r.reduce((a, b) => a + b, 0);
    if (rect.w >= rect.h) {
      const cw = s / rect.h; let cy = rect.y;
      r.forEach(v => { out.push({ x: rect.x, y: cy, w: cw, h: v / cw }); cy += v / cw; });
      rect = { x: rect.x + cw, y: rect.y, w: rect.w - cw, h: rect.h };
    } else {
      const rh = s / rect.w; let cx = rect.x;
      r.forEach(v => { out.push({ x: cx, y: rect.y, w: v / rh, h: rh }); cx += v / rh; });
      rect = { x: rect.x, y: rect.y + rh, w: rect.w, h: rect.h - rh };
    }
  };
  while (i < values.length) {
    const side = Math.min(rect.w, rect.h);
    if (!row.length || worst([...row, values[i]], side) <= worst(row, side)) { row.push(values[i]); i++; }
    else { place(row); row = []; }
  }
  if (row.length) place(row);
  return out;
}
function renderTreemap() {
  const el = $("#treemap");
  if (!el || !el.offsetWidth || !usage.folder) return;
  const items = usage.items.filter(i => i.size > 0).sort((a, b) => b.size - a.size).slice(0, 120);
  const W = el.clientWidth, H = el.clientHeight;
  const total = items.reduce((s, i) => s + i.size, 0);
  if (!total) { el.innerHTML = ""; return; }
  const light = document.documentElement.dataset.theme === "light";
  const rects = squarify(items.map(i => i.size / total * W * H), 0, 0, W, H);
  el.innerHTML = items.map((it, k) => {
    const r = rects[k];
    const bg = it.type === "dir" ? `hsl(${HUES[k % HUES.length]} ${light ? "45% 70%" : "30% 34%"})`
      : it.type === "file" ? (light ? "hsl(0 0% 80%)" : "hsl(0 0% 30%)") : (light ? "hsl(0 0% 88%)" : "hsl(0 0% 22%)");
    const label = r.w > 64 && r.h > 30 ? `<b>${esc(it.name)}</b><span>${fmt(it.size)}</span>` : "";
    const tip = `${it.name}\n${fmt(it.size)} (${(it.size / usage.folder.size * 100).toFixed(1)}%)\n${it.type === "rest" ? "" : it.path}`;
    return `<div class="tm ${it.type}" data-k="${k}" title="${esc(tip)}" style="left:${r.x}px;top:${r.y}px;width:${r.w}px;height:${r.h}px;background:${bg}">${label}</div>`;
  }).join("");
  $$(".tm", el).forEach(t => {
    const it = items[+t.dataset.k];
    t.onclick = () => { lists.usage = itemsList; if (it.type !== "rest") setFocus("usage", it.path); };
    if (it.type === "dir") t.ondblclick = () => openFolder(it.path);
  });
}
new ResizeObserver(() => { clearTimeout(renderTreemap.t); renderTreemap.t = setTimeout(renderTreemap, 80); }).observe($("#treemap"));

async function loadLargest() {
  try { usage.largest = (await api("largest?limit=300")).map(f => ({ ...f, type: "file", folder: parentOf(f.path) })); }
  catch (e) { return fail("Cannot list largest files", e); }
  renderLargest();
}
function renderLargest() {
  const tb = $("#largest-table tbody");
  if (!usage.largest.length) return placeholder(tb, 5, "No files found.");
  tb.innerHTML = sortRows(usage.largest, usage.lsort).map(f => `<tr data-k="${esc(f.path)}">${usageCb(f)}
    <td class="ellipsis" title="${esc(f.name)}">${esc(f.name)}</td>
    <td class="tail muted" title="${esc(f.folder)}"><bdi>${esc(f.folder)}</bdi></td>
    <td class="num">${fmt(f.size)}</td><td class="num">${date(f.mtime)}</td></tr>`).join("");
  markSorted($("#largest-table"), usage.lsort);
  restoreFocus(largestList);
}
sortable($("#largest-table"), usage.lsort, renderLargest);

async function loadTypes() {
  let types;
  try { types = await api("types"); } catch (e) { return fail("Cannot list file types", e); }
  const total = types.reduce((s, t) => s + t.size, 0) || 1;
  $("#types-table tbody").innerHTML = types.map(t => `<tr>
    <td>${esc(t.group)}</td><td class="num">${num(t.count)}</td><td class="num">${fmt(t.size)}</td>
    <td>${pcell(t.size / total * 100)}</td></tr>`).join("");
}

// ================================================================== shared search runner
// Duplicates, old files and build folders all: start -> poll status -> load results.
function searchRunner({ name, startRoute, statusRoute, body, progress, onDone, btn, cancel, bar }) {
  const run = async () => {
    try { await api(startRoute, body()); } catch (e) { return fail("Cannot start the search", e); }
    $(btn).disabled = true;
    $(cancel).disabled = false;
    $(bar).classList.remove("hidden");
    poll();
  };
  const poll = async () => {
    let s;
    try { s = await api(statusRoute); } catch (e) { return fail("Lost connection", e); }
    $(bar).querySelector("span").textContent = progress(s);
    status(`${name}: ${s.stage}`);
    if (s.state === "running") return setTimeout(poll, 400);
    $(btn).disabled = false;
    $(cancel).disabled = true;
    $(bar).classList.add("hidden");
    if (s.stage.startsWith("Error")) return fail(`${name} failed`, new Error(s.stage.slice(7)));
    if (s.state === "cancelled") return status(`${name}: stopped`);
    await onDone(s);
  };
  return run;
}

// ================================================================== browsers
const br = { data: null, selected: new Set(), touched: new Set(), loading: false };
const brKinds = () => $$("#view-browsers [data-kind]").filter(c => c.checked).map(c => c.dataset.kind);
const brSize = it => brKinds().reduce((s, k) => s + (it.sizes[k] || 0), 0);
async function loadBrowsers() {
  if (br.loading) return;
  br.loading = true;
  placeholder($("#br-table tbody"), 8, "Checking…");
  try { br.data = await api("browsers"); } catch (e) { return fail("Cannot read browser data", e); } finally { br.loading = false; }
  renderBrowsers();
}
function renderBrowsers() {
  const items = br.data.items, kinds = brKinds();
  for (const it of items) {
    if (it.running) br.selected.delete(it.id);
    else if (!br.touched.has(it.id)) br.selected.add(it.id);
  }
  const tb = $("#br-table tbody");
  if (!items.length) { placeholder(tb, 8, "No Chrome, Edge, Brave, Vivaldi, Opera or Firefox profiles found."); return updateBrSel(); }
  const cell = (it, k) => !it.offered.includes(k) ? "<td></td>"
    : `<td class="num${kinds.includes(k) ? "" : " muted"}">${fmt(it.sizes[k])}</td>`;
  tb.innerHTML = items.map(it => `<tr data-k="${esc(it.id)}" class="${it.running ? "disabled" : ""}">
    <td class="cb"><input type="checkbox" ${br.selected.has(it.id) ? "checked" : ""} ${it.running ? "disabled" : ""}></td>
    <td>${esc(it.browser)}</td><td title="${esc(it.folder)}">${esc(it.profile)}</td>
    ${["cache", "offline", "history", "cookies"].map(k => cell(it, k)).join("")}
    <td>${it.running ? "Running" : "Closed"}</td></tr>`).join("");
  restoreFocus("browsers");
  updateBrSel();
}
function updateBrSel() {
  const items = br.data?.items || [];
  const sel = items.filter(i => br.selected.has(i.id));
  const total = sel.reduce((s, i) => s + brSize(i), 0);
  const kinds = brKinds();
  $("#br-sel").textContent = !kinds.length ? "Choose what to remove" : sel.length ? `${plural(sel.length, "profile")} marked, ${fmt(total)}` : "Nothing marked";
  $("#br-clean").disabled = !sel.length || !kinds.length || !total;
  const avail = items.filter(i => !i.running);
  $("#br-all").checked = avail.length > 0 && avail.every(i => br.selected.has(i.id));
  $("#br-all").indeterminate = sel.length > 0 && !$("#br-all").checked;
  const running = [...new Set(items.filter(i => i.running).map(i => i.browser))];
  if (!br.focus) $("#br-details").textContent = running.length
    ? `${running.join(" and ")} ${running.length > 1 ? "are" : "is"} running and can't be cleaned. Close ${running.length > 1 ? "them" : "it"} (some browsers keep running from the notification area), then press Check again.`
    : "Cache and offline site data are deleted permanently. History and cookies go to the Recycle Bin.";
}
bindList("browsers", $("#br-table tbody"), {
  toggle(id, on) { br.touched.add(id); on ? br.selected.add(id) : br.selected.delete(id); updateBrSel(); },
  focus(id) {
    const it = id && br.data?.items.find(i => i.id === id);
    br.focus = it || null;
    if (!it) return updateBrSel();
    const k = br.data.kinds;
    $("#br-details").innerHTML = `<b>${esc(it.browser)}, ${esc(it.profile)}</b> <span class="mono">${esc(it.folder)}</span>\n` +
      it.offered.map(x => `<b>${esc(k[x].label)}</b> ${esc(k[x].help)}`).join("  ");
  },
});
$$("#view-browsers [data-kind]").forEach(c => c.onchange = () => br.data && renderBrowsers());
$("#br-all").onchange = e => {
  for (const it of br.data.items.filter(i => !i.running)) { br.touched.add(it.id); e.target.checked ? br.selected.add(it.id) : br.selected.delete(it.id); }
  renderBrowsers();
};
$("#br-refresh").onclick = loadBrowsers;
$("#br-clean").onclick = async () => {
  const kinds = brKinds(), k = br.data.kinds;
  const sel = br.data.items.filter(i => br.selected.has(i.id));
  const ok = await dialog({
    title: "Clean browser data",
    body: `<p>Remove ${esc(kinds.map(x => k[x].label.toLowerCase()).join(", "))} from ${plural(sel.length, "profile")}, ${fmt(sel.reduce((s, i) => s + brSize(i), 0))}:</p>
      <ul>${sel.map(i => `<li>${esc(i.browser)}, ${esc(i.profile)}: ${fmt(brSize(i))}</li>`).join("")}</ul>
      ${kinds.includes("cookies") ? '<p class="warn">Removing cookies signs you out of websites in these profiles.</p>' : ""}
      ${kinds.includes("history") ? "<p>History goes to the Recycle Bin. Bookmarks stay.</p>" : ""}
      <p class="muted">Keep the browsers closed until cleaning finishes.</p>`,
    ok: "Clean", danger: kinds.includes("cookies"),
  });
  if (!ok) return;
  $("#br-clean").disabled = true;
  status("Cleaning browser data");
  try {
    const { results } = await api("browsers/clean", { ids: sel.map(i => i.id), kinds });
    const freed = results.reduce((s, r) => s + (r.freed || 0), 0);
    const refused = results.filter(r => !r.ok);
    status(`Freed ${fmt(freed)} from browsers`);
    await message("Browser data cleaned", `<p>Freed ${fmt(freed)}.</p>
      <ul>${results.map(r => `<li>${esc(r.browser || "")}, ${esc(r.profile || r.id)}: ${r.ok ? fmt(r.freed) + (r.failed ? `, ${plural(r.failed, "file")} in use skipped` : "") : esc(r.reason)}</li>`).join("")}</ul>
      ${refused.length ? "<p>Nothing was removed from running browsers.</p>" : ""}`);
    br.touched.clear();
    loadBrowsers();
    loadSystem();
  } catch (e) { fail("Cleaning failed", e); updateBrSel(); }
};

// ================================================================== hibernation and page file
const sf = { data: null, polling: false };
async function loadSysfiles() {
  try { sf.data = await api("sysfiles"); } catch (e) { return fail("Cannot read hibernation and page file settings", e); }
  renderSysfiles();
  if (sf.data.job.state === "running" && !sf.polling) pollSysfiles();
}
function renderSysfiles() {
  const d = sf.data, h = d.hibernation, p = d.pagefile;
  const kv = rows => rows.map(([k, v]) => `<tr><td>${k}</td><td>${v}</td></tr>`).join("");
  $("#sf-hib").innerHTML = kv([
    ["Size on disk", h.size ? fmt(h.size) : "None"],
    ["Hibernation", h.enabled ? `On, ${h.type || "default"} file` : "Off"],
    ["Fast Startup", h.fast_startup ? "On" : "Off"],
    ["Memory (RAM)", fmt(d.ram)],
  ]);
  const cur = !h.enabled ? "off" : h.type || "full";
  const est = { off: 0, reduced: d.ram * 0.2, full: d.ram * 0.4 };
  const notes = {
    off: `frees ${h.size ? fmt(h.size) : "nothing now"}. Hibernate and Fast Startup are not available.`,
    reduced: `about ${fmt(est.reduced)}. Enough for Fast Startup; Hibernate is not available.`,
    full: `about ${fmt(est.full)}. Hibernate and Fast Startup both work.`,
  };
  $$("#sf-hib-choices label").forEach(l => {
    const r = $("input", l), v = r.value;
    $("[data-note]", l).textContent = notes[v];
    l.classList.toggle("current", v === cur);
    if (!sf.hibTouched) r.checked = v === cur;
  });
  const curPf = p.current.map(c => `${c.drive} ${fmt(c.size)}`).join(", ") || "None";
  const setting = { auto: "Windows manages the size on all drives", system: "Size managed by Windows on " + p.settings.map(s => s.drive).join(", "),
    custom: p.settings.map(s => `${s.drive} ${num(s.initial_mb)} to ${num(s.max_mb)} MB`).join(", "), none: "No page file" }[p.mode];
  $("#sf-pf").innerHTML = kv([["Size on disk", esc(curPf)], ["Setting", esc(setting)], [`Free on ${d.system_drive}`, fmt(d.system_free)]]);
  $$(".sf-drive").forEach(e => e.textContent = d.system_drive);
  const pfCur = p.mode === "custom" ? "custom" : p.mode === "auto" || p.mode === "system" ? "auto" : "";
  $$('input[name="pf"]').forEach(r => { r.closest("label").classList.toggle("current", r.value === pfCur); if (!sf.pfTouched) r.checked = r.value === pfCur; });
  if (!sf.pfTouched) {
    const c = p.mode === "custom" && p.settings.find(s => s.drive === d.system_drive);
    $("#sf-min").value = c ? c.initial_mb : 4096;
    $("#sf-max").value = c ? c.max_mb : Math.max(4096, Math.round(d.ram / 2 ** 30) * 1024);
  }
  updateSysfilesButtons();
}
function updateSysfilesButtons() {
  if (!sf.data) return;
  const running = sf.data.job.state === "running";
  const hib = $('input[name="hib"]:checked')?.value;
  const cur = !sf.data.hibernation.enabled ? "off" : sf.data.hibernation.type || "full";
  $("#sf-hib-apply").disabled = running || !hib || hib === cur;
  const pf = $('input[name="pf"]:checked')?.value, p = sf.data.pagefile;
  const same = pf === "auto" ? p.mode === "auto" || p.mode === "system"
    : p.mode === "custom" && p.settings.some(x => x.initial_mb === +$("#sf-min").value && x.max_mb === +$("#sf-max").value);
  $("#sf-pf-apply").disabled = running || !pf || same;
}
$$('input[name="hib"]').forEach(r => r.onchange = () => { sf.hibTouched = true; updateSysfilesButtons(); });
$$('input[name="pf"]').forEach(r => r.onchange = () => { sf.pfTouched = true; updateSysfilesButtons(); });
["#sf-min", "#sf-max"].forEach(id => $(id).oninput = () => { sf.pfTouched = true; $('input[name="pf"][value="custom"]').checked = true; updateSysfilesButtons(); });
$("#sf-refresh").onclick = () => { sf.hibTouched = sf.pfTouched = false; loadSysfiles(); };
async function pollSysfiles() {
  sf.polling = true;
  $("#sf-progress").classList.remove("hidden");
  for (;;) {
    let s;
    try { s = await api("sysfiles"); } catch (e) { sf.polling = false; return fail("Lost connection", e); }
    sf.data = s;
    $("#sf-text").textContent = s.job.message;
    if (s.job.state !== "running") break;
    updateSysfilesButtons();
    await new Promise(ok => setTimeout(ok, 800));
  }
  sf.polling = false;
  $("#sf-progress").classList.add("hidden");
  sf.hibTouched = sf.pfTouched = false;
  renderSysfiles();
  status(sf.data.job.message);
  message(sf.data.job.what === "pagefile" ? "Page file" : "Hibernation", `<p>${esc(sf.data.job.message)}</p>`);
  loadSystem();
}
async function startSysfileJob(route, body, title, text) {
  const ok = await dialog({ title, body: `<p>${text}</p><p class="muted">Windows will ask for administrator permission.</p>`, ok: "Apply" });
  if (!ok) return;
  try { await api(route, body); } catch (e) { return fail("Cannot apply", e); }
  sf.data.job.state = "running";
  updateSysfilesButtons();
  if (!sf.polling) pollSysfiles();
}
$("#sf-hib-apply").onclick = () => {
  const mode = $('input[name="hib"]:checked').value;
  const text = { off: "Turn hibernation off. hiberfil.sys is removed; Hibernate and Fast Startup stop working.",
    reduced: "Use a reduced hibernation file. Fast Startup keeps working; Hibernate is not available.",
    full: "Use a full hibernation file. Hibernate and Fast Startup both work." }[mode];
  startSysfileJob("sysfiles/hibernation", { mode }, "Hibernation", esc(text));
};
$("#sf-pf-apply").onclick = () => {
  const mode = $('input[name="pf"]:checked').value;
  const initial = +$("#sf-min").value, max = +$("#sf-max").value, min = sf.data.pagefile.min_mb;
  if (mode === "custom") {
    if (!(initial >= min)) return message("Page file", `<p>The initial size must be at least ${num(min)} MB.</p>`);
    if (!(max >= initial)) return message("Page file", "<p>The maximum size must be at least the initial size.</p>");
  }
  const text = mode === "auto" ? "Let Windows manage the page file size."
    : `Set the page file on ${esc(sf.data.system_drive)} to ${num(initial)} to ${num(max)} MB.` +
      (max * 2 ** 20 < sf.data.ram ? " This is less than the RAM: if programs use a lot of memory, they can close with out-of-memory errors." : "");
  startSysfileJob("sysfiles/pagefile", { mode, initial_mb: initial, max_mb: max }, "Page file", text + " The change applies after a restart.");
};

// ================================================================== scheduled cleaning
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
async function loadSchedule() {
  try { junk.schedule = await api("schedule"); } catch { return; }
  const s = junk.schedule;
  $("#sched-text").textContent = !s.enabled ? "Not scheduled"
    : `Cleans Safe items ${s.frequency === "daily" ? "every day" : "every " + s.day} at ${s.time}` +
      (s.last ? `. Last run ${s.last.time.slice(0, 16)}, freed ${fmt(s.last.freed)}` : "");
}
$("#sched-btn").onclick = async () => {
  if (!junk.schedule) await loadSchedule();
  const s = junk.schedule;
  const freq = s.enabled ? s.frequency : "off";
  const ok = await dialog({
    title: "Scheduled cleaning",
    body: `<p>Clean the items rated Safe automatically. The task runs while you are signed in, without administrator rights; if the PC was off at that time, it runs at the next chance.</p>
      <div class="form">
        <label for="sch-freq">Clean</label>
        <select id="sch-freq">${[["off", "Never"], ["daily", "Every day"], ["weekly", "Every week"]].map(([v, t]) => `<option value="${v}" ${v === freq ? "selected" : ""}>${t}</option>`).join("")}</select>
        <label for="sch-day">Day</label>
        <select id="sch-day" ${freq === "weekly" ? "" : "disabled"}>${DAYS.map(d => `<option ${d === s.day ? "selected" : ""}>${d}</option>`).join("")}</select>
        <label for="sch-time">Time</label>
        <input type="time" id="sch-time" value="${esc(s.time)}">
      </div>
      <p class="muted">Items: ${esc(s.items.join(", "))}.</p>
      ${s.other_copy && s.enabled ? '<p class="warn">The current task starts another copy of Clearspace. Saving points it to this one.</p>' : ""}`,
    ok: "Save",
  });
  const f = $("#sch-freq");
  if (!ok) return;
  const body = { frequency: f.value, day: $("#sch-day").value, time: $("#sch-time").value || "12:00" };
  try { await api("schedule", body); } catch (e) { return fail("Cannot save the schedule", e); }
  await loadSchedule();
  status(body.frequency === "off" ? "Scheduled cleaning turned off" : "Scheduled cleaning saved");
};
document.addEventListener("change", e => {
  if (e.target.id === "sch-freq") $("#sch-day").disabled = e.target.value !== "weekly";
});

// ================================================================== startup programs
const su = { data: null, sort: { key: "on", desc: true }, sel: null, loading: false, busy: false, marked: new Set() };
const markedStartup = () => (su.data?.items || []).filter(i => su.marked.has(i.id) && !i.locked);
const SU_KIND = { run: "Registry", folder: "Startup folder", store: "Store app", task: "Scheduled task", service: "Service" };
async function loadStartup() {
  if (su.loading) return;
  su.loading = true;
  if (!su.data) placeholder($("#su-table tbody"), 7, "Reading startup programs…");
  status("Reading startup programs");
  try {
    const d = await api("startup");
    d.items.forEach(it => { it.on = it.enabled ? 1 : 0; it.mem = it.running?.mem || 0; it.delay = it.slowed?.ms || 0; it.type = SU_KIND[it.kind]; });
    su.data = d;
    const ids = new Set(d.items.map(i => i.id));
    [...su.marked].forEach(id => ids.has(id) || su.marked.delete(id));
  } catch (e) { return fail("Cannot read startup programs", e); } finally { su.loading = false; }
  renderStartup();
  status("Ready");
}
function renderStartup() {
  const d = su.data, show = $("#su-show").value;
  const kind = $("#su-kind").value;
  const list = sortRows(d.items.filter(i => (show === "all" || (show === "on") === i.enabled) &&
    (kind === "all" || (kind === "programs" ? ["run", "folder", "store"].includes(i.kind) : i.kind === kind))), su.sort);
  const on = d.items.filter(i => i.enabled).length;
  const up = Date.now() / 1000 - d.booted;
  const upText = up < 3600 ? `${Math.round(up / 60)} minutes` : up < 172800 ? `${Math.round(up / 3600)} hours` : `${Math.round(up / 86400)} days`;
  $("#su-sum").textContent = `${on} of ${plural(d.items.length, "program")} start when you sign in. Windows was started ${upText} ago.` +
    (d.boot?.boot_ms ? ` The last startup took ${(d.boot.boot_ms / 1000).toFixed(1)} s (${d.boot.boot_at}).` : "");
  $("#su-table").classList.toggle("no-delay", !d.admin);
  $("#su-admin").classList.toggle("hidden", d.admin);
  const tb = $("#su-table tbody");
  if (!list.length) { placeholder(tb, 7, "No startup programs."); return selectStartup(null); }
  tb.innerHTML = list.map(i => `<tr data-k="${esc(i.id)}" class="${i.enabled ? "" : "off"}">
    <td class="cb"><input type="checkbox" ${su.marked.has(i.id) ? "checked" : ""} ${i.locked ? "disabled" : ""}></td>
    <td title="${esc(i.name)}">${ico(i.kind === "store" ? i.icon || storeIcon(i.family) : i.missing ? "" : i.exe)}${esc(i.name)}${i.missing ? ' <span class="warn-text">(program not found)</span>' : ""}</td>
    <td class="muted" title="${esc(i.publisher)}">${esc(i.publisher)}</td>
    <td>${i.enabled ? "On" : "Off"}</td>
    <td class="num">${i.running ? fmt(i.running.mem) : i.service_state === "Running" ? "Running" : '<span class="muted">Not running</span>'}</td>
    <td class="num delay">${i.slowed ? `${(i.slowed.ms / 1000).toFixed(1)} s` : ""}</td>
    <td>${esc(i.type)}</td></tr>`).join("");
  markSorted($("#su-table"), su.sort);
  restoreFocus("startup");
}
sortable($("#su-table"), su.sort, renderStartup);
function selectStartup(id) {
  const i = id && su.data?.items.find(x => x.id === id);
  su.sel = i || null;
  const btn = $("#su-toggle"), m = markedStartup();
  $("#su-unmark").classList.toggle("hidden", !m.length);
  if (m.length) {
    const on = m.some(x => x.enabled);  // any turned on: turn those off; all off: turn them on
    $("#su-sel").textContent = `${plural(m.length, "program")} marked`;
    btn.textContent = `${on ? "Turn off" : "Turn on"} ${m.length} marked`;
    btn.disabled = su.busy;
  } else {
    $("#su-sel").textContent = i ? i.name : "No program selected";
    btn.textContent = i && !i.enabled ? "Turn on" : "Turn off";
    btn.disabled = !i || !!i.locked || su.busy;
  }
  $("#su-open").disabled = !i || !i.exe;
  if (!i) { $("#su-details").textContent = "Select a program to see how it starts."; return; }
  const r = i.running;
  const lines = [
    `<b>Starts</b> <span class="mono">${esc(i.command || i.family)}</span>`,
    `<b>Registered in</b> ${esc(i.where)}${i.machine ? " (all users; changing it needs administrator permission)" : ""}`,
    r ? `<b>Running now</b> ${plural(r.count, "process", "processes")}, ${fmt(r.mem)} memory, ${r.cpu < 1 ? "under 1 s" : r.cpu < 120 ? Math.round(r.cpu) + " s" : Math.round(r.cpu / 60) + " min"} of CPU time and ${fmt(r.read)} read from disk since ${date(r.started)} ${new Date(r.started * 1000).toTimeString().slice(0, 5)}`
      : i.service_state === "Running" ? "<b>Running now</b> Yes (memory use is shown only when Clearspace runs as administrator)"
      : "<b>Running now</b> No",
  ];
  if (i.slowed) lines.push(`<b>Startup delay</b> Windows measured ${(i.slowed.ms / 1000).toFixed(1)} s of delay from this program on ${i.slowed.date}.`);
  if (!i.enabled && i.off_at) lines.push(`<b>Turned off</b> ${date(i.off_at)}`);
  if (i.locked) lines.push(`<b>Note</b> ${esc(i.locked)}.`);
  if (i.missing) lines.push("<b>Note</b> The program this entry starts no longer exists. Turning it off is safe.");
  if (i.kind === "task") lines.push(`<b>Runs</b> at ${i.trigger}${i.trigger === "boot" ? ", before anyone signs in" : ""}`);
  if (i.kind === "service") lines.push(`<b>Service</b> ${esc(i.service_state || "")}${i.delayed ? ", delayed start" : ""}. Turning it off sets it to Manual: it starts only when a program asks for it.`);
  $("#su-details").innerHTML = lines.join("\n");
}
bindList("startup", $("#su-table tbody"), {
  toggle(id, on) {
    const i = su.data?.items.find(x => x.id === id);
    if (!i || i.locked) return;
    on ? su.marked.add(id) : su.marked.delete(id);
    selectStartup(su.sel?.id);
  },
  focus: selectStartup,
  open() { revealStartup(); },
  menu(id) {
    const i = su.data.items.find(x => x.id === id);
    return [
      { label: i.enabled ? "Turn off" : "Turn on", fn: toggleStartup, disabled: !!i.locked || su.busy },
      "-",
      { label: "Open file location", fn: revealStartup, disabled: !i.exe },
      { label: "Copy command", fn: () => copyText(i.command), disabled: !i.command },
    ];
  },
});
function revealStartup() {
  const i = su.sel;
  if (i?.exe) api("reveal", { path: i.exe }).catch(e => fail("Cannot open the folder", e));
}
async function toggleMarkedStartup() {
  const m = markedStartup();
  const enable = !m.some(x => x.enabled);
  const todo = m.filter(x => x.enabled !== enable);
  const services = todo.filter(x => x.kind === "service").length;
  const asks = !su.data.admin && todo.some(x => x.kind === "service" || x.machine);
  const ok = await dialog({
    title: `${enable ? "Turn on" : "Turn off"} ${plural(todo.length, "program")}`,
    body: `${listOf(todo, x => x.name)}` +
      (enable ? "<p>They will start when you sign in, as before.</p>" : "<p>They won't start when you sign in. You can turn them on again here.</p>") +
      (services && !enable ? `<p class="muted">${plural(services, "service")} will be set to Manual: started only when a program asks for it.</p>` : "") +
      (asks ? '<p class="muted">Windows may ask for administrator permission.</p>' : ""),
    ok: enable ? "Turn on" : "Turn off",
  });
  if (!ok) return;
  su.busy = true;
  selectStartup(su.sel?.id);
  const failed = [];
  for (const [n, i] of todo.entries()) {
    status(`${enable ? "Turning on" : "Turning off"} ${i.name} (${n + 1} of ${todo.length})`);
    try {
      const r = await api("startup/toggle", { id: i.id, enable, name: i.name });
      if (!r.ok) { failed.push({ name: i.name, ok: false, message: r.message }); continue; }
      i.enabled = enable; i.on = enable ? 1 : 0;
      if (!enable) i.off_at = Date.now() / 1000;
      su.marked.delete(i.id);
    } catch (e) { failed.push({ name: i.name, ok: false, message: e.message }); }
  }
  su.busy = false;
  renderStartup();
  selectStartup(su.sel?.id);
  status(`${plural(todo.length - failed.length, "program")} ${enable ? "turned on" : "turned off"}`);
  if (failed.length) await message("Some were not changed", resultList(failed));
}
async function toggleStartup() {
  if (markedStartup().length) return toggleMarkedStartup();
  const i = su.sel;
  if (!i || i.locked) return;
  const enable = !i.enabled;
  if (i.kind === "service") {
    const ok = await dialog({ title: enable ? "Turn on" : "Turn off",
      body: enable ? `<p>${esc(i.name)} will start automatically again, as before.</p>`
        : `<p>${esc(i.name)} will start only when a program asks for it (Manual), instead of with Windows.</p>
           <p class="muted">Services of drivers, security software and hardware tools may be needed by them. If something stops working, turn it on again here.</p>`
        + (su.data.admin ? "" : '<p class="muted">Windows will ask for administrator permission.</p>'),
      ok: enable ? "Turn on" : "Turn off" });
    if (!ok) return;
  } else if (i.machine && !su.data.admin) {
    const ok = await dialog({ title: enable ? "Turn on" : "Turn off",
      body: `<p>${esc(i.name)} ${i.kind === "task" ? "is a scheduled task that may need" : "starts for all users of this PC. Windows will ask for"} administrator permission.</p>`,
      ok: enable ? "Turn on" : "Turn off" });
    if (!ok) return;
  }
  su.busy = true;
  selectStartup(i.id);
  status(`${enable ? "Turning on" : "Turning off"} ${i.name}`);
  try {
    const r = await api("startup/toggle", { id: i.id, enable, name: i.name });
    if (!r.ok) { su.busy = false; selectStartup(i.id); return message(i.name, `<p>${esc(r.message)}</p>`); }
    i.enabled = enable; i.on = enable ? 1 : 0;
    if (!enable) i.off_at = Date.now() / 1000;
    status(`${i.name} ${enable ? "will start" : "won't start"} when you sign in`);
  } catch (e) { fail("Cannot change it", e); }
  su.busy = false;
  renderStartup();
  selectStartup(i.id);
}
$("#su-toggle").onclick = toggleStartup;
$("#su-open").onclick = revealStartup;
$("#su-unmark").onclick = () => { su.marked.clear(); renderStartup(); selectStartup(su.sel?.id); };
$("#su-show").onchange = renderStartup;
$("#su-kind").onchange = renderStartup;
$("#su-refresh").onclick = loadStartup;

// ================================================================== windows update files
const wu = { data: null, polling: false };
async function loadWinupdate() {
  try { wu.data = await api("winupdate"); } catch (e) { return fail("Cannot read Windows Update files", e); }
  renderWinupdate();
  if (wu.data.job.state === "running" && !wu.polling) pollWinupdate();
}
function renderWinupdate() {
  const d = wu.data, a = d.analysis, job = d.job;
  const kv = rows => rows.map(([k, v]) => `<tr><td>${k}</td><td>${v}</td></tr>`).join("");
  const auto = d.auto_cleanup ? `${date(d.auto_cleanup)}, by Windows when the PC was idle` : "Unknown";
  $("#wu-store").innerHTML = a ? kv([
    ["Size shown by Explorer", fmt(a.explorer_size)],
    ["Actual size", fmt(a.actual_size)],
    ["Shared with Windows (needed)", fmt(a.shared)],
    ["Old versions and disabled features", fmt(a.backups)],
    ["Cache and temporary data", fmt(a.cache)],
    ["Old update packages DISM can remove", num(a.reclaimable)],
    ["Last cleanup", esc((a.last_cleanup || "Never").slice(0, 16))],
    ["Last automatic cleanup", esc(auto)],
  ]) + `<tr><td colspan="2" class="muted">Measured ${date(a.at)} ${new Date(a.at * 1000).toTimeString().slice(0, 5)}</td></tr>`
    : `<tr><td>Not measured yet. Analyze can take 5 to 15 minutes.</td></tr><tr><td class="muted">Last automatic cleanup: ${esc(auto)}</td></tr>`;
  $("#wu-advice").textContent = !a ? "" : a.reclaimable || a.recommended
    ? `DISM recommends a cleanup: ${plural(a.reclaimable, "old update package")} can be removed.`
    : "DISM does not recommend a cleanup now. Old versions are kept for a while after each update so it can be uninstalled.";
  $("#wu-other").innerHTML = d.other.map(o => `<tr><td>${esc(o.name)}</td><td class="num nowrap">${
    o.size === null ? "" : o.partial ? (o.size ? `at least ${fmt(o.size)}` : "Needs administrator") : fmt(o.size)}</td>
    <td class="muted">${esc(o.description)}</td></tr>`).join("");
  const running = job.state === "running";
  $("#wu-analyze").disabled = running;
  $("#wu-clean").disabled = running;
  $("#wu-progress").classList.toggle("hidden", !running);
  if (running) $("#wu-text").textContent = `${job.stage}${job.percent ? `: ${job.percent.toFixed(0)}%` : ""}` +
    (job.percent >= 95 ? ". The last step often takes several minutes." : "") +
    (job.action === "clean" ? " Keep the PC on; cleanup can take 10 to 30 minutes." : "");
}
async function pollWinupdate() {
  wu.polling = true;
  for (;;) {
    let s;
    try { s = await api("winupdate/status"); } catch (e) { wu.polling = false; return fail("Lost connection", e); }
    wu.data.job = s;
    renderWinupdate();
    if (s.state !== "running") break;
    status(s.stage);
    await new Promise(ok => setTimeout(ok, 1000));
  }
  wu.polling = false;
  await loadWinupdate();
  const r = wu.data.job.result;
  if (!r) return;
  status(r.message, r.ok ? "" : "err");
  if (wu.data.job.action === "clean") {
    loadSystem();
    message(r.ok ? "Cleanup finished" : "Cleanup did not finish",
      `<p>${esc(r.message)}</p>${r.ok && r.freed ? `<p>Free space on the system drive grew by ${fmt(r.freed)}.</p>` : ""}`);
  } else if (!r.ok) message("Analysis did not finish", `<p>${esc(r.message)}</p>`);
}
async function startWinupdate(action) {
  const reset = $("#wu-reset").checked;
  if (action === "clean") {
    const ok = await dialog({
      title: "Clean up Windows Update files",
      body: `<p>DISM removes component versions that newer updates replaced.${reset ? "" : " Installed updates can still be uninstalled afterwards."}</p>
        ${reset ? '<p class="warn">Installed updates become permanent: they can no longer be uninstalled.</p>' : ""}
        <p>It can take 10 to 30 minutes and can't be stopped safely. Keep the PC on.</p>
        <p class="muted">Windows will ask for administrator permission.</p>`,
      ok: "Clean up", danger: reset,
    });
    if (!ok) return;
  }
  try { await api("winupdate/start", { action, reset_base: reset }); } catch (e) { return fail("Cannot start DISM", e); }
  wu.data.job.state = "running";
  renderWinupdate();
  if (!wu.polling) pollWinupdate();
}
$("#wu-analyze").onclick = () => startWinupdate("analyze");
$("#wu-clean").onclick = () => startWinupdate("clean");
$("#wu-junk").onclick = () => go("junk");

// ================================================================== installed programs
const progs = { items: [], sort: { key: "size", desc: true }, polling: false, sel: null, marked: new Set() };
const isUpdateKey = k => typeof k === "string" && k.startsWith("u:");
const markedApps = () => progs.items.filter(a => progs.marked.has(a.key) && !a.blocked);
const typeOf = a => a.kind === "store" ? "Store app" : a.shared_component ? "Runtime or driver" : "Program";
async function refreshApps() {
  try { await api("apps/refresh", {}); } catch (e) { return fail("Cannot refresh", e); }
  if (!progs.polling) pollApps();
}
async function pollApps() {
  progs.polling = true;
  let s;
  try { s = await api("apps/status"); } catch (e) { progs.polling = false; return fail("Lost connection", e); }
  const inv = s.inventory, un = s.uninstall;
  progs.admin = s.admin;
  const busy = inv.state === "running" || un.state === "running";
  $("#apps-progress").classList.toggle("hidden", !busy);
  $("#apps-stop").classList.toggle("hidden", un.state !== "running");
  $("#apps-text").textContent = un.state === "running" ? un.stage
    : inv.stage.startsWith("Measuring") ? `Measuring program folders: ${num(inv.measured)} of ${num(inv.to_measure)}` : inv.stage;
  if (busy) status(un.state === "running" ? `Uninstalling ${un.app.name}` : "Reading installed programs");
  if (inv.stage.startsWith("Error")) fail("Cannot read installed programs", new Error(inv.stage.slice(7)));
  if (inv.state !== "idle") {
    try { progs.items = (await api("apps")).map(a => ({ ...a, type: typeOf(a) })); } catch { /* next poll */ }
    renderApps();
  }
  updateAppButtons(un.state === "running");
  if (un.state === "done" && un.result && !un.seen) {
    // each poll returns a new copy of the result, so the server keeps track of whether it was shown
    try { await api("apps/uninstall/seen", {}); } catch { /* shown once anyway */ }
    await showUninstallResult(un.result);
  }
  if (busy) return setTimeout(pollApps, inv.state === "running" ? 700 : 1000);
  progs.polling = false;
  if (!busy && current === "apps") status(`${plural(progs.items.length, "program")} installed`);
}
function visibleApps() {
  const f = $("#apps-filter").value.trim().toLowerCase();
  const kind = $("#apps-kind").value;
  const hide = $("#apps-hide-shared").checked;
  return progs.items.filter(a => (kind === "all" || a.kind === kind) && !(hide && a.shared_component)
    && (!f || a.name.toLowerCase().includes(f) || a.publisher.toLowerCase().includes(f)));
}
function renderApps() {
  const updates = $("#apps-kind").value === "updates";
  $("#apps-hide-shared").disabled = updates;
  if (updates) return renderWinUpdates();
  const tb = $("#apps-table tbody");
  const list = sortRows(visibleApps(), progs.sort);
  const total = list.reduce((s, a) => s + a.size, 0);
  $("#apps-sum").textContent = progs.items.length ? `${plural(list.length, "program")}, ${fmt(total)}` : "";
  if (!list.length) { placeholder(tb, 7, progs.items.length ? "No programs match the filter." : "Reading installed programs…"); return selectApp(null); }
  tb.innerHTML = list.map(a => `<tr data-k="${esc(a.key)}" class="${a.blocked ? "disabled" : ""}">
    <td class="cb"><input type="checkbox" ${progs.marked.has(a.key) ? "checked" : ""} ${a.blocked ? "disabled" : ""}></td>
    <td title="${esc(a.name)}">${ico(a.icon)}${esc(a.name)}</td>
    <td class="muted" title="${esc(a.publisher)}">${esc(a.publisher)}</td>
    <td class="num">${a.size_src ? fmt(a.size) : a.location && !a.shared_with ? "Measuring" : ""}</td>
    <td class="num">${date(a.installed)}</td>
    <td class="num">${a.used ? date(a.used) : '<span class="muted">No record</span>'}</td>
    <td>${esc(a.type)}</td></tr>`).join("");
  markSorted($("#apps-table"), progs.sort);
  restoreFocus("apps");
}
sortable($("#apps-table"), progs.sort, renderApps);
function selectApp(key) {
  if (isUpdateKey(key) || (!key && $("#apps-kind").value === "updates")) return selectWinUpdate(key);
  const a = key && progs.items.find(x => x.key === key);
  progs.sel = a || null;
  $("#apps-sel").textContent = a ? `${a.name}${a.version ? " " + a.version : ""}` : "No program selected";
  if (!a) {
    $("#apps-details").textContent = "Select a program to see where it is installed and how it is removed." + (progs.admin ? ""
      : "\nLast used comes from Windows' record of programs started from Start, the taskbar or a shortcut. Run as administrator to include every start.");
    return updateAppButtons();
  }
  const size = !a.size_src ? (a.shared_with ? `Not measured: its folder is shared with ${a.shared_with}` : "Unknown")
    : a.size_src === "measured" ? `${fmt(a.size)} in ${plural(a.files, "file")} (measured)`
    : `${fmt(a.size)} (reported by the installer${a.shared_with ? `; folder shared with ${a.shared_with}` : ""})`;
  const loc = a.location ? `${a.location}${a.loc_src === "guessed" ? " (found from its icon or uninstaller)" : ""}` : "Not recorded";
  const used = a.used ? `${date(a.used)} (${a.used_src})` : "No record";
  const notes = [a.blocked, a.shared_component ? "Other programs may need this runtime or driver." : ""].filter(Boolean).join(" ");
  $("#apps-details").innerHTML = `<b>Location</b> ${esc(loc)}\n<b>Size</b> ${esc(size)}   <b>Last used</b> ${esc(used)}\n` +
    `<b>Uninstall</b> <span class="mono">${esc(a.uninstall)}</span>${a.quiet ? '   <span class="muted">(can uninstall quietly)</span>' : ""}` +
    `${notes ? `\n<b>Note</b> ${esc(notes)}` : ""}`;
  updateAppButtons();
}
function updateAppButtons(running = progs.running) {
  progs.running = running;
  const btn = $("#apps-uninstall");
  if ($("#apps-kind").value === "updates") {
    const m = markedUpdates();
    $("#apps-unmark").classList.toggle("hidden", !m.length);
    $("#apps-open").disabled = true;
    btn.textContent = m.length ? `Uninstall ${m.length} marked` : "Uninstall update";
    btn.disabled = wup.running || (!m.length && !wup.sel);
    $("#apps-sel").textContent = m.length ? `${plural(m.length, "update")} marked` : wup.sel ? wup.sel.kb : "No update selected";
    return;
  }
  const a = progs.sel, marked = markedApps();
  $("#apps-unmark").classList.toggle("hidden", !marked.length);
  $("#apps-open").disabled = !a || !a.location;
  btn.textContent = marked.length ? `Uninstall ${marked.length} marked` : "Uninstall";
  btn.disabled = running || (marked.length ? false : !a || !!a.blocked);
  $("#apps-sel").textContent = marked.length ? `${plural(marked.length, "program")} marked, ${fmt(marked.reduce((s, x) => s + x.size, 0))}`
    : a ? `${a.name}${a.version ? " " + a.version : ""}` : "No program selected";
}
bindList("apps", $("#apps-table tbody"), {
  focus: selectApp,
  toggle(key, on) {
    if (isUpdateKey(key)) { on ? wup.marked.add(key.slice(2)) : wup.marked.delete(key.slice(2)); return updateAppButtons(); }
    on ? progs.marked.add(key) : progs.marked.delete(key);
    updateAppButtons();
  },
  open(key) { const a = progs.items.find(x => x.key === key); if (a?.location) api("reveal", { path: a.location }); },
  del(key) { selectApp(key); if (!$("#apps-uninstall").disabled) uninstallApp(); },
  menu(key) {
    if (isUpdateKey(key)) {
      return [
        { label: "Uninstall update", fn: uninstallWinUpdate, disabled: !!wup.running },
        { label: "Copy KB number", fn: () => copyText(key.slice(2)) },
      ];
    }
    const a = progs.items.find(x => x.key === key);
    return [
      { label: "Uninstall", fn: uninstallApp, disabled: !!a.blocked || progs.running },
      "-",
      { label: "Open folder", fn: () => api("reveal", { path: a.location }), disabled: !a.location },
      { label: "Copy name", fn: () => copyText(a.name) },
    ];
  },
});
$("#apps-filter").oninput = renderApps;
$("#apps-kind").onchange = () => { $("#apps-table tbody").innerHTML = ""; selectApp(null); renderApps(); };
$("#apps-unmark").onclick = () => {
  if ($("#apps-kind").value === "updates") wup.marked.clear(); else progs.marked.clear();
  renderApps(); updateAppButtons();
};
$("#apps-hide-shared").onchange = renderApps;
$("#apps-refresh").onclick = () => $("#apps-kind").value === "updates" ? loadWinUpdates() : refreshApps();
$("#apps-open").onclick = () => progs.sel?.location && api("reveal", { path: progs.sel.location });
$("#apps-stop").onclick = () => api("apps/uninstall/stop", {});
$("#apps-uninstall").onclick = uninstallApp;
async function uninstallApp() {
  if ($("#apps-kind").value === "updates") return uninstallWinUpdate();
  if (markedApps().length) return uninstallMarked();
  const a = progs.sel;
  if (!a) return;
  const ok = await dialog({
    title: `Uninstall ${a.name}`,
    body: `<p>${esc(a.name)}${a.version ? " " + esc(a.version) : ""}${a.size ? `, ${fmt(a.size)}` : ""}</p>
      ${a.kind === "store" ? "<p>The app is removed for your account.</p>"
        : `<p>The program's own uninstaller opens. Follow its steps. ${a.uninstall.toLowerCase().includes("msiexec") || a.key.startsWith("HKLM") ? "Windows may ask for administrator permission." : ""}</p>
           <p class="muted">Its window can open behind this one; check the taskbar.</p>`}
      ${a.shared_component ? '<p class="warn">This is a runtime or driver. Other programs may stop working without it.</p>' : ""}`,
    ok: "Uninstall", danger: a.shared_component,
  });
  if (!ok) return;
  try { await api("apps/uninstall", { key: a.key }); } catch (e) { return fail("Cannot uninstall", e); }
  updateAppButtons(true);
  if (!progs.polling) pollApps();
}
async function uninstallMarked() {
  const list = markedApps();
  const quiet = list.filter(a => a.quiet).length;
  const shared = list.filter(a => a.shared_component).length;
  const ok = await dialog({
    title: `Uninstall ${plural(list.length, "program")}`,
    body: `<p>They are uninstalled one after another:</p>
      <ul>${list.map(a => `<li>${esc(a.name)}${a.size ? `, ${fmt(a.size)}` : ""}</li>`).join("")}</ul>
      <label class="check"><input type="checkbox" id="un-quiet" ${quiet ? "" : "disabled"}>
        Uninstall quietly where the program allows it (${num(quiet)} of ${num(list.length)})</label>
      <p class="muted">Quietly: the uninstaller runs without asking questions. The others open their own window; follow its steps.
        Windows may ask for administrator permission for each one. Leftovers are offered after each program is gone.</p>
      ${shared ? `<p class="warn">${shared === 1 ? "One of them is a runtime or driver" : num(shared) + " of them are runtimes or drivers"}. Other programs may stop working without them.</p>` : ""}`,
    ok: "Uninstall", danger: !!shared,
  });
  if (!ok) return;
  const q = !!$("#un-quiet")?.checked;
  try { await api("apps/uninstall/batch", { keys: list.map(a => a.key), quiet: q }); } catch (e) { return fail("Cannot uninstall", e); }
  updateAppButtons(true);
  if (!progs.polling) pollApps();
}
async function showUninstallResult(r) {
  loadSystem();
  if (r.batch) {
    progs.marked.clear();
    renderApps();
    const done = r.items.filter(i => i.removed);
    status(`Uninstalled ${num(done.length)} of ${plural(r.items.length, "program")}`);
    await message("Uninstall finished", `<p>${num(done.length)} of ${plural(r.items.length, "program")} uninstalled.</p>
      <ul>${r.items.map(i => `<li>${esc(i.name)}: ${esc(i.message)}${i.leftovers?.length ? `, ${plural(i.leftovers.length, "leftover")}` : ""}</li>`).join("")}</ul>`);
    for (const i of done) if (i.leftovers?.length) await offerLeftovers({ ...i, admin: r.admin }, true);
    return;
  }
  if (!r.removed) return message(`${r.name} was not uninstalled`, `<p>${esc(r.message)}</p>`);
  status(`Uninstalled ${r.name}`);
  if (!(r.leftovers || []).length) return message("Uninstalled", `<p>${esc(r.name)} was uninstalled. Nothing was left behind.</p>`);
  return offerLeftovers(r, false);
}
async function offerLeftovers(r, many) {
  const left = r.leftovers || [];
  const row = i => `<label title="${esc(i.path)}"><input type="checkbox" data-id="${i.id}" ${i.personal ? "" : "checked"}>
      <span><b>${esc(i.where)}</b> <span class="mono">${esc(i.path)}</span>
      ${i.kind === "folder" ? `<span class="muted">${fmt(i.size)}</span>` : ""}
      ${i.personal ? '<span class="warn-text">saved games</span>' : ""}
      ${i.admin && !r.admin ? '<span class="muted">administrator</span>' : ""}</span></label>`;
  const ok = await dialog({
    title: many ? `Leftovers of ${r.name}` : "Uninstalled",
    body: `<p>${esc(r.name)} was uninstalled. It left these behind:</p>
      <div class="choices leftovers">${left.map(row).join("")}</div>
      <p class="muted">Folders go to the Recycle Bin. Registry keys are saved to a .reg file first; double-click it to restore.</p>`,
    ok: "Remove marked", cancel: "Keep all",
  });
  if (!ok) return;
  const ids = $$("#modal-body [data-id]").filter(c => c.checked).map(c => +c.dataset.id);
  if (!ids.length) return;
  try {
    const { results } = await api("apps/leftovers", { key: r.key, ids });
    const done = results.filter(x => x.ok), bad = results.filter(x => !x.ok);
    status(`Removed ${plural(done.length, "leftover")}` + (bad.length ? `, ${num(bad.length)} kept` : ""));
    if (bad.length) await message("Some leftovers were kept", `<ul>${bad.map(x => `<li>${esc(x.path)}: ${esc(x.reason)}</li>`).join("")}</ul>`);
    loadSystem();
  } catch (e) { fail("Could not remove leftovers", e); }
}

// ================================================================== program leftovers
const lo = { items: [], selected: new Set(), admin: false, sort: { key: "size", desc: true } };
const LO_RATING = { review: "Check", personal: "Personal" };
const startLeftovers = searchRunner({
  name: "Leftover search", startRoute: "leftovers", statusRoute: "leftovers/status", body: () => ({}),
  btn: "#lo-btn", cancel: "#lo-cancel", bar: "#lo-progress",
  progress: s => `${s.stage}: ${plural(s.checked, "folder")} checked, ${num(s.found)} found, ${s.elapsed} s`,
  async onDone(s) { await loadLeftovers(); status(`Leftover search finished in ${secs(s.elapsed)}`); },
});
async function loadLeftovers() {
  const r = await api("leftovers/results");
  lo.items = r.items;
  lo.admin = r.admin;
  lo.selected.clear();
  lo.searched = true;
  renderLeftovers();
}
function renderLeftovers() {
  const tb = $("#lo-table tbody");
  const total = lo.items.reduce((s, i) => s + i.size, 0);
  $("#lo-sum").textContent = lo.items.length ? `${plural(lo.items.length, "folder")}, ${fmt(total)}` : "";
  $("#lo-admin").classList.toggle("hidden", lo.admin || !lo.items.some(i => i.admin));
  if (!lo.items.length) { placeholder(tb, 7, lo.searched ? "No leftovers found." : "Press Search to look for leftovers."); return updateLoSel(); }
  const off = i => i.admin && !lo.admin;
  tb.innerHTML = sortRows(lo.items, lo.sort).map(i => `<tr data-k="${esc(i.path)}" class="${off(i) ? "disabled" : ""}">
    <td class="cb"><input type="checkbox" ${lo.selected.has(i.path) ? "checked" : ""} ${off(i) ? "disabled" : ""}></td>
    <td class="ellipsis" title="${esc(i.name)}">${esc(i.name)}</td>
    <td class="tail muted" title="${esc(i.path)}"><bdi>${esc(i.base)}</bdi></td>
    <td class="num">${fmt(i.size)}</td><td class="num">${num(i.files)}</td><td class="num">${date(i.modified)}</td>
    <td class="rate-${i.level}">${LO_RATING[i.level]}</td></tr>`).join("");
  markSorted($("#lo-table"), lo.sort);
  restoreFocus("leftovers");
  updateLoSel();
}
sortable($("#lo-table"), lo.sort, renderLeftovers);
function updateLoSel() {
  const sel = lo.items.filter(i => lo.selected.has(i.path));
  $("#lo-sel").textContent = sel.length ? `${plural(sel.length, "folder")} marked, ${fmt(sel.reduce((s, i) => s + i.size, 0))}` : "Nothing marked";
  $("#lo-remove").disabled = !sel.length;
}
bindList("leftovers", $("#lo-table tbody"), {
  toggle(path, on) {
    const i = lo.items.find(x => x.path === path);
    if (i && i.admin && !lo.admin) return;
    on ? lo.selected.add(path) : lo.selected.delete(path);
    updateLoSel();
  },
  focus(path) {
    const i = path && lo.items.find(x => x.path === path);
    $("#lo-details").innerHTML = i
      ? `<b>${esc(i.path)}</b>\n${fmt(i.size)} in ${plural(i.files, "file")}, last changed ${date(i.modified)}. ${esc(i.advice)}`
      : "Select a folder to see what it holds.";
  },
  open(path) { api("reveal", { path }); },
  menu: path => [
    { label: "Show in Explorer", fn: () => api("reveal", { path }) },
    { label: "Copy path", fn: () => copyText(path) },
  ],
});
$("#lo-btn").onclick = startLeftovers;
$("#lo-cancel").onclick = () => api("leftovers/cancel", {});
$("#lo-remove").onclick = async () => {
  const sel = lo.items.filter(i => lo.selected.has(i.path));
  const bytes = sel.reduce((s, i) => s + i.size, 0);
  const personal = sel.filter(i => i.level === "personal").length;
  const ok = await dialog({
    title: "Move leftovers to Recycle Bin",
    body: `<p>Move ${plural(sel.length, "folder")} (${fmt(bytes)}) to the Recycle Bin:</p>
      <ul>${sel.slice(0, 15).map(i => `<li>${esc(i.name)} in ${esc(i.base)}: ${fmt(i.size)}</li>`).join("")}${sel.length > 15 ? `<li>and ${sel.length - 15} more</li>` : ""}</ul>
      ${personal ? `<p class="warn">${personal === 1 ? "1 folder looks" : num(personal) + " folders look"} like saved games.</p>` : ""}
      <p>Each folder is checked again first. If a program you still use stops working, restore its folder from the Recycle Bin.</p>`,
    ok: "Move to Recycle Bin",
  });
  if (!ok) return;
  $("#lo-remove").disabled = true;
  try {
    const { results } = await api("leftovers/remove", { paths: sel.map(i => i.path) });
    const done = results.filter(r => r.ok), bad = results.filter(r => !r.ok);
    status(`Moved ${plural(done.length, "folder")} to the Recycle Bin` + (bad.length ? `, ${num(bad.length)} skipped` : ""));
    if (bad.length) await message("Some folders were skipped", `<ul>${bad.slice(0, 20).map(x => `<li>${esc(x.path)}: ${esc(x.reason)}</li>`).join("")}</ul>`);
    await loadLeftovers();
    loadSystem();
  } catch (e) { fail("Could not move folders", e); updateLoSel(); }
};

// ================================================================== duplicates
const dupes = { groups: [], selected: new Set(), shown: 400 };
const startDupes = searchRunner({
  name: "Duplicate search", startRoute: "dupes", statusRoute: "dupes/status",
  body: () => ({ path: $("#dupe-path").value.trim(), min_size: +$("#dupe-min").value }),
  btn: "#dupe-btn", cancel: "#dupe-cancel", bar: "#dupe-progress",
  progress(s) {
    let pct = 0, text = `${s.stage}: ${num(s.listed)} files`;
    if (s.stage.startsWith("Comparing")) { pct = 15; text = `${s.stage}: ${num(s.candidates)} files share a size with another file`; }
    if (s.stage.startsWith("Verifying")) { pct = 20 + (s.to_hash ? s.hashed / s.to_hash * 80 : 80); text = `${s.stage}: ${fmt(s.hashed)} of ${fmt(s.to_hash)}${s.cached ? `, ${plural(s.cached, "file")} known from an earlier search` : ""}`; }
    $("#dp-bar").style.width = pct.toFixed(1) + "%";
    return `${text}, ${s.elapsed} s`;
  },
  async onDone(s) { await loadDupes(); status(`Duplicate search finished in ${secs(s.elapsed)}`); },
});
async function loadDupes() {
  const r = await api("dupes/results");
  dupes.groups = r.groups;
  dupes.selected.clear();
  dupes.shown = 400;
  renderDupes();
}
function dupeLabel(path, groupName) {
  const i = path.lastIndexOf("\\");
  return path.slice(i + 1) === groupName ? path.slice(0, i + 1) : path;
}
function renderDupes() {
  const tb = $("#dupe-table tbody");
  const wasted = dupes.groups.reduce((s, g) => s + g.wasted, 0);
  const copies = dupes.groups.reduce((s, g) => s + g.files.length - 1, 0);
  $("#dupe-sum").textContent = dupes.groups.length
    ? `${plural(dupes.groups.length, "group")}, ${num(copies)} extra ${copies === 1 ? "copy" : "copies"}, ${fmt(wasted)} reclaimable` : "";
  $("#dupe-auto").disabled = $("#dupe-clear").disabled = !dupes.groups.length;
  if (!dupes.groups.length) { placeholder(tb, 5, "No duplicate files found."); return updateDupeSel(); }
  tb.innerHTML = dupes.groups.slice(0, dupes.shown).map(g =>
    `<tr class="grp"><td></td><td class="ellipsis">${esc(g.name)} <span class="muted">${g.files.length} copies</span></td>
      <td class="num">${fmt(g.size)}</td><td></td><td class="muted">${fmt(g.wasted)} reclaimable</td></tr>` +
    g.files.map(f => `<tr data-k="${esc(f.path)}" data-g="${g.id}">
      <td class="cb"><input type="checkbox" ${dupes.selected.has(f.path) ? "checked" : ""}></td>
      <td class="tail indent" title="${esc(f.path)}"><bdi>${esc(dupeLabel(f.path, g.name))}</bdi></td>
      <td class="num">${fmt(g.size)}</td><td class="num">${date(f.mtime)}</td>
      <td class="muted">${f.keep ? "Suggested copy to keep" : ""}</td></tr>`).join("")
  ).join("") + (dupes.groups.length > dupes.shown
    ? `<tr class="placeholder"><td colspan="5"><a id="dupe-more">Show ${Math.min(400, dupes.groups.length - dupes.shown)} more groups</a></td></tr>` : "");
  const more = $("#dupe-more");
  if (more) more.onclick = () => { dupes.shown += 400; renderDupes(); };
  restoreFocus("dupes");
  updateDupeSel();
}
function dupeGroupOf(path) { return dupes.groups.find(g => g.files.some(f => f.path === path)); }
function updateDupeSel() {
  let bytes = 0;
  for (const g of dupes.groups) for (const f of g.files) if (dupes.selected.has(f.path)) bytes += g.size;
  $("#dupe-sel").textContent = dupes.selected.size ? `${plural(dupes.selected.size, "file")} marked, ${fmt(bytes)}` : "Nothing marked";
  $("#dupe-remove").disabled = !dupes.selected.size;
}
bindList("dupes", $("#dupe-table tbody"), {
  noAll: true,  // every copy can't be marked: one per group is kept
  toggle(path, on, cb) {
    if (on) {
      const g = dupeGroupOf(path);
      if (g.files.every(f => f.path === path || dupes.selected.has(f.path))) {
        cb.checked = false;
        return status("At least one copy in each group must be kept", "err");
      }
      dupes.selected.add(path);
    } else dupes.selected.delete(path);
    updateDupeSel();
  },
  open(path) { api("reveal", { path }); },
  menu: path => [
    { label: "Show in Explorer", fn: () => api("reveal", { path }) },
    { label: "Copy path", fn: () => copyText(path) },
  ],
});
$("#dupe-btn").onclick = startDupes;
$("#dupe-path").onkeydown = e => { if (e.key === "Enter") startDupes(); };
$("#dupe-cancel").onclick = () => api("dupes/cancel", {});
$("#dupe-auto").onclick = () => { for (const g of dupes.groups) for (const f of g.files) if (!f.keep) dupes.selected.add(f.path); renderDupes(); };
$("#dupe-clear").onclick = () => { dupes.selected.clear(); renderDupes(); };
$("#dupe-remove").onclick = async () => {
  const paths = [...dupes.selected];
  const bytes = dupes.groups.reduce((s, g) => s + g.files.filter(f => dupes.selected.has(f.path)).length * g.size, 0);
  const ok = await dialog({
    title: "Move duplicates to Recycle Bin",
    body: `<p>Move ${plural(paths.length, "file")} (${fmt(bytes)}) to the Recycle Bin.</p>
      <p>Every group keeps at least one copy. Files changed since the search are skipped.</p>`,
    ok: "Move to Recycle Bin",
  });
  if (!ok) return;
  $("#dupe-remove").disabled = true;
  try {
    const r = await api("dupes/remove", { paths });
    status(`Moved ${plural(r.removed.length, "file")} to the Recycle Bin` + (r.refused.length ? `, ${num(r.refused.length)} skipped` : ""));
    if (r.refused.length) await message("Some files were skipped", `<ul>${r.refused.slice(0, 20).map(x => `<li>${esc(x.path)}: ${esc(x.reason)}</li>`).join("")}</ul>`);
    await loadDupes();
    loadSystem();
  } catch (e) { fail("Could not move files", e); updateDupeSel(); }
};

// ================================================================== old large files
const stale = { items: [], selected: new Set(), sort: { key: "size", desc: true } };
const STALE_RATING = { safe: "Safe", review: "Check", personal: "Personal", locked: "Game file" };
const startStale = searchRunner({
  name: "Old file search", startRoute: "stale", statusRoute: "stale/status",
  body: () => ({ path: $("#stale-path").value.trim(), min_size: +$("#stale-size").value, min_days: +$("#stale-age").value }),
  btn: "#stale-btn", cancel: "#stale-cancel", bar: "#stale-progress",
  progress: s => `${num(s.dirs)} folders checked, ${plural(s.found, "file")} found, ${s.elapsed} s`,
  async onDone(s) { await loadStale(); status(`Old file search finished in ${secs(s.elapsed)}`); },
});
async function loadStale() {
  const r = await api("stale/results");
  stale.items = r.items;
  stale.selected.clear();
  const prev = $("#stale-filter").value;
  $("#stale-filter").innerHTML = `<option value="All">All (${fmt(r.total)})</option>` +
    r.groups.map(([g, b, c]) => `<option value="${esc(g)}">${esc(g)} (${num(c)}, ${fmt(b)})</option>`).join("");
  $("#stale-filter").value = r.groups.some(g => g[0] === prev) ? prev : "All";
  renderStale();
}
function renderStale() {
  const tb = $("#stale-table tbody");
  const total = stale.items.reduce((s, i) => s + i.size, 0);
  const locked = stale.items.filter(i => i.locked).reduce((s, i) => s + i.size, 0);
  $("#stale-sum").textContent = stale.items.length
    ? `${plural(stale.items.length, "file")}, ${fmt(total)}${locked ? ` (${fmt(locked)} belongs to installed games)` : ""}` : "";
  const f = $("#stale-filter").value;
  const list = sortRows(stale.items.filter(i => f === "All" || i.group === f), stale.sort);
  if (!list.length) { placeholder(tb, 7, stale.items.length ? "No files of this type." : "No old large files found."); return updateStaleSel(); }
  tb.innerHTML = list.map(i => `<tr data-k="${esc(i.path)}" class="${i.locked ? "disabled" : ""}">
    <td class="cb"><input type="checkbox" ${stale.selected.has(i.path) ? "checked" : ""} ${i.locked ? "disabled" : ""}></td>
    <td class="ellipsis" title="${esc(i.name)}">${esc(i.name)}</td>
    <td class="tail muted" title="${esc(i.folder)}"><bdi>${esc(i.folder)}</bdi></td>
    <td>${esc(i.group)}</td><td class="num">${fmt(i.size)}</td><td class="num">${date(i.used)}</td>
    <td class="rate-${i.level}">${STALE_RATING[i.level]}</td></tr>`).join("");
  markSorted($("#stale-table"), stale.sort);
  restoreFocus("stale");
  updateStaleSel();
}
sortable($("#stale-table"), stale.sort, renderStale);
function updateStaleSel() {
  const sel = stale.items.filter(i => stale.selected.has(i.path));
  $("#stale-sel").textContent = sel.length ? `${plural(sel.length, "file")} marked, ${fmt(sel.reduce((s, i) => s + i.size, 0))}` : "Nothing marked";
  $("#stale-remove").disabled = !sel.length;
}
bindList("stale", $("#stale-table tbody"), {
  toggle(path, on) { on ? stale.selected.add(path) : stale.selected.delete(path); updateStaleSel(); },
  focus(path) {
    const i = path && stale.items.find(x => x.path === path);
    $("#stale-details").innerHTML = i
      ? `<b>${esc(i.name)}</b>, ${fmt(i.size)}, last modified ${date(i.mtime)}, last used ${date(i.used)}\n${esc(i.advice)}`
      : "Select a file to see the recommendation.";
  },
  open(path) { api("reveal", { path }); },
  menu: path => [
    { label: "Show in Explorer", fn: () => api("reveal", { path }) },
    { label: "Copy path", fn: () => copyText(path) },
  ],
});
$("#stale-filter").onchange = renderStale;
$("#stale-btn").onclick = startStale;
$("#stale-path").onkeydown = e => { if (e.key === "Enter") startStale(); };
$("#stale-cancel").onclick = () => api("stale/cancel", {});
$("#stale-remove").onclick = async () => {
  const sel = stale.items.filter(i => stale.selected.has(i.path));
  const bytes = sel.reduce((s, i) => s + i.size, 0);
  const personal = sel.filter(i => i.level === "personal").length;
  const ok = await dialog({
    title: "Move files to Recycle Bin",
    body: `<p>Move ${plural(sel.length, "file")} (${fmt(bytes)}) to the Recycle Bin:</p>
      <ul>${sel.slice(0, 15).map(i => `<li>${esc(i.name)}: ${fmt(i.size)}</li>`).join("")}${sel.length > 15 ? `<li>and ${sel.length - 15} more</li>` : ""}</ul>
      ${personal ? `<p class="warn">${plural(personal, "personal file")} marked. Make sure you have a copy.</p>` : ""}
      <p>Windows asks before deleting a file that is too large for the Recycle Bin.</p>`,
    ok: "Move to Recycle Bin",
  });
  if (!ok) return;
  $("#stale-remove").disabled = true;
  try {
    const { results } = await api("stale/remove", { paths: sel.map(i => i.path) });
    const done = results.filter(r => r.ok), bad = results.filter(r => !r.ok);
    status(`Moved ${plural(done.length, "file")} to the Recycle Bin` + (bad.length ? `, ${num(bad.length)} skipped` : ""));
    if (bad.length) await message("Some files were skipped", `<ul>${bad.slice(0, 20).map(x => `<li>${esc(x.path)}: ${esc(x.reason)}</li>`).join("")}</ul>`);
    await loadStale();
    loadSystem();
  } catch (e) { fail("Could not move files", e); updateStaleSel(); }
};

// ================================================================== project build folders
const proj = { projects: [], selected: new Set() };
const startProj = searchRunner({
  name: "Build folder search", startRoute: "projects", statusRoute: "projects/status",
  body: () => ({ path: $("#proj-path").value.trim() }),
  btn: "#proj-btn", cancel: "#proj-cancel", bar: "#proj-progress",
  progress: s => (s.stage.startsWith("Measuring")
    ? `Measuring: ${num(s.measured)} of ${num(s.found)} folders`
    : `${num(s.dirs)} folders checked, ${num(s.found)} found`) + `, ${s.elapsed} s`,
  async onDone(s) { await loadProj(); status(`Build folder search finished in ${secs(s.elapsed)}`); },
});
async function loadProj() {
  proj.projects = (await api("projects/results")).projects;
  proj.selected.clear();
  renderProj();
}
const daysSince = ts => ts ? (Date.now() / 1000 - ts) / 86400 : 1e9;
const visibleProjects = () => proj.projects.filter(p => daysSince(p.last_active) >= +$("#proj-age").value);
function renderProj() {
  const tb = $("#proj-table tbody");
  const list = visibleProjects();
  const total = list.reduce((s, p) => s + p.size, 0);
  $("#proj-sum").textContent = proj.projects.length ? `${plural(list.length, "project")}, ${fmt(total)}` : "";
  $("#proj-auto").disabled = $("#proj-clear").disabled = !list.length;
  if (!list.length) { placeholder(tb, 7, proj.projects.length ? "No projects match this filter." : "No build folders found."); return updateProjSel(); }
  tb.innerHTML = list.map(p =>
    `<tr class="grp"><td class="cb"><input type="checkbox" class="proj-all" data-p="${esc(p.path)}" title="Mark every folder of this project"></td><td colspan="3" class="ellipsis" title="${esc(p.path)}">${esc(p.name)} <span class="muted">${esc(p.path)}</span></td>
      <td class="num">${fmt(p.size)}</td><td colspan="2" class="muted">${p.last_active ? "Last change " + date(p.last_active) : ""}</td></tr>` +
    p.junk.map(j => `<tr data-k="${esc(j.path)}">
      <td class="cb"><input type="checkbox" ${proj.selected.has(j.path) ? "checked" : ""}></td>
      <td class="indent ellipsis" title="${esc(j.path)}">${esc(j.rel)}</td><td>${esc(j.kind)}</td>
      <td class="num">${num(j.files)}</td><td class="num">${fmt(j.size)}</td>
      <td class="rate-${j.level}">${j.level === "safe" ? "Safe" : "Review"}</td>
      <td class="ellipsis" title="${esc(j.hint)}">${/^[A-Z]/.test(j.hint) ? `<span class="muted">${esc(j.hint)}</span>` : `<code>${esc(j.hint)}</code>`}</td></tr>`).join("")
  ).join("");
  restoreFocus("projects");
  updateProjSel();
}
const selectedJunk = () => proj.projects.flatMap(p => p.junk.map(j => ({ ...j, projectName: p.name }))).filter(j => proj.selected.has(j.path));
function updateProjSel() {
  const sel = selectedJunk();
  $("#proj-sel").textContent = sel.length ? `${plural(sel.length, "folder")} marked, ${fmt(sel.reduce((s, j) => s + j.size, 0))}` : "Nothing marked";
  $("#proj-delete").disabled = !sel.length;
  // each project's checkbox: ticked when all its folders are marked, a dash when some are
  $$("#proj-table input.proj-all").forEach(cb => {
    const p = proj.projects.find(x => x.path === cb.dataset.p);
    const n = p ? p.junk.filter(j => proj.selected.has(j.path)).length : 0;
    cb.checked = !!p && n === p.junk.length;
    cb.indeterminate = n > 0 && n < (p?.junk.length || 0);
  });
}
$("#proj-table tbody").addEventListener("change", e => {
  if (!e.target.matches("input.proj-all")) return;
  const p = proj.projects.find(x => x.path === e.target.dataset.p);
  if (!p) return;
  p.junk.forEach(j => e.target.checked ? proj.selected.add(j.path) : proj.selected.delete(j.path));
  renderProj();
});
bindList("projects", $("#proj-table tbody"), {
  toggle(path, on) { on ? proj.selected.add(path) : proj.selected.delete(path); updateProjSel(); },
  open(path) { api("reveal", { path }); },
  menu: path => [
    { label: "Show in Explorer", fn: () => api("reveal", { path }) },
    { label: "Copy path", fn: () => copyText(path) },
  ],
});
$("#proj-btn").onclick = startProj;
$("#proj-path").onkeydown = e => { if (e.key === "Enter") startProj(); };
$("#proj-cancel").onclick = () => api("projects/cancel", {});
$("#proj-age").onchange = () => {
  const visible = new Set(visibleProjects().flatMap(p => p.junk.map(j => j.path)));
  for (const p of [...proj.selected]) if (!visible.has(p)) proj.selected.delete(p);
  renderProj();
};
$("#proj-auto").onclick = () => { for (const p of visibleProjects()) for (const j of p.junk) if (j.level === "safe") proj.selected.add(j.path); renderProj(); };
$("#proj-clear").onclick = () => { proj.selected.clear(); renderProj(); };
$("#proj-delete").onclick = async () => {
  const sel = selectedJunk();
  const bytes = sel.reduce((s, j) => s + j.size, 0);
  const review = sel.filter(j => j.level === "review").length;
  const ok = await dialog({
    title: "Delete build folders",
    body: `<p>Permanently delete ${plural(sel.length, "folder")} (${fmt(bytes)}). They are too large for the Recycle Bin.</p>
      <ul>${sel.slice(0, 15).map(j => `<li>${esc(j.projectName)}\\${esc(j.rel)}: ${fmt(j.size)}</li>`).join("")}${sel.length > 15 ? `<li>and ${sel.length - 15} more</li>` : ""}</ul>
      <p>Recreate them with the command in the Rebuild with column.</p>
      ${review ? `<p class="warn">${plural(review, "folder")} rated Review. Check you don't need them.</p>` : ""}`,
    ok: "Delete", danger: true,
  });
  if (!ok) return;
  $("#proj-delete").disabled = true;
  status("Deleting build folders");
  try {
    const { results } = await api("projects/delete", { paths: sel.map(j => j.path) });
    const freed = results.reduce((s, r) => s + r.freed, 0);
    const bad = results.filter(r => !r.ok);
    status(`Freed ${fmt(freed)}` + (bad.length ? `, ${plural(bad.length, "folder")} not fully deleted` : ""));
    if (bad.length) await message("Some folders were not fully deleted", `<ul>${bad.slice(0, 20).map(x => `<li>${esc(x.path)}: ${esc(x.reason)}</li>`).join("")}</ul>`);
    await loadProj();
    loadSystem();
  } catch (e) { fail("Delete failed", e); updateProjSel(); }
};

// ================================================================== WSL and Docker disks
const vd = { info: null, selected: new Set(), running: false, results: {} };
async function loadVdisks() {
  placeholder($("#vd-table tbody"), 7, "Checking…");
  try {
    const st = await api("vdisks/status");
    if (st.state === "running" && !vd.running) { vd.running = true; $("#vd-progress").classList.remove("hidden"); pollVdisks(); }
    vd.info = await api("vdisks");
  } catch (e) { return fail("Cannot check WSL and Docker disks", e); }
  const paths = new Set(vd.info.disks.map(d => d.path));
  for (const p of [...vd.selected]) if (!paths.has(p)) vd.selected.delete(p);
  if (!vd.selected.size) vd.info.disks.filter(d => !d.in_use && d.size > 1 << 30).forEach(d => vd.selected.add(d.path));
  renderVdisks();
}
function renderVdisks() {
  const i = vd.info;
  const row = (k, ok, text) => `<tr><td>${k}</td><td class="${ok ? "rate-safe" : "rate-bad"}">${text}</td></tr>`;
  $("#vd-checks").innerHTML =
    row("Docker Desktop", !i.docker_running, i.docker_running ? "Running. Quit it from its icon in the notification area, then press Check again." : "Not running") +
    row("WSL", true, i.running.length ? `Running (${esc(i.running.join(", "))}). It will be shut down.` : "Stopped") +
    row("Permissions", true, i.admin ? "Administrator" : "Windows will ask for administrator permission once");
  const tb = $("#vd-table tbody");
  if (!i.disks.length) placeholder(tb, 7, "No WSL or Docker Desktop disks found.");
  else tb.innerHTML = i.disks.map(d => {
    const r = vd.results[d.path];
    const result = !r ? (d.in_use ? '<span class="rate-review">In use</span>' : "")
      : r.ok ? `${fmt(r.before)} to ${fmt(r.after)}` : `<a data-log="${esc(d.path)}" class="rate-bad">Failed (details)</a>`;
    return `<tr data-k="${esc(d.path)}">
      <td class="cb"><input type="checkbox" ${vd.selected.has(d.path) ? "checked" : ""}></td>
      <td>${esc(d.name)}</td><td>${d.kind === "docker" ? "Docker" : "WSL"}${d.sparse ? ", sparse" : ""}</td>
      <td class="num">${fmt(d.size)}</td><td class="num">${date(d.modified)}</td>
      <td class="tail muted" title="${esc(d.path)}"><bdi>${esc(d.path)}</bdi></td><td>${result}</td></tr>`;
  }).join("");
  $$("[data-log]", tb).forEach(a => a.onclick = () => message("Compaction failed", `<pre>${esc(vd.results[a.dataset.log].error)}</pre>`));
  let cmds = "";
  const cmd = (c, what) => `<div class="cmd"><code>${esc(c)}</code><button class="btn small" data-copy="${esc(c)}">Copy</button><span class="what">${esc(what)}</span></div>`;
  if (i.disks.some(d => d.kind === "docker")) {
    cmds += '<p class="muted">Docker (while Docker Desktop is running; quit it before compacting):</p>' +
      cmd("docker system df", "show what can be freed") +
      cmd("docker image prune -a", "remove images not used by a container") +
      cmd("docker builder prune -a", "remove the build cache");
  }
  for (const d of i.disks.filter(d => d.kind === "wsl" && d.distro)) cmds += cmd(`wsl -d ${d.distro} -u root fstrim -av`, `mark free space in ${d.distro}`);
  $("#vd-cmds").innerHTML = cmds || '<p class="muted">No commands for these disks.</p>';
  $$("#vd-cmds [data-copy]").forEach(b => b.onclick = () => copyText(b.dataset.copy));
  restoreFocus("vdisks");
  updateVdSel();
}
function updateVdSel() {
  const sel = vd.info.disks.filter(d => vd.selected.has(d.path));
  $("#vd-sel").textContent = sel.length ? `${plural(sel.length, "disk")} marked, ${fmt(sel.reduce((s, d) => s + d.size, 0))}` : "Nothing marked";
  $("#vd-compact").disabled = !sel.length || vd.info.docker_running || vd.running;
}
bindList("vdisks", $("#vd-table tbody"), {
  toggle(path, on) { on ? vd.selected.add(path) : vd.selected.delete(path); updateVdSel(); },
  open(path) { api("reveal", { path }); },
  menu: path => [
    { label: "Show in Explorer", fn: () => api("reveal", { path }) },
    { label: "Copy path", fn: () => copyText(path) },
  ],
});
$("#vd-refresh").onclick = () => !vd.running && loadVdisks();
$("#vd-compact").onclick = async () => {
  const sel = vd.info.disks.filter(d => vd.selected.has(d.path));
  const ok = await dialog({
    title: "Compact virtual disks",
    body: `<ul>${sel.map(d => `<li>${esc(d.name)}: ${fmt(d.size)}</li>`).join("")}</ul>
      <p>WSL is shut down first${vd.info.running.length ? ", which closes open Linux terminals" : ""}.
      ${vd.info.admin ? "" : "Windows then asks for administrator permission."}</p>
      <p>Do not start WSL or Docker until this has finished. Large disks can take several minutes.</p>`,
    ok: "Compact",
  });
  if (!ok) return;
  try { await api("vdisks/compact", { paths: sel.map(d => d.path) }); } catch (e) { return fail("Cannot compact", e); }
  vd.running = true;
  updateVdSel();
  $("#vd-refresh").disabled = true;
  $("#vd-progress").classList.remove("hidden");
  pollVdisks();
};
async function pollVdisks() {
  let s;
  try { s = await api("vdisks/status"); } catch (e) { return fail("Lost connection", e); }
  $("#vd-text").textContent = `${s.stage}, ${s.elapsed} s`;
  status(s.stage);
  if (s.state === "running") return setTimeout(pollVdisks, 700);
  vd.running = false;
  $("#vd-refresh").disabled = false;
  $("#vd-progress").classList.add("hidden");
  for (const r of s.results) vd.results[r.path] = r;
  const saved = s.results.reduce((t, r) => t + r.saved, 0);
  if (s.stage.startsWith("Error")) fail("Compaction failed", new Error(s.stage.slice(7)));
  else status(`${s.stage}. ${fmt(saved)} returned to Windows`);
  await loadVdisks();
  loadSystem();
}

// ================================================================== activity log
const ACTIONS = {
  software: "Software", driver_update: "Driver update", driver_removed: "Driver removed", driver_backup: "Driver backup",
  driver_restore: "Driver restore", device_removed: "Device removed", device_fix: "Device", repair: "Repair",
  update_removed: "Update removed", shred: "Shred", end_task: "End program", free_ram: "Free up RAM", monitor_autostart: "Monitor at startup", shortcut: "Shortcut", empty_folders: "Empty folders",
  registry_removed: "Registry key", winsxs_cleanup: "Update cleanup", startup: "Startup", scheduled_clean: "Scheduled clean", system_setting: "Setting", uninstall: "Uninstall", clean: "Clean", empty_recycle_bin: "Empty Recycle Bin", recycle: "Recycle Bin", project_clean: "Delete folder", compact: "Compact disk", tool: "Start tool" };
async function loadLog() {
  let log;
  try { log = await api("log"); } catch (e) { return fail("Cannot read the activity log", e); }
  const tb = $("#log-table tbody");
  if (!log.length) return placeholder(tb, 5, "No changes made yet.");
  tb.innerHTML = log.map(e => {
    const notes = [e.failed ? `${plural(e.failed, "file")} skipped` : "", e.ok === false ? "Failed" : "", e.started === false ? "Not started" : "",
      e.on === true ? "On" : e.on === false ? "Off" : "", e.refused ? `${num(e.refused)} not allowed` : ""].filter(Boolean).join(", ");
    return `<tr><td class="num">${esc(e.time)}</td><td>${esc(ACTIONS[e.action] || e.action)}</td>
      <td class="ellipsis" title="${esc(e.path || "")}">${esc(e.name || e.path || e.tool || "")}</td>
      <td class="num">${e.freed !== undefined ? fmt(e.freed) : ""}</td><td class="muted">${esc(notes)}</td></tr>`;
  }).join("");
}

// ================================================================== app updates
// Asks GitHub for the latest release at start (quietly) and from Help > Check for updates.
let updating = false;
function showUpdate(u) {
  const on = !!(u && u.newer);
  $("#sb-update").classList.toggle("hidden", !on);
  if (on) $("#sb-update a").textContent = `Update to ${u.latest}`;
}
async function checkUpdate(quiet = false) {
  let u;
  try {
    u = await api("update/check");
  } catch (e) {
    if (!quiet) fail("Could not check for updates", e);
    return;
  }
  showUpdate(u);
  if (quiet) return;
  if (!u.newer) return message("Check for updates", `<p>Clearspace ${esc(u.current)} is the latest version.</p>`);
  const notes = u.notes ? `<pre class="notes">${esc(u.notes)}</pre>` : "";
  if (!u.installable) {
    return message("Update available", `<p>Clearspace ${esc(u.latest)} is available (you have ${esc(u.current)}).</p>${notes}
      <p>You are running from source: update with <b>git pull</b>, or get it from <a class="link" href="${esc(u.page)}" target="_blank">the release page</a>.</p>`);
  }
  const ok = await dialog({
    title: "Update available",
    body: `<p>Clearspace ${esc(u.latest)} is available (you have ${esc(u.current)}). Download: ${fmt(u.size)}.</p>${notes}
      <p>Clearspace restarts after the update. Searches and scans in progress are stopped.</p>`,
    ok: "Update and restart",
  });
  if (ok) installUpdate();
}
async function installUpdate() {
  try {
    await api("update/install", {});
  } catch (e) { return fail("Update failed", e); }
  let s;
  for (;;) {
    await new Promise(r => setTimeout(r, 500));
    try { s = await api("update/status"); } catch (e) { return fail("Update failed", e); }
    if (s.state !== "downloading") break;
    status(`Downloading Clearspace ${s.version}: ${s.total ? Math.floor(s.done * 100 / s.total) : 0}%`);
  }
  if (s.state !== "ready") return fail("Update failed", new Error(s.error || "Unknown error"));
  status(`Restarting into Clearspace ${s.version}`);
  updating = true;
  try { await api("update/restart", {}); } catch (e) { updating = false; return fail("Restart failed", e); }
  // the new copy takes over the same address: reload once it answers (it has a new token)
  const started = Date.now();
  for (;;) {
    await new Promise(r => setTimeout(r, 700));
    try {
      const r = await fetch("/", { cache: "no-store" });
      if (r.ok && !(await r.text()).includes(TOKEN)) { location.reload(); return; }
    } catch { /* not up yet */ }
    if (Date.now() - started > 30000) {
      updating = false;
      return message("Restart", "<p>Clearspace was updated but did not start again. Open it from the Start menu.</p>");
    }
  }
}

// ================================================================== start
// Check in now and every 5 s; say bye when the window closes, so Clearspace quits at once.
const PAGE_ID = Math.random().toString(36).slice(2);
const ping = () => api("ping?page=" + PAGE_ID).catch(() => { if (!updating) status("Clearspace is not running", "err"); });
ping();
setInterval(ping, 5000);
addEventListener("pagehide", () => fetch("/api/bye?page=" + PAGE_ID, { headers: { "X-Token": TOKEN }, keepalive: true }));
loadSystem().catch(e => fail("Cannot reach Clearspace", e));
loadJunk();
loadSchedule();
setTimeout(() => checkUpdate(true), 3000);
// open a view from the address, e.g. http://127.0.0.1:8765/#junk, or scan a folder: #analyze=C%3A%5CUsers
// (Explorer's right-click "Analyze with Clearspace")
const startView = location.hash.slice(1);
if (startView.startsWith("analyze=")) {
  const folder = decodeURIComponent(startView.slice(8));
  history.replaceState(null, "", location.pathname);  // a reload doesn't scan again
  go("usage");
  if (folder) startScan(folder);
} else if (startView && $(`.nav [data-view="${CSS.escape(startView)}"]`)) go(startView);
