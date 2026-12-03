#!/usr/bin/env python3
"""
핫딜레이더 텔레그램 알림 (3단계)
================================

수집된 핫딜 중 **이번 실행에서 새로 들어온 딜만** 골라 텔레그램 채널에 카드 형태로 보냅니다.

동작 조건
  · TELEGRAM_BOT_TOKEN 과 TELEGRAM_CHAT_ID 가 **둘 다** 환경변수에 있을 때만 동작합니다.
    하나라도 비어 있으면 아무 것도 하지 않고 조용히 0으로 끝납니다(사이트 수집은 그대로).
  · 키는 저장소에 두지 않습니다. 로컬은 `hotdeal-radar-secrets/telegram.env`,
    GitHub Actions 는 Secrets → 환경변수로만 주입합니다.

도배 방지
  · 한 번 실행에 최대 MAX_PER_RUN(5)건까지만 보냅니다.
  · 우선순위: ① 쿠팡 골드박스(노출 순위 빠른 것) → ② 추천·댓글 반응 높은 딜 → ③ 최신 딜.
  · 이미 보낸 딜 id는 `data/deals.json` 의 `telegram.sent_ids` 에 남겨 다음 실행에서 제외합니다.
    (Actions 워크플로가 data/deals.json 만 커밋하므로 상태도 함께 저장소에 남습니다.)

사용법
  python scripts/notify_telegram.py --dry-run            # 보낼 메시지 미리보기(발송 안 함)
  python scripts/notify_telegram.py --test 2             # data/deals.json 에서 2건 실제 발송(상태 기록 안 함)
  python scripts/notify_telegram.py --limit 3            # 신규 딜 최대 3건 발송
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "data" / "deals.json"

KST = timezone(timedelta(hours=9))
SITE_URL = "https://dkar5152-spec.github.io/hotdeal-radar/"
DISCLOSURE = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."

API_ROOT = "https://api.telegram.org"
MAX_PER_RUN = 5            # 한 실행 최대 발송 건수
MAX_SENT_IDS = 2000        # 상태 파일에 보관할 최근 발송 id 수
MESSAGE_LIMIT = 4000       # 텔레그램 메시지 길이(4096) 안전 여유
TIMEOUT = 20
NUMBER_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


class TelegramError(RuntimeError):
    """텔레그램 API가 ok=false 를 돌려준 경우."""

    def __init__(self, method: str, status: int | None, description: str):
        super().__init__(f"{method} 실패 (HTTP {status}): {description}")
        self.method = method
        self.status = status
        self.description = description


# ---------------------------------------------------------------------------
# 환경변수 / 상태
# ---------------------------------------------------------------------------
def from_env() -> tuple[str, str] | None:
    """(봇 토큰, 채팅 id) — 둘 다 있을 때만 돌려주고, 아니면 None."""
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        return None
    return token, chat_id


def is_configured() -> bool:
    return from_env() is not None


def normalize_chat_id(chat_id: str) -> str:
    """'@hotdeal_2026kr' 그대로, '-100…' 그대로, 'hotdeal_2026kr' 은 @를 붙인다."""
    chat_id = chat_id.strip()
    if not chat_id.startswith(("@", "-")) and not chat_id.lstrip("-").isdigit():
        return f"@{chat_id}"
    return chat_id


def load_sent_ids(payload: dict[str, Any] | None) -> list[str]:
    state = (payload or {}).get("telegram") or {}
    ids = state.get("sent_ids") or []
    return [str(i) for i in ids if i]


# ---------------------------------------------------------------------------
# 메시지 만들기
# ---------------------------------------------------------------------------
def _esc(text: str) -> str:
    """텔레그램 HTML parse_mode 용 이스케이프."""
    return html.escape(str(text or ""), quote=False)


def _attr(url: str) -> str:
    """href 안에 넣을 주소 이스케이프(& → &amp;)."""
    return html.escape(url or "", quote=True)


def format_price(deal: dict[str, Any]) -> str:
    price = deal.get("price")
    if not price:
        return ""
    currency = deal.get("currency") or "KRW"
    try:
        value = float(price)
    except (TypeError, ValueError):
        return ""
    if currency == "KRW":
        return f"{int(round(value)):,}원"
    if value == int(value):
        return f"{currency} {int(value):,}"
    return f"{currency} {value:,.2f}"


def deal_url(deal: dict[str, Any]) -> str:
    """클릭 링크: 수익 링크 → 원문 → 상품 주소 순."""
    return deal.get("affiliate_url") or deal.get("url") or deal.get("product_url") or SITE_URL


def is_affiliate(deal: dict[str, Any]) -> bool:
    return bool(deal.get("affiliate_url")) or deal.get("shop_group") == "coupang"


def deal_badges(deal: dict[str, Any]) -> list[str]:
    """가격 옆에 붙일 짧은 배지(쇼핑몰·배송·반응·품절)."""
    badges: list[str] = []
    shop = (deal.get("shop") or "").strip()
    if shop and shop != "기타":
        badges.append(shop)
    tags = [str(t) for t in (deal.get("tags") or [])]
    for wanted in ("로켓배송", "무료배송", "무료"):
        if wanted in tags:
            badges.append(("🚀" if wanted == "로켓배송" else "📦") + wanted)
            break
    votes = int(deal.get("votes") or 0)
    comments = int(deal.get("comments") or 0)
    if votes:
        badges.append(f"👍 {votes}")
    if comments:
        badges.append(f"💬 {comments}")
    if deal.get("sold_out"):
        badges.append("품절")
    return badges


def shorten(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def build_card(deal: dict[str, Any], index: int) -> str:
    """딜 1건 → 텔레그램 HTML 카드(여러 줄)."""
    number = NUMBER_EMOJI[index] if index < len(NUMBER_EMOJI) else f"{index + 1}."
    title = shorten(deal.get("title") or deal.get("raw_title") or "핫딜", 90)
    lines = [f"{number} <b>{_esc(title)}</b>"]

    meta: list[str] = []
    price = format_price(deal)
    if price:
        meta.append(f"💰 <b>{_esc(price)}</b>")
    meta.extend(_esc(b) for b in deal_badges(deal))
    if meta:
        lines.append(" · ".join(meta))

    lines.append(f'🔗 <a href="{_attr(deal_url(deal))}">바로가기</a>')
    return "\n".join(lines)


def build_message(deals: list[dict[str, Any]], now: datetime | None = None) -> str:
    """딜 목록 → 채널에 올릴 메시지 한 통(카드 여러 개)."""
    now = now or datetime.now(KST)
    count = len(deals)
    header = (
        f"🔥 <b>핫딜레이더</b> · 신규 특가 {count}건\n"
        f"<i>{now.astimezone(KST).strftime('%m/%d %H:%M')} 기준</i>"
    )
    cards = [build_card(deal, i) for i, deal in enumerate(deals)]

    footer_lines = [f'🛍 <a href="{_attr(SITE_URL)}">전체 핫딜 보기</a> · 뽐뿌·클리앙·쿠팡 골드박스 실시간']
    if any(is_affiliate(deal) for deal in deals):
        footer_lines.append("")
        footer_lines.append(_esc(DISCLOSURE))
    footer = "\n".join(footer_lines)

    body = header + "\n\n" + "\n\n".join(cards) + "\n\n" + footer
    if len(body) <= MESSAGE_LIMIT:
        return body

    # 너무 길면 카드를 뒤에서부터 덜어낸다(헤더·푸터는 유지)
    kept = list(cards)
    while kept and len(header + "\n\n" + "\n\n".join(kept) + "\n\n" + footer) > MESSAGE_LIMIT:
        kept.pop()
    return header + "\n\n" + "\n\n".join(kept) + "\n\n" + footer


# ---------------------------------------------------------------------------
# 딜 고르기
# ---------------------------------------------------------------------------
def _goldbox_rank(deal: dict[str, Any]) -> int:
    rank = deal.get("goldbox_rank")
    try:
        return int(rank) if rank is not None else 10**6
    except (TypeError, ValueError):
        return 10**6


def _engagement(deal: dict[str, Any]) -> int:
    return int(deal.get("votes") or 0) * 3 + int(deal.get("comments") or 0) * 2


def select_deals(
    deals: Iterable[dict[str, Any]],
    sent_ids: Iterable[str] = (),
    limit: int = MAX_PER_RUN,
) -> list[dict[str, Any]]:
    """아직 안 보낸 딜 중에서 최대 limit 건을 우선순위대로 고른다."""
    sent = {str(i) for i in sent_ids}
    candidates = [
        d for d in deals
        if d.get("id") and str(d["id"]) not in sent and not d.get("sold_out")
    ]
    goldbox = [d for d in candidates if d.get("is_goldbox")]
    goldbox.sort(key=lambda d: (_goldbox_rank(d), -_engagement(d)))
    others = [d for d in candidates if not d.get("is_goldbox")]
    # 반응(추천·댓글)이 높은 순, 같으면 최신순 (posted_at ISO 문자열은 사전순 = 시간순)
    others.sort(key=lambda d: (_engagement(d), d.get("posted_at") or ""), reverse=True)

    picked: list[dict[str, Any]] = []
    for deal in goldbox + others:
        if len(picked) >= max(0, limit):
            break
        picked.append(deal)
    return picked


# ---------------------------------------------------------------------------
# 발송
# ---------------------------------------------------------------------------
def _api(token: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{API_ROOT}/bot{token}/{method}"
    last_error: Exception | str | None = None
    for attempt in range(2):
        try:
            resp = requests.post(url, json=params or {}, timeout=TIMEOUT)
            try:
                payload = resp.json()
            except ValueError:
                last_error = f"HTTP {resp.status_code} {resp.text[:200]}"
                payload = {}
            if resp.status_code == 200 and payload.get("ok"):
                return payload
            description = str(payload.get("description") or f"HTTP {resp.status_code}")
            # 429(초당 한도)는 알려준 시간만큼 기다렸다 한 번 더
            if resp.status_code == 429 and attempt == 0:
                retry_after = (payload.get("parameters") or {}).get("retry_after", 3)
                try:
                    import time as _time
                    _time.sleep(min(float(retry_after), 30))
                except Exception:
                    pass
                continue
            raise TelegramError(method, resp.status_code, description)
        except TelegramError:
            raise
        except requests.RequestException as exc:
            last_error = exc
    raise TelegramError(method, None, f"네트워크 오류: {last_error}")


def get_me(token: str) -> dict[str, Any]:
    return _api(token, "getMe")["result"]


def send_message(
    token: str,
    chat_id: str,
    text: str,
    *,
    preview: bool = False,
) -> dict[str, Any]:
    """채널에 메시지 1건 발송. 성공하면 API result(Message) 반환."""
    payload = {
        "chat_id": normalize_chat_id(chat_id),
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": not preview},
    }
    return _api(token, "sendMessage", payload)["result"]


def notify(
    new_deals: Iterable[dict[str, Any]],
    sent_ids: Iterable[str] = (),
    *,
    limit: int = MAX_PER_RUN,
    now: datetime | None = None,
    preview: bool | None = None,
) -> tuple[list[str], dict[str, Any] | None]:
    """신규 딜을 골라 채널에 보낸다.

    반환: (이번에 실제로 보낸 딜 id 목록, 텔레그램 응답 메시지 또는 None)
    환경변수가 없으면 조용히 ([], None).
    """
    creds = from_env()
    if creds is None:
        return [], None
    token, chat_id = creds

    picked = select_deals(new_deals, sent_ids, limit=limit)
    if not picked:
        return [], None

    text = build_message(picked, now)
    show_preview = (len(picked) == 1) if preview is None else preview
    result = send_message(token, chat_id, text, preview=show_preview)
    return [str(d["id"]) for d in picked], result


def update_state(
    payload: dict[str, Any],
    newly_sent: Iterable[str],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """deals.json payload 의 telegram 상태를 갱신해 돌려준다(최근 id 만 보관)."""
    now = now or datetime.now(KST)
    state = dict(payload.get("telegram") or {})
    ids = [str(i) for i in (state.get("sent_ids") or []) if i]
    newly_sent = [str(i) for i in newly_sent if i]
    for deal_id in newly_sent:
        if deal_id not in ids:
            ids.append(deal_id)
    state["sent_ids"] = ids[-MAX_SENT_IDS:]
    if newly_sent:
        state["last_sent_at"] = now.astimezone(KST).isoformat(timespec="seconds")
        state["last_sent_count"] = len(newly_sent)
    payload["telegram"] = state
    return payload


# ---------------------------------------------------------------------------
# CLI (수동 확인·테스트용)
# ---------------------------------------------------------------------------
def _load_deals(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload, payload.get("deals", [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="핫딜레이더 텔레그램 알림을 보냅니다.")
    parser.add_argument("--limit", type=int, default=MAX_PER_RUN, help=f"최대 발송 건수(기본 {MAX_PER_RUN})")
    parser.add_argument("--dry-run", action="store_true", help="메시지만 출력하고 발송하지 않음")
    parser.add_argument("--test", nargs="?", type=int, const=2, default=None,
                        help="data/deals.json 의 딜에서 N건 실제 발송(상태 기록 없음, 기본 2)")
    parser.add_argument("--file", default=str(DATA_FILE), help="딜 데이터 경로(기본 data/deals.json)")
    parser.add_argument("--no-dedup", action="store_true", help="이미 보낸 딜도 후보에 포함")
    args = parser.parse_args(argv)

    path = Path(args.file)
    payload, deals = _load_deals(path)
    sent = [] if (args.test is not None or args.no_dedup) else load_sent_ids(payload)

    if args.dry_run:
        picked = select_deals(deals, sent, limit=args.limit)
        print(build_message(picked))
        print(f"\n--- 미리보기 {len(picked)}건 / 환경변수 설정됨: {is_configured()}", file=sys.stderr)
        return 0

    if not is_configured():
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 가 없어 건너뜁니다.", file=sys.stderr)
        return 0

    limit = args.test if args.test is not None else args.limit
    newly_sent, result = notify(deals, sent, limit=limit)
    if result is None:
        print("보낼 신규 딜이 없습니다.", file=sys.stderr)
        return 0
    print(f"발송 완료: {len(newly_sent)}건 · message_id={result.get('message_id')}", file=sys.stderr)
    print(SITE_URL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
