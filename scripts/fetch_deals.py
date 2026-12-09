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
  3. 쿠팡 골드박스 - 쿠팡 파트너스 Open API (환경변수 키가 있을 때만)

설계 원칙
  · 서버비 0원: 이 스크립트를 GitHub Actions가 매시간 실행하고 결과 JSON만 커밋합니다.
  · 비밀정보 없음: API 키/계정 정보는 이 저장소에 두지 않습니다. (Actions Secrets 의 환경변수로만 사용)
  · 예의 있는 수집: 요청 사이 지연, 짧은 타임아웃, 실패 시 기존 데이터 보존.
  · 한 수집원이 막히거나 구조가 바뀌어도 나머지로 계속 동작합니다.

쿠팡 파트너스 연동 (2단계)
  · COUPANG_ACCESS_KEY / COUPANG_SECRET_KEY 가 있으면
    ① 골드박스 특가를 수집하고 ② 딜의 실제 판매처 주소가 쿠팡 상품이면
    정규 상품 URL 로 바꾼 뒤 내 수익 단축 링크(link.coupang.com/a/…)로 변환합니다.
  · 키가 없으면 이 기능만 조용히 꺼지고 기존 수집·표시는 그대로 동작합니다.

사용법
  python scripts/fetch_deals.py            # 수집 후 data/deals.json 갱신
  python scripts/fetch_deals.py --dry-run  # 파일을 쓰지 않고 결과만 출력
  python scripts/fetch_deals.py --only clien -v
  python scripts/fetch_deals.py --no-coupang          # 쿠팡 연동 없이 수집
  python scripts/fetch_deals.py --resolve 10          # 판매처 주소 확인 건수 조절
  python scripts/fetch_deals.py --no-telegram         # 텔레그램 알림 없이 수집만

텔레그램 알림 (3단계)
  · TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 가 **둘 다** 있으면 이번 실행의 신규 딜을
    최대 5건 골라 채널(@hotdeal_2026kr)에 카드로 보냅니다. 없으면 조용히 건너뜁니다.
  · 이미 보낸 딜 id 는 data/deals.json 의 telegram.sent_ids 에 남겨 다시 보내지 않습니다.
  · 메시지 형식·테스트: python scripts/notify_telegram.py --dry-run
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coupang as coupang_api  # noqa: E402  (로컬 모듈: scripts/coupang.py)
import notify_telegram  # noqa: E402  (로컬 모듈: scripts/notify_telegram.py)
import render_static  # noqa: E402  (로컬 모듈: scripts/render_static.py — 검색봇용 정적 스냅샷)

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

# 쿠팡 수익 링크 변환: 한 번 실행에 확인할 게시글 수 / 확인 대상으로 볼 최근 기간
RESOLVE_LIMIT = 25
RESOLVE_MAX_AGE_DAYS = 3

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
# 수집원 3: 쿠팡 골드박스 (쿠팡 파트너스 Open API)
# ---------------------------------------------------------------------------
def fetch_coupang_goldbox(client: "coupang_api.CoupangPartners", now: datetime) -> list[dict[str, Any]]:
    """골드박스 특가를 딜 형태로 바꾼다. 상품마다 내 수익 단축 링크를 붙인다."""
    products = client.goldbox()

    # 정규 상품 URL → 단축 링크 (한 번에 최대 10건씩 알아서 나뉨)
    canonical = [
        coupang_api.canonical_product_url(item["productId"])
        for item in products
        if item.get("productId")
    ]
    shortened = client.deeplink(canonical) if canonical else {}

    deals: list[dict[str, Any]] = []
    for item in products:
        product_id = item.get("productId")
        name = " ".join((item.get("productName") or "").split())
        if not product_id or not name:
            continue

        product_url = coupang_api.canonical_product_url(product_id)
        short = (shortened.get(product_url) or {}).get("shorten_url")
        # 단축 링크가 안 되면 API 가 준(내 태그가 붙은) 링크를 그대로 쓴다.
        affiliate_url = short or item.get("productUrl") or product_url

        category = (item.get("categoryName") or "").strip()
        tags = extract_tags(name, category)
        if item.get("isRocket"):
            tags.insert(0, "로켓배송")
        elif item.get("isFreeShipping"):
            tags.insert(0, "무료배송")
        if category and category not in tags:
            tags.append(category)

        price = item.get("productPrice")
        deals.append(
            {
                "id": deal_id("coupang-goldbox", f"product:{product_id}"),
                "title": name,
                "raw_title": name,
                "url": affiliate_url,
                "affiliate_url": affiliate_url,
                "product_url": product_url,
                "product_id": str(product_id),
                "source": "coupang",
                "source_name": "쿠팡 · 골드박스",
                "shop": "쿠팡",
                "shop_group": "coupang",
                "price": int(round(float(price))) if price else None,
                "currency": "KRW" if price else None,
                "category": category,
                "tags": tags[:4],
                "author": "",
                "votes": 0,
                "comments": 0,
                "views": 0,
                "image": item.get("productImage") or "",
                "summary": f"쿠팡 골드박스 특가 · {category}" if category else "쿠팡 골드박스 특가",
                "sold_out": False,
                "posted_at": to_iso(now),
                "is_goldbox": True,
                "goldbox_rank": item.get("rank"),
                "affiliate": True,
            }
        )
    return deals


