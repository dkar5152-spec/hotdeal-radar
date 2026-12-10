#!/usr/bin/env python3
"""
핫딜레이더 - 검색봇용 정적 스냅샷 생성기
=========================================

`data/deals.json` 을 읽어 **자바스크립트 없이도 읽히는 정적 HTML 목록**을
`index.html` 안에 직접 써 넣고, `sitemap.xml` 의 lastmod 와 ItemList 구조화 데이터를 갱신합니다.

왜 필요한가
  index.html 은 app.js 가 deals.json 을 받아 그리는 구조라, 검색봇이 JS 를 실행하지 않고
  크롤링하면 본문에 상품 정보가 거의 없습니다. 그래서 최신 핫딜 40건을 정적 HTML 로 미리
  심어 두어, 크롤러가 제목·가격·쇼핑몰·게시 시각을 그대로 읽을 수 있게 합니다.

갱신 지점
  · index.html        : <!-- STATIC_DEALS:START --> ~ <!-- STATIC_DEALS:END --> 사이
  · index.html <head> : <!-- STATIC_JSONLD:START --> ~ <!-- STATIC_JSONLD:END --> 사이
  · sitemap.xml       : <lastmod>

사용법
  python scripts/render_static.py              # 스냅샷 갱신
  python scripts/render_static.py --check      # 갱신 없이 현재 index.html 검증
  python scripts/render_static.py --no-commit  # GitHub Actions 자동 커밋 끄기

GitHub Actions 연동
  워크플로가 `git add data/deals.json` 만 커밋하는 구조라서(fetch_deals.py 실행 직후 단계),
  이 스크립트는 Actions 러너에서 실행되면 직접 index.html·sitemap.xml 을 커밋·푸시합니다.
  (워크플로 파일은 수정하지 않습니다 — `.github/workflows/*` 푸시 권한이 없습니다.)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from html import escape, unescape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "data" / "deals.json"
INDEX_FILE = ROOT / "index.html"
SITEMAP_FILE = ROOT / "sitemap.xml"

SITE_URL = "https://dkar5152-spec.github.io/hotdeal-radar/"
# 딜에 상품 이미지가 없을 때 구조화 데이터에 넣는 대표 이미지(절대 URL, 1200x630).
# Google 판매자 목록에서 치명적인 'image 누락'이 생기지 않게 항상 이 값으로 폴백한다.
FALLBACK_IMAGE = SITE_URL + "assets/og-image.png"
KST = timezone(timedelta(hours=9))

MAX_ITEMS = 40        # 정적 목록에 넣을 최대 딜 수
GOLDBOX_LIMIT = 12    # 그중 쿠팡 골드박스 최대 건수 (다른 게시판 딜도 함께 노출)

DEALS_START = "<!-- STATIC_DEALS:START"
DEALS_END = "<!-- STATIC_DEALS:END -->"
JSONLD_START = "<!-- STATIC_JSONLD:START -->"
JSONLD_END = "<!-- STATIC_JSONLD:END -->"

BOT_NAME = "hotdeal-radar-bot"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"


# ---------------------------------------------------------------------------
# 딜 고르기
# ---------------------------------------------------------------------------
def _norm_title(title: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", (title or "").lower())


def _posted_key(deal: dict[str, Any]) -> str:
    return deal.get("posted_at") or deal.get("first_seen") or ""


def pick_deals(deals: list[dict[str, Any]], *, limit: int = MAX_ITEMS, goldbox_limit: int = GOLDBOX_LIMIT) -> list[dict[str, Any]]:
    """최신 핫딜을 고른다. 골드박스는 상위 순위 몇 건만 섞어 성격이 한쪽으로 쏠리지 않게 한다."""
    usable = [d for d in deals if d.get("title") and d.get("url") and not d.get("sold_out")]

    goldbox = sorted(
        (d for d in usable if d.get("is_goldbox")),
        key=lambda d: (d.get("goldbox_rank") or 99),
    )
    boards = sorted(
        (d for d in usable if not d.get("is_goldbox")),
        key=_posted_key,
        reverse=True,
    )

    picked: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(deal: dict[str, Any]) -> None:
        key = _norm_title(deal["title"])
        if not key or key in seen:
            return
        seen.add(key)
        picked.append(deal)

    for deal in goldbox[:goldbox_limit]:
        add(deal)
    for deal in boards:
        if len(picked) >= limit:
            break
        add(deal)
    for deal in goldbox[goldbox_limit:]:
        if len(picked) >= limit:
            break
        add(deal)

    picked.sort(key=_posted_key, reverse=True)
    return picked[:limit]


# ---------------------------------------------------------------------------
# HTML 조각 만들기
# ---------------------------------------------------------------------------
def _price_text(deal: dict[str, Any]) -> tuple[str, str]:
    price = deal.get("price")
    if not price:
        return "가격 정보 없음", " none"
    if deal.get("currency") == "USD":
        value = f"${price:,.0f}" if float(price).is_integer() else f"${price:,.2f}"
        return value, ""
    return f"{int(price):,}원", ""


def _price_label(deal: dict[str, Any]) -> str:
    return _price_text(deal)[0]


def _date_label(iso: str | None, now: datetime) -> str:
    if not iso:
        return ""
    try:
        stamp = datetime.fromisoformat(iso).astimezone(KST)
    except ValueError:
        return ""
    diff = now - stamp
    minutes = int(diff.total_seconds() // 60)
    if minutes < 60:
        return f"{max(minutes, 1)}분 전"
    if minutes < 60 * 24:
        return f"{minutes // 60}시간 전"
    return stamp.strftime("%m-%d %H:%M")


def _link_attrs(deal: dict[str, Any]) -> str:
    rel = "noopener nofollow"
    if deal.get("affiliate_url") and deal.get("url") == deal.get("affiliate_url"):
        rel += " sponsored"
    return f'target="_blank" rel="{rel}"'


def build_deals_block(deals: list[dict[str, Any]], payload: dict[str, Any], now: datetime) -> str:
    total = payload.get("count") or len(deals)
    updated = now.strftime("%Y년 %m월 %d일 %H:%M")

    rows: list[str] = []
    for deal in deals:
        price, price_cls = _price_text(deal)
        meta_bits = [deal.get("shop") or "기타"]
        if deal.get("category"):
            meta_bits.append(str(deal["category"]))
        when = _date_label(deal.get("posted_at"), now)
        if when:
            meta_bits.append(when)
        rows.append(
            "      <li>"
            f'<a href="{escape(deal["url"], quote=True)}" {_link_attrs(deal)}>'
            f'<span class="s-shop">{escape(meta_bits[0])}</span>'
            f'<span class="s-title">{escape(deal["title"])}</span>'
            f'<span class="s-price{price_cls}">{price}</span>'
            "</a>"
            "</li>"
        )

    return (
        f"{DEALS_START} :: scripts/render_static.py 가 자동 갱신합니다. 직접 수정하지 마세요. -->\n"
        '<section class="static-deals" aria-labelledby="staticDealsTitle">\n'
        '  <div class="section-head">\n'
        "    <div>\n"
        '      <h2 id="staticDealsTitle">오늘의 핫딜 목록</h2>\n'
        f'      <p class="section-sub">{updated} 기준 · 전체 {total:,}건 중 {len(deals)}건</p>\n'
        "    </div>\n"
        "  </div>\n"
        '  <ol class="static-list">\n'
        + "\n".join(rows)
        + "\n  </ol>\n"
        '  <p class="fine-print">뽐뿌·클리앙 알뜰구매·쿠팡 골드박스에 올라온 특가를 정리한 목록입니다. '
        "가격·재고·배송 조건은 판매처 기준이며, 게시 시각이 오래된 딜은 품절되었을 수 있습니다.</p>\n"
        "</section>\n"
        f"{DEALS_END}"
    )


def _abs_image(value: Any) -> str:
    """딜 이미지 값을 구조화 데이터에 넣을 수 있는 절대 http(s) URL 로 정규화한다."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("//"):
        text = "https:" + text
    if text.startswith("http://"):
        return "https://" + text[len("http://"):]
    if text.startswith("https://"):
        return text
    if text.startswith("/"):
        return urljoin(SITE_URL, text.lstrip("/"))
    return ""  # data: URI·상대경로 조각 등은 상품 이미지로 쓸 수 없음


