/* 핫딜레이더 — data/deals.json 을 읽어 카드 목록을 그립니다.
   상태: data/deals.json?v=<timestamp> 로 캐시를 우회해 매시간 갱신본을 받습니다. */

const DATA_URL = "data/deals.json";
const AUTO_REFRESH_MS = 5 * 60 * 1000; // 5분마다 새 데이터 확인
const NEW_WINDOW_MS = 3 * 60 * 60 * 1000; // 3시간 내 수집 = NEW

const el = {
  list: document.getElementById("list"),
  skeleton: document.getElementById("skeleton"),
  empty: document.getElementById("empty"),
  errorBox: document.getElementById("errorBox"),
  errorText: document.getElementById("errorText"),
  search: document.getElementById("search"),
  searchClear: document.getElementById("searchClear"),
  chips: document.getElementById("chips"),
  sort: document.getElementById("sort"),
  resultCount: document.getElementById("resultCount"),
  statTotal: document.getElementById("statTotal"),
  statFresh: document.getElementById("statFresh"),
  statUpdated: document.getElementById("statUpdated"),
  live: document.getElementById("liveStatus"),
  liveText: document.getElementById("liveText"),
  reload: document.getElementById("reload"),
  themeToggle: document.getElementById("themeToggle"),
  themeIcon: document.getElementById("themeIcon"),
  resetFilters: document.getElementById("resetFilters"),
  retry: document.getElementById("retry"),
  goldboxSection: document.getElementById("goldboxSection"),
  goldboxTrack: document.getElementById("goldboxTrack"),
  goldboxCount: document.getElementById("goldboxCount"),
};

const state = {
  deals: [],
  meta: null,
  group: "all",   // all | coupang | naver | other | shop:<이름>
  query: "",
  sort: "new",
};

/* ── 테마 ─────────────────────────────────── */
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  el.themeIcon.textContent = theme === "light" ? "☀️" : "🌙";
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", theme === "light" ? "#f6f7fb" : "#0b0f14");
  try { localStorage.setItem("hotdeal:theme", theme); } catch (_) {}
}

function initTheme() {
  let saved = null;
  try { saved = localStorage.getItem("hotdeal:theme"); } catch (_) {}
  const prefersLight = window.matchMedia("(prefers-color-scheme: light)").matches;
  applyTheme(saved || (prefersLight ? "light" : "dark"));
}

el.themeToggle.addEventListener("click", () => {
  const next = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
  applyTheme(next);
});

/* ── 도우미 ───────────────────────────────── */
const escapeHtml = (text = "") =>
  String(text).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));

function formatPrice(deal) {
  if (!deal.price) return { text: "가격 정보 없음", cls: "none" };
  if (deal.currency === "USD") {
    const digits = Number.isInteger(deal.price) ? 0 : 2;
    return { text: "$" + deal.price.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: 2 }), cls: "usd" };
  }
  return { text: deal.price.toLocaleString("ko-KR") + "원", cls: "" };
}

function timeAgo(iso, now = Date.now()) {
  if (!iso) return "시간 미상";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "시간 미상";
  const diff = Math.max(0, now - t);
  const min = Math.floor(diff / 60000);
  if (min < 1) return "방금";
  if (min < 60) return `${min}분 전`;
  const hour = Math.floor(min / 60);
  if (hour < 24) return `${hour}시간 전`;
  const day = Math.floor(hour / 24);
  if (day < 7) return `${day}일 전`;
  return new Date(iso).toLocaleDateString("ko-KR", { month: "numeric", day: "numeric" });
}

function shopClass(deal) {
  if (deal.shop_group === "coupang") return "shop coupang";
  if (deal.shop_group === "naver") return "shop naver";
  return "shop";
}

/* 제휴(수익) 링크로 나가는 카드인지 — 쿠팡 파트너스 고지 대상 */
function partnerBadge(deal) {
  if (!deal.affiliate_url) return "";
  return '<span class="flag partner">쿠팡 파트너스</span>';
}

/* ── 쿠팡 골드박스 줄 ─────────────────────── */
function goldboxCardHtml(deal) {
  const price = formatPrice(deal);
  const href = deal.affiliate_url || deal.url;
  const tags = deal.tags || [];
  const rocket = tags.includes("로켓배송") ? '<span class="gcard-badge rocket">로켓배송</span>' : "";
  const category = deal.category ? `<span class="gcard-badge">${escapeHtml(deal.category)}</span>` : "";
  const media = deal.image
    ? `<img src="${escapeHtml(deal.image)}" alt="" loading="lazy" referrerpolicy="no-referrer"
         onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'gcard-noimg',textContent:'🔥'}))">`
    : '<div class="gcard-noimg">🔥</div>';
  return `
  <article class="gcard" role="listitem">
    <a class="gcard-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer nofollow">
      <div class="gcard-media">${media}</div>
      <div class="gcard-body">
        <div class="gcard-badges">${rocket}${category}</div>
        <p class="gcard-title">${escapeHtml(deal.title)}</p>
        <p class="gcard-price ${price.cls}">${price.text}</p>
      </div>
    </a>
  </article>`;
}

