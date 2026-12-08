# 안모닷컴 · 안성의 모든 것

안성 시민과 방문객을 위한 공개 웹 포털입니다. 안성시 공식 누리집의 최신 소식을 **매일 두 번 자동으로 모아** 보여 주고, 공공포털 20곳·생활정보·교통 정보를 한 화면에 담았습니다.

- 공개 주소: <https://gthan74-ops.github.io/anmo-potal/>
- 운영: 아지트 안성 (대표 한규태) · 문의 kthan74@naver.com

## 구성

| 경로 | 설명 |
| --- | --- |
| `index.html` | 포털 화면 (단일 파일, 빌드 없음) |
| `data/feed.json` | 자동 수집된 소식 데이터 (워크플로우가 갱신) |
| `scripts/fetch_anseong_news.py` | 안성시 공식 사이트 수집기 (표준 라이브러리만 사용) |
| `.github/workflows/update-news.yml` | 매일 09:00 / 15:00 (KST) 자동 수집 · 커밋 |

> 배포 브랜치: GitHub Pages는 이 저장소의 **`gh-pages` 브랜치(/(root))** 를 서비스합니다. `main`의 내용을 그대로 올려 두었고, 수집 워크플로우는 `main` 커밋 후 `gh-pages`로도 미러링합니다. (저장소 Settings → Pages에서 Source를 `main`으로 바꾸면 미러링 단계는 지워도 됩니다.)

## 소식 수집원 (모두 안성시 공식 페이지만 사용)

1. 안성시청 보도자료 — `/portal/saeol/newsList.do`
2. 안성시청 고시·공고 — `/portal/saeol/gosiList.do`
3. 안성시청 공지사항 — `/portal/bbs/list.do` (ptIdx=16)
4. 안성 배움e(평생학습관) 공지 — `/edu/portal/bbs/list.do` (ptIdx=228)
5. 안성맞춤아트홀 공연·전시 — `/arthall/concert/list.do`

한 곳이 막히거나 구조가 바뀌어도 나머지 수집원으로 계속 동작하며, 5곳에서 고르게 최대 16건을 뽑아 최신순으로 싣습니다. 8건 미만이면 워크플로우가 실패로 표시되어 문제를 바로 알 수 있습니다.

## 자동 갱신 흐름

```
[GitHub Actions, 매일 09:00·15:00 KST]
   → python3 scripts/fetch_anseong_news.py
   → data/feed.json 갱신
   → 변경이 있으면 자동 커밋·푸시
   → GitHub Pages가 새 feed.json을 서비스
   → index.html이 페이지 로드 시 ./data/feed.json 을 fetch 해 카드 갱신
```

수동 실행: 저장소 **Actions → 안성 소식 자동 수집 → Run workflow**, 또는

```bash
python3 scripts/fetch_anseong_news.py            # data/feed.json 생성
python3 scripts/fetch_anseong_news.py --check    # 파일 저장 없이 결과만 확인
```

## 화면 동작

- 소식 카드 4건 × 최대 4페이지, 카테고리 탭(시정·혜택 / 일자리·교육 / 문화·관광 / 교통·로컬) 필터.
- 카드를 누르면 상세 모달에서 요약 본문과 **원문 사이트 열기 ↗**(새 탭) 링크를 제공합니다.
- `data/feed.json`을 못 불러오면(오프라인·최초 배포 직후) 내장 16건으로 자동 대체합니다.
- 날씨·대기질은 Open-Meteo에서 브라우저가 직접 받아 표시하며, 실패하면 안내 문구로 대체합니다.

## 주의

- 본문은 공식 게시글에서 발췌(최대 600자)한 요약이며, 전문과 첨부파일은 원문 링크에서 확인합니다. 각 게시글의 공공누리 이용조건을 따릅니다.
- 사이트 구조가 바뀌어 수집량이 급감하면 `scripts/fetch_anseong_news.py`의 파서를 갱신해야 합니다.