def _product_description(deal: dict[str, Any], price_label: str) -> str:
    """Product.description 을 채운다. 딜 요약을 정리해 쓰고, 없으면 제목·가격으로 만든다."""
    raw = unescape(str(deal.get("summary") or ""))
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    if len(raw) >= 10:
        if len(raw) > 300:
            cut = raw[:300]
            space = cut.rfind(" ")
            cut = cut[:space] if space >= 200 else cut
            return cut.rstrip(" ,·…") + "…"
        return raw
    shop = str(deal.get("shop") or "온라인 쇼핑몰")
    text = f"{shop}에서 올라온 '{deal['title']}' 핫딜"
    if price_label:
        text += f" · 가격 {price_label}"
    return text + " 정보입니다. 자세한 조건과 재고는 판매처 페이지에서 확인하세요."


def build_jsonld_block(deals: list[dict[str, Any]], payload: dict[str, Any]) -> str:
    items = []
    for position, deal in enumerate(deals, start=1):
        url = deal.get("product_url") or deal.get("url")
        item: dict[str, Any] = {
            "@type": "ListItem",
            "position": position,
            "name": deal["title"],
            "url": url,
        }
        price = deal.get("price")
        if price and deal.get("currency") == "KRW":
            price_label = _price_label(deal)
            image = _abs_image(deal.get("image")) or FALLBACK_IMAGE
            offer: dict[str, Any] = {
                "@type": "Offer",
                "price": int(price),
                "priceCurrency": "KRW",
                "availability": "https://schema.org/InStock",
                "url": url,
            }
            shop = str(deal.get("shop") or "").strip()
            if shop and shop != "기타":
                offer["seller"] = {"@type": "Organization", "name": shop}
            item["item"] = {
                "@type": "Product",
                "name": deal["title"],
                "url": url,
                "image": image,
                "description": _product_description(deal, price_label),
                "offers": offer,
            }
        items.append(item)

    data = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": "오늘의 핫딜 목록",
        "description": "뽐뿌·클리앙 알뜰구매·쿠팡 골드박스에서 모은 최신 핫딜 목록입니다.",
        "url": SITE_URL,
        "numberOfItems": len(items),
        "itemListOrder": "https://schema.org/ItemListOrderDescending",
        "itemListElement": items,
    }
    body = json.dumps(data, ensure_ascii=False, indent=1)
    return f"{JSONLD_START}\n<script type=\"application/ld+json\">\n{body}\n</script>\n{JSONLD_END}"


