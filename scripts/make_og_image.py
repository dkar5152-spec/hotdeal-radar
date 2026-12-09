#!/usr/bin/env python3
"""
핫딜레이더 - 공유 카드(OG 이미지) 생성기
=========================================

`assets/og-image.png` (1200x630) 를 만듭니다. 카카오톡·당근·스레드·X 공유 미리보기에 쓰입니다.
사이트 화이트 테마와 같은 색/타이포를 사용하므로, 디자인을 바꾸면 이 스크립트도 함께 고쳐 주세요.

사용법
  python scripts/make_og_image.py            # assets/og-image.png 갱신
  python scripts/make_og_image.py --out x.png
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT_REGULAR = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"

W, H = 1200, 630
SCALE = 2  # 안티에일리어싱용 배율

BG = "#ffffff"
SOFT = "#f6f7f9"
LINE = "#e9ebee"
TEXT = "#17191c"
TEXT_2 = "#4e5968"
TEXT_3 = "#8b95a1"
ACCENT = "#e53935"
ACCENT_WEAK = "#fdecea"


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_REGULAR, size * SCALE)


def text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], content: str, size: int, fill: str, *, bold: float = 0) -> None:
    """bold 는 같은 색 stroke 를 겹쳐 굵기를 흉내 낸다(레귤러 폰트만 있을 때)."""
    stroke = max(0, int(bold * SCALE))
    draw.text(
        (xy[0] * SCALE, xy[1] * SCALE),
        content,
        font=font(size),
        fill=fill,
        stroke_width=stroke,
        stroke_fill=fill,
    )


def measure(size: int, content: str) -> tuple[int, int]:
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    box = probe.textbbox((0, 0), content, font=font(size))
    return box[2] - box[0], box[3] - box[1]


def rounded(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], radius: int, fill: str | None = None, outline: str | None = None, width: int = 1) -> None:
    draw.rounded_rectangle(
        tuple(value * SCALE for value in box),
        radius=radius * SCALE,
        fill=fill,
        outline=outline,
        width=width * SCALE,
    )


def build() -> Image.Image:
    image = Image.new("RGB", (W * SCALE, H * SCALE), BG)
    draw = ImageDraw.Draw(image)

    # 배경: 아주 옅은 그레이 블록
    draw.rectangle((0, 0, 470 * SCALE, H * SCALE), fill=SOFT)

    # 로고
    rounded(draw, (72, 78, 72 + 46, 78 + 46), 12, fill=ACCENT)
    bolt_w, bolt_h = measure(24, "핫")
    text(draw, (72 + (46 - bolt_w // SCALE) // 2, 78 + (46 - bolt_h // SCALE) // 2 - 2), "핫", 24, "#ffffff", bold=1)
    text(draw, (132, 84), "핫딜레이더", 26, TEXT, bold=1)
    text(draw, (132, 116), "오늘의 핫딜 · 최저가 모음", 14, TEXT_3)

    # 헤드라인
    text(draw, (72, 200), "오늘 올라온", 46, TEXT, bold=1.2)
    text(draw, (72, 258), "핫딜을 한 화면에", 46, TEXT, bold=1.2)
    draw.rectangle((72 * SCALE, 340 * SCALE, 132 * SCALE, 345 * SCALE), fill=ACCENT)
    text(draw, (72, 370), "뽐뿌 · 클리앙 알뜰구매 · 쿠팡 골드박스", 20, TEXT_2)
    text(draw, (72, 402), "특가를 정리해 매시간 새로 올립니다", 20, TEXT_2)

    # 사이트 주소
    rounded(draw, (72, 480, 404, 528), 10, fill="#ffffff", outline=LINE)
    text(draw, (92, 494), "dkar5152-spec.github.io/hotdeal-radar", 17, TEXT_3)

    # 오른쪽: 딜 카드 목록 목업
    card_x, card_y, card_w = 560, 108, 560
    rounded(draw, (card_x, card_y, card_x + card_w, card_y + 414), 16, fill="#ffffff", outline=LINE)

    rows = [
        ("쿠팡", "무선 청소기 필터 세트 4개입", "9,900원", True),
        ("네이버", "국산 콩 두유 190ml 20팩", "12,500원", False),
        ("지마켓", "대방어 슬라이스 500g", "17,580원", False),
    ]
    y = card_y + 30
    for index, (shop, title, price, highlight) in enumerate(rows):
        rounded(draw, (card_x + 28, y, card_x + 28 + 66, y + 66), 10, fill=SOFT if not highlight else ACCENT_WEAK)
        text(draw, (card_x + 46, y + 22), shop, 12, ACCENT if highlight else TEXT_3, bold=0.6)

        text(draw, (card_x + 112, y + 6), title, 19, TEXT, bold=0.4)
        text(draw, (card_x + 112, y + 38), price, 21, ACCENT, bold=1)
        text(draw, (card_x + 112 + measure(21, price)[0] // SCALE + 12, y + 44), "무료배송", 12, TEXT_3)

        y += 66 + 34
        if index < len(rows) - 1:
            draw.rectangle(
                ((card_x + 28) * SCALE, (y - 17) * SCALE, (card_x + card_w - 28) * SCALE, (y - 16) * SCALE),
                fill=LINE,
            )

    text(draw, (card_x + 28, card_y + 366), "쇼핑몰 · 카테고리 필터와 검색으로 바로 비교", 14, TEXT_3)

    return image.resize((W, H), Image.LANCZOS)


def main() -> int:
    parser = argparse.ArgumentParser(description="공유 카드(OG 이미지)를 만듭니다.")
    parser.add_argument("--out", default=None, help="저장 경로 (기본 assets/og-image.png)")
    args = parser.parse_args()

    out = Path(args.out) if args.out else ROOT / "assets" / "og-image.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    build().save(out, "PNG", optimize=True)
    print(f"저장 완료: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
