# 핫딜레이더 (Hotdeal Radar)

국내 공개 핫딜 게시판(뽐뿌 RSS · 클리앙 알뜰구매)을 **매시간 자동 수집**해 한 화면에 보여주는
실시간 핫딜·최저가 큐레이션 사이트입니다.

**서버비 0원** 구조입니다. 서버 없이 **GitHub Actions**(수집) + **GitHub Pages**(웹)만으로 돌아갑니다.

- 사이트: https://dkar5152-spec.github.io/hotdeal-radar/ (Pages 활성화 후)
- 데이터(JSON): [`data/deals.json`](data/deals.json)

---

## 구조

```
├── index.html                        # 웹 화면 (정적 핫딜 목록 포함)
├── style.css                         # 화이트 기본 + 다크 테마, 반응형 UI
├── app.js                            # JSON 로딩 · 필터 · 검색 · 렌더링
├── data/deals.json                   # 수집 결과 (Actions가 자동 커밋)
├── scripts/fetch_deals.py            # 수집 스크립트 (게시판 + 쿠팡 골드박스)
├── scripts/render_static.py          # 검색봇용 정적 스냅샷(index.html·sitemap.xml) 생성
├── scripts/make_og_image.py          # 공유 카드(assets/og-image.png) 생성
├── scripts/coupang.py                # 쿠팡 파트너스 Open API 클라이언트(HMAC 서명 · 딜링크)
├── scripts/notify_telegram.py         # 신규 핫딜 텔레그램 채널 알림(중복 방지 · 카드 메시지)
├── requirements.txt
└── .github/workflows/update-deals.yml  # 매시간 자동 수집 워크플로우
```

### 데이터 흐름

```
[뽐뿌 RSS] ─┐
[클리앙 게시판] ├─→ fetch_deals.py ─→ data/deals.json ─→ GitHub Pages(index.html) ─→ 방문자
[쿠팡 골드박스] ┘        ▲                              ▲
(파트너스 Open API)      └── GitHub Actions (매시 07분, cron) ── Secrets: COUPANG_ACCESS_KEY / SECRET_KEY
```

## 수집원

| 수집원 | 주소 | 비고 |
|---|---|---|
| 뽐뿌 · 뽐뿌게시판 | `https://www.ppomppu.co.kr/rss.php?id=ppomppu` | 공식 RSS |
| 뽐뿌 · 쇼핑뽐뿌 | `https://www.ppomppu.co.kr/rss.php?id=pmarket` | 공식 RSS |
| 뽐뿌 · 해외뽐뿌 | `https://www.ppomppu.co.kr/rss.php?id=ppomppu4` | 공식 RSS |
| 클리앙 · 알뜰구매 | `https://www.clien.net/service/board/jirum` | 목록 HTML 2페이지 |
| 쿠팡 · 골드박스 | `…/openapi/v1/products/goldbox` | 쿠팡 파트너스 Open API (키 필요) |

- 한 곳이 막히거나 구조가 바뀌어도 나머지 수집원으로 계속 동작합니다(수집 상태는 `deals.json`의 `sources`에 기록).
- 요청은 매시간 수집원당 1~2회, 요청 사이 1.5초 지연을 둡니다. 개인 프로젝트 수준의 가벼운 사용을 전제로 합니다.