# ---------------------------------------------------------------------------
# 쿠팡 상품 링크 -> 내 수익 링크 변환 (뽐뿌/클리앙 게시글에서 실제 판매처 주소 추출)
# ---------------------------------------------------------------------------
def _decode_ppomppu_scrap(href: str) -> str | None:
    """뽐뿌 '바로가기' 링크의 target(base64)을 풀어 실제 판매처 주소를 얻는다."""
    match = re.search(r"[?&](?:amp;)?target=([A-Za-z0-9+/=%]+)", href)
    if not match:
        return None
    raw = urllib.parse.unquote(match.group(1))
    try:
        decoded = base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", "ignore")
    except Exception:
        return None
    return decoded if decoded.startswith("http") else None


def fetch_shop_target(deal: dict[str, Any]) -> str | None:
    """게시글 상세를 읽어 실제 판매처(상품) 주소를 찾는다."""
    resp = get(deal["url"], expect="html")
    resp.encoding = resp.apparent_encoding or "euc-kr"
    soup = BeautifulSoup(resp.text, "html.parser")

    source = deal.get("source")
    if source == "ppomppu":
        node = soup.select_one(".scrap_bx_txt a")
        target = _decode_ppomppu_scrap(node.get("href", "")) if node else None
        if target:
            return target
        direct = soup.select_one('a[href*="coupang.com"]')
        return direct.get("href") if direct else None

    if source == "clien":
        article = soup.select_one("article.post") or soup.select_one("div.post_article") or soup
        for anchor in article.select("span.outlink a, a[href]"):
            href = (anchor.get("href") or "").strip()
            if not href.startswith("http"):
                continue
            host = urllib.parse.urlparse(href).netloc.lower()
            if host.endswith("clien.net"):
                continue
            return href

    found = re.search(r"https?://[^\s\"'<>]*coupang\.com/(?:vp/)?products/\d+", resp.text)
    return found.group(0) if found else None


def rebuild_partner_link(url: str | None, tag: str | None) -> str | None:
    """deeplink 로 변환되지 않는 상품은 제휴 링크(AFFSDP)의 lptag 만 내 태그로 바꿔 쓴다.

    쿠팡 파트너스 응답(landingUrl)과 같은 형식이며, 상품이 내려간 경우에도 클릭이 끊기지 않는다.
    """
    if not url or not tag:
        return None
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    page_key = (query.get("pageKey") or [None])[0]
    if not page_key:
        return None
    params: dict[str, str] = {"lptag": tag, "pageKey": page_key}
    for key in ("itemId", "vendorItemId"):
        value = (query.get(key) or [None])[0]
        if value:
            params[key] = value
    return "https://link.coupang.com/re/AFFSDP?" + urllib.parse.urlencode(params)


