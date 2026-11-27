"use strict";
{
const $ = (id) => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
const TOUR_KEY = "kiriwake-tour-v1";
const TOUR = {
  1: "① まず、設計資料のフォルダを指定します。初めてなら「架空の資料で試す」を押してください。",
  2: "② 道具が資料をどう読んだかを図で確かめます。違っていたら「表ごとの読み方」で直せます。",
  3: "③ 症状を書きます。下の例文や端末名を押すと入ります。",
  4: "④ まず見る所を1つだけ出します。ほかの候補は下に畳んであります。",
};
const state = { step: 1, max: 1, folder: "", read: null, result: null, view: "phys", status: null, previewKey: null };

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v);
  }
  for (const k of kids) if (k) e.append(k);
  return e;
}
function sv(tag, attrs = {}, text) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  return e;
}
const trunc = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + "…" : s || "");
async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  return r.json();
}

/* ---------- 段の切り替え（全手順と現在地を常に見せる） ---------- */
function go(n) {
  state.step = n;
  state.max = Math.max(state.max, n);
  for (let i = 1; i <= 4; i++) $("step-" + i).hidden = i !== n;
  document.querySelectorAll(".steps li").forEach((li) => {
    const s = +li.dataset.step;
    li.className = s === n ? "cur" : s <= state.max ? "done" : "lock";
    li.querySelector("button").disabled = s > state.max;
    li.querySelector("button").setAttribute("aria-current", s === n ? "step" : "false");
  });
  showCoach();
  requestAnimationFrame(centerDiagrams);
  const h = $("step-" + n).querySelector("h2");
  if (h) { h.setAttribute("tabindex", "-1"); h.focus({ preventScroll: true }); }
  window.scrollTo({ top: 0 });
}
function showCoach() {
  let done = false;
  try { done = localStorage.getItem(TOUR_KEY) === "done"; } catch (e) { /* 保存できない環境 */ }
  const off = new URLSearchParams(location.search).get("tour") === "0";
  $("coach").hidden = done || off;
  $("coach-text").textContent = TOUR[state.step];
  if (state.step === 4 && !done) { try { localStorage.setItem(TOUR_KEY, "done"); } catch (e) { /* */ } }
}

/* ---------- 送信の札と設定 ---------- */
function judgeMode() { return document.querySelector("input[name=judge]:checked").value; }
function showPrivacy(info) {
  $("privacy").className = "pill " + (info.sends_out ? "send" : "safe");
  $("privacy-label").textContent = info.sends_out ? "外へ送る" : "外へ送らない";
  $("privacy").title = info.label + " — " + info.what;
  $("privacy-what").textContent = info.label + " — " + info.what;
}
function onMode() {
  const m = judgeMode();
  $("consent").hidden = !(m === "jev" || m === "clef");
  if (state.status) showPrivacy(state.status.privacy[m === "local" && !state.status.local_judge ? "off" : m]);
}
function openSettings(open) {
  $("settings").hidden = !open;
  $("open-settings").setAttribute("aria-expanded", String(open));
  if (open) $("close-settings").focus(); else $("open-settings").focus();
}

/* ---------- ① 資料 ---------- */
async function readFolder(folder) {
  $("err-1").hidden = true;
  $("go-read").disabled = true; $("go-read").textContent = "読んでいます…";
  try {
    const r = await post("/api/read", { folder, images: $("images").checked });
    if (r.error) { $("err-1").textContent = r.error; $("err-1").hidden = false; return false; }
    state.folder = folder; state.read = r;
    $("sum-1").textContent = folder === "@sample" ? "架空の資料" : trunc(folder.split("/").pop(), 16);
    renderRead();
    go(2);
    return true;
  } finally {
    $("go-read").disabled = false; $("go-read").textContent = "この資料を読む";
  }
}