# ---------------------------------------------------------------------------
# 파일 갱신
# ---------------------------------------------------------------------------
def replace_block(html: str, start_marker: str, end_marker: str, new_block: str, *, label: str) -> str:
    start = html.find(start_marker)
    if start == -1:
        raise SystemExit(f"{label}: 시작 표시({start_marker})를 index.html 에서 찾을 수 없습니다.")
    end = html.find(end_marker, start)
    if end == -1:
        raise SystemExit(f"{label}: 끝 표시({end_marker})를 index.html 에서 찾을 수 없습니다.")
    end += len(end_marker)
    return html[:start] + new_block + html[end:]


def update_sitemap(now: datetime) -> bool:
    if not SITEMAP_FILE.exists():
        return False
    text = SITEMAP_FILE.read_text(encoding="utf-8")
    stamp = now.strftime("%Y-%m-%dT%H:%M:%S%z")
    stamp = stamp[:-2] + ":" + stamp[-2:]  # +0900 -> +09:00
    new_text, count = re.subn(r"<lastmod>[^<]*</lastmod>", f"<lastmod>{stamp}</lastmod>", text, count=1)
    if count == 0:
        return False
    if new_text == text:
        return False
    SITEMAP_FILE.write_text(new_text, encoding="utf-8")
    return True


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        handle.write(text)
        tmp = Path(handle.name)
    os.replace(tmp, path)


