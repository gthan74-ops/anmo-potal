# 페이지 스크립트 회귀 검사

`index.html` 안의 스크립트를 quickjs로 실행해 카드 렌더링·상세 모달·필터·폴백·이스케이프를 확인합니다.

```bash
pip install quickjs
python3 tests/check_page.py     # PASS / FAIL
```

DOM은 최소 스텁으로 대체하며, `data/feed.json`의 실제 수집 데이터를 그대로 사용합니다.
