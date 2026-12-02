{
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const won = (n) => Number(n).toLocaleString("ko-KR") + "원";
const ls = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* 저장 공간이 없으면 이번 화면만 유지 */ } },
};

function makeToken() {
  if (crypto.randomUUID) return crypto.randomUUID().replace(/-/g, "");
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

let products = [];
let freeShip = 30000;
let shipFee = 3000;
let aiEnabled = false;
let metaOk = false;
let cart = ls.get("asak-cart", {});
let filter = "all";
let clientToken = localStorage.getItem("asak-client") || "";
if (!/^[A-Za-z0-9_-]{8,80}$/.test(clientToken)) {
  clientToken = makeToken();
  localStorage.setItem("asak-client", clientToken);
}
let adminToken = sessionStorage.getItem("asak-admin") || "";
let mineMode = { type: "token" };
let bids = [];
let bidScope = "open";
let hist = [];
let busy = false;
const ORDER_STATUS = ["접수", "입금확인", "출고", "배송완료", "취소"];
const BID_STATUS = ["검토", "참여", "포기", "낙찰", "유찰"];

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.body) headers["Content-Type"] = "application/json";
  if (opts.auth) {
    if (!adminToken) {
      const err = new Error("관리자 인증이 필요합니다.");
      err.status = 401;
      throw err;
    }
    headers.Authorization = "Bearer " + adminToken;
  }
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = {};
  try { data = await res.json(); } catch (e) { data = {}; }
  if (!res.ok) {
    let message = "요청을 처리하지 못했어요.";
    if (typeof data.detail === "string") message = data.detail;
    else if (Array.isArray(data.detail)) message = "입력 내용을 확인해 주세요.";
    const err = new Error(message);
    err.status = res.status;
    throw err;
  }
  return data;
}

/* 히어로 그림: 시루 + 콩나물 */
{
  let s = 7;
  const r = () => (s = (s * 9301 + 49297) % 233280) / 233280;
  let st = "";
  for (let i = 0; i < 46; i++) {
    const x = 130 + r() * 220, top = 70 + r() * 70 + Math.abs(x - 240) * 0.25, b = x + (r() - 0.5) * 30, c = x + (r() - 0.5) * 40;
    st += `<path d="M${b} 205 C${c} ${top + 70} ${x + (r() - 0.5) * 20} ${top + 40} ${x} ${top}" stroke="#f7f4e6" stroke-width="4.2" fill="none" stroke-linecap="round"/><ellipse cx="${x}" cy="${top - 6}" rx="10" ry="8" fill="#f2c230" transform="rotate(${(r() - 0.5) * 40} ${x} ${top - 6})"/><ellipse cx="${x - 3}" cy="${top - 9}" rx="3.5" ry="2.2" fill="#fbe58f"/>`;
  }
  $("#pot").innerHTML = `<ellipse cx="240" cy="338" rx="190" ry="16" fill="#0d2a18"/><g class="sway">${st}</g>
 <path d="M110 200 H370 L340 330 H140 Z" fill="#4a2f1f"/><path d="M110 200 H370 L362 236 H118 Z" fill="#5e3c27"/><path d="M140 330 L118 236 H140 L158 330Z" fill="#ffffff14"/>
 <ellipse cx="240" cy="200" rx="132" ry="16" fill="#6b4630"/><ellipse cx="240" cy="200" rx="118" ry="11" fill="#2a1a10"/>
 <path d="M60 210 C90 170 120 196 112 214 C130 260 90 300 70 290 Z" fill="#0f0f0f" opacity=".85"/><path d="M60 210 C80 200 100 204 112 214" stroke="#333" stroke-width="2" fill="none"/>
 <g fill="#8ec5ff" opacity=".8"><path d="M400 120 q6 10 0 14 q-6 -4 0 -14Z"/><path d="M420 160 q5 8 0 11 q-5 -3 0 -11Z"/><path d="M390 180 q4 7 0 10 q-4 -3 0 -10Z"/></g>`;
}

