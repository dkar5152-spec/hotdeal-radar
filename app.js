/* 핫딜레이더 — data/deals.json 을 읽어 딜 목록을 그립니다.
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
  category: document.getElementById("category"),
  sort: document.getElementById("sort"),
  resultCount: document.getElementById("resultCount"),
  statTotal: document.getElementById("statTotal"),
  statFresh: document.getElementById("statFresh"),
  statUpdated: document.getElementById("statUpdated"),
  live: document.getElementById("liveStatus"),
  liveText: document.getElementById("liveText"),
  reload: document.getElementById("reload"),
  themeToggle: document.getElementById("themeToggle"),
  resetFilters: document.getElementById("resetFilters"),
  retry: document.getElementById("retry"),
  goldboxSection: document.getElementById("goldboxSection"),
  goldboxTrack: document.getElementById("goldboxTrack"),
  goldboxCount: document.getElementById("goldboxCount"),
};

const state = {
  deals: [],
  meta: null,
  group: "all",      // all | coupang | naver | other | shop:<이름>
  category: "all",
  query: "",
  sort: "new",
};

/* ── 테마 (기본은 화이트, 선택은 저장) ────── */
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", theme === "light" ? "#ffffff" : "#131417");
  try { localStorage.setItem("hotdeal:theme", theme); } catch (_) {}
}

function initTheme() {
  let saved = null;
  try { saved = localStorage.getItem("hotdeal:theme"); } catch (_) {}
  applyTheme(saved === "dark" ? "dark" : "light");
}

el.themeToggle.addEventListener("click", () => {
  const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  applyTheme(next);
});

/* ── 도우미 ───────────────────────────────── */
const escapeHtml = (text = "") =>
  String(text).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));

const THUMB_PLACEHOLDER =
  '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3.5 4.5A1.5 1.5 0 0 1 5 3h10a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 15 17H5a1.5 1.5 0 0 1-1.5-1.5v-11Zm2 .5v7.2l2.6-2.6 2.1 2.1 3-3 2.3 2.3V5H5.5Z"/></svg>';

function formatPrice(deal) {
  if (!deal.price) return { text: "가격 정보 없음", cls: "none" };
  if (deal.currency === "USD") {
    const digits = Number.isInteger(deal.price) ? 0 : 2;
    return {
      text: "$" + deal.price.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: 2 }),
      cls: "usd",
    };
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

function shopBadge(deal) {
  const cls = deal.shop_group === "coupang" ? "badge coupang"
    : deal.shop_group === "naver" ? "badge naver" : "badge";
  return `<span class="${cls}">${escapeHtml(deal.shop || "기타")}</span>`;
}

function fmtTimeLabel(iso) {
  if (!iso) return "–";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "–";
  return date.toLocaleString("ko-KR", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

/* ── 쿠팡 골드박스 줄 ─────────────────────── */
function goldboxCardHtml(deal) {
  const price = formatPrice(deal);
  const href = deal.affiliate_url || deal.url;
  const tags = deal.tags || [];
  const rocket = tags.includes("로켓배송") ? '<span class="gcard-badge rocket">로켓배송</span>' : "";
  const category = deal.category && deal.category !== "로켓배송"
    ? `<span class="gcard-badge">${escapeHtml(deal.category)}</span>` : "";
  // 이미지가 없거나 깨지면 뒤에 깔린 회색 면이 그대로 보인다(별도 아이콘 없이 담백하게).
  const media = `<div class="gcard-noimg"></div>` + (deal.image
    ? `<img src="${escapeHtml(deal.image)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">`
    : "");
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
  el.goldboxCount.textContent = `${rows.length}개`;
  el.goldboxTrack.innerHTML = rows.map(goldboxCardHtml).join("");
}

/* ── 쇼핑몰 탭 ────────────────────────────── */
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

  // 기타 안에서 눈에 띄는 쇼핑몰은 별도 탭으로 (개수 많은 순 4개)
  const extra = [...shops.entries()]
    .filter(([name, n]) => !["쿠팡", "네이버", "기타"].includes(name) && n >= 3)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 4)
    .map(([name, n]) => ({ key: `shop:${name}`, label: name, count: n }));

  el.chips.innerHTML = [...base, ...extra].map((chip) => `
    <button class="tab" role="tab" data-key="${escapeHtml(chip.key)}"
      aria-selected="${state.group === chip.key}">${escapeHtml(chip.label)}<span class="n">${chip.count}</span></button>`).join("");
}