function renderGoldbox() {
  const rows = state.deals
    .filter((deal) => deal.is_goldbox)
    .sort((a, b) => (a.goldbox_rank || 99) - (b.goldbox_rank || 99));
  if (!el.goldboxSection || !el.goldboxTrack) return;
  if (!rows.length) {
    el.goldboxSection.hidden = true;
    return;
  }
  el.goldboxSection.hidden = false;
  el.goldboxCount.textContent = `${rows.length}개 · 매시간 갱신`;
  el.goldboxTrack.innerHTML = rows.map(goldboxCardHtml).join("");
}

/* ── 필터 칩 ──────────────────────────────── */
function buildChips() {
  const counts = { all: state.deals.length, coupang: 0, naver: 0 };
  const shops = new Map();
  for (const deal of state.deals) {
    if (deal.shop_group === "coupang") counts.coupang += 1;
    else if (deal.shop_group === "naver") counts.naver += 1;
    shops.set(deal.shop, (shops.get(deal.shop) || 0) + 1);
  }
  const rest = state.deals.length - counts.coupang - counts.naver;

  const base = [
    { key: "all", label: "전체", count: counts.all },
    { key: "coupang", label: "쿠팡", count: counts.coupang },
    { key: "naver", label: "네이버", count: counts.naver },
    { key: "other", label: "기타", count: rest },
  ];

  // 기타 안에서 눈에 띄는 쇼핑몰은 별도 칩으로 (개수 많은 순 5개)
  const extra = [...shops.entries()]
    .filter(([name, n]) => !["쿠팡", "네이버", "기타"].includes(name) && n >= 2)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 5)
    .map(([name, n]) => ({ key: `shop:${name}`, label: name, count: n }));

  el.chips.innerHTML = [...base, ...extra].map((chip) => `
    <button class="chip" role="tab" data-key="${escapeHtml(chip.key)}"
      aria-selected="${state.group === chip.key}">
      ${escapeHtml(chip.label)}<span class="n">${chip.count}</span>
    </button>`).join("");
}

el.chips.addEventListener("click", (event) => {
  const chip = event.target.closest(".chip");
  if (!chip) return;
  state.group = chip.dataset.key;
  document.querySelectorAll(".chip").forEach((node) => {
    node.setAttribute("aria-selected", String(node === chip));
  });
  render();
});

/* ── 렌더 ─────────────────────────────────── */
function visibleDeals() {
  const query = state.query.trim().toLowerCase();
  let rows = state.deals.filter((deal) => {
    if (state.group === "coupang" && deal.shop_group !== "coupang") return false;
    if (state.group === "naver" && deal.shop_group !== "naver") return false;
    if (state.group === "other" && (deal.shop_group === "coupang" || deal.shop_group === "naver")) return false;
    if (state.group.startsWith("shop:") && deal.shop !== state.group.slice(5)) return false;
    if (!query) return true;
    const haystack = [deal.title, deal.shop, deal.source_name, ...(deal.tags || []), deal.category]
      .join(" ").toLowerCase();
    return query.split(/\s+/).every((word) => haystack.includes(word));
  });

  const time = (deal) => new Date(deal.posted_at || deal.first_seen || 0).getTime() || 0;
  if (state.sort === "votes") {
    rows.sort((a, b) => (b.votes || 0) - (a.votes || 0) || time(b) - time(a));
  } else if (state.sort === "price") {
    rows.sort((a, b) => {
      const pa = a.currency === "USD" ? (a.price || 0) * 1400 : (a.price ?? Infinity);
      const pb = b.currency === "USD" ? (b.price || 0) * 1400 : (b.price ?? Infinity);
      return pa - pb || time(b) - time(a);
    });
  } else {
    rows.sort((a, b) => time(b) - time(a));
  }
  return rows;
}

function cardHtml(deal) {
  const price = formatPrice(deal);
  const isNew = deal.first_seen && Date.now() - new Date(deal.first_seen).getTime() < NEW_WINDOW_MS;
  const media = deal.image
    ? `<div class="card-media"><img src="${escapeHtml(deal.image)}" alt="" loading="lazy"
         referrerpolicy="no-referrer" onerror="this.closest('.card-media').classList.add('noimg');this.remove();"></div>`
    : "";

  const flags = [];
  if (isNew) flags.push('<span class="flag">NEW</span>');
  if (deal.sold_out) flags.push('<span class="flag soldout">품절</span>');
  flags.push(partnerBadge(deal));

  const tags = (deal.tags || []).slice(0, 3)
    .map((tag) => `<span class="tag">${escapeHtml(tag)}</span>`).join("");

  const votes = deal.votes > 0 ? `<span class="votes">👍 ${deal.votes}</span><span class="sep">·</span>` : "";

  // 수익 링크가 있으면 ‘쿠팡에서 보기’가 그 링크로 나간다(제목 링크는 원문 게시글).
  const ctaHref = deal.affiliate_url || deal.url;
  const ctaLabel = deal.affiliate_url ? "쿠팡에서 보기 ↗" : "바로가기 ↗";

  return `
  <article class="card">
    ${media}
    <div class="card-body">
      <div class="badges" style="position:static;padding:0;">
        <span class="${shopClass(deal)}">${escapeHtml(deal.shop)}</span>
        ${flags.join("")}
      </div>
      <h2 class="card-title">
        <a href="${escapeHtml(deal.url)}" target="_blank" rel="noopener noreferrer nofollow">${escapeHtml(deal.title)}</a>
      </h2>
      <div class="price-row">
        <span class="price ${price.cls}">${price.text}</span>
      </div>
      ${tags ? `<div class="tags">${tags}</div>` : ""}
      <div class="card-meta">
        ${votes}
        <span>${escapeHtml(deal.source_name || deal.source)}</span>
        <span class="sep">·</span>
        <span>${timeAgo(deal.posted_at)}</span>
      </div>
      <div class="card-foot">
        <a class="buy${deal.affiliate_url ? " partner" : ""}" href="${escapeHtml(ctaHref)}" target="_blank" rel="noopener noreferrer nofollow">${ctaLabel}</a>
      </div>
    </div>
  </article>`;
}