def resolve_product_links(
    deals: list[dict[str, Any]],
    client: "coupang_api.CoupangPartners",
    limit: int,
    now: datetime,
    *,
    verbose: bool = False,
) -> int:
    """아직 확인하지 않은 게시글의 판매처 주소를 읽고, 쿠팡 상품이면 수익 링크로 바꾼다."""
    cutoff = now - timedelta(days=RESOLVE_MAX_AGE_DAYS)

    def is_target(deal: dict[str, Any]) -> bool:
        if deal.get("source") not in ("ppomppu", "clien"):
            return False
        if deal.get("links_checked_at"):
            return False
        stamp = deal.get("posted_at")
        if not stamp:
            return True
        try:
            return datetime.fromisoformat(stamp) >= cutoff
        except ValueError:
            return True

    pending = [deal for deal in deals if is_target(deal)]
    pending.sort(key=lambda d: d.get("posted_at") or "", reverse=True)
    pending = pending[: max(0, limit)]
    if not pending:
        return 0

    # 1단계: 게시글에서 실제 판매처 주소 읽기
    coupang_deals: list[tuple[dict[str, Any], str]] = []
    for deal in pending:
        try:
            target = fetch_shop_target(deal)
        except Exception as exc:  # 한 게시글 실패가 전체를 막지 않도록
            target = None
            if verbose:
                print(f"  [skip] {deal['url']}: {exc}", file=sys.stderr)
        deal["links_checked_at"] = to_iso(now)
        if target:
            deal["target_url"] = target
            product_id = coupang_api.product_id_from_url(target)
            if product_id:
                coupang_deals.append((deal, product_id))
        time.sleep(DELAY_BETWEEN_REQUESTS / 2)

    if not coupang_deals:
        print(f"  판매처 주소 {len(pending)}건 확인 · 쿠팡 상품 0건", file=sys.stderr)
        return 0

    # 2단계: 쿠팡 상품 주소를 내 단축 링크로 변환
    canonical = {pid: coupang_api.canonical_product_url(pid) for _, pid in coupang_deals}
    shortened = client.deeplink(canonical.values())

    converted = 0
    for deal, product_id in coupang_deals:
        affiliate_url = None
        method = None
        match = shortened.get(canonical[product_id])
        if match:
            affiliate_url, method = match["shorten_url"], "deeplink"
        else:
            rebuilt = rebuild_partner_link(deal.get("target_url"), client.partner_tag)
            if rebuilt:  # 판매 종료 등으로 단축 링크를 못 만든 경우 → 내 태그 제휴 링크
                affiliate_url, method = rebuilt, "tag-rewrite"
        if not affiliate_url:
            continue  # 상품 주소를 알아도 수익 링크를 만들 수 없으면 게시글 링크 유지
        deal["product_id"] = product_id
        deal["product_url"] = canonical[product_id]
        deal["affiliate_url"] = affiliate_url
        deal["affiliate"] = True
        deal["affiliate_source"] = method
        if deal.get("shop_group") != "coupang":
            deal["shop"] = "쿠팡"
            deal["shop_group"] = "coupang"
        converted += 1

    print(
        f"  판매처 주소 {len(pending)}건 확인 · 쿠팡 상품 {len(coupang_deals)}건 · 수익 링크 {converted}건 변환",
        file=sys.stderr,
    )
    return converted


# ---------------------------------------------------------------------------
# 병합 및 저장
# ---------------------------------------------------------------------------
def load_payload() -> dict[str, Any]:
    if not DATA_FILE.exists():
        return {}
    try:
        payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return payload if isinstance(payload, dict) else {}


def load_existing() -> dict[str, dict[str, Any]]:
    return {d["id"]: d for d in load_payload().get("deals", []) if d.get("id")}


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
            # 골드박스는 매시간 다시 받아오므로 "올린 시각"은 처음 본 시각을 유지
            if deal.get("is_goldbox") and previous.get("posted_at"):
                deal["posted_at"] = previous["posted_at"]
            # 수익 링크·판매처 주소·확인 시각 같은 부가 정보는 다음 실행으로 이어준다
            for key in ("affiliate_url", "product_url", "product_id", "target_url", "links_checked_at", "affiliate", "affiliate_source"):
                if not deal.get(key) and previous.get(key):
                    deal[key] = previous[key]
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


