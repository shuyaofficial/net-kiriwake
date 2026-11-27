"use strict";
const $ = (id) => document.getElementById(id);
let status = null;
let previewKey = null;   // 送る中身を見せた時の資料と症状。変わったら見せ直す

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v);
  }
  for (const k of kids) if (k) e.append(k);
  return e;
}

function judgeMode() { return document.querySelector("input[name=judge]:checked").value; }

function showPrivacy(info) {
  const pill = $("privacy");
  pill.className = "pill " + (info.sends_out ? "send" : "safe");
  $("privacy-label").textContent = info.sends_out ? "外へ送る: " + info.destination.split("（")[0] : "外へ送らない";
  $("privacy-what").textContent = info.label + " — " + info.what;
}

function onModeChange() {
  const m = judgeMode();
  $("consent").hidden = !(m === "jev" || m === "clef");
  if (status) showPrivacy(status.privacy[m === "local" && !status.local_judge ? "off" : m]);
}

async function loadStatus() {
  status = await (await fetch("/api/status")).json();
  $("ver").textContent = "v" + status.version;
  if (!status.local_judge) {
    const local = document.querySelector("input[value=local]");
    local.closest("label").querySelector("small").textContent = "未導入: " + status.local_note + "（規則だけで動きます）";
  }
  onModeChange();
}

async function listDocs(folder) {
  const ul = $("docs"); ul.replaceChildren();
  $("figure").hidden = true;
  if (!folder) return;
  const r = await (await fetch("/api/docs?folder=" + encodeURIComponent(folder))).json();
  if (r.error) { ul.append(el("li", { text: r.error })); return; }
  $("doc-count").textContent = r.files.length + " 件";
  for (const f of r.files) {
    ul.append(el("li", {}, el("span", { class: "k", text: f.kind }), el("span", { class: "p", text: f.path, title: f.path })));
  }
  const img = r.files.find((f) => f.kind === "image");
  if (img) {
    $("diagram").src = "/api/image?folder=" + encodeURIComponent(folder) + "&path=" + encodeURIComponent(img.path);
    $("figcap").textContent = img.path;
    $("figure").hidden = false;
  }
}

function card(c, i) {
  const chips = el("div", { class: "chips" });
  if (c.kind === "fact") chips.append(el("span", { class: "chip fact", text: "事実（資料・設定の食い違い）" }));
  else if (c.kind === "ask") chips.append(el("span", { class: "chip guess", text: "情報が足りない" }));
  else chips.append(el("span", { class: "chip guess", text: "推測（定番の手順から）" }));
  if (c.judge_pick) chips.append(el("span", { class: "chip judge", text: "判断の係が推した" }));
  for (const ev of c.evidence.slice(0, 3)) chips.append(el("span", { class: "chip", text: ev, title: ev }));
  return el("li", { class: "card" + (i === 0 ? " first" : "") },
    el("div", { class: "head" },
      el("span", { class: "num", text: String(i + 1) }),
      el("h3", { text: c.title }),
      el("span", { class: "layer", text: c.layer_name })),
    el("p", { class: "why", text: c.why }),
    chips.childElementCount ? chips : null,
    c.commands.length ? el("pre", { class: "cmd", text: c.commands.join("\n") }) : null);
}

async function run() {
  const btn = $("run");
  const mode = judgeMode();
  if (mode === "jev" || mode === "clef") {
    const key = $("folder").value.trim() + "\n" + $("symptom").value.trim();
    if (previewKey !== key) { $("allow").checked = false; $("allow").disabled = true; }
    if (!$("allow").checked) {
      $("path").textContent = "API モードは、先に「送る中身を全文見る」で中身を確かめ、「見た中身を送ることを許可する」にチェックを入れたときだけ動きます。症状か資料を変えたら見直してください。";
      return;
    }
  }
  btn.disabled = true; btn.textContent = "切り分け中…";
  try {
    const body = { folder: $("folder").value.trim(), symptom: $("symptom").value.trim(), judge: mode, allow_send: $("allow").checked, images: $("images").checked };
    const r = await (await fetch("/api/analyze", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })).json();
    if (r.error) { $("path").textContent = r.error; return; }
    render(r);
  } finally {
    btn.disabled = false; btn.textContent = "切り分ける";
  }
}

const ROLE_JA = { "": "（使わない）", device: "機器", ifname: "ポート", peer: "接続先・対向", mode: "モード", vlan: "VLAN", allowed: "許可VLAN", ip: "IP", desc: "説明・備考", network: "ネットワーク", cidr: "マスク", gw: "GW", name: "名前", host: "端末", hostip: "端末の IP" };

