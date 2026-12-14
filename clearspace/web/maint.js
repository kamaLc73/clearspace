"use strict";
// Maintenance views: software updates, drivers, repair, browser extensions, broken shortcuts, empty folders,
// registry problems, plus disk usage search/export/shred and Windows updates in Installed programs.
// Uses the helpers of app.js (loaded first).

const pause = ms => new Promise(r => setTimeout(r, ms));

// Poll a background job until it ends. pick: the job inside the status (default: the status itself).
// bar: a .progress line whose <span> shows the stage. Returns { status, job }.
async function waitJob(route, pick, bar, tick) {
  const el = bar ? $(bar) : null;
  el?.classList.remove("hidden");
  try {
    for (;;) {
      const s = await api(route);
      const j = pick ? pick(s) : s;
      const pct = j.percent > 0 && j.percent < 100 ? ` ${Math.round(j.percent)}%` : "";
      if (el) $("span", el).textContent = `${j.stage || "Working"}${pct}, ${j.elapsed} s`;
      if (j.state === "running") status(`${j.stage || "Working"}${pct}`);
      tick?.(j, s);
      if (j.state !== "running") {
        const bad = j.result?.ok === false;
        status(bad ? j.result.message || "Failed" : "Done", bad ? "err" : "");  // callers may say more
        return { status: s, job: j };
      }
      await pause(700);
    }
  } finally {
    el?.classList.add("hidden");
  }
}

// One line per item of a run: what happened to it.
function resultList(results) {
  return `<ul>${results.map(r => `<li>${esc(r.name || r.path)}: ${r.ok ? esc(r.message || "Done.") : `<span class="warn">${esc(r.message || r.reason || "Failed")}</span>`}</li>`).join("")}</ul>`;
}
const listOf = (items, name, max = 15) =>
  `<ul>${items.slice(0, max).map(i => `<li>${esc(name(i))}</li>`).join("")}${items.length > max ? `<li>and ${num(items.length - max)} more</li>` : ""}</ul>`;

// A table whose rows can be marked with a checkbox. o: view, table, key(i), row(i) (cells after the
// checkbox), cols, idle/empty texts, sel and btn selectors, details, describe(i), canMark(i), menu(i), open(i).
function markList(o) {
  const table = $("#" + o.table), tb = $("tbody", table);
  const idleDetails = o.details ? $(o.details).innerHTML : "";
  const L = { items: [], marked: new Set(), sort: o.sort, loaded: false, focused: null, busy: false };
  const can = i => !o.canMark || o.canMark(i);
  L.find = k => L.items.find(i => o.key(i) === k);
  L.markedItems = () => L.items.filter(i => L.marked.has(o.key(i)) && can(i) && (!o.filter || o.filter(i)));
  L.set = items => {
    L.items = items;
    L.loaded = true;
    const keys = new Set(items.map(o.key));
    [...L.marked].forEach(k => keys.has(k) || L.marked.delete(k));
    L.render();
  };
  L.drop = keys => { const gone = new Set(keys); L.set(L.items.filter(i => !gone.has(o.key(i)))); };
  L.render = () => {
    const list = o.filter ? L.items.filter(o.filter) : L.items;
    if (o.sum) $(o.sum).textContent = L.loaded ? o.summary(list) : "";
    if (!list.length) {
      placeholder(tb, o.cols, L.loaded ? (typeof o.empty === "function" ? o.empty() : o.empty) : o.idle);
      L.update();
      return restoreFocus(o.view);
    }
    tb.innerHTML = sortRows(list, L.sort).map(i => {
      const k = o.key(i), ok = can(i);
      return `<tr data-k="${esc(k)}" class="${ok || o.dim === false ? "" : "disabled"}">` +
        (o.mark === false ? "" : `<td class="cb"><input type="checkbox" ${L.marked.has(k) ? "checked" : ""} ${ok ? "" : "disabled"}></td>`) +
        `${o.row(i)}</tr>`;
    }).join("");
    markSorted(table, L.sort);
    restoreFocus(o.view);
    L.update();
  };
  L.update = () => {
    const m = L.markedItems();
    if (o.sel) $(o.sel).textContent = m.length ? o.selText(m) : "Nothing marked";
    if (o.btn) $(o.btn).disabled = !m.length || L.busy;
    o.onUpdate?.(m);
  };
  L.markAll = on => { L.items.filter(i => can(i) && (!o.filter || o.filter(i))).forEach(i => on ? L.marked.add(o.key(i)) : L.marked.delete(o.key(i))); L.render(); };
  sortable(table, L.sort, L.render);
  bindList(o.view, tb, {
    toggle(k, on) {
      const i = L.find(k);
      if (!i || !can(i)) return;
      on ? L.marked.add(k) : L.marked.delete(k);
      L.update();
    },
    focus(k) {
      const i = k != null ? L.find(k) : null;
      L.focused = i || null;
      if (o.details) $(o.details).innerHTML = i ? o.describe(i) : idleDetails;
      o.onFocus?.(i || null);
    },
    open: o.open ? k => { const i = L.find(k); if (i) o.open(i); } : undefined,
    menu: o.menu ? k => { const i = L.find(k); return i ? o.menu(i) : []; } : undefined,
  });
  return L;
}
const pathMenu = path => [
  { label: "Show in Explorer", fn: () => api("reveal", { path }) },
  { label: "Copy path", fn: () => copyText(path) },
];
const adminNote = (id, show) => $(id).classList.toggle("hidden", !show);

// ================================================================== disk usage: search, export, shred
const usageSearch = {
  items: [], q: "", sort: { key: "size", desc: true },
  reset() {
    this.items = [];
    this.q = "";
    $("#us-sum").textContent = "";
    renderUsageSearch();
  },
  drop(path) {
    const n = this.items.length;
    this.items = this.items.filter(i => i.path !== path && !i.path.startsWith(path + "\\"));
    if (n === this.items.length) return;
    $("#us-sum").textContent = plural(this.items.length, "match", "matches");
    renderUsageSearch();
  },
};
async function findInScan() {
  const q = $("#us-q").value.trim();
  if (!q) return;
  if (!usage.root) return message("Search", "<p>Scan a location first. The search looks through the last scan.</p>");
  let r;
  try { r = await api("usage/search?q=" + encodeURIComponent(q)); } catch (e) { return fail("Search failed", e); }
  usageSearch.q = q;
  usageSearch.items = r.items.map(i => ({ ...i, folder: parentOf(i.path) }));
  $("#us-sum").textContent = r.total ? `${plural(r.total, "match", "matches")}${r.more ? `, the ${num(r.items.length)} largest shown` : ""}` : "";
  renderUsageSearch();
}
function renderUsageSearch() {
  const tb = $("#search-table tbody"), s = usageSearch;
  if (!s.items.length) {
    return placeholder(tb, 5, s.q ? `Nothing in the scan has a name like “${esc(s.q)}”.`
      : "Scan a location, then find folders and files in it by name.");
  }
  tb.innerHTML = sortRows(s.items, s.sort).map(i => `<tr data-k="${esc(i.path)}">${usageCb(i)}
    <td title="${esc(i.name)}">${esc(i.name)}${i.type === "dir" ? '<span class="muted">\\</span>' : ""}</td>
    <td class="tail muted" title="${esc(i.folder)}"><bdi>${esc(i.folder)}</bdi></td>
    <td class="num">${fmt(i.size)}</td><td class="num">${date(i.mtime)}</td></tr>`).join("");
  markSorted($("#search-table"), s.sort);
  restoreFocus("usage-search");
}
sortable($("#search-table"), usageSearch.sort, renderUsageSearch);
bindList("usage-search", $("#search-table tbody"), {
  toggle: toggleUsage,
  focus: selectUsage,
  open(k) { const it = usageItem(k); if (it?.type === "dir") showInFolders(it.path); else if (it) api("reveal", { path: it.path }); },
  del(k) { const it = usageItem(k); if (it) recycleItem(it); },
  menu(k) {
    const it = usageItem(k);
    if (!it) return [];
    return [
      ...(it.type === "dir" ? [{ label: "Open in Folders", fn: () => showInFolders(it.path) }] : []),
      ...pathMenu(it.path),
      "-",
      ...usageDeleteMenu(it),
    ];
  },
});
$("#us-find").onclick = findInScan;
$("#us-q").onkeydown = e => { if (e.key === "Enter") findInScan(); };