/* ── 카테고리 셀렉트 ──────────────────────── */
const SHIPPING_TAGS = new Set(["로켓배송", "무료배송", "로켓프레시", "쿠팡", "네이버"]);

function buildCategories() {
  const counts = new Map();
  for (const deal of state.deals) {
    for (const tag of deal.tags || []) {
      if (SHIPPING_TAGS.has(tag)) continue;
      counts.set(tag, (counts.get(tag) || 0) + 1);
    }
    const category = (deal.category || "").trim();
    if (category && !SHIPPING_TAGS.has(category) && category.length <= 8) {
      counts.set(category, (counts.get(category) || 0) + 1);
    }
  }
  const options = [...counts.entries()]
    .filter(([, n]) => n >= 3)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 12);

  const keep = state.category;
  el.category.innerHTML = ['<option value="all">전체</option>']
    .concat(options.map(([name, n]) => `<option value="${escapeHtml(name)}">${escapeHtml(name)} (${n})</option>`))
    .join("");
  el.category.value = options.some(([name]) => name === keep) ? keep : "all";
  state.category = el.category.value;
}

el.chips.addEventListener("click", (event) => {
  const chip = event.target.closest(".tab");
  if (!chip) return;
  state.group = chip.dataset.key;
  el.chips.querySelectorAll(".tab").forEach((node) => {
    node.setAttribute("aria-selected", String(node === chip));
  });
  render();
});

el.category.addEventListener("change", () => {
  state.category = el.category.value;
  render();
});

el.sort.addEventListener("change", () => {
  state.sort = el.sort.value;
  render();
});