function cardHTML(p) {
  const q = cart[p.id] || 0;
  return `<article class="card"><div class="pic">${p.tag ? `<span class="tag">${esc(p.tag)}</span>` : ""}<svg viewBox="0 0 150 130">${[0, 1, 2, 3, 4].map((i) => `<use href="#${p.kind}" x="${18 + i * 22}" y="${(i % 2) * 8}" width="30" height="120"/>`).join("")}</svg></div>
 <div class="body"><h3>${esc(p.name)}</h3><p>${esc(p.desc)}</p><div class="row" style="margin-top:auto;padding-top:8px"><div class="price">${won(p.price)}</div>
 ${q ? `<div class="qty"><button type="button" data-d="-1" data-id="${esc(p.id)}" aria-label="빼기">−</button><span>${q}</span><button type="button" data-d="1" data-id="${esc(p.id)}" aria-label="더하기">+</button></div>` : `<button class="btn" type="button" data-d="1" data-id="${esc(p.id)}">담기</button>`}</div></div></article>`;
}

function render() {
  if (metaOk) {
    $("#grid").innerHTML = products.filter((p) => filter === "all" || p.group === filter).map(cardHTML).join("") || '<div class="empty">보여줄 상품이 없어요.</div>';
  }
  const n = Object.values(cart).reduce((a, b) => a + b, 0);
  $("#cartN").textContent = n;
  if (!$("#drawer").classList.contains("on") || !$("#cartBody").querySelector(".ok")) renderCart();
  ls.set("asak-cart", cart);
}

function add(id, d) {
  if (!products.find((p) => p.id === id)) return false;
  cart[id] = Math.max(0, (cart[id] || 0) + d);
  if (!cart[id]) delete cart[id];
  render();
  return true;
}

function totals() {
  const sub = Object.entries(cart).reduce((a, [id, q]) => {
    const p = products.find((x) => x.id === id);
    return a + (p ? p.price * q : 0);
  }, 0);
  const ship = sub === 0 || sub >= freeShip ? 0 : shipFee;
  return { sub, ship, total: sub + ship };
}

function renderCart(done) {
  const b = $("#cartBody");
  const items = Object.entries(cart);
  if (done) {
    b.innerHTML = `<div class="ok"><b>주문이 접수됐어요.</b><br>주문번호 ${esc(done.id)}<br>${esc(String(done.at || "").slice(0, 10))} · ${won(done.total)}<br>결제 안내는 연락처로 보내드립니다.</div>`;
    return;
  }
  if (!items.length) {
    b.innerHTML = '<div class="empty">장바구니가 비어 있어요.<br>콩나물 한 봉지 어떠세요?</div>';
    return;
  }
  const t = totals();
  b.innerHTML = items.map(([id, q]) => {
    const p = products.find((x) => x.id === id);
    if (!p) return "";
    return `<div class="ci"><div><b>${esc(p.name)}</b><br><span style="color:var(--muted)">${won(p.price)} × ${q}</span></div><div class="qty"><button type="button" data-d="-1" data-id="${esc(id)}" aria-label="빼기">−</button><span>${q}</span><button type="button" data-d="1" data-id="${esc(id)}" aria-label="더하기">+</button></div></div>`;
  }).join("") +
    `<div class="sum"><div><span>상품 금액</span><b>${won(t.sub)}</b></div><div><span>배송비</span><b>${t.ship ? won(t.ship) : "무료"}</b></div><div style="font-size:18px"><span>합계</span><b>${won(t.total)}</b></div>${t.ship ? `<small style="color:var(--muted)">${won(freeShip - t.sub)} 더 담으면 무료배송</small>` : ""}</div>
 <form id="orderForm"><label>받는 분<input id="oName" required autocomplete="name"></label><label>연락처<input id="oPhone" required inputmode="tel" autocomplete="tel" placeholder="010-0000-0000"></label>
 <label>주소<input id="oAddr" required autocomplete="street-address"></label><label>받을 날짜<input id="oDate" type="date" required></label><label>요청사항<textarea id="oMemo" rows="2" placeholder="문 앞에 놓아 주세요 등"></textarea></label><button class="btn y" type="submit">주문하기</button></form>`;
  const d = new Date();
  d.setDate(d.getDate() + 1);
  const iso = (date) => {
    const z = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return z.toISOString().slice(0, 10);
  };
  $("#oDate").value = iso(d);
  $("#oDate").min = iso(new Date());
  const saved = ls.get("asak-me", {});
  ["oName", "oPhone", "oAddr"].forEach((k) => { if (saved[k]) $("#" + k).value = saved[k]; });
}

