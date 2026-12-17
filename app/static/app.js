"use strict";
let S = null;            // state from server
let status = {};         // mac -> {reachable, on, brightness}
const $ = (s, el = document) => el.querySelector(s);
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const ROLES = {
  erev: ["First night", "Erev Shabbos / Erev Yom Tov, the day it starts"],
  middle: ["In-between days", "Shabbos/Yom Tov days that aren't the last, e.g. 1st day of Yom Tov"],
  last: ["Last day", "Shabbos day, or the last day of Yom Tov"],
};

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: {"Content-Type": "application/json"},
    ...opts,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}

function toast(msg, isError) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = isError ? "error" : "";
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), isError ? 5000 : 2200);
}

// ---------- time formatting ----------
function fmtSpec(spec) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(spec || "");
  if (m) return fmtClock(+m[1], +m[2]);
  const s = /^(sunset|sunrise)\s*(?:([+-])\s*(\d+))?$/i.exec(spec || "");
  if (!s) return spec;
  const word = s[1].toLowerCase();
  if (!s[3] || +s[3] === 0) return word;
  return `${s[3]} min ${s[2] === "-" ? "before" : "after"} ${word}`;
}
function fmtClock(h, m) {
  const ap = h >= 12 ? "PM" : "AM";
  const hh = h % 12 || 12;
  return `${hh}:${String(m).padStart(2, "0")} ${ap}`;
}
// Always show times in the home's time zone, wherever the phone is.
const homeTZ = () => ({timeZone: S?.settings?.timezone || undefined});
function fmtDT(iso, withDay = true) {
  const d = new Date(iso);
  const t = d.toLocaleTimeString([], {hour: "numeric", minute: "2-digit", ...homeTZ()});
  return withDay ? fmtDay(d, "short") + ", " + t : t;
}
function fmtDay(d, weekday = "short") {
  return d.toLocaleDateString([], {weekday, month: "short", day: "numeric", ...homeTZ()});
}

// A small control for "7:30 PM" / "18 min before sunset".
function timeSpec(el, value) {
  el.innerHTML = `
    <select><option value="clock">At a time</option><option value="sunset">Sunset</option><option value="sunrise">Sunrise</option></select>
    <input type="time">
    <select class="dir"><option value="-">min before</option><option value="+">min after</option></select>
    <input type="number" class="off" min="0" max="600" inputmode="numeric">`;
  const [kind, clock, dir, off] = [el.children[0], el.children[1], el.children[2], el.children[3]];
  const sync = () => {
    const isClock = kind.value === "clock";
    clock.hidden = !isClock;
    dir.hidden = off.hidden = isClock;
  };
  kind.onchange = sync;
  const m = /^(sunset|sunrise)\s*(?:([+-])\s*(\d+))?$/i.exec(value || "");
  if (m) {
    kind.value = m[1].toLowerCase();
    dir.value = m[2] || "-";
    off.value = m[3] || 0;
  } else {
    kind.value = "clock";
    const c = /^(\d{1,2}):(\d{2})$/.exec(value || "");
    clock.value = c ? `${c[1].padStart(2, "0")}:${c[2]}` : "19:00";
    off.value = 0;
  }
  sync();
  el.getValue = () => {
    if (kind.value === "clock") {
      if (!clock.value) throw new Error("Please choose a time");
      return clock.value;
    }
    const n = parseInt(off.value || "0", 10);
    return n ? `${kind.value}${dir.value}${n}` : kind.value;
  };
}

// ---------- loading ----------
async function load() {
  S = await api("/api/state");
  renderMode();
  renderDevices();
  renderGroups();
  renderRules("shabbos");
  renderRules("weekday");
}
function renderMode() {
  const el = $("#mode");
  if (S.mode.active) {
    el.className = "mode active";
    el.textContent = `🕯️ ${S.mode.title} plan running until ${fmtDT(S.mode.until)}`;
  } else {
    el.className = "mode";
    el.textContent = "Weekday schedule running";
  }
}