def render(*, quiet: bool = False) -> dict[str, Any]:
    """index.html · sitemap.xml 을 최신 스냅샷으로 갱신하고 결과 요약을 돌려준다."""
    payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    deals = payload.get("deals") or []
    now = datetime.now(KST)

    picked = pick_deals(deals)
    if not picked:
        raise SystemExit("정적 목록에 넣을 딜이 없습니다 (data/deals.json 확인).")

    html = INDEX_FILE.read_text(encoding="utf-8")
    updated_html = replace_block(html, DEALS_START, DEALS_END, build_deals_block(picked, payload, now), label="정적 딜 목록")
    updated_html = replace_block(updated_html, JSONLD_START, JSONLD_END, build_jsonld_block(picked, payload), label="구조화 데이터")

    html_changed = updated_html != html
    if html_changed:
        _atomic_write(INDEX_FILE, updated_html)
    sitemap_changed = update_sitemap(now)

    summary = {
        "items": len(picked),
        "total": payload.get("count") or len(deals),
        "html_changed": html_changed,
        "sitemap_changed": sitemap_changed,
        "updated_at": now.isoformat(timespec="seconds"),
    }
    if not quiet:
        print(
            f"정적 스냅샷 {summary['items']}건 · index.html {'갱신' if html_changed else '변경 없음'} · "
            f"sitemap {'갱신' if sitemap_changed else '변경 없음'}",
            file=sys.stderr,
        )
    return summary


# ---------------------------------------------------------------------------
# GitHub Actions 자동 커밋 (워크플로가 data/deals.json 만 커밋하는 구조 보완)
# ---------------------------------------------------------------------------
def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=120)