/* ---------- ② 読み方 ---------- */
const ROLE_JA = { "": "（使わない）", device: "機器", ifname: "ポート", peer: "接続先・対向", mode: "モード", vlan: "VLAN", allowed: "許可VLAN", ip: "IP", desc: "説明・備考", network: "ネットワーク", cidr: "マスク", gw: "GW", name: "名前", host: "端末", hostip: "端末の IP" };
function renderRead() {
  const rd = state.read.reading, t = state.read.topology;
  $("read-warn").hidden = !rd.warning;
  $("read-warn").textContent = rd.warning || "";
  $("read-nums").textContent = "機器 " + t.devices.length + " 台・端末 " + rd.hosts + " 台・ポート " + (rd.design_ports + rd.config_ports) + " 口・VLAN " + t.segments.length;
  $("sum-2").textContent = "端末 " + rd.hosts + " 台";
  $("read-count").textContent = "使った表 " + rd.used_tables + "・読まなかった表 " + rd.unread_tables;
  if (rd.warning) $("read-box").open = true;
  drawDiagram($("diag-2"), $("diag-2-cap"), state.view, {});
  renderTables(rd);
  $("examples").replaceChildren(...state.read.examples.map((x) => chip(x, () => { $("symptom").value = x; $("symptom").focus(); })));
  $("host-chips").replaceChildren(...state.read.hosts.slice(0, 12).map((h) => chip(h, () => insertAtCursor($("symptom"), h + " "))));
}
function renderTables(rd) {
  const tables = rd.tables.slice().sort((a, b) => (b.kind !== "unknown") - (a.kind !== "unknown")).slice(0, 30);
  $("read-tables").replaceChildren(...tables.map((t) => {
    const byHeader = {};
    for (const [role, h] of Object.entries(t.roles)) byHeader[h] = role;
    const sels = t.headers.map((h) => {
      const sel = el("select", { "data-h": h, "aria-label": h + " の役割" });
      for (const [v, ja] of Object.entries(ROLE_JA)) {
        const o = el("option", { value: v, text: ja });
        if ((byHeader[h] || "") === v) o.selected = true;
        sel.append(o);
      }
      return el("label", {}, document.createTextNode(h || "（無題）"), sel);
    });
    const btn = el("button", { type: "button", class: "ghost", text: "この対応で読み直す" });
    btn.addEventListener("click", async () => {
      const roles = {};
      btn.closest(".rt").querySelectorAll("select").forEach((s) => { if (s.value) roles[s.value] = s.dataset.h; });
      await post("/api/roles", { folder: state.folder, key: t.source + ":" + t.line, roles });
      await readFolder(state.folder);
      $("read-box").open = true;
    });
    return el("div", { class: "rt" + (t.kind === "unknown" ? " unread" : "") },
      el("div", {}, el("span", { class: "kind", text: t.kind_ja + " " + t.read + "/" + t.rows + " 行" }), document.createTextNode(t.via !== "規則" ? "　［" + t.via + "］" : "")),
      el("div", { class: "src", text: t.source + ":" + t.line }),
      el("div", { class: "cols" }, ...sels), btn);
  }));
}
function chip(text, onClick) {
  const b = el("button", { type: "button", class: "chip", text });
  b.addEventListener("click", onClick);
  return b;
}
function insertAtCursor(t, s) {
  const i = t.selectionStart ?? t.value.length;
  t.value = t.value.slice(0, i) + s + t.value.slice(i);
  t.focus(); t.setSelectionRange(i + s.length, i + s.length);
}