/* ── 렌더 ─────────────────────────────────── */
function visibleDeals() {
  const query = state.query.trim().toLowerCase();
  const rows = state.deals.filter((deal) => {
    if (state.group === "coupang" && deal.shop_group !== "coupang") return false;
    if (state.group === "naver" && deal.shop_group !== "naver") return false;
    if (state.group === "other" && (deal.shop_group === "coupang" || deal.shop_group === "naver")) return false;
    if (state.group.startsWith("shop:") && deal.shop !== state.group.slice(5)) return false;
    if (state.category !== "all") {
      const tags = deal.tags || [];
      if (!tags.includes(state.category) && (deal.category || "").trim() !== state.category) return false;
    }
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

function dealHtml(deal) {
  const price = formatPrice(deal);
  const isNew = deal.first_seen && Date.now() - new Date(deal.first_seen).getTime() < NEW_WINDOW_MS;

  const tags = (deal.tags || [])
    .filter((tag) => !SHIPPING_TAGS.has(tag) || tag === "로켓배송")
    .slice(0, 2)
    .map((tag) => `<span class="badge tag">${escapeHtml(tag)}</span>`)
    .join("");

  const flags = [];
  if (isNew) flags.push('<span class="badge new">NEW</span>');
  if (deal.sold_out) flags.push('<span class="badge soldout">품절</span>');

  const media = `<div class="deal-thumb">${THUMB_PLACEHOLDER}${deal.image
    ? `<img src="${escapeHtml(deal.image)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">`
    : ""}</div>`;

  // 수익 링크가 있으면 ‘쿠팡에서 보기’가 그 링크로 나간다(행 전체는 원문 게시글).
  const ctaHref = deal.affiliate_url || deal.url;
  const ctaLabel = deal.affiliate_url ? "쿠팡에서 보기" : "게시글 보기";
  const votes = deal.votes > 0 ? `<span class="deal-votes">추천 ${deal.votes}</span>` : "";

  return `
  <li class="deal">
    <div class="deal-inner">
      <a class="deal-hit" href="${escapeHtml(deal.url)}" target="_blank" rel="noopener noreferrer nofollow">
        <span class="sr-only">${escapeHtml(deal.title)}</span>
      </a>
      ${media}
      <div class="deal-body">
        <div class="deal-badges">
          ${shopBadge(deal)}${flags.join("")}${tags}
        </div>
        <p class="deal-title">${escapeHtml(deal.title)}</p>
        <div class="deal-foot">
          <span class="deal-price ${price.cls}">${price.text}</span>
          <span class="deal-meta">${escapeHtml(deal.source_name || deal.source)} · ${timeAgo(deal.posted_at)}</span>
          ${votes}
          <a class="deal-cta" href="${escapeHtml(ctaHref)}" target="_blank" rel="noopener noreferrer nofollow">${ctaLabel}</a>
        </div>
      </div>
    </div>
  </li>`;
}

function render() {
  const rows = visibleDeals();
  el.resultCount.textContent = `핫딜 ${rows.length.toLocaleString("ko-KR")}건`;
  el.list.innerHTML = rows.map(dealHtml).join("");
  el.empty.hidden = rows.length !== 0;
  el.list.hidden = rows.length === 0;
}

/* ── 데이터 ───────────────────────────────── */
function updateStatus(meta) {
  if (!meta) {
    el.live.className = "status fail";
    el.liveText.textContent = "연결 실패";
    return;
  }
  const updated = new Date(meta.generated_at);
  const ageMs = Date.now() - updated.getTime();
  const stale = ageMs > 3 * 60 * 60 * 1000;
  el.live.className = "status" + (stale ? " stale" : "");
  el.liveText.textContent = stale
    ? `마지막 수집 ${timeAgo(meta.generated_at)}`
    : `${timeAgo(meta.generated_at)} 갱신`;

  el.statTotal.textContent = (meta.count ?? meta.deals?.length ?? 0).toLocaleString("ko-KR");
  el.statFresh.textContent = (meta.fresh_24h ?? 0).toLocaleString("ko-KR");
  el.statUpdated.textContent = fmtTimeLabel(meta.generated_at);

  const sources = (meta.sources || []).filter((s) => s.ok).map((s) => s.name);
  if (sources.length) el.live.title = `수집원: ${sources.join(", ")}`;
}

async function load({ silent = false } = {}) {
  if (!silent) {
    el.skeleton.hidden = false;
    el.list.hidden = true;
    el.errorBox.hidden = true;
  }
  try {
    const response = await fetch(`${DATA_URL}?v=${Date.now()}`, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    state.deals = Array.isArray(data.deals) ? data.deals : [];
    state.meta = data;
    buildChips();
    buildCategories();
    render();
    renderGoldbox();
    updateStatus(data);
    el.skeleton.hidden = true;
    el.list.hidden = state.deals.length === 0;
    el.errorBox.hidden = true;
  } catch (error) {
    console.error(error);
    el.skeleton.hidden = true;
    if (state.deals.length === 0) {
      el.list.hidden = true;
      el.empty.hidden = true;
      el.errorBox.hidden = false;
      el.errorText.textContent = `핫딜 데이터를 읽지 못했습니다 (${error.message}). 잠시 후 새로고침해 주세요.`;
      updateStatus(null);
    } else {
      el.live.className = "status fail";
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

el.reload.addEventListener("click", () => load({ silent: false }));
el.retry.addEventListener("click", () => load({ silent: false }));

el.resetFilters.addEventListener("click", () => {
  state.group = "all";
  state.category = "all";
  state.query = "";
  el.search.value = "";
  el.searchClear.hidden = true;
  el.category.value = "all";
  el.chips.querySelectorAll(".tab").forEach((node) => {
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