## 로컬 실행

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/fetch_deals.py -v        # data/deals.json 갱신
python -m http.server 8000             # http://localhost:8000 에서 화면 확인
```

> `index.html`을 파일로 바로 열면 `fetch`가 막히는 브라우저가 있어, 위처럼 간단한 서버로 여는 편이 안전합니다.

## 화면 기능

- 컴팩트한 딜 목록(썸네일·쇼핑몰 배지·태그·가격·출처·등록 시간·추천수) — 모바일 1열, 데스크톱 2열
- **쿠팡 골드박스 특가 줄** — 쿠팡 파트너스 API로 받은 오늘의 특가를 상단에 가로 스크롤로 노출(키가 없으면 자동으로 숨김)
- 수익 링크에는 `쿠팡에서 보기` 버튼(쿠팡 상품 페이지로 이동, 행 전체는 원문 게시글로 이동)
- 쇼핑몰 탭: **전체 / 쿠팡 / 네이버 / 기타** (+ 자주 올라오는 쇼핑몰 자동 탭), 카테고리 셀렉트
- 검색(제목·쇼핑몰·태그), 정렬(최신순 / 추천순 / 가격 낮은순)
- 화이트 기본 테마 + 다크 테마 전환(선택값 저장)
- 상단 **대가성 고지** 영역(제휴 마케팅 수수료 안내)
- 5분마다 자동 새로고침, 새 데이터는 `NEW` 배지 표시

## 검색 노출(SEO) 구조

`index.html` 은 `data/deals.json` 을 JS로 그리기 때문에, 크롤러가 JS를 실행하지 않으면 본문이 비어 보입니다.
그래서 최신 핫딜 40건(쿠팡 골드박스 최대 12건 + 게시판 최신순)을 **정적 HTML 목록**으로 `index.html` 안에 심어 둡니다.

- 생성: `python scripts/render_static.py` (검증: `--check`)
- 갱신 위치
  - `index.html` 의 `<!-- STATIC_DEALS:START … END -->` 사이
  - `index.html` `<head>` 의 `<!-- STATIC_JSONLD:START … END -->` (schema.org `ItemList`)
  - `sitemap.xml` 의 `<lastmod>`
- `fetch_deals.py` 가 `data/deals.json` 을 저장한 뒤 자동으로 호출합니다(`--no-static` 로 생략 가능).
- 워크플로는 `data/deals.json` 만 커밋하는 구조라, **Actions 러너에서는 `render_static.py` 가 직접 index.html·sitemap.xml 을 커밋·푸시**합니다(워크플로 파일은 건드리지 않음).

## 보안 원칙

- **API 키·비밀번호·개인정보를 이 저장소에 커밋하지 않습니다.** `.gitignore`가 `.env`, `coupang-api.json` 등을 차단합니다.
- 쿠팡 파트너스 등 비밀키는 2단계에서 **GitHub Actions Secrets**(`Settings → Secrets and variables → Actions`)에만 저장하고, 워크플로우에서 환경변수로 주입합니다.
- 저장소에 들어가는 것은 공개 게시판에서 수집한 제목·가격·링크뿐입니다.

## 운영 메모

- Actions는 기본 브랜치에서만 스케줄이 돌아갑니다.
- 저장소 `Settings → Actions → General → Workflow permissions` 가 **Read and write** 여야 자동 커밋이 됩니다.
- 수집원 구조가 바뀌면 `scripts/fetch_deals.py`의 해당 파서만 손보면 됩니다.

## 2단계 로드맵

1. **쿠팡 파트너스 API 연동 — 완료 (2026-12-03)**
   - `scripts/coupang.py`가 골드박스 특가를 받아 오고, 상품마다 **내 파트너스 단축 링크**(`link.coupang.com/a/…`)를 붙입니다.
   - 뽐뿌 · 클리앙 게시글은 상세 페이지에서 **실제 판매처 주소**를 읽어(뽐뿌 ‘바로가기’의 base64 target, 클리앙 `span.outlink`) 쿠팡 상품이면 정규 상품 URL 로 바꿔 수익 링크로 변환합니다. 한 번 확인한 글은 `links_checked_at`으로 표시해 다시 읽지 않습니다(실행당 기본 25건).
   - `deeplink` API 는 `AFFSDP` 주소가 아니라 `https://www.coupang.com/vp/products/<productId>` 를 받아야 동작합니다. 판매 종료 등으로 변환되지 않으면 응답의 `lptag` 만 내 태그로 바꾼 제휴 링크를 씁니다.
   - 키는 **GitHub Actions Secrets**에만 둡니다: `Settings → Secrets and variables → Actions` → `COUPANG_ACCESS_KEY`, `COUPANG_SECRET_KEY`. 키가 없으면 이 기능만 꺼지고 사이트는 그대로 동작합니다.
   - 대가성 문구(“이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.”)를 상단 고지·골드박스 영역·푸터에 표시합니다.
2. **텔레그램 알림 봇 — 완료 (2026-12-03)**
   - `scripts/notify_telegram.py` + `fetch_deals.py` 연동. `TELEGRAM_BOT_TOKEN`·`TELEGRAM_CHAT_ID` 가 **둘 다** 있을 때만 동작하고, 없으면 조용히 건너뜁니다.
   - 실행마다 **새로 들어온 딜만** 최대 5건(쿠팡 골드박스 우선 → 추천·댓글 반응순 → 최신순) 카드로 채널에 보냅니다. 보낸 딜 id는 `data/deals.json` 의 `telegram.sent_ids` 에 남겨 다시 보내지 않습니다.
   - 메시지에는 제목·가격·쇼핑몰·배지·바로가기 링크, 하단 `전체 핫딜 보기` 링크, 쿠팡 링크가 포함되면 대가성 문구가 들어갑니다.
   - 미리보기: `python scripts/notify_telegram.py --dry-run` · 단독 발송 테스트: `--test 2`
3. **유입 채널 확장** — 진행 중 (2026-12-10)
   - 검색 유입용 정적 핫딜 목록(40건)을 `index.html` 에 생성 — `scripts/render_static.py`
   - ItemList 구조화 데이터, `sitemap.xml` lastmod 자동 갱신
   - 남은 일: 상품별 개별 정적 페이지, 커뮤니티 공유용 요약 카드

## 고지

이 사이트는 쿠팡 파트너스 등 제휴 마케팅의 일환으로 일정액의 수수료를 제공받을 수 있습니다.
수집한 딜의 가격·재고·혜택은 판매처 사정에 따라 달라질 수 있으며, 결제 전 판매처에서 확인해야 합니다.
게시물 삭제를 원하는 작성자는 저장소 이슈로 알려 주세요.