// ---------- lights ----------
function deviceEntries() {
  return Object.entries(S.devices).sort((a, b) => a[1].name.localeCompare(b[1].name));
}
// ---------- groups ----------
function renderGroups() {
  const list = $("#group-list");
  const groups = S.groups || [];
  if (!groups.length) {
    list.innerHTML = `<div class="empty">No groups yet. A group lets you switch several lights together, e.g. "Downstairs" or "Bathrooms", and use it in schedules.</div>`;
    return;
  }
  list.innerHTML = groups.map((g, i) => {
    const on = g.devices.filter((m) => status[m]?.on).length;
    return `<div class="card group" data-i="${i}">
      <div class="info"><div class="name">${esc(g.name)}</div>
        <div class="sub">${esc(deviceNames(g.devices))}${Object.keys(status).length ? ` · ${on} of ${g.devices.length} on` : ""}</div></div>
      <div class="gbtns"><button data-on="1">On</button><button data-on="0">Off</button><button class="edit" data-edit="1">Edit</button></div>
    </div>`;
  }).join("");
  list.querySelectorAll(".group").forEach((el) => {
    const g = groups[+el.dataset.i];
    $(".info", el).onclick = () => editGroup(+el.dataset.i);
    $("button[data-edit]", el).onclick = () => editGroup(+el.dataset.i);
    el.querySelectorAll("button[data-on]").forEach((b) => (b.onclick = async () => {
      try {
        await api(`/api/groups/${g.id}/set`, {method: "POST", body: {on: b.dataset.on === "1"}});
        toast(`${g.name} ${b.dataset.on === "1" ? "on" : "off"}`);
      } catch (e) { toast(e.message, true); }
      refreshStatus();
    }));
  });
}
function editGroup(index) {
  const groups = S.groups || [];
  const fresh = index < 0;
  const g = fresh ? {name: "", devices: []} : groups[index];
  const f = $("#editor-form");
  f.className = "form";
  f.innerHTML = `<h2>${fresh ? "New group" : "Group"}</h2>
    <label>Name <input name="gname" value="${esc(g.name)}" placeholder="e.g. Bathrooms"></label>
    <label>Lights</label><div class="chips">${deviceEntries().map(([mac, d]) =>
      `<label><input type="checkbox" name="dev" value="${esc(mac)}" ${g.devices.includes(mac) ? "checked" : ""}>${esc(d.name)}</label>`).join("")}</div>
    <div class="buttons"><button value="save" class="primary">Save</button><button value="cancel" formnovalidate>Cancel</button>
    ${fresh ? "" : `<button value="delete" class="danger" formnovalidate>Delete group</button>`}</div>`;
  const dlg = $("#editor");
  dlg.showModal();
  dlg.onclose = async () => {
    const choice = dlg.returnValue;
    if (choice === "cancel" || !choice) return;
    const next = groups.slice();
    const out = {...g, name: f.gname.value, devices: [...f.querySelectorAll("input[name=dev]:checked")].map((x) => x.value)};
    if (choice === "delete") {
      if (!confirm(`Delete the group ${g.name}? Schedules using it will stop using it.`)) return;
      next.splice(index, 1);
    } else if (fresh) next.push(out); else next[index] = out;
    try {
      S.groups = await api("/api/groups", {method: "PUT", body: next});
      if (choice === "delete") await load();
      renderGroups();
      toast("Saved");
    } catch (e) {
      toast(e.message, true);
      if (choice === "save") setTimeout(() => editGroup(index), 50);
    }
  };
}
$("#add-group").onclick = () => editGroup(-1);

// Wall switches and dimmers (HS200, HS210, HS220, KS...) vs plugs (HS103, HS107, EP10, KP...)
const isPlug = (model) => !/^(HS2|KS|ES)/i.test(model || "");