function renderReading(rd) {
  $("read-warn").hidden = !rd.warning;
  $("read-warn").textContent = rd.warning || "";
  $("read-count").textContent = "端末 " + rd.hosts + " 台・ポート " + (rd.design_ports + rd.config_ports) + " 口・表 " + rd.used_tables + " 枚を使用（読まなかった表 " + rd.unread_tables + "）";
  if (rd.warning) $("read-box").open = true;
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
      await fetch("/api/roles", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ folder: $("folder").value.trim(), key: t.source + ":" + t.line, roles }) });
      run();
    });
    return el("div", { class: "rt" + (t.kind === "unknown" ? " unread" : "") },
      el("div", {}, el("span", { class: "kind", text: t.kind_ja + " " + t.read + "/" + t.rows + " 行" }), document.createTextNode(t.via !== "規則" ? "　［" + t.via + "］" : "")),
      el("div", { class: "src", text: t.source + ":" + t.line + (t.heading ? "　" + t.heading : "") }),
      el("div", { class: "cols" }, ...sels), btn);
  }));
}

function render(r) {
  if (r.reading) renderReading(r.reading);
  showPrivacy(r.judge.privacy);
  $("path").textContent = r.group && r.group.length
    ? "症状から読んだこと: " + r.group.join("・") + " が同時に落ちている（共通の上位から見る）" + (r.path.length ? "（経路の機器: " + r.path.join("・") + "）" : "")
    : r.endpoints.length
    ? "症状から読んだ通信: " + r.endpoints.map((e) => e.label).join(" → ") + (r.path.length ? "（経路の機器: " + r.path.join("・") + "）" : "")
    : "症状から送信元と宛先を読めませんでした。右の質問に答えると絞れます。";
  $("cards").replaceChildren(...r.candidates.slice(0, 3).map(card));
  $("guess-note").hidden = !(r.candidates.length && r.candidates[0].basis !== "事実");
  const facts = r.facts;
  $("facts-box").hidden = facts.length === 0;
  $("fact-count").textContent = facts.length + " 件";
  $("facts").replaceChildren(...facts.map((f) => el("li", { text: f.text + "（" + f.sources.join(", ") + "）" })));
  const notes = [...r.notes];
  if (r.judge.used) notes.push("判断の係（" + r.judge.mode + "）の確からしさ: " + (r.judge.confidence ?? "—") + "・" + r.judge.ms + "ms");
  $("notes").replaceChildren(...notes.map((n) => el("li", { text: n })));
  $("sent-box").hidden = !r.judge.sent;
  $("sent-body").textContent = r.judge.sent ? JSON.stringify(r.judge.sent, null, 2) : "";
  $("qs").replaceChildren(...r.questions.slice(0, 5).map((q) => {
    const b = el("button", { type: "button" }, el("span", {}, document.createTextNode(q.text),
      q.judge_pick ? el("span", { class: "pick", text: "  推し" }) : null, el("small", { text: q.why })));
    b.addEventListener("click", () => {
      const t = $("symptom");
      t.value = t.value.replace(/\s*$/, "") + "\n" + q.text + " → ";
      t.focus(); t.setSelectionRange(t.value.length, t.value.length);
      b.classList.add("done");
    });
    return el("li", {}, b);
  }));
}

async function preview() {
  const body = { folder: $("folder").value.trim(), symptom: $("symptom").value.trim(), images: $("images").checked };
  const r = await (await fetch("/api/preview", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })).json();
  const pre = $("preview-body");
  pre.textContent = JSON.stringify(r, null, 2);
  pre.hidden = false;
  previewKey = body.folder + "\n" + body.symptom;
  $("allow").disabled = false;
}

document.querySelectorAll("input[name=judge]").forEach((r) => r.addEventListener("change", onModeChange));
$("use-sample").addEventListener("click", () => {
  $("folder").value = status.sample.folder;
  $("symptom").value = status.sample.symptom;
  listDocs(status.sample.folder);
});
$("folder").addEventListener("change", () => listDocs($("folder").value.trim()));
$("run").addEventListener("click", run);
$("preview").addEventListener("click", preview);
loadStatus().then(() => {
  // ?demo=1 … 架空の資料で1回切り分けて見せる（初めての1回用）
  if (new URLSearchParams(location.search).get("demo") === "1") {
    const want = new URLSearchParams(location.search).get("judge");
    if (want === "off" || !status.local_judge) document.querySelector("input[value=off]").checked = true;
    onModeChange();
    $("use-sample").click();
    run();
  }
});