$("#scan-export").onclick = async () => {
  try {
    const r = await api("usage/export", {});
    status(`Saved ${r.path}`);
  } catch (e) { fail("Could not export", e); }
};

async function shredItems(items) {
  const files = items.reduce((s, i) => s + (i.type === "dir" ? i.files || 0 : 1), 0);
  const bytes = items.reduce((s, i) => s + (i.size || 0), 0);
  const ok = await dialog({
    title: "Shred",
    body: `${listOf(items, i => i.path)}<p>${plural(files, "file")}, ${fmt(bytes)}</p>
      <p class="warn">Shredded files are overwritten with random data and deleted. They do not go to the Recycle Bin and can't be restored by anyone, including you.</p>
      <p class="muted">Windows' folders, program folders and your main folders are refused. Links and hard-linked files are kept.
        On an SSD the drive may still hold old copies of the data in places Windows can't reach.</p>`,
    ok: "Shred", danger: true,
  });
  if (!ok) return;
  try { await api("shred", { paths: items.map(i => i.path) }); } catch (e) { return fail("Cannot shred", e); }
  let job;
  try { ({ job } = await waitJob("shred/status")); } catch (e) { return fail("Lost connection", e); }
  const r = job.result || {};
  const failed = r.failed || [];
  items.forEach(i => { if (!failed.some(f => f.path === i.path || f.path.startsWith(i.path + "\\"))) dropUsageItem(i.path); });
  status(`Shredded ${plural(r.done || 0, "file")}, ${fmt(r.freed || 0)}`);
  loadSystem();
  if (r.message) return message("Shred failed", `<p>${esc(r.message)}</p>`);
  if (failed.length) {
    await message("Some files were kept", `<p>${plural(r.failed_count, "file")} could not be shredded:</p>
      <ul>${failed.slice(0, 30).map(f => `<li>${esc(f.path)}: ${esc(f.reason)}</li>`).join("")}</ul>`);
  }
}

// ================================================================== installed programs: Windows updates
const wup = { items: null, sel: null, loading: false, running: false, marked: new Set() };  // marked: KB numbers
const markedUpdates = () => (wup.items || []).filter(u => wup.marked.has(u.kb));
async function loadWinUpdates() {
  wup.loading = true;
  wup.items = null;
  wup.sel = null;
  renderWinUpdates();
  try { wup.items = (await api("apps/updates")).items; } catch (e) { wup.items = []; fail("Cannot read installed updates", e); }
  const kbs = new Set(wup.items.map(u => u.kb));
  [...wup.marked].forEach(kb => kbs.has(kb) || wup.marked.delete(kb));
  wup.loading = false;
  if ($("#apps-kind").value === "updates") renderApps();
}
function renderWinUpdates() {
  const tb = $("#apps-table tbody");
  if (!wup.items) {
    $("#apps-sum").textContent = "";
    if (!wup.loading) loadWinUpdates();
    placeholder(tb, 7, "Reading installed updates…");
    return selectWinUpdate(null);
  }
  const f = $("#apps-filter").value.trim().toLowerCase();
  const list = wup.items.map(u => ({ key: "u:" + u.kb, name: u.title, publisher: "Microsoft", size: 0, installed: u.date,
    used: "", type: u.kind || "Update" })).filter(u => !f || u.name.toLowerCase().includes(f) || u.key.toLowerCase().includes(f));
  $("#apps-sum").textContent = plural(list.length, "update");
  if (!list.length) { placeholder(tb, 7, wup.items.length ? "No updates match the filter." : "Windows lists no installed updates."); return selectWinUpdate(null); }
  tb.innerHTML = sortRows(list, progs.sort).map(u => `<tr data-k="${esc(u.key)}">
    <td class="cb"><input type="checkbox" ${wup.marked.has(u.key.slice(2)) ? "checked" : ""}></td><td title="${esc(u.name)}">${esc(u.name)}</td><td class="muted">Microsoft</td><td class="num"></td>
    <td class="num">${esc(u.installed)}</td><td class="num"></td><td>${esc(u.type)}</td></tr>`).join("");
  markSorted($("#apps-table"), progs.sort);
  restoreFocus("apps");
}
function selectWinUpdate(key) {
  const u = key && wup.items?.find(x => "u:" + x.kb === key);
  wup.sel = u || null;
  $("#apps-details").innerHTML = u
    ? `<b>${esc(u.kb)}</b> ${esc(u.title)}\n<b>Installed</b> ${esc(u.date || "date not recorded")}   <b>Kind</b> ${esc(u.kind || "Update")}\n` +
      "Remove an update only when it causes a problem. Windows Update may install it again."
    : "Updates Windows lists as installed. Remove one only when it causes a problem.\n" +
      "Cumulative Windows 11 updates often can't be removed this way: use Settings > Windows Update > Update history > Uninstall updates.";
  updateAppButtons();
}
// Marked updates are removed one after another: each asks for permission and to confirm.
async function uninstallMarkedUpdates() {
  const m = markedUpdates();
  const ok = await dialog({
    title: `Uninstall ${plural(m.length, "update")}`,
    body: `${listOf(m, u => `${u.kb} ${u.title}`)}
      <p>They are removed one after another. For each one Windows asks for administrator permission, then the Windows Update Standalone Installer asks you to confirm. A restart is usually needed to finish.</p>
      <p class="warn">Security updates protect this PC. Remove them only to fix a problem they caused.</p>`,
    ok: "Uninstall",
  });
  if (!ok) return;
  wup.running = true;
  updateAppButtons();
  const results = [];
  try {
    for (const [n, u] of m.entries()) {
      status(`Uninstalling ${u.kb} (${n + 1} of ${m.length})`);
      try { await api("apps/updates/uninstall", { kb: u.kb }); }
      catch (e) { results.push({ name: u.kb, ok: false, message: e.message }); continue; }
      const { job } = await waitJob("apps/updates/status", null, "#apps-progress");
      const r = job.result || {};
      results.push({ name: u.kb, ok: !!r.ok, message: r.message });
      if (r.ok) wup.marked.delete(u.kb);
    }
  } catch (e) { fail("Lost connection", e); }
  finally { wup.running = false; }
  const done = results.filter(r => r.ok).length;
  await message(`${plural(done, "update")} removed`, resultList(results));
  loadWinUpdates();
}
async function uninstallWinUpdate() {
  if (wup.running) return;
  if (markedUpdates().length) return uninstallMarkedUpdates();
  const u = wup.sel;
  if (!u) return;
  const ok = await dialog({
    title: `Uninstall ${u.kb}`,
    body: `<p>${esc(u.title)}</p>
      <p>Windows asks for administrator permission, then the Windows Update Standalone Installer asks you to confirm. A restart is usually needed to finish.</p>
      <p class="warn">Security updates protect this PC. Remove one only to fix a problem it caused.</p>`,
    ok: "Uninstall",
  });
  if (!ok) return;
  try { await api("apps/updates/uninstall", { kb: u.kb }); } catch (e) { return fail("Cannot uninstall the update", e); }
  wup.running = true;
  updateAppButtons();
  let job;
  try { ({ job } = await waitJob("apps/updates/status", null, "#apps-progress")); } catch (e) { return fail("Lost connection", e); }
  finally { wup.running = false; }
  const r = job.result || {};
  await message(r.ok ? `${u.kb} removed` : `${u.kb} was not removed`, `<p>${esc(r.message || "")}</p>`);
  loadWinUpdates();
}