function renderDevices() {
  const list = $("#device-list");
  const entries = deviceEntries();
  if (!entries.length) {
    list.innerHTML = `<div class="empty">No devices yet. Tap <b>Find devices</b>.<br>This computer must be on the same Wi-Fi as your switches.</div>`;
    return;
  }
  list.innerHTML = entries.map(([mac, d]) => {
    const st = status[mac] || {};
    const unreachable = st.reachable === false;
    const dim = st.brightness !== null && st.brightness !== undefined;
    const plug = isPlug(d.model);
    return `<div class="card device ${st.on ? "on" : ""} ${unreachable ? "unreachable" : ""}" data-mac="${esc(mac)}">
      <div class="bulb">${plug ? "🔌" : "💡"}</div>
      <div class="info">
        <div class="name">${esc(d.name)} <button class="edit" data-edit="1">Edit</button></div>
        <div class="sub">${unreachable ? "⚠️ Not responding" : st.reachable ? (st.on ? "On" + (dim ? ` · ${st.brightness}%` : "") : "Off") : "…"}
          · ${esc((d.model || "").replace("(US)", ""))}${d.enabled === false ? " · schedules ignored" : ""}</div>
        ${dim ? `<input type="range" min="1" max="100" value="${st.brightness}">` : ""}
      </div>
      <label class="switch"><input type="checkbox" ${st.on ? "checked" : ""} ${unreachable ? "disabled" : ""}><span class="slider"></span></label>
    </div>`;
  }).join("");
  list.querySelectorAll(".device").forEach((card) => {
    const mac = card.dataset.mac;
    $(".switch input", card).onchange = (e) => setDevice(mac, {on: e.target.checked});
    const range = $("input[type=range]", card);
    if (range) range.onchange = (e) => setDevice(mac, {on: true, brightness: +e.target.value});
    $("button[data-edit]", card).onclick = () => editDevice(mac);
  });
}
async function refreshStatus() {
  try {
    status = await api("/api/devices/status");
    renderDevices();
    renderGroups();
  } catch (e) { /* ignore */ }
}
async function setDevice(mac, body) {
  try {
    const st = await api(`/api/devices/${encodeURIComponent(mac)}/set`, {method: "POST", body});
    status[mac] = {reachable: true, ...st};
  } catch (e) {
    toast(e.message, true);
  }
  renderDevices();
}
async function editDevice(mac) {
  const d = S.devices[mac];
  const groups = S.groups || [];
  const f = $("#editor-form");
  f.className = "form";
  f.innerHTML = `<h2>${esc(d.name)}</h2>
    <label>Name <input name="dname" value="${esc(d.name)}"></label>
    <label>Groups</label>
    <div class="chips">${groups.length ? groups.map((g) =>
      `<label><input type="checkbox" name="grp" value="${esc(g.id)}" ${g.devices.includes(mac) ? "checked" : ""}>${esc(g.name)}</label>`).join("")
      : `<span class="hint">No groups yet. Make one with <b>+ New group</b> on the Lights tab.</span>`}</div>
    <label class="check"><input type="checkbox" name="follow" ${d.enabled !== false ? "checked" : ""}> Follow schedules</label>
    <div class="buttons"><button value="save" class="primary">Save</button><button value="cancel" formnovalidate>Cancel</button></div>
    <details class="more"><summary>More options</summary>
      <p class="hint">${esc(d.model || "")} · ${esc(d.host || "")} · ${esc(mac)}</p>
      <p class="hint">Remove this device from the app only if you no longer have it. If it's still plugged in, it comes back the next time you tap Find devices. It is also taken out of every group and schedule.</p>
      <button value="delete" class="danger" formnovalidate>Remove from app</button>
    </details>`;
  const dlg = $("#editor");
  dlg.showModal();
  dlg.onclose = async () => {
    try {
      if (dlg.returnValue === "save") {
        S.devices[mac] = await api(`/api/devices/${encodeURIComponent(mac)}`, {method: "PATCH",
          body: {name: f.dname.value, enabled: f.follow.checked}});
        const want = new Set([...f.querySelectorAll("input[name=grp]:checked")].map((x) => x.value));
        const changed = groups.some((g) => want.has(g.id) !== g.devices.includes(mac));
        if (changed) {
          const next = groups.map((g) => ({...g, devices: want.has(g.id)
            ? [...new Set([...g.devices, mac])] : g.devices.filter((m) => m !== mac)}));
          S.groups = await api("/api/groups", {method: "PUT", body: next});
        }
        toast("Saved");
      } else if (dlg.returnValue === "delete" && confirm(`Remove ${d.name} from the app?`)) {
        await api(`/api/devices/${encodeURIComponent(mac)}`, {method: "DELETE"});
        await load();
      }
    } catch (e) { toast(e.message, true); }
    renderDevices();
    renderGroups();
  };
}
$("#discover").onclick = async () => {
  toast("Searching the network…");
  try {
    const r = await api("/api/devices/discover", {method: "POST"});
    toast(`Found ${r.found} devices`);
    await load();
    await refreshStatus();
  } catch (e) { toast(e.message, true); }
};

