# 🔥 핫딜레이더 (Hotdeal Radar)

국내 공개 핫딜 게시판(뽐뿌 RSS · 클리앙 알뜰구매)을 **매시간 자동 수집**해 한 화면에 보여주는
실시간 핫딜·최저가 큐레이션 사이트입니다.

**서버비 0원** 구조입니다. 서버 없이 **GitHub Actions**(수집) + **GitHub Pages**(웹)만으로 돌아갑니다.

- 사이트: https://dkar5152-spec.github.io/hotdeal-radar/ (Pages 활성화 후)
- 데이터(JSON): [`data/deals.json`](data/deals.json)

---

## 구조

```
├── index.html                        # 웹 화면
├── style.css                         # 다크/라이트 테마, 반응형 UI
├── app.js                            # JSON 로딩 · 필터 · 검색 · 렌더링
├── data/deals.json                   # 수집 결과 (Actions가 자동 커밋)
├── scripts/fetch_deals.py            # 수집 스크립트
├── requirements.txt
└── .github/workflows/update-deals.yml  # 매시간 자동 수집 워크플로우
```

### 데이터 흐름

```
[뽐뿌 RSS] ─┐
            ├─→ fetch_deals.py ─→ data/deals.json ─→ GitHub Pages(index.html) ─→ 방문자
[클리앙 게시판] ┘        ▲
                        └── GitHub Actions (매시 07분, cron)
```

## 수집원

| 수집원 | 주소 | 비고 |
|---|---|---|
| 뽐뿌 · 뽐뿌게시판 | `https://www.ppomppu.co.kr/rss.php?id=ppomppu` | 공식 RSS |
| 뽐뿌 · 쇼핑뽐뿌 | `https://www.ppomppu.co.kr/rss.php?id=pmarket` | 공식 RSS |
| 뽐뿌 · 해외뽐뿌 | `https://www.ppomppu.co.kr/rss.php?id=ppomppu4` | 공식 RSS |
| 클리앙 · 알뜰구매 | `https://www.clien.net/service/board/jirum` | 목록 HTML 2페이지 |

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

- 실시간 카드 목록(썸네일·쇼핑몰 배지·가격·출처·등록 시간·추천수)
- 쇼핑몰 필터: **전체 / 쿠팡 / 네이버 / 기타** (+ 자주 올라오는 쇼핑몰 자동 칩)
- 검색(제목·쇼핑몰·태그), 정렬(최신순 / 추천순 / 가격 낮은순)
- 다크·라이트 테마 전환(브라우저 설정 존중, 선택값 저장)
- 모바일 2열 · 데스크톱 다열 반응형 그리드
- 상단 **대가성 고지** 영역(제휴 마케팅 수수료 안내)
- 5분마다 자동 새로고침, 새 데이터는 `NEW` 배지 표시

## 보안 원칙

- **API 키·비밀번호·개인정보를 이 저장소에 커밋하지 않습니다.** `.gitignore`가 `.env`, `coupang-api.json` 등을 차단합니다.
- 쿠팡 파트너스 등 비밀키는 2단계에서 **GitHub Actions Secrets**(`Settings → Secrets and variables → Actions`)에만 저장하고, 워크플로우에서 환경변수로 주입합니다.
- 저장소에 들어가는 것은 공개 게시판에서 수집한 제목·가격·링크뿐입니다.

## 운영 메모

- Actions는 기본 브랜치에서만 스케줄이 돌아갑니다.
- 저장소 `Settings → Actions → General → Workflow permissions` 가 **Read and write** 여야 자동 커밋이 됩니다.
- 수집원 구조가 바뀌면 `scripts/fetch_deals.py`의 해당 파서만 손보면 됩니다.

## 2단계 로드맵

1. **쿠팡 파트너스 API 연동** — Actions Secrets에 `COUPANG_ACCESS_KEY` / `COUPANG_SECRET_KEY` 등록 → 파트너스 상품을 별도 섹션으로 수집, 제휴 링크 자동 생성.
2. **텔레그램 알림 봇** — 새 딜 중 추천·가격 조건을 넘는 것만 채널로 발송(`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`).
3. **유입 채널 확장** — 검색 유입용 상품별 정적 페이지 생성, 메타태그/사이트맵, 커뮤니티 공유용 요약 카드.

## 고지

이 사이트는 쿠팡 파트너스 등 제휴 마케팅의 일환으로 일정액의 수수료를 제공받을 수 있습니다.
수집한 딜의 가격·재고·혜택은 판매처 사정에 따라 달라질 수 있으며, 결제 전 판매처에서 확인해야 합니다.
게시물 삭제를 원하는 작성자는 저장소 이슈로 알려 주세요.