// ================================================================== software updates
const sw = { data: null, loading: false };
const swList = markList({
  view: "software", table: "sw-table", cols: 5, sort: { key: "name", desc: false }, dim: false,
  key: i => i.id,
  idle: "Press Check for updates.",
  empty: "Everything is up to date.",
  sum: "#sw-sum", sel: "#sw-sel", btn: "#sw-install", details: "#sw-details",
  filter: i => i.view === $("#sw-show").value && (!i.ignored || $("#sw-ignored").checked),
  summary: list => {
    const comps = $("#sw-show").value === "components";
    if (comps) return `${plural(list.filter(c => !c.installed).length, "component")} not installed, ${plural(list.filter(c => c.installed && c.can).length, "update")}`;
    const ign = (sw.data?.updates || []).filter(u => sw.data.ignored.includes(u.id)).length;
    return `${plural(list.length, "update")}${ign ? `, ${num(ign)} ignored` : ""}`;
  },
  selText: m => `${plural(m.length, "item")} marked`,
  canMark: i => i.can,
  row: i => `<td title="${esc(i.name)}">${ico(i.view === "updates" ? appIcon(i.name) : "")}${esc(i.name)}</td><td>${esc(i.version)}</td><td>${esc(i.available)}</td>
    <td class="${i.warn ? "warn-text" : "muted"}" title="${esc(i.note)}">${esc(i.note)}</td>`,
  describe: i => `<b>${esc(i.name)}</b>   <span class="mono">${esc(i.id)}</span>\n${esc(i.about)}`,
  menu: i => i.view === "updates" ? [
    { label: i.ignored ? "Stop ignoring" : "Ignore this program's updates", fn: () => ignoreUpdate(i.id, !i.ignored) },
    { label: "Copy ID", fn: () => copyText(i.id) },
  ] : [{ label: "Copy ID", fn: () => copyText(i.id) }],
});
function swRows(d) {
  const ign = new Set(d.ignored || []);
  const ups = (d.updates || []).map(u => ({
    view: "updates", id: u.id, name: u.name, version: u.version, available: u.available, ignored: ign.has(u.id),
    can: u.usable && !ign.has(u.id), warn: !u.usable,
    note: !u.usable ? "Update it from the program itself" : ign.has(u.id) ? "Ignored" : u.source === "msstore" ? "Microsoft Store" : "",
    about: `Installed ${u.version}, available ${u.available}. Source: ${u.source || "winget"}.` +
      (u.usable ? " Its installer runs quietly; close the program first." : " winget can't identify it exactly, so it is not updated from here."),
  }));
  const comps = (d.components || []).map(c => ({
    view: "components", id: c.id, name: c.name, ignored: false, installed: c.installed,
    version: c.installed ? c.version || "Installed" : "Not installed",
    available: c.installed ? c.available || "" : c.kind === "feature" ? "Windows feature" : "Can be installed",
    can: !c.installed || !!c.available, warn: false,
    note: c.why, about: c.why + (c.kind === "feature" ? " Turned on with DISM; needs administrator permission." : ""),
  }));
  return [...ups, ...comps];
}
async function loadSoftware(check) {
  if (sw.loading) return;
  sw.loading = true;
  try {
    sw.data = await api("software");
    adminNote("#sw-admin", !sw.data.admin);
    if (!sw.data.winget) {
      $("#sw-check").disabled = true;
      swList.loaded = true;
      swList.set([]);
      return placeholder($("#sw-table tbody"), 5,
        "winget is not installed. Install or update App Installer from the Microsoft Store, then come back.");
    }
    const j = sw.data.job;
    if (j.state === "running") return await followSoftware();
    if ((check && sw.data.updates === null) || check === "force") {
      await api("software/check", {});
      return await followSoftware();
    }
    swShow();
  } catch (e) { fail("Software updates", e); } finally { sw.loading = false; }
}
function swShow() {
  if (sw.data.updates === null) { swList.loaded = false; swList.render(); }
  else swList.set(swRows(sw.data));
  if (sw.data.error) $("#sw-sum").textContent = `winget: ${sw.data.error}`;
}
async function followSoftware() {
  $("#sw-check").disabled = true;
  $("#sw-stop").classList.toggle("hidden", sw.data.job.action !== "install");
  if (!swList.loaded) placeholder($("#sw-table tbody"), 5, "Checking with winget…");
  swList.busy = true;
  try {
    const { status: s, job } = await waitJob("software", x => x.job, "#sw-progress");
    sw.data = s;
    swShow();
    const r = job.result || {};
    if (job.action === "install" && r.results) {
      status(`Software: ${num(r.results.filter(x => x.ok).length)} of ${num(r.results.length)} done`);
      await message("Install finished", resultList(r.results));
    } else if (r.ok === false) {
      await message("Could not check for updates", `<p>${esc(r.message)}</p>`);
    } else status(`Software: ${plural((s.updates || []).length, "update")} found`);
  } finally {
    swList.busy = false;
    $("#sw-check").disabled = false;
    swList.update();
  }
}
async function ignoreUpdate(id, ignore) {
  try { await api("software/ignore", { id, ignore }); } catch (e) { return fail("Cannot change it", e); }
  sw.data = await api("software");
  swShow();
}
$("#sw-check").onclick = () => loadSoftware("force");
$("#sw-show").onchange = () => { swList.render(); $("#sw-ignored").parentElement.classList.toggle("hidden", $("#sw-show").value !== "updates"); };
$("#sw-ignored").onchange = () => swList.render();
$("#sw-stop").onclick = () => api("software/stop", {}).then(() => status("Stopping after the current program"));
$("#sw-install").onclick = async () => {
  const m = swList.markedItems();
  const feature = m.some(i => i.id === "NetFx3");
  const ok = await dialog({
    title: `Install ${plural(m.length, "item")}`,
    body: `${listOf(m, i => `${i.name}${i.available && i.view === "updates" ? " " + i.available : ""}`)}
      <p>One after another, each with its own installer running quietly. Close these programs first; an installer may close them.</p>
      <p class="muted">Programs installed for all users ask for administrator permission one by one.${feature ? " .NET Framework 3.5 is downloaded by Windows and turned on with DISM." : ""}</p>`,
    ok: "Install",
  });
  if (!ok) return;
  try { await api("software/install", { ids: m.map(i => i.id) }); } catch (e) { return fail("Cannot install", e); }
  swList.marked.clear();
  sw.data.job = { action: "install" };
  followSoftware();
};
onView.software = () => { if (!sw.data && !sw.loading) loadSoftware(true); };
onRefresh.software = () => loadSoftware(false);