/* ---------- 構成図（SVG。外部の部品は使わない） ---------- */
function drawDiagram(svg, cap, view, hl) {
  svg.replaceChildren();
  const t = (state.result && state.result.topology) || state.read.topology;
  const info = view === "logi" ? drawLogical(svg, t, hl) : drawPhysical(svg, t, hl);
  requestAnimationFrame(centerDiagrams);
  const unk = t.unknown || [];
  cap.textContent = (view === "logi" ? "VLAN ごとの GW と端末。" : "機器・リンクと、端末の収容。") +
    (unk.length ? " 「？」は資料から決められなかった所（" + unk.slice(0, 3).map((u) => u.what + " " + u.name).join("・") + (unk.length > 3 ? " ほか" : "") + "）。" : "") + (info || "");
}
// 狭い画面では図の枠を横に動かし、「まず見る所」を真ん中に出す（段が表示されてから）
function centerDiagrams() {
  document.querySelectorAll(".diagram svg").forEach((svg) => {
    const box = svg.parentElement, focusX = +svg.dataset.focusX || 0, vbW = svg.viewBox.baseVal.width || 1;
    if (focusX && svg.clientWidth && box.scrollWidth > box.clientWidth) box.scrollLeft = Math.max(0, focusX * (svg.clientWidth / vbW) - box.clientWidth / 2);
  });
}
function drawPhysical(svg, t, hl) {
  svg.dataset.focusX = "";
  const devs = t.devices.map((d) => d.name);
  const nb = {}; devs.forEach((d) => { nb[d] = new Set(); });
  t.links.forEach((l) => { if (nb[l.a] && nb[l.b]) { nb[l.a].add(l.b); nb[l.b].add(l.a); } });
  const hostsOf = (d) => t.hosts.filter((h) => h.device === d);
  // 段: 端末がつながる機器を一番下（0）に置き、リンクをたどって上へ積む。端末が無い資料は L3 を上に
  const lv = {};
  let q = devs.filter((d) => hostsOf(d).length);
  if (!q.length) { devs.forEach((d) => { lv[d] = t.devices.find((x) => x.name === d).role === "l3" ? 1 : 0; }); }
  else {
    q.forEach((d) => { lv[d] = 0; });
    while (q.length) { const n = []; q.forEach((d) => nb[d].forEach((e) => { if (lv[e] === undefined) { lv[e] = lv[d] + 1; n.push(e); } })); q = n; }
    const mx = Math.max(0, ...Object.values(lv));
    devs.forEach((d) => { if (lv[d] === undefined) lv[d] = mx + 1; });
  }
  const levels = [...new Set(Object.values(lv))].sort((a, b) => b - a);
  const SLOT = 78, BOXW = 140, BOXH = 38, GAP = 18, ROWH = 110;
  const bottom = devs.filter((d) => lv[d] === 0);
  const colW = bottom.map((d) => Math.max(BOXW + GAP, Math.min(hostsOf(d).length, 5) * SLOT + 16));
  const rows = levels.map((L) => devs.filter((d) => lv[d] === L));
  const rowW = rows.map((r, i) => (levels[i] === 0 ? colW.reduce((a, b) => a + b, 0) : r.length * (BOXW + GAP)));
  const W = Math.max(600, ...rowW.map((w) => w + 40));
  const hasHosts = t.hosts.some((h) => lv[h.device] === 0);
  const H = 20 + levels.length * ROWH + (hasHosts ? 110 : 0);
  svg.setAttribute("viewBox", "0 0 " + W + " " + H);
  svg.setAttribute("width", W); svg.style.width = "100%"; svg.style.minWidth = Math.min(W, 640) + "px";
  const pos = {};
  // 下から順に x を決める（上の段は、つながる下の機器の真上あたり。重なれば間を詰めずに押し出す）
  levels.slice().reverse().forEach((L, ri) => {
    const r = rows[levels.length - 1 - ri], y = 20 + (levels.length - 1 - ri) * ROWH;
    if (L === 0 && q !== undefined) {
      let x = 20 + Math.max(0, (W - 40 - colW.reduce((a, b) => a + b, 0)) / 2);
      r.forEach((d) => { const w = colW[bottom.indexOf(d)] || BOXW + GAP; pos[d] = { x: x + w / 2, y }; x += w; });
      return;
    }
    const want = r.map((d) => {
      const below = [...nb[d]].filter((e) => pos[e] && lv[e] < L);
      return { d, x: below.length ? below.reduce((a, e) => a + pos[e].x, 0) / below.length : null };
    });
    let free = 20 + BOXW / 2;
    want.forEach((w, i) => { if (w.x === null) w.x = (W / (r.length + 1)) * (i + 1); });
    want.sort((a, b) => a.x - b.x).forEach((w) => { const x = Math.max(w.x, free); pos[w.d] = { x, y }; free = x + BOXW + GAP; });
    const over = free - GAP - BOXW / 2 - (W - 20);
    if (over > 0) r.forEach((d) => { pos[d].x -= over; });
  });
  const isTop = (d) => hl.top && hl.top.device === d;
  const onPath = (d) => hl.path && hl.path.includes(d);
  const ifHot = (dev, ifn) => hl.top && hl.top.device === dev && hl.top.ifname && ifn && hl.top.ifname.split(",").includes(ifn);
  const g = sv("g", { "font-size": "13", "font-family": "Hiragino Sans, Noto Sans JP, sans-serif" });
  t.links.forEach((l, i) => {
    const A = pos[l.a], B = pos[l.b]; if (!A || !B) return;
    const hot = ifHot(l.a, l.a_if) || ifHot(l.b, l.b_if), path = onPath(l.a) && onPath(l.b);
    const stroke = hot ? "#b0473c" : path ? "#2f7f78" : "#8b94a1", sw = hot || path ? 2.5 : 1.2;
    let d;
    if (A.y === B.y) d = `M${Math.min(A.x, B.x) + BOXW / 2},${A.y + BOXH / 2} H${Math.max(A.x, B.x) - BOXW / 2}`;
    else { const [U, D] = A.y < B.y ? [A, B] : [B, A]; const my = U.y + BOXH + (D.y - U.y - BOXH) / 2 + (i % 3) * 4 - 4; d = `M${U.x},${U.y + BOXH} V${my} H${D.x} V${D.y}`; }
    g.append(sv("path", { d, fill: "none", stroke, "stroke-width": sw }));
    if (hot) {
      const end = ifHot(l.a, l.a_if) ? { p: A, ifn: l.a_if } : { p: B, ifn: l.b_if };
      g.append(sv("text", { x: end.p.x + BOXW / 2 + 4, y: end.p.y + BOXH + 14, fill: "#b0473c", "font-size": "11" }, end.ifn));
    }
  });
  devs.forEach((d) => {
    if (devs.length > 1 && !nb[d].size) {
      const p = pos[d];
      g.append(sv("text", { x: p.x + BOXW / 2 + 4, y: p.y + 14, fill: "#7b8594", "font-size": "12" }, "？"));
    }
  });
  for (const d of devs) {
    const p = pos[d]; if (!p) continue;
    const hot = isTop(d), path = onPath(d);
    g.append(sv("rect", { x: p.x - BOXW / 2, y: p.y, width: BOXW, height: BOXH, rx: 8, fill: "#ffffff",
      stroke: hot ? "#b0473c" : path ? "#2f7f78" : "#1d2a3a", "stroke-width": hot || path ? 2.5 : 1.2 }));
    g.append(sv("text", { x: p.x, y: p.y + 24, "text-anchor": "middle", fill: "#1d2a3a" }, trunc(d, 16)));
    if (hot) {
      svg.dataset.focusX = p.x;
      g.append(sv("circle", { cx: p.x + BOXW / 2 - 8, cy: p.y + 8, r: 5, fill: "#b0473c" }));
      g.append(sv("rect", { x: p.x - BOXW / 2 - 2, y: p.y - 21, width: 74, height: 18, fill: "#fcfbf9" }));
      g.append(sv("text", { x: p.x - BOXW / 2, y: p.y - 7, fill: "#b0473c", "font-size": "12", "font-weight": "700" }, "まず見る所"));
    }
  }
  const hy = 20 + (levels.length - 1) * ROWH + BOXH;
  bottom.forEach((d) => {
    const hs = hostsOf(d), show = hs.slice(0, hs.length > 5 ? 4 : 5), rest = hs.length - show.length;
    const n = show.length + (rest > 0 ? 1 : 0); if (!n) return;
    const x0 = pos[d].x - ((n - 1) * SLOT) / 2, by = hy + 28;
    g.append(sv("path", { d: `M${pos[d].x},${hy} V${by} M${x0},${by} H${x0 + (n - 1) * SLOT}`, fill: "none", stroke: "#8b94a1", "stroke-width": 1.1 }));
    show.forEach((h, j) => {
      const hx = x0 + j * SLOT, hot = ifHot(d, h.ifname), mine = hl.hosts && hl.hosts.includes(h.name);
      g.append(sv("line", { x1: hx, y1: by, x2: hx, y2: by + 22, stroke: hot ? "#b0473c" : "#8b94a1", "stroke-width": hot ? 2.5 : 1.1 }));
      g.append(sv("circle", { cx: hx, cy: by + 30, r: mine || hot ? 8 : 6, fill: hot ? "#b0473c" : mine ? "#2f7f78" : "#8fb9b4" }));
      g.append(sv("text", { x: hx, y: by + 54, "text-anchor": "middle", "font-size": "11", fill: "#1d2a3a" }, trunc(h.name, 10)));
      if (h.ifname) g.append(sv("text", { x: hx, y: by + 70, "text-anchor": "middle", "font-size": "10", fill: hot ? "#b0473c" : "#7b8594" }, trunc(h.ifname, 10)));
    });
    if (rest > 0) g.append(sv("text", { x: x0 + show.length * SLOT, y: by + 35, "text-anchor": "middle", "font-size": "12", fill: "#7b8594" }, "+" + rest));
  });
  svg.append(g);
  return "";
}
function drawLogical(svg, t, hl) {
  const segs = t.segments;
  const ROW = 58, W = 880;
  const H = Math.max(80, 24 + segs.length * ROW);
  svg.setAttribute("viewBox", "0 0 " + W + " " + H);
  svg.setAttribute("width", W); svg.style.width = "100%"; svg.style.minWidth = "640px";
  const g = sv("g", { "font-size": "13", "font-family": "Hiragino Sans, Noto Sans JP, sans-serif" });
  if (!segs.length) g.append(sv("text", { x: 20, y: 40, fill: "#7b8594" }, "VLAN・セグメントを資料から読めませんでした（？）"));
  segs.forEach((s, i) => {
    const y = 16 + i * ROW;
    const hotLane = hl.vlans && s.vlan && hl.vlans.includes(s.vlan);
    const hotGw = hl.top && s.vlan && hl.top.ifname === "vlan" + s.vlan;
    g.append(sv("rect", { x: 10, y, width: 250, height: 42, rx: 8, fill: hotLane ? "#e6f1ef" : "#ffffff", stroke: hotLane ? "#2f7f78" : "#1d2a3a", "stroke-width": hotLane ? 2 : 1.1 }));
    g.append(sv("text", { x: 22, y: y + 18, fill: "#1d2a3a", "font-weight": "700" }, trunc("VLAN " + (s.vlan ?? "？") + (s.name ? " " + s.name : ""), 20)));
    g.append(sv("text", { x: 22, y: y + 34, fill: "#4a5666", "font-size": "11" }, s.network));
    g.append(sv("line", { x1: 260, y1: y + 21, x2: 300, y2: y + 21, stroke: "#8b94a1" }));
    g.append(sv("rect", { x: 300, y, width: 220, height: 42, rx: 8, fill: "#ffffff", stroke: hotGw ? "#b0473c" : "#1d2a3a", "stroke-width": hotGw ? 2.5 : 1.1, "stroke-dasharray": s.gw_device ? "" : "4 3" }));
    g.append(sv("text", { x: 312, y: y + 18, fill: "#1d2a3a" }, "GW " + trunc(s.gw_device || "？", 16)));
    g.append(sv("text", { x: 312, y: y + 34, fill: "#4a5666", "font-size": "11" }, s.gw || "？"));
    if (hotGw) g.append(sv("circle", { cx: 512, cy: y + 8, r: 5, fill: "#b0473c" }));
    const hs = s.hosts.slice(0, 4), rest = s.hosts.length - hs.length;
    g.append(sv("line", { x1: 520, y1: y + 21, x2: 548, y2: y + 21, stroke: "#8b94a1" }));
    hs.forEach((h, j) => {
      const hx = 560 + j * 78;
      const mine = hl.hosts && hl.hosts.includes(h);
      g.append(sv("circle", { cx: hx, cy: y + 13, r: 6, fill: mine ? "#2f7f78" : "#8fb9b4" }));
      g.append(sv("text", { x: hx, y: y + 36, "text-anchor": "middle", "font-size": "11", fill: "#1d2a3a" }, trunc(h, 10)));
    });
    if (rest > 0) g.append(sv("text", { x: 560 + hs.length * 78, y: y + 18, "text-anchor": "middle", "font-size": "12", fill: "#7b8594" }, "+" + rest));
  });
  svg.append(g);
  return "";
}