// ---------- rules ----------
function deviceNames(macs) {
  const groups = Object.fromEntries((S.groups || []).map((g) => ["group:" + g.id, g.name]));
  return macs.map((m) => groups[m] ? groups[m] + " (group)" : S.devices[m]?.name).filter(Boolean).join(", ") || "No lights";
}
function ruleSummary(r, kind) {
  if (r.type === "loop") {
    const on = r.action === "on";
    return `<span class="badge loop ${on ? "keepon" : ""}">KEEP ${on ? "ON" + (r.brightness ? " " + r.brightness + "%" : "") : "OFF"}</span>checks every ${r.interval_min} min, from ${fmtSpec(r.start)} on the first night until ${fmtSpec(r.end)} on the last day`;
  }
  const act = r.action === "on" ? `<span class="badge">ON${r.brightness ? " " + r.brightness + "%" : ""}</span>` : `<span class="badge off">OFF</span>`;
  const when = kind === "weekday"
    ? (r.days.length === 7 ? "every day" : r.days.map((d) => DAYS[d]).join(", "))
    : r.roles.map((x) => ROLES[x][0]).join(", ");
  return `${act}${fmtSpec(r.time)} · ${when}`;
}
function renderRules(kind) {
  const rules = S[`${kind}_rules`];
  const list = $(`#${kind}-list`);
  if (!rules.length) {
    list.innerHTML = `<div class="empty">Nothing set up yet.</div>`;
    return;
  }
  const order = (r) => (r.type === "loop" ? "0" : "1") + (r.time || "");
  const sorted = rules.map((r, i) => [r, i]).sort((a, b) => order(a[0]).localeCompare(order(b[0])));
  list.innerHTML = sorted.map(([r, i]) => `
    <div class="card rule ${r.enabled === false ? "disabled" : ""}" data-i="${i}">
      ${r.name ? `<div class="title">${esc(r.name)}${r.enabled === false ? " (paused)" : ""}</div>` : ""}
      <div class="what">${ruleSummary(r, kind)}</div>
      <div class="who">${esc(deviceNames(r.devices))}</div>
    </div>`).join("");
  list.querySelectorAll(".rule").forEach((el) => (el.onclick = () => editRule(kind, +el.dataset.i)));
}