// ================================================================== drivers
const dr = { tab: "dr-updates", loaded: {}, status: null, busy: {} };
const isFirmware = u => /firmware|bios|uefi/i.test(`${u.title} ${u.cls}`);
const drUpdates = markList({
  view: "drivers-updates", table: "dr-up-table", cols: 6, sort: { key: "name", desc: false },
  key: u => u.device_id,
  idle: "Press Scan for driver updates. It takes under a minute.",
  empty: () => dr.status?.missed
    ? `No newer drivers found for ${plural(dr.status.checked, "device")}. ${plural(dr.status.missed, "device")} could not be checked: the catalog was busy. Scan again in a few minutes.`
    : `All drivers are up to date (${plural(dr.status?.checked || 0, "device")} checked).`,
  sel: "#dr-up-sel", btn: "#dr-up-install", details: "#dr-up-details",
  selText: m => `${plural(m.length, "driver")} marked, ${fmt(m.reduce((s, u) => s + u.size, 0))}`,
  row: u => `<td title="${esc(u.name)}">${esc(u.name)}${isFirmware(u) ? ' <span class="warn-text">firmware</span>' : ""}</td>
    <td>${esc(u.cls)}</td><td class="num muted">${esc(u.installed)} <small>${esc(u.installed_date)}</small></td>
    <td class="num">${esc(u.version)} <small>${esc(u.date)}</small></td><td class="num">${fmt(u.size)}</td>`,
  describe: u => `<b>${esc(u.name)}</b>\nNew: ${esc(u.title)} (${esc(u.version)}, ${esc(u.date)}).\nInstalled now: ${esc(u.provider)} ${esc(u.installed)}, ${esc(u.installed_date)}. Hardware ID <span class="mono">${esc(u.hwid)}</span>` +
    (isFirmware(u) ? "\nThis updates the firmware (BIOS) of the PC or a part. Keep a laptop plugged in and don't turn the PC off while it installs." : ""),
});
function drStatus(s) {
  dr.status = s;
  if (s.updates) drUpdates.set(s.updates.map(u => ({ ...u, size: u.size || 0 })));
}
async function drSearch() {
  try { await api("drivers/search", {}); } catch (e) { return fail("Cannot search", e); }
  await drFollow("updates");
}
async function drFollow(which) {
  const bar = { updates: "#dr-up-progress", store: "#dr-st-progress", devices: dr.tab === "dr-ghosts" ? "#dr-gh-progress" : "#dr-pr-progress" }[which];
  // each job blocks only its own buttons: a driver search doesn't stop a backup
  const own = { updates: ["#dr-search"], store: ["#dr-st-backup", "#dr-st-restore"], devices: ["#dr-gh-list", "#dr-pr-scan"] }[which];
  const list = { updates: drUpdates, store: drStore, devices: drGhosts }[which];
  own.forEach(b => $(b).disabled = true);
  list.busy = true;
  dr.busy[which] = true;
  list.update();
  drProblemButtons();
  try {
    const { status: s, job } = await waitJob("drivers", x => x.jobs[which], bar);
    drStatus(s);
    return job;
  } catch (e) { fail("Lost connection", e); return null; } finally {
    list.busy = false;
    dr.busy[which] = false;
    own.forEach(b => $(b).disabled = false);
    list.update();
    drProblemButtons();
  }
}
const drOutcome = async (title, job) => {
  const r = job?.result;
  if (!r) return;
  if (r.results) await message(title, resultList(r.results) + (r.reboot ? "<p>Restart Windows to finish.</p>" : ""));
  else if (r.message) await message(title, `<p>${esc(r.message)}</p>`);
};
async function drScan() {
  await drSearch();
  const r = dr.status?.jobs.updates.result;
  if (r && r.ok === false) return message("Driver updates", `<p>${esc(r.message)}</p>`);
  const n = (dr.status?.updates || []).length;
  status(n ? `${plural(n, "driver update")} found` : `All drivers are up to date (${plural(dr.status?.checked || 0, "device")} checked)`);
}
$("#dr-search").onclick = drScan;
$("#dr-up-install").onclick = async () => {
  const m = drUpdates.markedItems();
  const fw = m.filter(isFirmware);
  const ok = await dialog({
    title: `Install ${plural(m.length, "driver")}`,
    body: `${listOf(m, u => `${u.name}: ${u.installed} to ${u.version}`)}
      <p>Clearspace downloads them from Microsoft, makes a restore point, saves a copy of each driver in use, then installs the new ones. Windows asks for administrator permission. A restart may be needed.</p>
      ${fw.length ? '<p class="warn">Firmware (BIOS) update: keep a laptop plugged in and don\'t turn the PC off until it is done. The PC may restart more than once.</p>' : ""}`,
    ok: "Update", danger: !!fw.length,
  });
  if (!ok) return;
  try { await api("drivers/install", { ids: m.map(u => u.device_id) }); } catch (e) { return fail("Cannot install", e); }
  const job = await drFollow("updates");
  const r = job?.result;
  await drOutcome("Driver update finished", job);
  if (r?.restore_point) status(`No restore point was made: ${r.restore_point}`);
};

// problems
async function loadProblems() {
  placeholder($("#dr-pr-table tbody"), 3, "Checking devices…");
  try { drProblems.set((await api("drivers/problems")).items); } catch (e) { fail("Cannot read devices", e); }
  dr.loaded.problems = true;
}
const drProblems = markList({
  view: "drivers-problems", table: "dr-pr-table", cols: 3, mark: false, sort: { key: "name", desc: false },
  key: d => d.id,
  idle: "Checking devices…",
  empty: "No device has a problem.",
  details: "#dr-pr-details",
  row: d => `<td title="${esc(d.name)}">${esc(d.name || d.id)}</td><td>${esc(d.cls)}</td><td class="warn-text" title="${esc(d.explain)}">${esc(d.explain)}</td>`,
  describe: d => `<b>${esc(d.name || d.id)}</b> ${esc(d.maker)}, problem code ${d.code}\n${esc(d.explain)}\n<span class="mono">${esc(d.id)}</span>`,
  onFocus: () => drProblemButtons(),
  menu: d => [{ label: "Copy device ID", fn: () => copyText(d.id) }],
});
function drProblemButtons() {
  const d = drProblems.focused;
  $("#dr-pr-enable").disabled = !d || d.code !== 22 || !!dr.busy.devices;
  $("#dr-pr-restart").disabled = !d || !!dr.busy.devices;
}
async function deviceAction(action, d) {
  try { await api("drivers/device", { action, id: d?.id || "" }); } catch (e) { return fail("Cannot do it", e); }
  const job = await drFollow("devices");
  await drOutcome({ enable: "Turn on device", restart: "Restart device", scan: "Scan for hardware changes" }[action], job);
  loadProblems();
}
$("#dr-pr-refresh").onclick = loadProblems;
$("#dr-pr-scan").onclick = () => deviceAction("scan");
$("#dr-pr-enable").onclick = () => drProblems.focused && deviceAction("enable", drProblems.focused);
$("#dr-pr-restart").onclick = () => drProblems.focused && deviceAction("restart", drProblems.focused);