/* ---------- ④ 結果 ---------- */
async function run() {
  const mode = judgeMode();
  if (mode === "jev" || mode === "clef") {
    const key = state.folder + "\n" + $("symptom").value.trim();
    if (state.previewKey !== key) { $("allow").checked = false; $("allow").disabled = true; }
    if (!$("allow").checked) { openSettings(true); return; }
  }
  const btn = $("go-run");
  btn.disabled = true; btn.textContent = "切り分け中…";
  try {
    const r = await post("/api/analyze", { folder: state.folder, symptom: $("symptom").value.trim(), judge: mode, allow_send: $("allow").checked, images: $("images").checked });
    if (r.error) { alertBox(r.error); return; }
    state.result = r;
    renderResult(r);
    go(4);
  } finally { btn.disabled = false; btn.textContent = "切り分ける"; }
}
function alertBox(msg) { $("err-1").textContent = msg; $("err-1").hidden = false; go(1); }
function copyBtn(text) {
  const b = el("button", { type: "button", class: "copy", text: "コピー", "aria-label": "コマンドをコピー" });
  b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(text); b.textContent = "コピー済み"; b.classList.add("ok"); }
    catch (e) { const sel = getSelection(); const r = document.createRange(); r.selectNodeContents(b.previousSibling); sel.removeAllRanges(); sel.addRange(r); b.textContent = "選びました"; }
  });
  return b;
}
function renderResult(r) {
  showPrivacy(r.judge.privacy);
  const c = r.candidates[0];
  $("sum-3").textContent = trunc($("symptom").value.trim(), 14);
  $("sum-4").textContent = c ? trunc((c.device || "") + " " + (c.ifname || ""), 16) : "";
  $("guess-note").hidden = !(c && c.basis === "推測");
  const cmds = (c.commands || []).join("\n");
  $("top").replaceChildren(
    el("span", { class: "basis " + (c.basis === "事実" ? "fact" : "guess"), text: c.basis === "事実" ? "資料の食い違い（事実）" : c.basis === "質問" ? "情報が足りない" : "推測（定番の手順から）" }),
    el("h3", { text: c.title }),
    el("p", { text: trunc(c.why, 120) }),
    cmds ? el("div", { class: "cmdrow" }, el("pre", { class: "cmd", text: cmds }), copyBtn(cmds)) : null,
    c.evidence.length ? el("div", { class: "ev", text: "根拠: " + c.evidence.slice(0, 2).join("、") }) : null);
  const eps = r.endpoints || [];
  const hl = { top: c, path: r.path, hosts: (r.group && r.group.length ? r.group : eps.map((e) => e.host)).filter(Boolean),
               vlans: eps.map((e) => e.vlan).filter(Boolean) };
  const useLogi = c && c.ifname && c.ifname.startsWith("vlan");
  drawDiagram($("diag-4"), $("diag-4-cap"), useLogi ? "logi" : "phys", hl);
  const more = r.candidates.slice(1, 6);
  $("more-count").textContent = "候補 " + more.length + "・事実 " + r.facts.length + "・質問 " + Math.min(r.questions.length, 4);
  $("more").replaceChildren(...more.map((m) => el("li", {},
    el("div", { class: "t", text: "［" + m.basis + "］" + m.title }), el("div", { class: "why", text: trunc(m.why, 100) }))));
  $("qs").replaceChildren(...r.questions.slice(0, 4).map((q) => {
    const b = el("button", { type: "button", text: q.text });
    b.addEventListener("click", () => { $("symptom").value = $("symptom").value.replace(/\s*$/, "") + "\n" + q.text + " → "; go(3); $("symptom").focus(); });
    return el("li", {}, b);
  }));
  const notes = [...r.notes];
  if (r.judge.used) notes.push("判断の係（" + r.judge.mode + "）: " + r.judge.ms + "ms");
  $("notes").replaceChildren(...notes.map((n) => el("li", { text: n })));
  $("sent-box").hidden = !r.judge.sent;
  $("sent-body").textContent = r.judge.sent ? JSON.stringify(r.judge.sent, null, 2) : "";
}