function editRule(kind, index, fresh) {
  const rules = S[`${kind}_rules`];
  const r = fresh || rules[index];
  const isLoop = r.type === "loop";
  const f = $("#editor-form");
  f.className = "form";
  const groupChips = (S.groups || []).map((g) =>
    `<label class="grp"><input type="checkbox" name="dev" value="group:${esc(g.id)}" ${r.devices.includes("group:" + g.id) ? "checked" : ""}>▦ ${esc(g.name)}</label>`).join("");
  const lightChips = groupChips + deviceEntries().map(([mac, d]) =>
    `<label><input type="checkbox" name="dev" value="${esc(mac)}" ${r.devices.includes(mac) ? "checked" : ""}>${esc(d.name)}</label>`).join("");
  let body = `<h2>${isLoop ? "Keep on/off loop" : "On/off time"}</h2>
    <label>Name (optional) <input name="name" value="${esc(r.name)}" placeholder="${isLoop ? "Kids' rooms" : "Dining room evening"}"></label>
    <label>Lights</label><div class="chips">${lightChips || "<span class='hint'>Find devices first</span>"}</div>`;
  if (isLoop) {
    body += `<label>Keep these lights</label>
      <div class="chips">
        <label><input type="radio" name="action" value="off" ${r.action !== "on" ? "checked" : ""}>Off</label>
        <label><input type="radio" name="action" value="on" ${r.action === "on" ? "checked" : ""}>On</label>
      </div>
      <p class="hint">Checks these lights over and over and switches back any that someone changed, e.g. a child pressing a switch.</p>
      <label>Brightness for dimmers when kept on (optional, 1–100) <input name="brightness" type="number" min="1" max="100" value="${r.brightness ?? ""}" placeholder="leave as is"></label>
      <label>Check every (minutes) <input name="interval" type="number" step="0.25" min="0.25" value="${r.interval_min}"></label>
      <label>Starts on the first night at</label><div class="timespec" id="ts-start"></div>
      <label>Ends on the last day at</label><div class="timespec" id="ts-end"></div>`;
  } else {
    body += `<label>Action</label>
      <div class="chips">
        <label><input type="radio" name="action" value="on" ${r.action === "on" ? "checked" : ""}>Turn on</label>
        <label><input type="radio" name="action" value="off" ${r.action === "off" ? "checked" : ""}>Turn off</label>
      </div>
      <label>Brightness for dimmers (optional, 1–100) <input name="brightness" type="number" min="1" max="100" value="${r.brightness ?? ""}" placeholder="leave as is"></label>
      <label>Time</label><div class="timespec" id="ts-time"></div>`;
    if (kind === "weekday") {
      body += `<label>Days</label><div class="chips">${DAYS.map((d, i) =>
        `<label><input type="checkbox" name="day" value="${i}" ${r.days.includes(i) ? "checked" : ""}>${d}</label>`).join("")}</div>`;
    } else {
      body += `<label>Which days</label><div class="rolelist">${Object.entries(ROLES).map(([k, [t, sub]]) =>
        `<label><input type="checkbox" name="role" value="${k}" ${r.roles.includes(k) ? "checked" : ""}><span>${t}<small>${sub}</small></span></label>`).join("")}</div>
        <p class="hint">Times after midnight belong to the next day. E.g. 1:00 AM Friday night is on "Last day" for a plain Shabbos.</p>`;
    }
  }
  body += `<label class="check"><input type="checkbox" name="enabled" ${r.enabled !== false ? "checked" : ""}> Active</label>
    <div class="buttons"><button value="save" class="primary">Save</button><button value="cancel" formnovalidate>Cancel</button>
    ${fresh ? "" : `<button value="copy" formnovalidate>Duplicate</button><button value="delete" class="danger" formnovalidate>Delete</button>`}</div>`;
  f.innerHTML = body;
  if (isLoop) {
    timeSpec($("#ts-start", f), r.start);
    timeSpec($("#ts-end", f), r.end);
  } else {
    timeSpec($("#ts-time", f), r.time);
  }
  const dlg = $("#editor");
  dlg.showModal();
  dlg.onclose = async () => {
    const choice = dlg.returnValue;
    if (choice === "cancel" || !choice) return;
    let next = rules.slice();
    try {
      if (choice === "delete") {
        if (!confirm("Delete this?")) return;
        next.splice(index, 1);
      } else if (choice === "copy") {
        const c = JSON.parse(JSON.stringify(r));
        delete c.id;
        c.name = (c.name || "") + " (copy)";
        next.push(c);
      } else {
        const out = {...r, name: f.name.value, enabled: f.enabled.checked,
          devices: [...f.querySelectorAll("input[name=dev]:checked")].map((x) => x.value)};
        if (isLoop) {
          out.interval_min = parseFloat(f.interval.value);
          out.action = f.querySelector("input[name=action]:checked")?.value || "off";
          out.brightness = out.action === "on" && f.brightness.value ? +f.brightness.value : null;
          out.start = $("#ts-start", f).getValue();
          out.end = $("#ts-end", f).getValue();
        } else {
          out.action = f.querySelector("input[name=action]:checked")?.value || "on";
          out.brightness = f.brightness.value ? +f.brightness.value : null;
          out.time = $("#ts-time", f).getValue();
          if (kind === "weekday") out.days = [...f.querySelectorAll("input[name=day]:checked")].map((x) => +x.value);
          else out.roles = [...f.querySelectorAll("input[name=role]:checked")].map((x) => x.value);
        }
        if (fresh) next.push(out); else next[index] = out;
      }
      S[`${kind}_rules`] = await api(`/api/rules/${kind}`, {method: "PUT", body: next});
      renderRules(kind);
      toast("Saved");
    } catch (e) {
      toast(e.message, true);
      if (choice === "save") setTimeout(() => editRule(kind, index, fresh), 50);
    }
  };
}
$("#add-event").onclick = () => editRule("shabbos", -1,
  {type: "event", name: "", devices: [], action: "on", brightness: null, time: "19:00", roles: ["erev"], enabled: true});
$("#add-loop").onclick = () => editRule("shabbos", -1,
  {type: "loop", name: "", devices: [], action: "off", brightness: null, interval_min: 10, start: "16:00", end: "21:00", enabled: true});
$("#add-weekday").onclick = () => editRule("weekday", -1,
  {name: "", devices: [], action: "on", brightness: null, time: "19:00", days: [0, 1, 2, 3, 6], enabled: true});