function alertBox(msg) {
  $("#cartBody").insertAdjacentHTML("afterbegin", `<div class="empty" style="margin-bottom:12px">${esc(msg)}</div>`);
}

async function placeOrder(e) {
  e.preventDefault();
  const items = Object.entries(cart).map(([id, qty]) => ({ id, qty }));
  if (!items.length) return;
  const button = e.target.querySelector("button");
  if (button) button.disabled = true;
  const phone = $("#oPhone").value.trim();
  const name = $("#oName").value.trim();
  const addr = $("#oAddr").value.trim();
  try {
    const done = await api("/api/orders", {
      method: "POST",
      body: {
        name, phone, addr,
        date: $("#oDate").value,
        memo: $("#oMemo").value.trim(),
        items,
        client_token: clientToken,
      },
    });
    ls.set("asak-me", { oName: name, oPhone: phone, oAddr: addr });
    cart = {};
    render();
    renderCart(done);
    mineMode = { type: "token" };
    loadMine();
  } catch (err) {
    alertBox(err.message);
    if (button) button.disabled = false;
  }
}

async function loadMine() {
  const box = $("#mineBox");
  const query = mineMode.type === "phone"
    ? "/api/orders?phone=" + encodeURIComponent(mineMode.phone)
    : "/api/orders?token=" + encodeURIComponent(clientToken);
  try {
    const data = await api(query);
    const list = data.orders || [];
    if (!list.length) {
      box.innerHTML = '<div class="empty">아직 주문 내역이 없어요.</div>';
      return;
    }
    box.innerHTML = `<table class="stack"><thead><tr><th>주문번호</th><th>상품</th><th>받는 날</th><th>금액</th><th>상태</th></tr></thead><tbody>${list.map((o) => `<tr><td>${esc(o.id)}</td><td>${esc((o.items || []).map((i) => i.name + " ×" + i.qty).join(", "))}</td><td>${esc(o.date)}</td><td class="n">${won(+o.total || 0)}</td><td><span class="pill">${esc(o.status)}</span></td></tr>`).join("")}</tbody></table>`;
  } catch (err) {
    box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}

function showAdmin(on) {
  $("#adminLogin").hidden = on;
  $("#adminApp").hidden = !on;
}
function showBids(on) {
  $("#bidLogin").hidden = on;
  $("#bidApp").hidden = !on;
}

async function login(password, msgEl) {
  try {
    const data = await api("/api/admin/login", { method: "POST", body: { password } });
    adminToken = data.token;
    sessionStorage.setItem("asak-admin", adminToken);
    msgEl.textContent = "";
    route();
  } catch (err) {
    msgEl.textContent = err.message;
  }
}

function logout() {
  adminToken = "";
  sessionStorage.removeItem("asak-admin");
  showAdmin(false);
  showBids(false);
  route();
}

function dropAuth(err, msgEl) {
  if (err.status === 401 || err.status === 503) {
    adminToken = "";
    sessionStorage.removeItem("asak-admin");
    if (msgEl && err.status === 503) msgEl.textContent = err.message;
    return true;
  }
  return false;
}

async function loadAdmin() {
  if (!adminToken) { showAdmin(false); return; }
  try {
    const [orders, inquiries] = await Promise.all([
      api("/api/admin/orders", { auth: true }),
      api("/api/admin/inquiries", { auth: true }),
    ]);
    showAdmin(true);
    const list = orders.orders || [];
    $("#admOrders").innerHTML = list.length ? `<table class="stack"><thead><tr><th>주문번호</th><th>고객</th><th>상품</th><th>받는 날</th><th>금액</th><th>상태</th></tr></thead><tbody>${list.map((o) => `<tr><td>${esc(o.id)}<br><small style="color:var(--muted)">${esc(String(o.at || "").slice(0, 16).replace("T", " "))}</small></td><td>${esc(o.name)}<br>${esc(o.phone)}<br><small>${esc(o.addr)}</small>${o.memo ? `<br><small>“${esc(o.memo)}”</small>` : ""}</td><td>${esc((o.items || []).map((i) => i.name + " ×" + i.qty).join(", "))}</td><td>${esc(o.date)}</td><td class="n">${won(+o.total || 0)}</td><td><select data-id="${esc(o.id)}" aria-label="상태">${ORDER_STATUS.map((s) => `<option${s === o.status ? " selected" : ""}>${s}</option>`).join("")}</select></td></tr>`).join("")}</tbody></table>` : '<div class="empty">아직 주문이 없어요.</div>';
    const qs = inquiries.inquiries || [];
    $("#admInq").innerHTML = qs.length ? `<table class="stack"><thead><tr><th>접수번호</th><th>유형</th><th>내용</th><th>연락처</th></tr></thead><tbody>${qs.map((q) => `<tr><td>${esc(q.id)}<br><small style="color:var(--muted)">${esc(String(q.created_at || "").slice(0, 16).replace("T", " "))}</small></td><td><span class="pill">${esc(q.category)}</span></td><td>${esc(q.summary)}</td><td>${esc(q.contact || "-")}</td></tr>`).join("")}</tbody></table>` : '<div class="empty">접수된 문의가 없어요.</div>';
  } catch (err) {
    if (dropAuth(err, $("#adminLoginMsg"))) { showAdmin(false); return; }
    $("#admOrders").innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}

function prettyWhen(d) {
  if (!d) return "미상";
  return String(d).replace("T", " ").slice(0, 16);
}

function dday(d) {
  if (!d) return "";
  const t = Math.ceil((new Date(d) - new Date()) / 864e5);
  if (Number.isNaN(t)) return "";
  if (t < 0) return "마감";
  if (t === 0) return "D-day";
  return "D-" + t;
}

function visibleBids() {
  const q = $("#bidQ").value.trim();
  return bids.filter((b) => {
    if (bidScope === "open") {
      if (["포기", "낙찰", "유찰"].includes(b.status)) return false;
      if (dday(b.deadline) === "마감") return false;
    } else if (bidScope !== "all" && b.status !== bidScope) return false;
    if (!q) return true;
    return [b.title, b.org, b.item, b.region, b.notice_no, b.keyword, b.ntce_instt].join(" ").includes(q);
  }).sort((a, b) => (a.deadline || "9").localeCompare(b.deadline || "9"));
}

function renderBids() {
  const list = visibleBids();
  $("#bidList").innerHTML = list.length ? `<table class="stack"><thead><tr><th>마감</th><th>발주기관</th><th>품목·수량</th><th>예정가격</th><th>적합도</th><th>상태</th></tr></thead><tbody>${list.map((b) => {
    const dd = dday(b.deadline);
    const link = /^https?:\/\//.test(b.link || "") ? `<br><a href="${esc(b.link)}" target="_blank" rel="noopener">공고 보기</a>` : "";
    const source = b.source === "g2b" ? "자동수집" : "직접입력";
    return `<tr><td><span class="dd${/^D-[0-3]$|D-day/.test(dd) ? " hot" : ""}">${esc(dd)}</span><br><small>${esc(prettyWhen(b.deadline))}</small></td><td>${esc(b.org || "-")}<br><small style="color:var(--muted)">${esc(b.title)}</small><br><small>${esc(b.notice_no)} · ${esc(source)}${b.category ? " · " + esc(b.category) : ""}${b.region ? " · " + esc(b.region) : ""}</small>${link}</td><td>${esc(b.item || "-")}<br><small>${esc(b.qty || "")}${b.delivery ? " · " + esc(b.delivery) : ""}</small></td><td class="n">${esc(b.price || "-")}</td><td><b>${esc(b.fit)}</b>/5<br><small style="color:var(--muted)">${esc(b.note || "")}</small></td><td><select data-b="${esc(b.notice_no)}" aria-label="입찰 상태">${BID_STATUS.map((s) => `<option${s === b.status ? " selected" : ""}>${s}</option>`).join("")}</select></td></tr>`;
  }).join("")}</tbody></table>` : '<div class="empty">이 조건의 입찰 공고가 없어요. 위에서 직접 입력하거나, 수집 명령이 돌아가면 여기에 쌓입니다.</div>';
}

function collectLine(data) {
  if (!data.last_collect_at) return "아직 자동 수집 기록이 없어요. 서버의 수집 명령이 실행되면 여기에 시간이 표시됩니다.";
  const when = String(data.last_collect_at).replace("T", " ").slice(0, 16);
  const ok = data.last_collect_ok === "1" ? "성공" : "실패";
  return `마지막 수집 ${when} · ${ok} · ${data.last_collect_summary || ""}`;
}

async function loadBids() {
  if (!adminToken) { showBids(false); return; }
  try {
    const data = await api("/api/admin/bids", { auth: true });
    showBids(true);
    bids = data.bids || [];
    aiEnabled = !!data.ai_enabled;
    $("#collectLine").textContent = collectLine(data);
    if (document.activeElement !== $("#extraKw")) $("#extraKw").value = data.extra_keywords || "";
    $("#aiBid").hidden = !aiEnabled;
    $("#noAiBid").hidden = aiEnabled;
    renderBids();
  } catch (err) {
    if (dropAuth(err, $("#bidLoginMsg"))) { showBids(false); return; }
    $("#bidList").innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}

function bubble(cls, text) {
  const d = document.createElement("div");
  d.className = "m " + cls;
  d.textContent = text;
  $("#log").append(d);
  $("#log").scrollTop = 1e9;
  return d;
}

async function ask(text) {
  if (busy || !text.trim()) return;
  busy = true;
  bubble("u", text);
  const history = hist.slice();
  const out = bubble("b", "…");
  try {
    const saved = ls.get("asak-me", {});
    const data = await api("/api/chat", {
      method: "POST",
      body: { message: text, history, client_token: clientToken, phone: saved.oPhone || "" },
    });
    out.textContent = data.reply || "답변을 받지 못했어요.";
    hist.push({ role: "user", content: text }, { role: "assistant", content: out.textContent });
    if (hist.length > 20) hist = hist.slice(-20);
    for (const action of data.actions || []) {
      if (action.type === "add_to_cart") add(action.id, Number(action.qty) || 1);
    }
  } catch (err) {
    out.textContent = err.message;
  }
  busy = false;
}

function openChat() {
  $("#chat").classList.add("on");
  $("#fab").style.display = "none";
  if (!$("#log").children.length) {
    bubble("b", aiEnabled
      ? "안녕하세요, 아삭농원 상담원 아삭이예요. 상품 추천, 보관법, 주문 상태, 식당 대량주문까지 편하게 물어보세요."
      : "안녕하세요, 아삭농원이에요. 지금은 AI 상담이 꺼져 있어 메시지를 문의로 접수합니다. 연락처를 함께 적어 주시면 좋아요.");
  }
  $("#chatIn").focus();
}
function closeChat() {
  $("#chat").classList.remove("on");
  $("#fab").style.display = "";
}
function openCart() { renderCart(); $("#drawer").classList.add("on"); $("#scrim").classList.add("on"); }
function closeCart() { $("#drawer").classList.remove("on"); $("#scrim").classList.remove("on"); }

$("#chips").innerHTML = ["콩나물국 2인분이면 뭘 사요?", "숙주 보관법", "내 주문 어디쯤?", "식당 정기배송 문의", "반품하고 싶어요"].map((c) => `<button type="button">${esc(c)}</button>`).join("");

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-d]");
  if (b) add(b.dataset.id, +b.dataset.d);
});
$("#shop .tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  filter = b.dataset.f;
  document.querySelectorAll("#shop .tabs button").forEach((x) => x.setAttribute("aria-pressed", x === b));
  render();
});
$("#openCart").onclick = openCart;
$("#closeCart").onclick = closeCart;
$("#scrim").onclick = closeCart;
$("#cartBody").addEventListener("submit", placeOrder);
$("#fab").onclick = openChat;
$("#heroChat").onclick = openChat;
$("#closeChat").onclick = closeChat;
$("#chatForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = $("#chatIn").value;
  $("#chatIn").value = "";
  ask(v);
});
$("#chips").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b) ask(b.textContent);
});
$("#reloadMine").onclick = loadMine;
$("#mineForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const phone = $("#minePhone").value.trim();
  if (!phone) { mineMode = { type: "token" }; }
  else mineMode = { type: "phone", phone };
  loadMine();
});
$("#adminLogin").addEventListener("submit", (e) => {
  e.preventDefault();
  login($("#adminPw").value, $("#adminLoginMsg"));
});
$("#bidLogin").addEventListener("submit", (e) => {
  e.preventDefault();
  login($("#bidPw").value, $("#bidLoginMsg"));
});
$("#adminOut").onclick = logout;
$("#bidOut").onclick = logout;
$("#admOrders").addEventListener("change", async (e) => {
  const s = e.target.closest("select");
  if (!s) return;
  try {
    await api("/api/admin/orders/" + encodeURIComponent(s.dataset.id), { method: "PATCH", auth: true, body: { status: s.value } });
  } catch (err) {
    s.insertAdjacentText("afterend", " 저장 실패");
  }
});
$("#aiSum").onclick = async () => {
  const o = $("#aiOut");
  o.hidden = false;
  o.textContent = "정리하는 중…";
  try {
    const data = await api("/api/admin/summary", { method: "POST", auth: true, body: {} });
    o.textContent = data.text;
  } catch (err) {
    o.textContent = err.message;
  }
};
$("#bidTabs").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  bidScope = b.dataset.s;
  document.querySelectorAll("#bidTabs button").forEach((x) => x.setAttribute("aria-pressed", x === b));
  renderBids();
});
$("#bidQ").addEventListener("input", renderBids);
$("#reloadBids").onclick = loadBids;
$("#saveKw").onclick = async () => {
  try {
    await api("/api/admin/keywords", { method: "PUT", auth: true, body: { extra_keywords: $("#extraKw").value } });
    $("#kwMsg").textContent = "저장했어요. 다음 수집부터 반영됩니다.";
  } catch (err) {
    $("#kwMsg").textContent = err.message;
  }
};
$("#bidParse").onclick = async () => {
  const text = $("#bidIn").value.trim();
  const m = $("#bidMsg");
  if (!text) { m.textContent = "공고문을 먼저 붙여넣어 주세요."; return; }
  m.textContent = "AI가 공고를 읽는 중…";
  try {
    const data = await api("/api/admin/bids/parse", { method: "POST", auth: true, body: { text } });
    $("#bidIn").value = "";
    m.textContent = "저장했어요: " + (data.bid.org || data.bid.title || "공고");
    await loadBids();
  } catch (err) {
    m.textContent = err.message;
  }
};
$("#bidForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("#bidFormMsg");
  msg.textContent = "저장하는 중…";
  try {
    const data = await api("/api/admin/bids", {
      method: "POST",
      auth: true,
      body: {
        title: $("#bTitle").value.trim(),
        org: $("#bOrg").value.trim(),
        item: $("#bItem").value.trim(),
        qty: $("#bQty").value.trim(),
        deadline: $("#bDeadline").value,
        price: $("#bPrice").value.trim(),
        region: $("#bRegion").value.trim(),
        link: $("#bLink").value.trim(),
        notice_no: $("#bNo").value.trim(),
        delivery: $("#bDelivery").value.trim(),
        note: $("#bNote").value.trim(),
      },
    });
    $("#bidForm").reset();
    msg.textContent = (data.action === "updated" ? "같은 공고번호라 내용을 갱신했어요: " : "저장했어요: ") + (data.bid.org || data.bid.title || "공고");
    await loadBids();
  } catch (err) {
    msg.textContent = err.message;
  }
});
$("#bidList").addEventListener("change", async (e) => {
  const s = e.target.closest("select");
  if (!s) return;
  const b = bids.find((x) => x.notice_no === s.dataset.b);
  if (b) b.status = s.value;
  try {
    await api("/api/admin/bids/" + encodeURIComponent(s.dataset.b), { method: "PATCH", auth: true, body: { status: s.value } });
  } catch (err) {
    s.insertAdjacentText("afterend", " 저장 실패");
  }
});

function route() {
  const h = location.hash;
  $("#admin").classList.toggle("on", h === "#admin");
  $("#bids").classList.toggle("on", h === "#bids");
  if (h === "#admin") loadAdmin();
  if (h === "#bids") loadBids();
}
window.addEventListener("hashchange", route);
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  closeCart();
  closeChat();
});

async function boot() {
  try {
    const meta = await api("/api/meta");
    products = meta.products || [];
    freeShip = meta.free_shipping || freeShip;
    shipFee = meta.shipping_fee ?? shipFee;
    aiEnabled = !!meta.ai_enabled;
    metaOk = true;
    if (!aiEnabled) $("#chatRole").textContent = "문의 접수 · 담당자가 확인해요";
  } catch (e) {
    $("#grid").innerHTML = '<div class="empty">상품을 불러오지 못했어요. 새로고침해 주세요.</div>';
  }
  render();
  const saved = ls.get("asak-me", {});
  if (saved.oPhone) $("#minePhone").value = saved.oPhone;
  loadMine();
  route();
}
boot();
}
