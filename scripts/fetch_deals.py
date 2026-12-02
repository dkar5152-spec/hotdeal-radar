#!/usr/bin/env python3
"""
핫딜레이더(Hotdeal Radar) - 핫딜 수집 스크립트
================================================

공개된 한국 핫딜 게시판에서 최신 딜을 모아 `data/deals.json` 으로 저장합니다.

수집원 (2026-12 기준 접근 확인)
  1. 뽐뿌 RSS  - https://www.ppomppu.co.kr/rss.php?id=<게시판>
     · ppomppu  : 뽐뿌게시판(종합)
     · pmarket  : 쇼핑뽐뿌
     · ppomppu4 : 해외뽐뿌
  2. 클리앙 알뜰구매 - https://www.clien.net/service/board/jirum

설계 원칙
  · 서버비 0원: 이 스크립트를 GitHub Actions가 매시간 실행하고 결과 JSON만 커밋합니다.
  · 비밀정보 없음: API 키/계정 정보는 이 저장소에 두지 않습니다. (2단계에서 Actions Secrets 사용)
  · 예의 있는 수집: 요청 사이 지연, 짧은 타임아웃, 실패 시 기존 데이터 보존.
  · 한 수집원이 막히거나 구조가 바뀌어도 나머지로 계속 동작합니다.

사용법
  python scripts/fetch_deals.py            # 수집 후 data/deals.json 갱신
  python scripts/fetch_deals.py --dry-run  # 파일을 쓰지 않고 결과만 출력
  python scripts/fetch_deals.py --only clien -v
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "data" / "deals.json"

KST = timezone(timedelta(hours=9))
REPO_URL = "https://github.com/dkar5152-spec/hotdeal-radar"
USER_AGENT = f"Mozilla/5.0 (compatible; HotdealRadar/0.1; +{REPO_URL})"

REQUEST_TIMEOUT = 20
RETRIES = 2
DELAY_BETWEEN_REQUESTS = 1.5  # 초
MAX_AGE_DAYS = 7              # 이보다 오래된 딜은 보관하지 않음
MAX_DEALS = 400               # 데이터 파일 최대 보관 개수
MIN_PRICE_KRW = 100           # 1+1, 2개 같은 숫자를 가격으로 오인하지 않도록 하는 하한

_session = requests.Session()
_session.headers.update(
    {
        "User-Agent": USER_AGENT,
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
)


# ---------------------------------------------------------------------------
# 쇼핑몰 분류
# ---------------------------------------------------------------------------
# (정규식, 화면에 보일 이름, 그룹)  — 위에서부터 먼저 맞는 규칙 사용
SHOP_RULES: list[tuple[str, str, str]] = [
    (r"쿠팡|coupang", "쿠팡", "coupang"),
    (r"네이버|naver|스마트스토어", "네이버", "naver"),
    (r"지마켓|g마켓|gmarket|G9", "지마켓", "other"),
    (r"11번가|11st", "11번가", "other"),
    (r"롯데온|롯데마트|롯데홈쇼핑", "롯데온", "other"),
    (r"SSG|쓱닷컴|이마트|emart", "SSG/이마트", "other"),
    (r"알리|aliexpress|AliExpress", "알리익스프레스", "other"),
    (r"아마존|amazon|Amazon", "아마존", "other"),
    (r"테무|temu|Temu", "테무", "other"),
    (r"무신사|musinsa", "무신사", "other"),
    (r"올리브영|oliveyoung", "올리브영", "other"),
    (r"컬리|kurly|마켓컬리", "컬리", "other"),
    (r"오늘의집|ohou", "오늘의집", "other"),
    (r"티몬|tmon", "티몬", "other"),
    (r"위메프|wemakeprice", "위메프", "other"),
    (r"홈플러스|homeplus", "홈플러스", "other"),
    (r"다나와|danawa", "다나와", "other"),
    (r"GOG|gog\.com", "GOG", "other"),
    (r"스팀|steam|Steam", "스팀", "other"),
]

TAG_RULES: list[tuple[str, str]] = [
    (r"일시\s*무료|무료로|가격\s*0원|100%\s*할인|free\b", "무료"),
    (r"게임|스팀|steam|GOG|닌텐도|플스|PS[45]", "게임"),
    (r"노트북|맥북|컴퓨터|CPU|그래픽카드|SSD|모니터|키보드|마우스", "PC/IT"),
    (r"아이폰|아이패드|갤럭시|휴대폰|스마트폰", "모바일"),
    (r"식품|과일|고기|커피|라면|간식|생수|우유|닭가슴살", "식품"),
    (r"화장품|로션|세럼|크림|샴푸|뷰티", "뷰티"),
    (r"운동|헬스|요가|등산|캠핑", "스포츠"),
    (r"가전|세탁기|냉장고|청소기|에어컨|공기청정기", "가전"),
    (r"패션|의류|신발|운동화|가방", "패션"),
    (r"해외직구|배대지|아마존|알리", "해외직구"),
]


def classify_shop(title: str, hint: str = "") -> tuple[str, str]:
    """제목/힌트에서 쇼핑몰 이름과 그룹을 추정한다."""
    haystack = f"{hint} {title}"
    for pattern, name, group in SHOP_RULES:
        if re.search(pattern, haystack, re.IGNORECASE):
            return name, group
    return "기타", "other"


def extract_tags(title: str, category: str = "") -> list[str]:
    haystack = f"{category} {title}"
    tags = [tag for pattern, tag in TAG_RULES if re.search(pattern, haystack, re.IGNORECASE)]
    return tags[:3]


# 가격 추출 ---------------------------------------------------------------
_CUR_UNIT = re.compile(
    r"\$\s?(\d+(?:\.\d+)?)"                       # $349.20
    r"|(\d+(?:\.\d+)?)\s*(?:usd|달러|불)\b",       # 149 usd / 149 달러
    re.IGNORECASE,
)
_MANWON = re.compile(r"(\d+(?:\.\d+)?)\s*만\s*원")          # 85.14만원
_MAN = re.compile(r"(\d+(?:\.\d+)?)\s*만(?![개명원])")       # 26.9만 / 41만원대
_WON = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{3,})\s*원")      # 19,350원
_BARE_IN_PAREN = re.compile(r"[(\[]\s*(\d{1,3}(?:,\d{3})+)\s*(?:/|,)")  # (153,430 / 무료배송)


def extract_price(title: str) -> tuple[int | float | None, str | None]:
    """제목에서 가격을 뽑아 (값, 통화) 로 돌려준다. 통화는 'KRW' 또는 'USD'."""
    m = _MANWON.search(title)
    if m:
        value = int(round(float(m.group(1)) * 10_000))
        if value >= MIN_PRICE_KRW:
            return value, "KRW"

    m = _MAN.search(title)
    if m:
        value = int(round(float(m.group(1)) * 10_000))
        if value >= 10_000:
            return value, "KRW"

    for m in _WON.finditer(title):
        value = int(m.group(1).replace(",", ""))
        if value >= MIN_PRICE_KRW:
            return value, "KRW"

    m = _BARE_IN_PAREN.search(title)
    if m:
        value = int(m.group(1).replace(",", ""))
        if value >= MIN_PRICE_KRW:
            return value, "KRW"

    m = _CUR_UNIT.search(title)
    if m:
        raw = m.group(1) or m.group(2)
        if raw:
            value = round(float(raw), 2)
            if value >= 1:
                return value, "USD"

    return None, None


def strip_shop_prefix(title: str) -> str:
    """'[쿠팡] 제목' 처럼 앞에 붙은 대괄호 머리말을 떼어 표시를 깔끔하게 한다."""
    cleaned = re.sub(r"^\s*(?:\[[^\]]{1,20}\]\s*)+", "", title).strip()
    return cleaned or title.strip()


def parse_price_prefix(title: str) -> str:
    m = re.match(r"^\s*\[([^\]]{1,20})\]", title)
    return m.group(1).strip() if m else ""


# ---------------------------------------------------------------------------
# 공통 도우미
# ---------------------------------------------------------------------------
def deal_id(source: str, url: str) -> str:
    return hashlib.sha1(f"{source}|{url}".encode("utf-8")).hexdigest()[:12]


def to_iso(dt: datetime) -> str:
    return dt.astimezone(KST).isoformat(timespec="seconds")


def parse_rss_date(text: str) -> datetime | None:
    """RSS pubDate 를 파싱한다. (예: 'Wed, 02 Dec 2026 14:27:56 GMT')"""
    text = (text or "").strip()
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S %z", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc if "GMT" in text else KST)
            return dt
        except ValueError:
            continue
    return None


def safe_int(text: str | None) -> int:
    if not text:
        return 0
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        # '23.3 k' 같은 표기
        m = re.match(r"([\d.]+)\s*[kK]", text.strip())
        if m:
            try:
                return int(float(m.group(1)) * 1000)
            except ValueError:
                return 0
        return 0
    return int(digits)


def get(url: str, *, expect: str = "xml") -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            resp = _session.get(url, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 200 and resp.content:
                return resp
            last_error = RuntimeError(f"HTTP {resp.status_code} ({len(resp.content)} bytes)")
        except requests.RequestException as exc:  # 네트워크 오류
            last_error = exc
        if attempt < RETRIES:
            time.sleep(2 + attempt * 2)
    raise RuntimeError(f"{url} 요청 실패: {last_error}")


def make_deal(
    *,
    source: str,
    source_name: str,
    title: str,
    url: str,
    posted_at: datetime | None,
    shop_hint: str = "",
    category: str = "",
    author: str = "",
    votes: int = 0,
    comments: int = 0,
    views: int = 0,
    image: str = "",
    sold_out: bool = False,
    summary: str = "",
) -> dict[str, Any]:
    title = " ".join(title.split())
    shop, group = classify_shop(title, shop_hint)
    price, currency = extract_price(title)
    return {
        "id": deal_id(source, url),
        "title": strip_shop_prefix(title),
        "raw_title": title,
        "url": url,
        "source": source,
        "source_name": source_name,
        "shop": shop,
        "shop_group": group,
        "price": price,
        "currency": currency,
        "category": category,
        "tags": extract_tags(title, category),
        "author": author,
        "votes": votes,
        "comments": comments,
        "views": views,
        "image": image,
        "summary": " ".join(summary.split())[:140],
        "sold_out": sold_out,
        "posted_at": to_iso(posted_at) if posted_at else None,
    }


# ---------------------------------------------------------------------------
# 수집원 1: 뽐뿌 RSS
# ---------------------------------------------------------------------------
PPOMPPU_BOARDS = {
    "ppomppu": "뽐뿌게시판",
    "pmarket": "쇼핑뽐뿌",
    "ppomppu4": "해외뽐뿌",
}


def normalize_url(url: str) -> str:
    """http/https, 추적 파라미터 차이를 정리해 중복을 줄인다."""
    url = url.strip().replace("http://", "https://", 1) if url.startswith("http://") else url.strip()
    url = re.sub(r"[?&](utm_[^=&]+|from|ref|fbclid)=[^&]*", "", url)
    return url.rstrip("&?")


def fetch_ppomppu(board: str) -> list[dict[str, Any]]:
    name = PPOMPPU_BOARDS.get(board, board)
    try:
        resp = get(f"https://www.ppomppu.co.kr/rss.php?id={board}")
    except RuntimeError:
        # https 가 막힌 환경(해외 러너 등)에서는 http 로 한 번 더 시도
        resp = get(f"http://www.ppomppu.co.kr/rss.php?id={board}")
    root = BeautifulSoup(resp.content, "xml")
    if root.find("rss") is None:  # 방어적 처리
        root = BeautifulSoup(resp.text, "html.parser")

    deals: list[dict[str, Any]] = []
    for item in root.find_all("item"):
        title = item.find("title").get_text(strip=True) if item.find("title") else ""
        link = item.find("link").get_text(strip=True) if item.find("link") else ""
        if not title or not link:
            continue

        # hits 는 RSS 확장 필드: [추천|조회|댓글|...] 형태
        votes = comments = views = 0
        hits = item.find("hits")
        if hits and hits.get_text(strip=True):
            parts = re.findall(r"\d+", hits.get_text(strip=True))
            if len(parts) >= 3:
                votes, views, comments = int(parts[0]), int(parts[1]), int(parts[2])
            elif parts:
                views = int(parts[0])

        deals.append(
            make_deal(
                source="ppomppu",
                source_name=f"뽐뿌 · {name}",
                title=title,
                url=normalize_url(link),
                posted_at=parse_rss_date(item.find("pubDate").get_text(strip=True) if item.find("pubDate") else ""),
                shop_hint=parse_price_prefix(title),
                author=(item.find("author").get_text(strip=True) if item.find("author") else ""),
                votes=votes,
                comments=comments,
                views=views,
                summary=(item.find("description").get_text(strip=True) if item.find("description") else ""),
            )
        )
    return deals


# ---------------------------------------------------------------------------
# 수집원 2: 클리앙 알뜰구매
# ---------------------------------------------------------------------------
CLIEN_BOARD = "https://www.clien.net/service/board/jirum"


def fetch_clien(pages: int = 2) -> list[dict[str, Any]]:
    deals: list[dict[str, Any]] = []
    for page in range(pages):
        resp = get(f"{CLIEN_BOARD}?&po={page}")
        soup = BeautifulSoup(resp.text, "html.parser")
        for item in soup.select("div.list_item"):
            classes = item.get("class") or []
            if "notice" in classes or "notice_jirum" in classes:
                continue
            title_link = item.select_one(".list_subject a")
            if not title_link:
                continue
            title = " ".join(title_link.get_text(" ", strip=True).split())
            href = title_link.get("href", "")
            if not title or not href:
                continue

            url = href if href.startswith("http") else f"https://www.clien.net{href.split('#')[0]}"
            category_el = item.select_one(".keyword")
            category = " ".join(category_el.get_text(" ", strip=True).split()) if category_el else ""
            category = re.sub(r"^\d+\s*", "", category).strip()  # 앞에 붙는 추천수 숫자 제거
            sold_out = ("품절" in category) or bool(item.select_one(".sold_out"))

            reply_el = item.select_one(".list_reply")
            comments = safe_int(reply_el.get_text(strip=True)) if reply_el else 0
            votes_el = item.select_one(".list_votes")
            votes = safe_int(votes_el.get_text(strip=True)) if votes_el else 0
            hit_el = item.select_one(".hit")
            views = safe_int(hit_el.get_text(strip=True)) if hit_el else 0
            author_el = item.select_one(".nickname")
            author = " ".join(author_el.get_text(" ", strip=True).split()) if author_el else ""

            stamp_el = item.select_one(".timestamp")
            posted_at = None
            if stamp_el and stamp_el.get_text(strip=True):
                try:
                    posted_at = datetime.strptime(stamp_el.get_text(strip=True), "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
                except ValueError:
                    posted_at = None

            img_el = item.select_one(".list_image img") or item.select_one("img")
            image = img_el.get("src", "") if img_el else ""

            preview_el = item.select_one(".list_preview")
            summary = preview_el.get_text(" ", strip=True) if preview_el else ""

            deals.append(
                make_deal(
                    source="clien",
                    source_name="클리앙 · 알뜰구매",
                    title=title,
                    url=url.split("?")[0],
                    posted_at=posted_at,
                    shop_hint=parse_price_prefix(title),
                    category=category,
                    author=author,
                    votes=votes,
                    comments=comments,
                    views=views,
                    image=image,
                    sold_out=sold_out,
                    summary=summary,
                )
            )
        time.sleep(DELAY_BETWEEN_REQUESTS)
    return deals


# ---------------------------------------------------------------------------
# 병합 및 저장
# ---------------------------------------------------------------------------
def load_existing() -> dict[str, dict[str, Any]]:
    if not DATA_FILE.exists():
        return {}
    try:
        payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return {d["id"]: d for d in payload.get("deals", []) if d.get("id")}


def merge(existing: dict[str, dict[str, Any]], fresh: Iterable[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    cutoff = now - timedelta(days=MAX_AGE_DAYS)
    merged: dict[str, dict[str, Any]] = {}

    for deal in fresh:
        previous = existing.get(deal["id"])
        if previous:
            deal["first_seen"] = previous.get("first_seen", to_iso(now))
            # 이전 값이 더 크면 유지(추천/조회는 시간이 지나면 줄 수 있음)
            for key in ("votes", "comments", "views"):
                deal[key] = max(deal.get(key) or 0, previous.get(key) or 0)
            if not deal.get("price") and previous.get("price"):
                deal["price"] = previous["price"]
                deal["currency"] = previous.get("currency")
            deal["summary"] = deal.get("summary") or previous.get("summary", "")
            deal["image"] = deal.get("image") or previous.get("image", "")
        else:
            deal["first_seen"] = to_iso(now)
        merged[deal["id"]] = deal

    for deal_id_, previous in existing.items():
        if deal_id_ in merged:
            continue
        posted = previous.get("posted_at")
        try:
            posted_dt = datetime.fromisoformat(posted) if posted else None
        except ValueError:
            posted_dt = None
        if posted_dt and posted_dt < cutoff:
            continue  # 오래된 딜은 버린다
        previous.setdefault("first_seen", posted or to_iso(now))
        merged[deal_id_] = previous

    # 목록에 계속 걸려 있는 오래된 글도 이 기간을 넘기면 내린다
    def too_old(deal: dict[str, Any]) -> bool:
        stamp = deal.get("posted_at")
        if not stamp:
            return False
        try:
            return datetime.fromisoformat(stamp) < cutoff
        except ValueError:
            return False

    deals = [d for d in merged.values() if not too_old(d)]

    def sort_key(deal: dict[str, Any]) -> str:
        return deal.get("posted_at") or deal.get("first_seen") or ""

    deals.sort(key=sort_key, reverse=True)
    return deals[:MAX_DEALS]


def build_payload(deals: list[dict[str, Any]], statuses: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    cutoff_24h = now - timedelta(hours=24)
    fresh_24h = 0
    for deal in deals:
        stamp = deal.get("posted_at")
        if not stamp:
            continue
        try:
            if datetime.fromisoformat(stamp).astimezone(KST) >= cutoff_24h:
                fresh_24h += 1
        except ValueError:
            continue

    return {
        "site": "핫딜레이더",
        "version": 1,
        "generated_at": to_iso(now),
        "updated_label": now.astimezone(KST).strftime("%Y-%m-%d %H:%M"),
        "count": len(deals),
        "fresh_24h": fresh_24h,
        "sources": statuses,
        "deals": deals,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="한국 핫딜 게시판에서 최신 딜을 수집합니다.")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 출력")
    parser.add_argument("--limit", type=int, default=0, help="출력할 최대 딜 수(테스트용)")
    parser.add_argument("--only", choices=["ppomppu", "clien"], help="한 수집원만 실행")
    parser.add_argument("--verbose", "-v", action="store_true", help="수집 과정 상세 출력")
    args = parser.parse_args()

    now = datetime.now(KST)
    fresh: list[dict[str, Any]] = []
    statuses: list[dict[str, Any]] = []

    jobs: list[tuple[str, str, Any]] = []
    if args.only in (None, "ppomppu"):
        for board in PPOMPPU_BOARDS:
            jobs.append(("ppomppu", f"뽐뿌 · {PPOMPPU_BOARDS[board]}", lambda b=board: fetch_ppomppu(b)))
    if args.only in (None, "clien"):
        jobs.append(("clien", "클리앙 · 알뜰구매", lambda: fetch_clien(2)))

    for source, label, job in jobs:
        try:
            items = job()
            fresh.extend(items)
            statuses.append({"id": source, "name": label, "ok": True, "fetched": len(items), "error": None})
            print(f"[ok]   {label}: {len(items)}건", file=sys.stderr)
        except Exception as exc:  # 한 수집원 실패가 전체를 막지 않도록
            statuses.append({"id": source, "name": label, "ok": False, "fetched": 0, "error": str(exc)[:200]})
            print(f"[fail] {label}: {exc}", file=sys.stderr)
        time.sleep(DELAY_BETWEEN_REQUESTS)

    if not fresh:
        print("수집된 딜이 없습니다. 기존 데이터를 유지합니다.", file=sys.stderr)
        if DATA_FILE.exists():
            return 0
        return 1

    existing = load_existing()
    deals = merge(existing, fresh, now)
    payload = build_payload(deals, statuses, now)

    print(
        f"총 {payload['count']}건 (24시간 내 {payload['fresh_24h']}건) · "
        f"신규 {sum(1 for d in deals if d.get('first_seen') == to_iso(now))}건",
        file=sys.stderr,
    )

    if args.verbose or args.limit:
        for deal in deals[: args.limit or 10]:
            price = f"{deal['price']:,}{'원' if deal['currency'] == 'KRW' else ' ' + str(deal['currency'])}" if deal.get("price") else "가격미상"
            print(f"  · [{deal['shop']}] {deal['title'][:60]} | {price} | 추천 {deal['votes']} | {deal['source']}", file=sys.stderr)

    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:2000])
        return 0

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, DATA_FILE)
    print(f"저장 완료: {DATA_FILE.relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