/* ---------- つなぎ ---------- */
async function init() {
  state.status = await (await fetch("/api/status")).json();
  $("ver").textContent = "v" + state.status.version;
  if (!state.status.local_judge) {
    const l = document.querySelector("input[value=local]");
    l.disabled = true; l.closest("label").querySelector("small").textContent = "未導入（規則だけで動きます）";
  }
  onMode(); go(1);
  const q = new URLSearchParams(location.search);
  if (q.get("demo") === "1") {
    $("folder").value = "@sample";
    if (await readFolder("@sample")) { $("symptom").value = state.status.sample.symptom; if (q.get("step") !== "2") await run(); }
  }
}
document.querySelectorAll("input[name=judge]").forEach((r) => r.addEventListener("change", onMode));
document.querySelectorAll(".steps button").forEach((b) => b.addEventListener("click", () => { const s = +b.closest("li").dataset.step; if (s <= state.max) go(s); }));
document.querySelectorAll(".back").forEach((b) => b.addEventListener("click", () => go(+b.dataset.to)));
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  state.view = b.dataset.view;
  document.querySelectorAll(".tabs button").forEach((x) => x.setAttribute("aria-selected", String(x === b)));
  drawDiagram($("diag-2"), $("diag-2-cap"), state.view, {});
}));
$("go-read").addEventListener("click", () => { const f = $("folder").value.trim(); if (f) readFolder(f); else { $("err-1").textContent = "フォルダを入れてください（試すだけなら「架空の資料で試す」）。"; $("err-1").hidden = false; } });
$("folder").addEventListener("keydown", (e) => { if (e.key === "Enter") $("go-read").click(); });
$("use-sample").addEventListener("click", () => { $("folder").value = "@sample"; readFolder("@sample"); });
$("go-symptom").addEventListener("click", () => go(3));
$("go-run").addEventListener("click", () => { if ($("symptom").value.trim()) run(); else $("symptom").focus(); });
$("coach-close").addEventListener("click", () => { try { localStorage.setItem(TOUR_KEY, "done"); } catch (e) { /* */ } $("coach").hidden = true; });
$("tour-again").addEventListener("click", () => { try { localStorage.removeItem(TOUR_KEY); } catch (e) { /* */ } openSettings(false); showCoach(); });
$("open-settings").addEventListener("click", () => openSettings(true));
$("close-settings").addEventListener("click", () => openSettings(false));
$("settings").addEventListener("click", (e) => { if (e.target === $("settings")) openSettings(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("settings").hidden) openSettings(false); });
$("preview").addEventListener("click", async () => {
  const r = await post("/api/preview", { folder: state.folder, symptom: $("symptom").value.trim(), images: $("images").checked });
  $("preview-body").textContent = JSON.stringify(r, null, 2); $("preview-body").hidden = false;
  state.previewKey = state.folder + "\n" + $("symptom").value.trim(); $("allow").disabled = false;
});
init();
}