def commit_and_push(paths: list[Path], message: str, *, quiet: bool = False) -> bool:
    """Actions 러너에서만 동작한다. 실패해도 예외를 던지지 않는다(수집 자체를 막지 않기 위해)."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False

    rel = [str(path.relative_to(ROOT)) for path in paths]
    status = _git("status", "--porcelain", *rel)
    if status.returncode != 0:
        print(f"[warn] git status 실패: {status.stderr.strip()}", file=sys.stderr)
        return False
    if not status.stdout.strip():
        return False

    staged = _git("add", *rel)
    if staged.returncode != 0:
        print(f"[warn] git add 실패: {staged.stderr.strip()}", file=sys.stderr)
        return False

    commit = _git("-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", "commit", "-m", message)
    if commit.returncode != 0:
        print(f"[warn] git commit 실패: {commit.stderr.strip() or commit.stdout.strip()}", file=sys.stderr)
        return False

    for attempt in range(3):
        push = _git("push")
        if push.returncode == 0:
            if not quiet:
                print(f"[ok] 정적 스냅샷 커밋·푸시 완료: {message}", file=sys.stderr)
            return True
        print(f"[warn] git push 실패({attempt + 1}/3): {push.stderr.strip()[:300]}", file=sys.stderr)
        _git("pull", "--rebase", "--autostash", "origin", "main")
    # 푸시에 실패해도 다음 워크플로 단계가 남은 변경을 함께 올린다.
    return False


# ---------------------------------------------------------------------------
# 검증
# ---------------------------------------------------------------------------
def check() -> int:
    problems: list[str] = []
    html = INDEX_FILE.read_text(encoding="utf-8")

    for marker in (DEALS_START, DEALS_END, JSONLD_START, JSONLD_END):
        if html.count(marker) != 1:
            problems.append(f"표시가 정확히 1개가 아닙니다: {marker} ({html.count(marker)}개)")

    start = html.find(DEALS_START)
    end = html.find(DEALS_END, start)
    if start != -1 and end != -1:
        block = html[start:end]
        items = len(re.findall(r"<li>", block))
        if items < 20:
            problems.append(f"정적 목록 항목이 너무 적습니다: {items}건")
        if "<script" in block:
            problems.append("정적 목록 안에 script 태그가 있습니다.")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", block):
            problems.append("정적 목록에 제어 문자가 있습니다.")
        links = re.findall(r'href="([^"]+)"', block)
        if len(links) != len(set(links)):
            problems.append("정적 목록에 중복 링크가 있습니다.")
        if not all(link.startswith("https://") for link in links):
            problems.append("http(s) 가 아닌 링크가 있습니다.")

    json_start = html.find(JSONLD_START)
    json_end = html.find(JSONLD_END, json_start)
    if json_start != -1 and json_end != -1:
        block = html[json_start:json_end]
        match = re.search(r"<script type=\"application/ld\+json\">(.*?)</script>", block, re.S)
        if not match:
            problems.append("구조화 데이터 script 를 찾을 수 없습니다.")
        else:
            try:
                data = json.loads(match.group(1))
                if data.get("@type") != "ItemList" or not data.get("itemListElement"):
                    problems.append("구조화 데이터 ItemList 가 비어 있습니다.")
                else:
                    products = 0
                    for entry in data["itemListElement"]:
                        product = entry.get("item") if isinstance(entry, dict) else None
                        if not isinstance(product, dict) or product.get("@type") != "Product":
                            continue
                        products += 1
                        label = f"{entry.get('position')}번({str(entry.get('name'))[:24]})"
                        image = product.get("image")
                        if isinstance(image, list):
                            image = image[0] if image else ""
                        if not image:
                            problems.append(f"Product image 누락: {label}")
                        elif not str(image).startswith("https://"):
                            problems.append(f"Product image 가 절대 https URL 이 아님: {label} ({image})")
                        if not str(product.get("description") or "").strip():
                            problems.append(f"Product description 누락: {label}")
                        offers = product.get("offers") or {}
                        if not offers.get("price") or not offers.get("priceCurrency"):
                            problems.append(f"Offer price/priceCurrency 누락: {label}")
                    if products == 0:
                        problems.append("구조화 데이터에 Product 항목이 없습니다.")
                    else:
                        print(f"[info] Product 항목 {products}건 · image 누락 0건 확인", file=sys.stderr)
            except json.JSONDecodeError as exc:
                problems.append(f"구조화 데이터 JSON 오류: {exc}")

    if "data-deals-start" in html:
        problems.append("남은 임시 표시가 있습니다.")

    if problems:
        for problem in problems:
            print(f"[fail] {problem}", file=sys.stderr)
        return 1
    print(f"[ok] index.html 정적 스냅샷 검증 통과 (항목 {len(re.findall(r'<li>', html[html.find(DEALS_START):html.find(DEALS_END)]))}건)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="검색봇용 정적 핫딜 스냅샷을 index.html 에 갱신합니다.")
    parser.add_argument("--check", action="store_true", help="갱신하지 않고 현재 index.html 만 검증")
    parser.add_argument("--no-commit", action="store_true", help="Actions 자동 커밋을 하지 않음")
    parser.add_argument("--quiet", "-q", action="store_true", help="로그 최소화")
    args = parser.parse_args()

    if args.check:
        return check()

    summary = render(quiet=args.quiet)
    if not args.no_commit and (summary["html_changed"] or summary["sitemap_changed"]):
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        commit_and_push(
            [INDEX_FILE, SITEMAP_FILE],
            f"chore(seo): 정적 핫딜 스냅샷 {summary['items']}건 갱신 {stamp}",
            quiet=args.quiet,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