function render() {
  const rows = visibleDeals();
  el.resultCount.textContent = `핫딜 ${rows.length.toLocaleString("ko-KR")}건`;
  el.list.innerHTML = rows.map(cardHtml).join("");
  el.empty.hidden = rows.length !== 0;
  el.list.hidden = rows.length === 0;
}

/* ── 데이터 ───────────────────────────────── */
function updateStatus(meta, ok = true) {
  if (!meta) {
    el.live.className = "live fail";
    el.liveText.textContent = "연결 실패";
    return;
  }
  const updated = new Date(meta.generated_at);
  const ageMs = Date.now() - updated.getTime();
  const stale = ageMs > 3 * 60 * 60 * 1000;
  el.live.className = "live" + (stale ? " stale" : "");
  el.liveText.textContent = stale
    ? `마지막 수집 ${timeAgo(meta.generated_at)}`
    : `실시간 · ${timeAgo(meta.generated_at)} 갱신`;

  el.statTotal.textContent = (meta.count ?? meta.deals?.length ?? 0).toLocaleString("ko-KR");
  el.statFresh.textContent = (meta.fresh_24h ?? 0).toLocaleString("ko-KR");
  el.statUpdated.textContent = updated.toLocaleString("ko-KR", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
  const sources = (meta.sources || []).filter((s) => s.ok).map((s) => s.name);
  if (sources.length) {
    document.getElementById("refreshLabel").textContent = "매시간";
    const coupang = meta.coupang && meta.coupang.enabled
      ? ` · 쿠팡 파트너스 링크 ${(meta.coupang.affiliate_links ?? 0).toLocaleString("ko-KR")}건`
      : "";
    el.live.title = `수집원: ${sources.join(", ")}${coupang}`;
  }
}

async function load({ silent = false } = {}) {
  if (!silent) {
    el.skeleton.hidden = false;
    el.errorBox.hidden = true;
  }
  try {
    const response = await fetch(`${DATA_URL}?v=${Date.now()}`, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    state.deals = Array.isArray(data.deals) ? data.deals : [];
    state.meta = data;
    buildChips();
    render();
    renderGoldbox();
    updateStatus(data);
    el.skeleton.hidden = true;
    el.errorBox.hidden = true;
  } catch (error) {
    console.error(error);
    el.skeleton.hidden = true;
    if (state.deals.length === 0) {
      el.list.hidden = true;
      el.empty.hidden = true;
      el.errorBox.hidden = false;
      el.errorText.textContent = `deals.json 을 읽지 못했습니다 (${error.message}). GitHub Actions가 아직 한 번도 돌지 않았다면 데이터가 비어 있을 수 있습니다.`;
      updateStatus(null, false);
    } else {
      el.live.className = "live fail";
      el.liveText.textContent = "새로고침 실패";
    }
  }
}

/* ── 이벤트 ───────────────────────────────── */
let searchTimer = null;
el.search.addEventListener("input", () => {
  el.searchClear.hidden = !el.search.value;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.query = el.search.value;
    render();
  }, 120);
});

el.searchClear.addEventListener("click", () => {
  el.search.value = "";
  el.searchClear.hidden = true;
  state.query = "";
  render();
  el.search.focus();
});

el.sort.addEventListener("change", () => {
  state.sort = el.sort.value;
  render();
});

el.reload.addEventListener("click", () => load({ silent: false }));
el.retry.addEventListener("click", () => load({ silent: false }));

el.resetFilters.addEventListener("click", () => {
  state.group = "all";
  state.query = "";
  el.search.value = "";
  el.searchClear.hidden = true;
  document.querySelectorAll(".chip").forEach((node) => {
    node.setAttribute("aria-selected", String(node.dataset.key === "all"));
  });
  render();
});

document.addEventListener("keydown", (event) => {
  if (event.key === "/" && document.activeElement !== el.search) {
    event.preventDefault();
    el.search.focus();
  }
});

/* ── 시작 ─────────────────────────────────── */
initTheme();
load();
setInterval(() => load({ silent: true }), AUTO_REFRESH_MS);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") load({ silent: true });
});