// ---------- calendar ----------
async function renderCalendar() {
  const list = $("#calendar-list");
  const blocks = await api("/api/calendar");
  list.innerHTML = blocks.map((b) => {
    const first = new Date(b.erev + "T17:00:00Z");
    const last = new Date(b.days[b.days.length - 1] + "T17:00:00Z");
    const range = `${fmtDay(first)} – ${fmtDay(last)}`;
    const yt = b.title !== "Shabbos";
    return `<div class="card block ${b.skip ? "skipped" : ""} ${yt ? "yt" : ""}" data-key="${b.key}">
      <div class="info"><div class="title">${yt ? "✡︎ " : ""}<b>${esc(b.title)}</b></div><div class="when">${range}</div></div>
      <label class="switch" title="Run the plan"><input type="checkbox" ${b.skip ? "" : "checked"}><span class="slider"></span></label>
    </div>`;
  }).join("");
  list.querySelectorAll(".block").forEach((el) => {
    const key = el.dataset.key;
    $(".info", el).onclick = () => showPreview(key);
    $("input", el).onchange = async (e) => {
      try {
        await api(`/api/calendar/${key}/skip`, {method: "POST", body: {skip: !e.target.checked}});
        el.classList.toggle("skipped", !e.target.checked);
        toast(e.target.checked ? "Plan will run" : "Skipped: weekday schedule will run instead");
      } catch (err) { toast(err.message, true); }
    };
  });
}
async function showPreview(key) {
  const p = await api(`/api/calendar/${key}/preview`);
  const b = p.block;
  let html = `<h2>${esc(b.title)}</h2>
    <p class="hint">Weekday schedule pauses ${fmtDT(b.mode_start)} and resumes ${fmtDT(b.mode_end)}.</p>`;
  if (b.skip) html += `<p><b>Skipped.</b> The weekday schedule will run instead.</p>`;
  else if (!p.items.length) html += `<p class="empty">No Shabbos plan set up yet.</p>`;
  let lastDay = "";
  for (const it of p.items) {
    const d = new Date(it.time);
    const day = fmtDay(d, "long");
    if (day !== lastDay) { html += `<div class="preview-day">${day}</div>`; lastDay = day; }
    html += `<div class="preview-item"><time>${fmtDT(it.time, false)}</time><div><b>${esc(it.text)}</b>${it.end ? " " + fmtDT(it.end) : ""}<br>${esc(it.devices.join(", "))}</div></div>`;
  }
  $("#preview-body").innerHTML = html;
  $("#preview").showModal();
}

// ---------- settings ----------
function renderSettings() {
  const f = $("#settings-form");
  const s = S.settings;
  for (const el of f.querySelectorAll("input")) {
    if (el.type === "checkbox") el.checked = !!s[el.name];
    else if (el.name && el.name in s) el.value = s[el.name];
  }
  f.querySelectorAll(".timespec").forEach((el) => timeSpec(el, s[el.dataset.name]));
}
$("#settings-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  const body = {};
  for (const el of f.querySelectorAll("input")) {
    if (!el.name) continue;
    body[el.name] = el.type === "checkbox" ? el.checked : el.value;
  }
  try {
    f.querySelectorAll(".timespec").forEach((el) => (body[el.dataset.name] = el.getValue()));
    S.settings = await api("/api/settings", {method: "PUT", body});
    toast("Settings saved");
    renderMode();
  } catch (err) { toast(err.message, true); }
};
$("#test-notify").onclick = async () => {
  try { await api("/api/test-notification", {method: "POST"}); toast("Sent. Check your phone."); }
  catch (e) { toast(e.message + " (Save settings first)", true); }
};
$("#run-check").onclick = async () => {
  toast("Checking all lights…");
  try { await api("/api/precheck", {method: "POST"}); toast("Done. See Activity below."); renderLog(); }
  catch (e) { toast(e.message, true); }
};
async function renderLog() {
  const items = await api("/api/log");
  $("#log").innerHTML = items.length ? items.map((x) =>
    `<div class="${x.level}"><time>${fmtDT(x.time)}</time>${esc(x.text)}</div>`).join("") : "<div class='empty'>Nothing yet</div>";
}

// ---------- tabs ----------
let current = "lights";
document.querySelectorAll("nav button").forEach((btn) => (btn.onclick = () => showTab(btn.dataset.tab)));
function showTab(name) {
  current = name;
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((t) => (t.hidden = t.id !== `tab-${name}`));
  if (name === "lights") refreshStatus();
  if (name === "calendar") renderCalendar().catch((e) => toast(e.message, true));
  if (name === "settings") { renderSettings(); renderLog(); }
  window.scrollTo(0, 0);
}
setInterval(() => {
  if (document.hidden) return;
  if (current === "lights") refreshStatus();
  api("/api/state").then((s) => { S.mode = s.mode; renderMode(); }).catch(() => {});
}, 15000);

load().then(refreshStatus).catch((e) => toast("Can't reach the Shabbos Lights computer: " + e.message, true));
