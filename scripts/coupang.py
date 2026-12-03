#!/usr/bin/env python3
"""
쿠팡 파트너스 Open API 클라이언트 (핫딜레이더 2단계)
=====================================================

역할
  1. 골드박스(/products/goldbox) — 쿠팡이 매일 선정한 특가 목록을 가져온다.
  2. 딜링크(/deeplink)          — 상품 URL 을 내 파트너스 단축 링크(link.coupang.com/a/…)로 바꾼다.
  3. 상품검색(/products/search) — (선택) 키워드로 상품을 찾을 때.

중요
  · 키는 **환경변수로만** 받습니다: COUPANG_ACCESS_KEY / COUPANG_SECRET_KEY.
    저장소 파일·커밋·로그에 절대 남기지 않습니다. (GitHub Actions Secrets 로 주입)
  · deeplink 는 `AFFSDP` 주소가 아니라 **정규 상품 URL**(https://www.coupang.com/vp/products/<id>)을
    넣어야 400 없이 단축 링크가 만들어집니다. (AFFSDP 주소는 400 "url convert failed")
  · 키가 없으면 이 모듈은 조용히 비활성 상태가 되고, 사이트는 기존 수집원만으로 동작합니다.

사용법(단독 실행은 디버그용)
  COUPANG_ACCESS_KEY=… COUPANG_SECRET_KEY=… python scripts/coupang.py goldbox
  … python scripts/coupang.py deeplink https://www.coupang.com/vp/products/9496608730
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Iterable

import requests

API_DOMAIN = "https://api-gateway.coupang.com"
API_BASE = "/v2/providers/affiliate_open_api/apis/openapi/v1"

GOLDBOX_PATH = f"{API_BASE}/products/goldbox"
DEEPLINK_PATH = f"{API_BASE}/deeplink"
SEARCH_PATH = f"{API_BASE}/products/search"

# 쿠팡 파트너스가 요구하는 대가성 문구 (사이트 푸터·쿠팡 딜 영역에 그대로 노출)
DISCLOSURE = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."

DEEPLINK_BATCH = 10  # 한 번에 변환할 수 있는 주소 수
TIMEOUT = 20
RETRIES = 2

# 상품 URL 에서 상품 ID 를 뽑는 패턴 (정규 URL, 모바일 URL, 제휴 AFFSDP 의 pageKey)
_PRODUCT_ID_PATTERNS = (
    re.compile(r"coupang\.com/(?:vp/)?products/(\d+)"),
    re.compile(r"coupang\.com/[^\s\"'<>]*[?&]pageKey=(\d+)"),
    re.compile(r"link\.coupang\.com/[^\s\"'<>]*[?&]pageKey=(\d+)"),
)


class CoupangError(RuntimeError):
    pass


def is_coupang_url(url: str | None) -> bool:
    """쿠팡(혹은 쿠팡 제휴 링크) 주소인지."""
    if not url:
        return False
    host = urllib.parse.urlparse(url).netloc.lower()
    return host.endswith("coupang.com")


def product_id_from_url(url: str | None) -> str | None:
    """상품 URL/제휴 링크에서 상품 ID(productId)를 뽑는다."""
    if not url:
        return None
    for pattern in _PRODUCT_ID_PATTERNS:
        match = pattern.search(url)
        if match:
            return match.group(1)
    return None


def canonical_product_url(product_id: str | int) -> str:
    """deeplink API 가 받아주는 정규 상품 주소."""
    return f"https://www.coupang.com/vp/products/{product_id}"


class CoupangPartners:
    """쿠팡 파트너스 Open API (HMAC CEA 인증)."""

    def __init__(self, access_key: str, secret_key: str, timeout: int = TIMEOUT):
        self.access_key = access_key
        self.secret_key = secret_key
        self.timeout = timeout
        self.session = requests.Session()
        self.partner_tag: str | None = None  # 골드박스 응답의 lptag 로 확인

    # ── 생성 ────────────────────────────────────────────────────────────
    @classmethod
    def from_env(cls) -> "CoupangPartners | None":
        access_key = (os.environ.get("COUPANG_ACCESS_KEY") or "").strip()
        secret_key = (os.environ.get("COUPANG_SECRET_KEY") or "").strip()
        if not access_key or not secret_key:
            return None
        return cls(access_key, secret_key)

    @staticmethod
    def is_configured() -> bool:
        return bool(
            (os.environ.get("COUPANG_ACCESS_KEY") or "").strip()
            and (os.environ.get("COUPANG_SECRET_KEY") or "").strip()
        )

    # ── 서명 ────────────────────────────────────────────────────────────
    def _authorization(self, method: str, path: str, query: str = "") -> str:
        signed_date = datetime.now(timezone.utc).strftime("%y%m%dT%H%M%SZ")
        message = signed_date + method.upper() + path + query
        signature = hmac.new(
            self.secret_key.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return (
            f"CEA algorithm=HmacSHA256, access-key={self.access_key}, "
            f"signed-date={signed_date}, signature={signature}"
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote) if params else ""
        url = API_DOMAIN + path + (f"?{query}" if query else "")
        headers = {
            "Authorization": self._authorization(method, path, query),
            "Content-Type": "application/json;charset=UTF-8",
            "Accept": "application/json",
        }
        last_error: Exception | str | None = None
        for attempt in range(RETRIES + 1):
            try:
                resp = self.session.request(
                    method,
                    url,
                    headers=headers,
                    json=body,
                    timeout=self.timeout,
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("rCode") == "0":
                        return payload
                    # rCode 400 등: 재시도해도 결과가 같으므로 바로 예외
                    raise CoupangError(
                        f"{method} {path} rCode={payload.get('rCode')} {payload.get('rMessage')}"
                    )
                last_error = f"HTTP {resp.status_code} {resp.text[:200]}"
            except CoupangError:
                raise
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
            if attempt < RETRIES:
                time.sleep(1.5 * (attempt + 1))
        raise CoupangError(f"{method} {path} 실패: {last_error}")

    # ── API ─────────────────────────────────────────────────────────────
    def goldbox(self) -> list[dict[str, Any]]:
        """쿠팡 골드박스 상품 목록."""
        payload = self._request("GET", GOLDBOX_PATH)
        items = payload.get("data") or []
        if isinstance(items, dict):  # 방어적 처리
            items = items.get("productData") or []
        for item in items:
            match = re.search(r"lptag=([A-Za-z0-9]+)", item.get("productUrl", "") or "")
            if match and not self.partner_tag:
                self.partner_tag = match.group(1)
        return items

    def deeplink(self, urls: Iterable[str]) -> dict[str, dict[str, str]]:
        """상품 URL 목록 → {원본주소: {shorten_url, landing_url}} (변환 실패한 주소는 빠짐)."""
        unique: list[str] = []
        for url in urls:
            if url and url not in unique:
                unique.append(url)

        result: dict[str, dict[str, str]] = {}
        for start in range(0, len(unique), DEEPLINK_BATCH):
            chunk = unique[start : start + DEEPLINK_BATCH]
            try:
                payload = self._request("POST", DEEPLINK_PATH, body={"coupangUrls": chunk})
            except CoupangError as exc:
                print(f"[warn] deeplink 변환 실패({len(chunk)}건): {exc}", file=sys.stderr)
                continue
            for item in payload.get("data") or []:
                original = item.get("originalUrl")
                shortened = item.get("shortenUrl")
                if original and shortened:
                    result[original] = {
                        "shorten_url": shortened,
                        "landing_url": item.get("landingUrl") or "",
                    }
        return result

    def search(self, keyword: str, limit: int = 5) -> dict[str, Any]:
        """키워드 상품 검색 (참고용)."""
        return self._request(
            "GET",
            SEARCH_PATH,
            params={"keyword": keyword, "limit": limit},
        )


def summarize_products(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """골드박스 응답을 사이트에서 쓰기 좋은 형태로 정리(디버그용)."""
    return [
        {
            "productId": item.get("productId"),
            "productName": item.get("productName"),
            "productPrice": item.get("productPrice"),
            "categoryName": item.get("categoryName"),
            "isRocket": item.get("isRocket"),
        }
        for item in items
    ]


if __name__ == "__main__":
    client = CoupangPartners.from_env()
    if client is None:
        print("COUPANG_ACCESS_KEY / COUPANG_SECRET_KEY 환경변수가 필요합니다.")
        raise SystemExit(1)
    if len(sys.argv) < 2:
        print("Usage: coupang.py goldbox | deeplink <url> [url…]")
        raise SystemExit(1)
    if sys.argv[1] == "goldbox":
        products = client.goldbox()
        print(f"골드박스 {len(products)}건 · 파트너 태그 {client.partner_tag}")
        print(json.dumps(summarize_products(products), ensure_ascii=False, indent=1))
    elif sys.argv[1] == "deeplink":
        print(json.dumps(client.deeplink(sys.argv[2:]), ensure_ascii=False, indent=1))