// driver store
const drStore = markList({
  view: "drivers-store", table: "dr-st-table", cols: 8, sort: { key: "original", desc: false },
  key: p => p.inf,
  idle: "Reading the driver store…",
  empty: "No old driver versions.",
  sum: "#dr-st-sum", sel: "#dr-st-sel", btn: "#dr-st-remove", details: "#dr-st-details",
  filter: p => !$("#dr-st-oldonly").checked || p.old,
  summary: () => {
    const old = drStore.items.filter(p => p.old);
    return `${plural(drStore.items.length, "driver package")}, ${fmt(drStore.items.reduce((s, p) => s + p.size, 0))}; ` +
      `${plural(old.length, "old version")}, ${fmt(old.reduce((s, p) => s + p.size, 0))}`;
  },
  selText: m => `${plural(m.length, "driver")} marked, ${fmt(m.reduce((s, p) => s + p.size, 0))}`,
  canMark: p => p.old,
  row: p => `<td title="${esc(p.original)}">${esc(p.original)} <span class="muted">${esc(p.inf)}</span></td><td>${esc(p.provider)}</td>
    <td>${esc(p.class)}</td><td>${esc(p.version)}</td><td class="num">${esc(p.date)}</td><td class="num">${fmt(p.size)}</td>
    <td class="${p.old ? "warn-text" : p.in_use ? "" : "muted"}">${p.state}</td>`,
  describe: p => `<b>${esc(p.original)}</b> (${esc(p.inf)}) ${esc(p.provider)}, version ${esc(p.version)} from ${esc(p.date)}\n` +
    `Signed by ${esc(p.signer || "unknown")}. ${p.in_use ? "A device uses it." : "No device uses it."}` +
    (p.newer ? ` Newer version: ${esc(p.newer)}.` : ""),
});
async function loadStore() {
  try {
    const r = await api("drivers/store");
    drStore.set(r.items.map(p => ({ ...p, state: p.in_use ? "In use" : p.old ? "Old version" : "Not in use" })));
  } catch (e) { fail("Cannot read the driver store", e); }
  dr.loaded.store = true;
}
$("#dr-st-refresh").onclick = loadStore;
$("#dr-st-oldonly").onchange = () => drStore.render();
$("#dr-st-remove").onclick = async () => {
  const m = drStore.markedItems();
  const ok = await dialog({
    title: `Remove ${plural(m.length, "old driver")}`,
    body: `${listOf(m, p => `${p.original} ${p.version} (${p.inf}), ${p.provider}`)}
      <p>Only versions with a newer version of the same driver next to them, and no device using them, are removed.
        Windows asks for administrator permission. Each one is checked again first.</p>
      <p class="muted">A removed version can't be rolled back to in Device Manager. Back up the drivers first if you want a copy.</p>`,
    ok: "Remove",
  });
  if (!ok) return;
  try { await api("drivers/remove_old", { infs: m.map(p => p.inf) }); } catch (e) { return fail("Cannot remove", e); }
  const job = await drFollow("store");
  await drOutcome("Old drivers", job);
  loadStore();
};
const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
async function askFolder(title, text, value, ok) {
  const go = await dialog({
    title, ok,
    body: `${text}<p><input type="text" id="ask-folder" class="path" spellcheck="false" style="width:100%" value="${esc(value)}"></p>`,
  });
  return go ? $("#ask-folder").value.trim() : "";
}
$("#dr-st-backup").onclick = async () => {
  const folder = await askFolder("Back up drivers",
    "<p>Copies every driver that programs and Windows Update installed (not the ones that come with Windows) to this folder. Windows asks for administrator permission.</p>",
    `${sys?.home || "%USERPROFILE%"}\\Documents\\Driver backup ${today()}`, "Back up");
  if (!folder) return;
  try { await api("drivers/backup", { folder }); } catch (e) { return fail("Cannot back up", e); }
  const job = await drFollow("store");
  const r = job?.result || {};
  await message(r.ok ? "Drivers backed up" : "Backup failed", `<p>${esc(r.message || "")}</p>${r.folder ? `<p class="mono">${esc(r.folder)}</p>` : ""}`);
  if (r.ok && r.folder) api("reveal", { path: r.folder });
};
$("#dr-st-restore").onclick = async () => {
  const folder = await askFolder("Restore a driver backup",
    "<p>Installs every driver in this folder and its subfolders, for example a backup made here. Windows asks for administrator permission.</p>",
    `${sys?.home || "%USERPROFILE%"}\\Documents\\`, "Restore");
  if (!folder) return;
  try { await api("drivers/restore", { folder }); } catch (e) { return fail("Cannot restore", e); }
  const job = await drFollow("store");
  await drOutcome("Restore drivers", job);
  loadStore();
};

// devices that are not connected
const drGhosts = markList({
  view: "drivers-ghosts", table: "dr-gh-table", cols: 4, sort: { key: "name", desc: false },
  key: d => d.id,
  idle: "Press List devices.",
  empty: "No devices to list.",
  sel: "#dr-gh-sel", btn: "#dr-gh-remove", details: "#dr-gh-details",
  selText: m => `${plural(m.length, "device")} marked`,
  row: d => `<td title="${esc(d.name)}">${esc(d.name || d.id)}</td><td>${esc(d.cls)}</td><td class="num">${esc(d.seen || "")}</td>`,
  describe: d => `<b>${esc(d.name || d.id)}</b> ${esc(d.cls)}${d.seen ? `, last connected ${esc(d.seen)}` : ""}\n<span class="mono">${esc(d.id)}</span>`,
  menu: d => [{ label: "Copy device ID", fn: () => copyText(d.id) }],
});
function showGhosts() {
  const g = dr.status?.ghosts;
  if (!g) return;
  drGhosts.set(g.items || []);
  if (current === "drivers" && dr.tab === "dr-ghosts") status(`${plural(drGhosts.items.length, "device")} not connected`);
}
$("#dr-gh-list").onclick = async () => {
  try { await api("drivers/ghosts", {}); } catch (e) { return fail("Cannot list devices", e); }
  const job = await drFollow("devices");
  if (job?.result?.ok === false) return message("Devices", `<p>${esc(job.result.message)}</p>`);
  showGhosts();
};
$("#dr-gh-remove").onclick = async () => {
  const m = drGhosts.markedItems();
  const ok = await dialog({
    title: `Remove ${plural(m.length, "device")}`,
    body: `${listOf(m, d => `${d.name || d.id} (${d.cls})`)}
      <p>Their entries are removed. If you connect one again, Windows sets it up again. Windows asks for administrator permission.</p>`,
    ok: "Remove",
  });
  if (!ok) return;
  try { await api("drivers/ghosts/remove", { ids: m.map(d => d.id) }); } catch (e) { return fail("Cannot remove", e); }
  const job = await drFollow("devices");
  await drOutcome("Devices", job);
  showGhosts();
};