def build_payload(
    deals: list[dict[str, Any]],
    statuses: list[dict[str, Any]],
    now: datetime,
    *,
    coupang_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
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
        "coupang": coupang_info or {"enabled": False},
        "disclosure": coupang_api.DISCLOSURE,
        "deals": deals,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="한국 핫딜 게시판에서 최신 딜을 수집합니다.")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 출력")
    parser.add_argument("--limit", type=int, default=0, help="출력할 최대 딜 수(테스트용)")
    parser.add_argument("--only", choices=["ppomppu", "clien"], help="한 수집원만 실행")
    parser.add_argument("--verbose", "-v", action="store_true", help="수집 과정 상세 출력")
    parser.add_argument("--no-coupang", action="store_true", help="쿠팡 파트너스 연동 없이 수집")
    parser.add_argument("--resolve", type=int, default=None, help=f"게시글 판매처 주소 확인 건수(기본 {RESOLVE_LIMIT})")
    parser.add_argument("--no-telegram", action="store_true", help="텔레그램 알림 없이 수집만")
    parser.add_argument("--telegram-limit", type=int, default=notify_telegram.MAX_PER_RUN,
                        help=f"한 번에 보낼 텔레그램 알림 최대 건수(기본 {notify_telegram.MAX_PER_RUN})")
    parser.add_argument("--no-static", action="store_true", help="검색봇용 정적 스냅샷(index.html·sitemap.xml) 갱신 생략")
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

    # ── 쿠팡 파트너스: 골드박스 수집 (키가 있을 때만) ────────────────
    coupang_client = None if args.no_coupang else coupang_api.CoupangPartners.from_env()
    coupang_ok = False
    if coupang_client is None:
        reason = "--no-coupang" if args.no_coupang else "키 없음(COUPANG_ACCESS_KEY/COUPANG_SECRET_KEY)"
        print(f"[skip] 쿠팡 파트너스 연동 꺼짐: {reason}", file=sys.stderr)
        statuses.append({"id": "coupang", "name": "쿠팡 · 골드박스", "ok": False, "fetched": 0, "error": reason})
    elif args.only is None:
        try:
            items = fetch_coupang_goldbox(coupang_client, now)
            fresh.extend(items)
            coupang_ok = True
            statuses.append({"id": "coupang", "name": "쿠팡 · 골드박스", "ok": True, "fetched": len(items), "error": None})
            print(f"[ok]   쿠팡 · 골드박스: {len(items)}건", file=sys.stderr)
        except Exception as exc:
            statuses.append({"id": "coupang", "name": "쿠팡 · 골드박스", "ok": False, "fetched": 0, "error": str(exc)[:200]})
            print(f"[fail] 쿠팡 · 골드박스: {exc}", file=sys.stderr)

    if not fresh:
        print("수집된 딜이 없습니다. 기존 데이터를 유지합니다.", file=sys.stderr)
        if DATA_FILE.exists():
            return 0
        return 1

    previous_payload = load_payload()
    existing = {d["id"]: d for d in previous_payload.get("deals", []) if d.get("id")}
    deals = merge(existing, fresh, now)
    new_deals = [d for d in deals if d["id"] not in existing]

    # ── 쿠팡 상품 → 내 수익 단축 링크 (게시글 판매처 주소 확인 후) ────
    converted = 0
    if coupang_client is not None and args.only is None:
        try:
            converted = resolve_product_links(
                deals,
                coupang_client,
                RESOLVE_LIMIT if args.resolve is None else args.resolve,
                now,
                verbose=args.verbose,
            )
        except Exception as exc:  # 링크 변환 실패가 전체 수집을 막지 않도록
            print(f"[warn] 쿠팡 링크 변환 중 오류: {exc}", file=sys.stderr)

    affiliate_links = sum(1 for deal in deals if deal.get("affiliate_url"))
    goldbox_count = sum(1 for deal in deals if deal.get("is_goldbox"))
    coupang_info = {
        "enabled": coupang_client is not None,
        "partner_tag": (coupang_client.partner_tag if coupang_client else None),
        "goldbox": goldbox_count,
        "affiliate_links": affiliate_links,
        "converted_last_run": converted,
        "goldbox_ok": coupang_ok,
    }

    payload = build_payload(deals, statuses, now, coupang_info=coupang_info)
    # 이전 실행의 발송 이력(sent_ids)을 이어받아 중복 발송을 막는다
    if isinstance(previous_payload.get("telegram"), dict):
        payload["telegram"] = dict(previous_payload["telegram"])

    # ── 텔레그램 알림 (토큰·채널이 둘 다 있을 때만, 신규 딜 최대 5건) ──────
    telegram_sent: list[str] = []
    telegram_state: dict[str, Any] = {
        "enabled": notify_telegram.is_configured(),
        "new_last_run": len(new_deals),
    }
    if args.dry_run:
        if new_deals:
            print(
                f"[telegram] 신규 {len(new_deals)}건 → 미리보기만(발송 안 함)",
                file=sys.stderr,
            )
    elif args.no_telegram:
        print("[telegram] --no-telegram: 발송 건너뜀", file=sys.stderr)
    elif not notify_telegram.is_configured():
        pass  # 환경변수가 없으면 조용히 건너뜀
    elif new_deals:
        try:
            telegram_sent, message = notify_telegram.notify(
                new_deals,
                notify_telegram.load_sent_ids(previous_payload),
                limit=args.telegram_limit,
                now=now,
            )
            if message is None:
                print("[telegram] 보낼 신규 딜 없음(이미 발송됨/품절)", file=sys.stderr)
            else:
                print(
                    f"[telegram] 발송 완료 {len(telegram_sent)}건 · message_id={message.get('message_id')}",
                    file=sys.stderr,
                )
        except notify_telegram.TelegramError as exc:
            print(f"[warn] 텔레그램 발송 실패: {exc}", file=sys.stderr)
    else:
        print("[telegram] 이번 실행 신규 딜 0건 → 건너뜀", file=sys.stderr)

    # 발송에 성공한 id만 상태에 기록한다(중복 발송 방지 — data/deals.json 에 함께 저장·커밋)
    notify_telegram.update_state(payload, telegram_sent, now=now)
    payload["telegram"].update(telegram_state)
    if telegram_sent:
        payload["telegram"]["last_sent_count"] = len(telegram_sent)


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
    try:
        shown = DATA_FILE.relative_to(ROOT)
    except ValueError:  # 테스트에서 저장 경로를 바꿔 끼운 경우
        shown = DATA_FILE
    print(f"저장 완료: {shown}", file=sys.stderr)

    # ── 검색봇용 정적 스냅샷(index.html · sitemap.xml) 갱신 ──────────────
    # index.html 은 JS 로 목록을 그리므로, 크롤러가 읽을 수 있는 정적 목록을 함께 갱신한다.
    if not args.no_static:
        try:
            summary = render_static.render(quiet=not args.verbose)
            if os.environ.get("GITHUB_ACTIONS") == "true" and (summary["html_changed"] or summary["sitemap_changed"]):
                # 워크플로는 data/deals.json 만 커밋하므로(index.html 은 대상 아님), 여기서 직접 올린다.
                stamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
                render_static.commit_and_push(
                    [render_static.INDEX_FILE, render_static.SITEMAP_FILE],
                    f"chore(seo): 정적 핫딜 스냅샷 {summary['items']}건 갱신 {stamp_utc}",
                    quiet=not args.verbose,
                )
        except SystemExit as exc:  # 표시가 없거나 딜이 비었을 때 — 수집 결과 자체는 유지
            print(f"[warn] 정적 스냅샷 갱신 건너뜀: {exc}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001  정적 갱신 실패가 수집을 막지 않도록
            print(f"[warn] 정적 스냅샷 갱신 실패: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