// this PC
async function loadPc() {
  dr.loaded.pc = true;
  let i;
  try { i = await api("drivers/sysinfo"); } catch (e) { $("#dr-pc").innerHTML = ""; return fail("Cannot read system information", e); }
  const kv = rows => `<table class="kv">${rows.filter(r => r && r[1] !== undefined && r[1] !== "").map(([k, v]) =>
    `<tr><td class="muted">${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</table>`;
  const box = (title, html) => `<fieldset class="box"><legend>${title}</legend>${html}</fieldset>`;
  const arr = x => Array.isArray(x) ? x : x ? [x] : [];
  const mode = m => (m || "").replace(/ x \d+ colors$/, "");
  $("#dr-pc").innerHTML =
    box("Computer", kv([["Maker and model", `${i.maker || ""} ${i.model || ""}`.trim()], ["Motherboard", i.board],
      ["BIOS", `${i.bios || ""}${i.bios_date ? `, ${i.bios_date}` : ""}`], ["Windows", `${i.os || ""} ${i.release || ""} (build ${i.build || "?"})`],
      ["Windows installed", i.installed], ["Last start", i.boot]])) +
    box("Processor", kv(arr(i.cpus).map(c => [c.name, `${c.cores} cores, ${c.threads} threads, ${c.mhz} MHz`]))) +
    box("Memory", kv([["Total", fmt(i.ram)], ...arr(i.memory).map(m => [m.slot || "Slot", `${fmt(m.size)} ${m.maker || ""}, ${m.speed} MT/s`])])) +
    box("Graphics", kv(arr(i.gpus).map(g => [g.name, `driver ${g.driver}${g.date ? ` from ${g.date}` : ""}${g.mode ? `, ${mode(g.mode)}` : ""}`]))) +
    box("Disks", kv(arr(i.disks).map(d => [d.name, `${fmt(d.size)} ${d.media || ""} ${d.bus || ""}, ${d.health || "health unknown"}`]))) +
    box("Network", kv(arr(i.nets).map(n => [n.name, `${n.status}${n.status === "Up" ? `, ${n.speed}` : ""}`]))) +
    (arr(i.battery).length ? box("Battery", kv(arr(i.battery).map(b => [b.name, `${b.charge}% charged`]))) : "");
}

// graphics drivers
async function loadGpu() {
  dr.loaded.gpu = true;
  const tb = $("#dr-gpu-table tbody");
  let r;
  try { r = await api("drivers/graphics"); } catch (e) { tb.innerHTML = ""; return fail("Cannot read the graphics cards", e); }
  if (!r.items.length) { tb.innerHTML = '<tr class="placeholder"><td colspan="5">No NVIDIA, AMD or Intel graphics found.</td></tr>'; return; }
  tb.innerHTML = r.items.map(g => {
    const months = g.age_days == null ? null : Math.floor(g.age_days / 30.4);
    const st = months == null ? ["Date unknown", ""] : months < 4 ? ["Recent", "gpu-good"]
      : months < 12 ? [`${months} months old`, "gpu-warn"] : [`${(months / 12).toFixed(1)} years old`, "gpu-bad"];
    return `<tr><td title="${esc(g.name)}">${esc(g.name)}</td><td class="num" title="${esc(g.driver)}">${esc(g.version)}</td><td class="num">${esc(g.date)}</td>
      <td class="${st[1]}" title="${esc(st[0])}">${esc(st[0])}</td>
      <td>${g.app ? `<button class="btn small" data-gpu="${esc(g.vid)}" data-kind="app">Open ${esc(g.app)}</button> ` : ""}
        <button class="btn small" data-gpu="${esc(g.vid)}" data-kind="page">${esc(g.vendor)} driver page</button></td></tr>`;
  }).join("");
}
$("#dr-gpu-table").onclick = async e => {
  const b = e.target.closest("[data-gpu]");
  if (!b) return;
  try {
    await api("drivers/graphics/open", { vid: b.dataset.gpu, kind: b.dataset.kind });
    status(b.dataset.kind === "app" ? `Opened ${b.textContent.replace(/^Open /, "")}` : "Opened the driver page in your browser");
  } catch (err) { fail("Cannot open", err); }
};
$("#dr-gpu-refresh").onclick = loadGpu;

$$("#dr-tabs .tab").forEach(t => t.onclick = () => drTab(t.dataset.tab));
function drTab(tab) {
  dr.tab = tab;
  $$("#dr-tabs .tab").forEach(x => x.classList.toggle("active", x.dataset.tab === tab));
  $$("#view-drivers .tab-panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + tab));
  lists.drivers = lists[{ "dr-updates": "drivers-updates", "dr-problems": "drivers-problems", "dr-store": "drivers-store", "dr-ghosts": "drivers-ghosts" }[tab]];
  if (tab === "dr-problems" && !dr.loaded.problems) loadProblems();
  if (tab === "dr-store" && !dr.loaded.store) loadStore();
  if (tab === "dr-pc" && !dr.loaded.pc) loadPc();
  if (tab === "dr-gpu" && !dr.loaded.gpu) loadGpu();
}
onView.drivers = async () => {
  if (dr.status) return;
  lists.drivers = lists["drivers-updates"];
  try { drStatus(await api("drivers")); } catch (e) { return fail("Drivers", e); }
  showGhosts();
  const running = Object.entries(dr.status.jobs).find(([, j]) => j.state === "running");
  if (running) drFollow(running[0]);
  else if (!dr.status.updates) drScan();  // like a driver updater app: check as soon as Drivers opens
};
onRefresh.drivers = () => {
  if (dr.tab === "dr-problems") loadProblems();
  else if (dr.tab === "dr-store") loadStore();
  else if (dr.tab === "dr-pc") loadPc();
  else if (dr.tab === "dr-gpu") loadGpu();
};

// ================================================================== repair Windows
const rp = { status: null, security: null, plan: null, running: false };
const RP_TOOLS = [
  ["dism", "Repairs the store of Windows files that SFC copies from, with good copies from Windows Update. Run it first. 10 to 30 minutes."],
  ["sfc", "Checks every Windows file and replaces damaged ones. 5 to 15 minutes."],
  ["chkdsk", "Checks the chosen drive's file system while you keep working, and fixes what it can without a restart."],
  ["optimize", "TRIM on an SSD, defragment on a hard disk: Windows' weekly drive maintenance, now, on the chosen drive."],
  ["dns", "Forgets saved website addresses. Helps when a site won't load after it moved."],
  ["netreset", "Resets Winsock and TCP/IP to defaults when the connection is broken. Fixed IP settings go back to automatic; Wi-Fi networks are kept. Restart afterwards."],
  ["audio", "Restarts the Windows audio services when sound stops working."],
];
async function loadRepair() {
  try { rp.status = await api("repair"); } catch (e) { return fail("Repair Windows", e); }
  const s = rp.status;
  const sel = $("#rp-drive"), was = sel.value;
  sel.innerHTML = s.drives.map(d => `<option value="${esc(d.root)}">${esc(d.root)} ${esc(d.label || "")}</option>`).join("");
  sel.value = s.drives.some(d => d.root === was) ? was : s.system_drive;
  renderRepairTools();
  if (s.job.state === "running") followRepair();
  loadSecurity();
}
function renderRepairTools() {
  const s = rp.status;
  $("#rp-tools tbody").innerHTML = RP_TOOLS.map(([id, what]) => {
    const t = s.tools[id], last = s.last[id];
    return `<tr><td class="wrap">${esc(t.name)}${t.admin ? '<br><span class="muted">Administrator</span>' : ""}</td><td class="wrap muted">${esc(what)}</td>
      <td class="wrap ${last ? (last.ok ? "rate-safe" : "rate-bad") : ""}">${last ? esc(`${last.drive ? last.drive + " " : ""}${last.message}`) : ""}</td>
      <td><button class="btn small" data-run="${id}" ${rp.running ? "disabled" : ""}>Run</button></td></tr>`;
  }).join("");
  $$("#view-repair [data-run]").forEach(b => b.disabled = rp.running || (["scan", "signatures"].includes(b.dataset.run) && !s.defender_cli));
}
async function runRepair(tool) {
  if (tool === "netreset" && !await dialog({
    title: "Reset the network settings",
    body: "<p>Winsock and TCP/IP go back to their defaults and the DNS cache is cleared. Fixed IP addresses and DNS servers set by hand go back to automatic. Wi-Fi networks and passwords are kept.</p><p>Restart Windows afterwards.</p>",
    ok: "Reset",
  })) return;
  const drive = $("#rp-drive").value;
  try { await api("repair/run", { tool, drive }); } catch (e) { return fail("Cannot start it", e); }
  followRepair();
}
async function followRepair() {
  rp.running = true;
  renderRepairTools();
  $("#rp-output-box").classList.remove("hidden");
  $("#rp-output").textContent = "";
  let res;
  try {
    res = await waitJob("repair", x => x.job, "#rp-progress", j => { if (j.output) $("#rp-output").textContent = j.output; });
  } catch (e) { rp.running = false; return fail("Lost connection", e); }
  rp.running = false;
  rp.status = res.status;
  renderRepairTools();
  const r = res.job.result || {};
  if (res.job.output) $("#rp-output").textContent = res.job.output;
  status(`${rp.status.tools[r.tool]?.name || "Repair"}: ${r.message || ""}`, r.ok ? "" : "err");
  if (["scan", "signatures"].includes(r.tool)) loadSecurity();
  await message(r.ok ? "Done" : "Not done", `<p>${esc(r.message || "")}</p>`);
}
async function loadSecurity() {
  let s;
  try { s = rp.security = await api("repair/security"); } catch (e) { $("#rp-security").innerHTML = ""; return fail("Cannot read security status", e); }
  const on = x => x ? "On" : '<span class="warn-text">Off</span>';
  const rows = [
    ...(s.av || []).map(a => [`Antivirus: ${esc(a.name)}`, `${on(a.on)}${a.on ? (a.current ? ", up to date" : ', <span class="warn-text">out of date</span>') : ""}`]),
    ...(s.firewall || []).map(f => [`Firewall: ${esc(f.name)} networks`, on(f.on)]),
    ...(s.defender ? [
      ["Real-time protection (Defender)", on(s.defender.realtime)],
      ["Virus definitions", esc(s.defender.signatures || "unknown")],
      ["Last quick scan", esc(s.defender.quick || "never")],
      ["Last full scan", esc(s.defender.full || "never")],
    ] : []),
  ];
  $("#rp-security").innerHTML = rows.map(([k, v]) => `<tr><td class="muted">${k}</td><td>${v}</td></tr>`).join("")
    || '<tr><td class="muted">Windows did not report security information.</td></tr>';
  rp.plan = (s.plans || []).find(p => p.active)?.guid || null;
  $("#rp-plans").innerHTML = (s.plans || []).map(p => `<label class="${p.active ? "current" : ""}">
    <input type="radio" name="rp-plan" value="${esc(p.guid)}" ${p.active ? "checked" : ""}> ${esc(p.name)}
    ${p.windows ? "" : '<span class="muted">added by a program</span>'}</label>`).join("");
  $$("#rp-plans input").forEach(r => r.onchange = () => { rp.plan = r.value; planButtons(); });
  planButtons();
  $("#rp-game").textContent = `Game Mode is ${s.game_mode ? "on" : "off"}. While a game runs, Windows holds back updates and background work.`;
}
function planButtons() {
  const p = (rp.security?.plans || []).find(x => x.guid === rp.plan);
  $("#rp-plan-use").disabled = !p || p.active;
  $("#rp-plan-remove").disabled = !p || p.active || p.windows;
}
$("#rp-plan-use").onclick = async () => {
  try { await api("repair/plan", { guid: rp.plan }); status("Power plan changed"); } catch (e) { fail("Cannot change the plan", e); }
  loadSecurity();
};
$("#rp-plan-remove").onclick = async () => {
  const p = rp.security.plans.find(x => x.guid === rp.plan);
  if (!p || !await dialog({ title: "Remove power plan", body: `<p>${esc(p.name)}</p><p>A program added this plan. Windows' own plans are kept.</p>`, ok: "Remove" })) return;
  try { await api("repair/plan/delete", { guid: p.guid }); status(`Removed the ${p.name} power plan`); } catch (e) { fail("Cannot remove the plan", e); }
  loadSecurity();
};
$("#view-repair").addEventListener("click", e => {
  const b = e.target.closest("[data-run]");
  if (b && !b.disabled) runRepair(b.dataset.run);
});
$("#rp-refresh").onclick = loadRepair;
onView.repair = () => { if (!rp.status) loadRepair(); };
onRefresh.repair = loadRepair;

// ================================================================== browser extensions
const ex = { data: null };
const exKey = i => `${i.bid}|${i.profile_dir}|${i.id}`;
const exList = markList({
  view: "extensions", table: "ex-table", cols: 6, mark: false, sort: { key: "name", desc: false },
  key: exKey,
  idle: "Reading extensions…",
  empty: "No extensions found.",
  sum: "#ex-sum", details: "#ex-details",
  filter: i => !$("#ex-browser").value || i.browser === $("#ex-browser").value,
  summary: list => `${plural(list.length, "extension")}${list.some(i => i.policy) ? `, ${num(list.filter(i => i.policy).length)} forced by policy` : ""}`,
  row: i => `<td title="${esc(i.name)}">${ico(i.icon)}${esc(i.name)}${i.theme ? ' <span class="muted">theme</span>' : ""}</td>
    <td>${esc(i.browser)}</td><td>${esc(i.profile)}</td><td class="${i.enabled ? "" : "muted"}">${i.state}</td>
    <td class="${i.policy ? "warn-text" : ""}">${esc(i.source)}</td><td>${esc(i.version)}</td>`,
  describe: i => `<b>${esc(i.name)}</b> ${esc(i.version)}   <span class="mono">${esc(i.id)}</span>\n${esc(i.about || "")}` +
    (i.policy ? `\nForced on by a policy: <span class="mono">${esc(i.policy.key)}\\${esc(i.policy.value)}</span>` : "") +
    (i.installed ? `\nInstalled ${date(i.installed)}` : ""),
  onFocus: i => {
    $("#ex-open").disabled = !i || !ex.data?.browsers[i.bid];
    $("#ex-policy").disabled = !i || !i.policy;
  },
  open: i => exOpen(i),
  menu: i => [
    { label: "Open in browser", fn: () => exOpen(i), disabled: !ex.data?.browsers[i.bid] },
    { label: "Remove policy", fn: () => exPolicy(i), disabled: !i.policy },
    "-",
    { label: "Copy ID", fn: () => copyText(i.id) },
    ...(i.folder ? [{ label: "Show folder in Explorer", fn: () => api("reveal", { path: i.folder }) }] : []),
  ],
});
async function loadExtensions() {
  try { ex.data = await api("extensions"); } catch (e) { return fail("Cannot read extensions", e); }
  const d = ex.data;
  const items = d.items.map(i => ({ ...i, state: i.enabled ? "On" : "Off" }));
  for (const p of d.policies) {
    const match = items.filter(i => i.id === p.id && i.browser === p.browser);
    match.forEach(i => { i.policy = p; });
    if (!match.length) {
      items.push({ browser: p.browser, bid: p.browser.toLowerCase(), profile: "All profiles", profile_dir: "", id: p.id,
        name: p.name || `Extension ${p.id}`, version: "", about: `Policy value: ${p.data}`, enabled: true, state: "Forced",
        source: "Policy", policy: p, folder: "", installed: 0 });
    }
  }
  const sel = $("#ex-browser"), was = sel.value;
  sel.innerHTML = '<option value="">All</option>' + [...new Set(items.map(i => i.browser))].map(b => `<option>${esc(b)}</option>`).join("");
  sel.value = [...sel.options].some(o => o.value === was) ? was : "";
  adminNote("#ex-admin", !d.admin && d.policies.some(p => p.admin));
  exList.set(items);
}
function exOpen(i) {
  if (!i) return;
  api("extensions/open", { bid: i.bid, profile_dir: i.profile_dir, id: i.id })
    .then(() => status(`Opened the extensions page of ${i.browser}${i.profile ? ` (${i.profile})` : ""}`))
    .catch(e => fail("Cannot open the browser", e));
}
async function exPolicy(i) {
  const p = i?.policy;
  if (!p) return;
  const ok = await dialog({
    title: "Remove extension policy",
    body: `<p>${esc(i.name)} is forced on in ${esc(p.browser)} by this policy value:</p>
      <p class="mono">${esc(p.key)}\\${esc(p.value)} = ${esc(p.data)}</p>
      <p>The key is saved to a .reg file first. After it is removed, restart the browser and remove the extension there.
        If a program keeps adding the policy back, uninstall that program.</p>
      ${p.admin && !ex.data.admin ? '<p class="muted">Windows asks for administrator permission.</p>' : ""}`,
    ok: "Remove policy",
  });
  if (!ok) return;
  try {
    const r = await api("extensions/policy/remove", { key: p.key, value: p.value });
    status(`Removed the policy. Backup: ${r.backup}`);
  } catch (e) { return fail("Could not remove the policy", e); }
  loadExtensions();
}
$("#ex-browser").onchange = () => exList.render();
$("#ex-refresh").onclick = loadExtensions;
$("#ex-open").onclick = () => exOpen(exList.focused);
$("#ex-policy").onclick = () => exPolicy(exList.focused);
onView.extensions = () => { if (!ex.data) loadExtensions(); };
onRefresh.extensions = loadExtensions;

// ================================================================== broken shortcuts
const scList = markList({
  view: "shortcuts", table: "sc-table", cols: 4, sort: { key: "name", desc: false },
  key: i => i.path,
  idle: "Press Search.",
  empty: "No broken shortcuts or empty Start menu folders.",
  sum: "#sc-sum", sel: "#sc-sel", btn: "#sc-remove", details: "#sc-details",
  summary: list => `${plural(list.filter(i => i.kind === "shortcut").length, "broken shortcut")}, ${plural(list.filter(i => i.kind === "folder").length, "empty folder")}`,
  selText: m => `${plural(m.length, "item")} marked`,
  canMark: i => !i.off,
  row: i => `<td title="${esc(i.name)}">${esc(i.name)}${i.kind === "folder" ? ' <span class="muted">folder</span>' : ""}</td>
    <td>${esc(i.where)}</td><td class="tail muted" title="${esc(i.detail)}"><bdi>${esc(i.detail)}</bdi></td>`,
  describe: i => `<b>${esc(i.path)}</b>\n${i.kind === "shortcut" ? `Opens ${esc(i.detail)}, which is gone.` : "An empty folder in the Start menu."}` +
    (i.off ? " Shortcuts for all users need administrator rights." : ""),
  open: i => api("reveal", { path: i.path }),
  menu: i => pathMenu(i.path),
});
$("#sc-btn").onclick = async () => {
  $("#sc-btn").disabled = true;
  try {
    const r = await api("shortcuts");
    adminNote("#sc-admin", !r.admin && r.items.some(i => i.admin));
    scList.set(r.items);
    status(`Found ${plural(r.items.length, "item")}`);
  } catch (e) { fail("Search failed", e); } finally { $("#sc-btn").disabled = false; }
};
$("#sc-remove").onclick = async () => {
  const m = scList.markedItems();
  const ok = await dialog({
    title: "Move to Recycle Bin",
    body: `${listOf(m, i => `${i.name} (${i.where})`)}<p>Each one is checked again first. You can restore them from the Recycle Bin.</p>`,
    ok: "Move to Recycle Bin",
  });
  if (!ok) return;
  try {
    const { results } = await api("shortcuts/remove", { paths: m.map(i => i.path) });
    afterRecycle(scList, results, "item");
  } catch (e) { fail("Could not remove them", e); }
};
async function afterRecycle(L, results, word) {
  const done = results.filter(r => r.ok), bad = results.filter(r => !r.ok);
  L.drop(done.map(r => r.path));
  status(`Moved ${plural(done.length, word)} to the Recycle Bin` + (bad.length ? `, ${num(bad.length)} kept` : ""));
  if (bad.length) await message("Some were kept", `<ul>${bad.map(r => `<li>${esc(r.path)}: ${esc(r.reason)}</li>`).join("")}</ul>`);
}

// ================================================================== empty folders
const emList = markList({
  view: "empty", table: "em-table", cols: 4, sort: { key: "folder", desc: false },
  key: i => i.path,
  idle: "Choose a folder and press Search.",
  empty: "No empty folders found.",
  sum: "#em-sum", sel: "#em-sel", btn: "#em-remove", details: "#em-details",
  summary: list => plural(list.length, "empty folder"),
  selText: m => `${plural(m.length, "folder")} marked`,
  onUpdate: () => { $("#em-all").disabled = !emList.items.length; },
  row: i => `<td title="${esc(i.name)}">${esc(i.name)}</td><td class="tail muted" title="${esc(i.folder)}"><bdi>${esc(i.folder)}</bdi></td>
    <td class="num">${date(i.modified)}</td>`,
  describe: i => `<b>${esc(i.path)}</b>\nNo files in it or in any folder below. Last changed ${date(i.modified)}.`,
  open: i => api("reveal", { path: i.path }),
  menu: i => pathMenu(i.path),
});
const startEmpty = searchRunner({
  name: "Empty folder search", startRoute: "empty", statusRoute: "empty/status",
  body: () => ({ path: $("#em-path").value.trim() }),
  btn: "#em-btn", cancel: "#em-cancel", bar: "#em-progress",
  progress: s => `${plural(s.checked, "folder")} checked, ${num(s.found)} empty, ${s.elapsed} s`,
  async onDone(s) {
    const r = await api("empty/results");
    emList.set(r.items);
    status(`Empty folder search finished in ${secs(s.elapsed)}`);
  },
});
$("#em-btn").onclick = startEmpty;
$("#em-path").onkeydown = e => { if (e.key === "Enter") startEmpty(); };
$("#em-cancel").onclick = () => api("empty/cancel", {});
$("#em-all").onclick = () => emList.markAll(emList.markedItems().length < emList.items.length);
$("#em-remove").onclick = async () => {
  const m = emList.markedItems();
  const ok = await dialog({
    title: "Move empty folders to Recycle Bin",
    body: `${listOf(m, i => i.path)}<p>Each folder is checked again first. Some programs expect a folder to exist even when it is empty; restore it from the Recycle Bin if one complains.</p>`,
    ok: "Move to Recycle Bin",
  });
  if (!ok) return;
  try {
    const { results } = await api("empty/remove", { paths: m.map(i => i.path) });
    afterRecycle(emList, results, "folder");
  } catch (e) { fail("Could not remove them", e); }
};
onView.empty = () => { if (!$("#em-path").value) $("#em-path").value = sys?.home || ""; };

// ================================================================== registry problems
const rgList = markList({
  view: "registry", table: "rg-table", cols: 4, sort: { key: "name", desc: false },
  key: i => i.key,
  idle: "Press Search.",
  empty: "No registry entries point to missing programs.",
  sum: "#rg-sum", sel: "#rg-sel", btn: "#rg-remove", details: "#rg-details",
  summary: list => plural(list.length, "entry", "entries"),
  selText: m => `${plural(m.length, "entry", "entries")} marked`,
  row: i => `<td title="${esc(i.name)}">${esc(i.name)}</td><td>${esc(i.kind)}</td>
    <td class="tail muted" title="${esc(i.missing)}"><bdi>${esc(i.missing)}</bdi></td>`,
  describe: i => `<b>${esc(i.name)}</b> points to ${esc(i.missing)}, which is gone.\n<span class="mono">${esc(i.key)}</span>` +
    (i.off ? "\nAn entry for all users: Windows asks for administrator permission to remove it." : ""),
  menu: i => [{ label: "Copy key", fn: () => copyText(i.key) }],
});
$("#rg-btn").onclick = async () => {
  $("#rg-btn").disabled = true;
  try {
    const r = await api("regscan");
    adminNote("#rg-admin", !r.admin && r.items.some(i => i.admin));
    rgList.set(r.items);
    status(`Found ${plural(r.items.length, "entry", "entries")}`);
  } catch (e) { fail("Search failed", e); } finally { $("#rg-btn").disabled = false; }
};
$("#rg-remove").onclick = async () => {
  const m = rgList.markedItems();
  const ok = await dialog({
    title: `Remove ${plural(m.length, "registry entry", "registry entries")}`,
    body: `${listOf(m, i => `${i.name} (${i.kind})`)}
      <p>Each key is checked again, then saved to a .reg file in Clearspace's backups folder before it is removed. Double-click the file to put the key back.</p>
      ${m.some(i => i.off) ? '<p class="muted">Windows asks for administrator permission for the entries for all users.</p>' : ""}`,
    ok: "Remove",
  });
  if (!ok) return;
  try {
    const { results } = await api("regscan/remove", { keys: m.map(i => i.key) });
    const done = results.filter(r => r.ok), bad = results.filter(r => !r.ok);
    rgList.drop(done.map(r => r.path));
    status(`Removed ${plural(done.length, "entry", "entries")}` + (bad.length ? `, ${num(bad.length)} kept` : ""));
    if (bad.length) await message("Some entries were kept", `<ul>${bad.map(r => `<li>${esc(r.path)}: ${esc(r.reason)}</li>`).join("")}</ul>`);
  } catch (e) { fail("Could not remove them", e); }
};

// ================================================================== performance monitor
// A separate small window (monitor.py). Its state is read each time the View menu opens.
const mon = { running: false, autostart: false };
async function loadMonitor() {
  try { Object.assign(mon, await api("monitor")); } catch { return; }
  $("#m-monitor").classList.toggle("on", mon.running);
  $("#m-monitor-auto").classList.toggle("on", mon.autostart);
}
async function toggleMonitor() {
  await loadMonitor();
  try {
    if (mon.running) {
      const r = await api("monitor/stop", {});
      if (!r.ok) return message("Performance monitor", "<p>The monitor runs as administrator, so this window can't close it. Right-click it and choose <b>Close the monitor</b>.</p>");
      status("Performance monitor closed");
    } else {
      status("Starting the performance monitor");
      const r = await api("monitor/start", {});
      status(r.ok ? "Performance monitor started. Drag it where you want it; right-click it for options." : "The performance monitor did not start", r.ok ? "" : "err");
    }
  } catch (e) { fail("Performance monitor", e); }
  loadMonitor();
}
async function toggleMonitorAuto() {
  await loadMonitor();
  try { await api("monitor/autostart", { on: !mon.autostart }); } catch (e) { return fail("Could not change it", e); }
  await loadMonitor();
  status(mon.autostart ? "The performance monitor starts with Windows" : "The performance monitor no longer starts with Windows");
}
$("#menu-view").addEventListener("click", loadMonitor);
loadMonitor();

// a view opened from the address before this file loaded
onView[current]?.();
