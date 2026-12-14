#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
안모닷컴(안성의 모든 것) 자동 소식 수집기
==========================================

안성시 공식 누리집(anseong.go.kr)의 공개 게시판에서 최신 소식을 수집해
`data/feed.json` 으로 저장합니다. GitHub Actions(`update-news.yml`)가
매일 09:00 / 15:00 (KST) 이 스크립트를 실행합니다.

수집원
  1. 안성시청 보도/해명자료   /portal/saeol/newsList.do
  2. 안성시청 고시/공고        /portal/saeol/gosiList.do
  3. 안성시청 공지사항         /portal/bbs/list.do
  4. 안성 배움e(평생학습관)    /edu/portal/bbs/list.do
  5. 안성맞춤아트홀 공연·전시   /arthall/concert/list.do

출력 항목: id, cat, source, icon, title, body, url, date
표준 라이브러리만 사용합니다(pip 의존성 없음).
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import random
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "https://www.anseong.go.kr"
KST = timezone(timedelta(hours=9))

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)

TARGET_ITEMS = 16          # 피드에 싣는 최대 건수 (4건 × 1~4페이지)
MAX_PER_SOURCE = 6         # 한 수집원에서 가져오는 최대 건수
MIN_OK_ITEMS = 8           # 이보다 적으면 비정상 실행으로 간주
BODY_LIMIT = 600           # 모달 본문 최대 길이(글자)
DETAIL_TIMEOUT = 12        # 상세 본문 요청 1회 제한 시간(초)
DETAIL_WORKERS = 4         # 상세 본문 동시 요청 수(서버 부담을 낮게 유지)
LIST_TIMEOUT = 20          # 목록 요청 1회 제한 시간(초)

CAT_CITY = "시정·혜택"
CAT_JOB = "일자리·교육"
CAT_CULTURE = "문화·관광"
CAT_TRANSIT = "교통·로컬"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def fetch(url: str, timeout: int = 25, retries: int = 2) -> str:
    """공개 페이지를 가져와 UTF-8 문자열로 돌려준다. 실패 시 예외."""
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
                    "Cache-Control": "no-cache",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
            try:
                return raw.decode(charset, errors="replace")
            except LookupError:
                return raw.decode("utf-8", errors="replace")
        except (urllib.error.URLError, urllib.error.HTTPError, socket.timeout, OSError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1) + random.random())
    raise RuntimeError(f"fetch failed: {url} ({last_err})") from last_err


# ---------------------------------------------------------------------------
# HTML 유틸
# ---------------------------------------------------------------------------
TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>", re.S | re.I)


def html_to_text(fragment: str) -> str:
    """HTML 조각을 줄바꿈이 살아 있는 평문으로 바꾼다."""
    s = SCRIPT_RE.sub(" ", fragment)
    # 화면 낭독기용 숨김 텍스트(예: 새 글 배지)는 제목에 붙지 않게 뺀다
    s = re.sub(r'(?is)<span[^>]*class="[^"]*blind[^"]*"[^>]*>.*?</span>', " ", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|dd|dt|td)>", "\n", s)
    s = TAG_RE.sub("", s)
    s = htmllib.unescape(s)
    s = s.replace("\u00a0", " ").replace("\u200b", "")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def norm_date(raw: str) -> str:
    """'2026.12.08' / '2026-12-08' / '2026.12.08 10:20' → 'YYYY-MM-DD'."""
    m = re.search(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", raw or "")
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{y:04d}-{mo:02d}-{d:02d}"


def is_http_url(url: str) -> bool:
    return bool(re.match(r"^https?://", url or ""))


def table_rows(html: str, table_marker: str) -> list[str]:
    """지정한 <table> 안의 <tr> 조각 목록."""
    start = html.find(table_marker)
    if start < 0:
        return []
    end = html.find("</table>", start)
    if end < 0:
        end = start + 200_000
    chunk = html[start:end]
    return re.findall(r"<tr[^>]*>(.*?)</tr>", chunk, re.S)


def cells(row: str) -> list[str]:
    return re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)


def pick_date(row_cells: list[str]) -> str:
    for c in reversed(row_cells):
        t = html_to_text(c)
        if re.fullmatch(r"\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}", t):
            return norm_date(t)
    m = re.search(r"(\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2})", html_to_text(row))
    return norm_date(m.group(1)) if m else ""


# 원문 페이지가 인코딩 오류로 글자를 '?'로 깨뜨려 내려보내는 경우를 보정한다.
TITLE_FIXES = {
    "수면임?": "수면임대",
    # 목록 마크업의 부제가 제목 뒤에 붙어 잘린 경우
    "조정 하수도 요금, 2027년부터 이렇게 달...": "조정",
}


def clean_title(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    t = t.replace("“", "‘").replace("”", "’")
    t = re.sub(r"\s*새\s*글$", "", t).strip()
    for broken, fixed in TITLE_FIXES.items():
        t = t.replace(broken, fixed)
    return t


# ---------------------------------------------------------------------------
# 상세 본문 추출
# ---------------------------------------------------------------------------
BODY_STOP_MARKERS = ("첨부 파일", "첨부파일", "본 공공저작물은", "페이지 만족도", "목록")


def extract_body(page_html: str, title: str = "") -> str:
    """게시글 상세 페이지에서 본문만 뽑아 정리한다."""
    idx = page_html.find('class="view_cont')
    if idx < 0:
        idx = page_html.find('class="bod_view')
    if idx < 0:
        return ""
    tag_end = page_html.find(">", idx)
    body_start = tag_end + 1 if tag_end > 0 else idx
    end_candidates = [page_html.find(d, body_start) for d in ('class="control', 'class="btn_wrap', 'class="board_btn')]
    end_candidates = [e for e in end_candidates if e > 0]
    end = min(end_candidates) if end_candidates else body_start + 30_000
    text = html_to_text(page_html[body_start:end])

    # 본문 끝에 따라붙는 안내 문구 제거
    cut = len(text)
    for marker in BODY_STOP_MARKERS:
        p = text.find(marker)
        if 0 < p < cut:
            cut = p
    text = text[:cut].strip()

    # 제목이 본문 안에 다시 나오면 그 앞의 페이지 군더더기를 잘라낸다
    if title:
        key = re.sub(r"\s+", "", title)
        norm_lines = [re.sub(r"\s+", "", ln) for ln in text.split("\n")]
        for i, ln in enumerate(norm_lines):
            if key and key in ln and len(ln) <= len(key) + 2:
                text = "\n".join(text.split("\n")[i + 1:])
                break

    # 제목·메타데이터 중복 줄 정리
    lines = [ln.strip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln]
    if title and len(lines) > 1:
        # 첫 줄이 제목과 사실상 같은 줄일 때만 중복으로 보고 지운다.
        # (본문 첫 문장이 제목으로 시작하는 경우까지 지우면 본문이 통째로 사라진다)
        first = lines[0].replace(" ", "")
        key = title.replace(" ", "")
        if first and key in first and len(first) <= len(key) + 2:
            lines = lines[1:]
    meta_re = re.compile(
        r"^(고시공고번호|등록일|담당부서|작성자|작성일|배포일|조회수?|분류|첨부)\s*[:：]"
    )
    lines = [ln for ln in lines if not meta_re.match(ln)]

    body = "\n".join(lines)
    body = re.sub(r"[ \t]+", " ", body)
    body = re.sub(r"\n{2,}", "\n", body).strip()
    if len(body) > BODY_LIMIT:
        body = body[:BODY_LIMIT].rstrip()
        # 문장 중간에서 잘리면 마지막 문장부호 뒤로 정리
        for mark in (".", "다.", "요.", "!", "?"):
            p = body.rfind(mark)
            if p > BODY_LIMIT * 0.55:
                body = body[: p + len(mark)]
                break
        body = body.rstrip() + " …"
    return body


# ---------------------------------------------------------------------------
# 카테고리 분류
# ---------------------------------------------------------------------------
JOB_RE = re.compile(r"채용|모집|강사|수강|교육|평생학습|일자리|취업|인턴|공모|지원사업|장학|아카데미")
CULTURE_RE = re.compile(r"공연|전시|축제|문화예술|문화관광|문화가 있는|기획전|음악회|아트홀|박물관|미술|문학관|관광|체험")
TRANSIT_RE = re.compile(r"버스|교통|도로|주차|택시|철도|노선|운행")
WELFARE_RE = re.compile(r"복지|지원금|수당|카드|혜택|의료|보건|건강|돌봄|아동|어르신|청년")


def classify(title: str, default: str) -> str:
    t = title or ""
    if CULTURE_RE.search(t):
        return CAT_CULTURE
    if JOB_RE.search(t):
        return CAT_JOB
    if TRANSIT_RE.search(t):
        return CAT_TRANSIT
    if WELFARE_RE.search(t):
        return CAT_CITY
    return default


# ---------------------------------------------------------------------------
# 수집원별 목록 파서
# ---------------------------------------------------------------------------
def parse_saeol(html: str, kind: str) -> list[dict]:
    """보도자료(news) / 고시공고(gosi) 목록 표 파싱."""
    rows = table_rows(html, 'class="tableSt_list')
    out: list[dict] = []
    for row in rows:
        m = re.search(r"boardView\('1'\s*,\s*'(\d+)'\)", row)
        if not m:
            continue
        idx = m.group(1)
        td = cells(row)
        if len(td) < 3:
            continue
        title = ""
        for c in td:
            if "boardView" in c:
                a = re.search(r"<a[^>]*>(.*?)</a>", c, re.S)
                if a:
                    title = clean_title(html_to_text(a.group(1)))
                break
        if not title:
            continue
        date = pick_date(td)
        dept = ""
        for c in td:
            t = html_to_text(c)
            if t and t != title and not re.fullmatch(r"[\d.,\s]+", t) and not re.search(r"제?\d{4}-\d+", t):
                dept = re.sub(r"\s+", " ", t)
        if kind == "gosi":
            # 고시공고번호 셀(예: "안성시 공고 제2026-3246호")은 담당부서가 아니다
            dept = "" if re.search(r"(공고|고시)\s*제?\s*\d{4}", dept) else dept
        if kind == "news":
            url = f"{BASE}/portal/saeol/newsView.do?newsEpctNo={idx}&mId=0502010100"
        else:
            url = f"{BASE}/portal/saeol/gosiView.do?notAncmtMgtNo={idx}&mId=0501040000"
        out.append(
            {
                "board": kind,
                "idx": idx,
                "title": title,
                "dept": dept,
                "date": date,
                "url": url,
            }
        )
    return out


def cell_before_date(row_cells: list[str]) -> str:
    """날짜 셀 바로 앞 셀을 담당부서/작성자로 본다."""
    for i in range(len(row_cells) - 1, 0, -1):
        t = html_to_text(row_cells[i])
        if re.fullmatch(r"\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}", t):
            for prev in reversed(row_cells[:i]):
                pt = re.sub(r"\s+", " ", html_to_text(prev)).strip()
                if pt and not re.fullmatch(r"[\d.,\s]+", pt):
                    return pt
            return ""
    return ""


def parse_bbs(html: str, site: str, m_id: str, pt_idx: str) -> list[dict]:
    """일반 게시판(공지사항·배움e) 목록 표 파싱."""
    rows = table_rows(html, 'class="bod_list')
    out: list[dict] = []
    for row in rows:
        m = re.search(r"goTo\.view\('[^']*'\s*,\s*'(\d+)'\s*,\s*'(\d+)'\s*,\s*'(\d+)'\)", row)
        if not m:
            continue
        b_idx, row_pt, row_mid = m.group(1), m.group(2), m.group(3)
        td = cells(row)
        if len(td) < 3:
            continue
        title = ""
        a = re.search(r"<a[^>]*>(.*?)</a>", row, re.S)
        if a:
            title = clean_title(html_to_text(a.group(1)))
        if not title:
            continue
        date = pick_date(td)
        dept = cell_before_date(td)
        if site == "edu":
            url = f"{BASE}/edu/portal/bbs/view.do?mId={row_mid}&bIdx={b_idx}&ptIdx={row_pt}"
        else:
            url = f"{BASE}/portal/bbs/view.do?mId={row_mid}&bIdx={b_idx}&ptIdx={row_pt}"
        out.append(
            {
                "board": site,
                "idx": b_idx,
                "title": title,
                "dept": dept,
                "date": date,
                "url": url,
            }
        )
    return out


def parse_arthall(html: str) -> list[dict]:
    """안성맞춤아트홀 공연·전시 목록 파싱."""
    out: list[dict] = []
    blocks = re.split(r'<div class="con_listInfo">', html)[1:]
    for raw_block in blocks:
        block = raw_block.split('<div class="fR">')[0]
        h4 = re.search(r"<h4[^>]*>(.*?)</h4>", block, re.S)
        if not h4:
            continue
        title = clean_title(html_to_text(h4.group(1)))
        if not title:
            continue
        fields: dict[str, str] = {}
        for li in re.findall(r"<li>(.*?)</li>", block, re.S):
            key = re.search(r'<span class="title">(.*?)</span>', li, re.S)
            val = re.search(r'<span class="sub">(.*?)</span>', li, re.S)
            if key and val:
                fields[clean_title(html_to_text(key.group(1)))] = clean_title(html_to_text(val.group(1)))
        period = fields.get("기간", "")
        start_date = norm_date(period.split("~")[0]) if period else ""
        # 상세 페이지 idx: 같은 블록 뒤쪽의 go_view('3389')
        idx_m = re.search(r"go_view\('(\d+)'\)", raw_block)
        idx = idx_m.group(1) if idx_m else ""
        body_parts = []
        for k in ("기간", "시간", "장소", "입장권", "관람연령"):
            if fields.get(k):
                body_parts.append(f"{k}: {fields[k]}")
        if not body_parts:
            continue
        out.append(
            {
                "board": "arthall",
                "idx": idx or title,
                "title": title,
                "dept": "안성맞춤아트홀",
                "date": start_date,
                "url": (
                    f"{BASE}/arthall/concert/view.do?idx={idx}&scCategory=&mId=0202010100"
                    if idx
                    else f"{BASE}/arthall/concert/list.do?mId=0202010100"
                ),
                "body": "\n".join(body_parts),
            }
        )
    return out


# ---------------------------------------------------------------------------
# 수집원 정의
# ---------------------------------------------------------------------------
SOURCES = [
    {
        "key": "news",
        "name": "안성시청 보도자료",
        "icon": "📰",
        "default_cat": CAT_CITY,
        "list_url": f"{BASE}/portal/saeol/newsList.do?mId=0502010100",
        "parse": lambda h: parse_saeol(h, "news"),
        "needs_detail": True,
    },
    {
        "key": "gosi",
        "name": "안성시청 고시·공고",
        "icon": "📢",
        "default_cat": CAT_CITY,
        "list_url": f"{BASE}/portal/saeol/gosiList.do?mId=0501040000",
        "parse": lambda h: parse_saeol(h, "gosi"),
        "needs_detail": True,
    },
    {
        "key": "notice",
        "name": "안성시청 공지사항",
        "icon": "📌",
        "default_cat": CAT_CITY,
        "list_url": f"{BASE}/portal/bbs/list.do?ptIdx=16&mId=0501010000",
        "parse": lambda h: parse_bbs(h, "portal", "0501010000", "16"),
        "needs_detail": True,
    },
    {
        "key": "edu",
        "name": "안성 배움e",
        "icon": "🎓",
        "default_cat": CAT_JOB,
        "list_url": f"{BASE}/edu/portal/bbs/list.do?ptIdx=228&mId=0901010000",
        "parse": lambda h: parse_bbs(h, "edu", "0901010000", "228"),
        "needs_detail": True,
    },
    {
        "key": "arthall",
        "name": "안성맞춤아트홀",
        "icon": "🎭",
        "default_cat": CAT_CULTURE,
        "list_url": f"{BASE}/arthall/concert/list.do?mId=0202010100",
        "parse": parse_arthall,
        "needs_detail": False,
    },
]


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# 메인 파이프라인
# ---------------------------------------------------------------------------
def collect() -> tuple[list[dict], list[dict]]:
    collected: dict[str, list[dict]] = {}
    report: list[dict] = []

    for src in SOURCES:
        try:
            page = fetch(src["list_url"], timeout=LIST_TIMEOUT)
            items = src["parse"](page)
        except Exception as exc:  # 수집원 하나가 죽어도 나머지는 계속
            log(f"[WARN] {src['name']} 목록 수집 실패: {exc}")
            report.append({"key": src["key"], "name": src["name"], "ok": False, "count": 0, "error": str(exc)})
            collected[src["key"]] = []
            continue

        # 중복·빈 제목 제거, 날짜 내림차순
        seen: set[str] = set()
        clean: list[dict] = []
        for it in items:
            if not it.get("title") or it["url"] in seen:
                continue
            seen.add(it["url"])
            clean.append(it)
        clean.sort(key=lambda x: x.get("date") or "0000-00-00", reverse=True)
        clean = clean[:MAX_PER_SOURCE]
        collected[src["key"]] = clean
        log(f"[OK] {src['name']}: {len(clean)}건 (목록 {len(items)}건)")
        report.append({"key": src["key"], "name": src["name"], "ok": bool(clean), "count": len(clean)})

    # 라운드로빈으로 수집원별 균형 있게 뽑기
    picked: list[tuple[dict, dict]] = []
    cursor = {src["key"]: 0 for src in SOURCES}
    while len(picked) < TARGET_ITEMS:
        progressed = False
        for src in SOURCES:
            key = src["key"]
            i = cursor[key]
            if i < len(collected[key]):
                picked.append((src, collected[key][i]))
                cursor[key] = i + 1
                progressed = True
                if len(picked) >= TARGET_ITEMS:
                    break
        if not progressed:
            break

    # 상세 본문 수집 (최종 선정분만, 동시 요청으로 전체 시간을 줄인다)
    detail_pages: dict[str, str] = {}
    need_detail = [it for src, it in picked if src["needs_detail"] and is_http_url(it["url"])]

    def _detail(pair: tuple[str, str]) -> tuple[str, str | None]:
        url, title = pair
        try:
            return url, fetch(url, timeout=DETAIL_TIMEOUT, retries=1)
        except Exception as exc:
            log(f"[WARN] 본문 수집 실패 {title[:30]}… : {exc}")
            return url, None

    if need_detail:
        started_detail = time.time()
        with ThreadPoolExecutor(max_workers=DETAIL_WORKERS) as pool:
            for url, page in pool.map(_detail, [(it["url"], it["title"]) for it in need_detail]):
                if page:
                    detail_pages[url] = page
        log(f"[OK] 상세 본문 {len(detail_pages)}/{len(need_detail)}건 · {time.time() - started_detail:.1f}s")

    feed_items: list[dict] = []
    for src, it in picked:
        body = it.get("body", "")
        if src["needs_detail"] and is_http_url(it["url"]):
            page = detail_pages.get(it["url"])
            if page:
                body = extract_body(page, it["title"]) or body
        if not body:
            body = "자세한 내용은 원문에서 확인해 주세요."
        dept = (it.get("dept") or "").strip()
        if re.fullmatch(r"(평생관리자|관리자|admin|운영자)", dept):
            dept = ""
        if dept and dept != src["name"] and len(dept) <= 30:
            body = f"{body}\n\n담당: {dept}".strip()

        cat = classify(it["title"], src["default_cat"])
        feed_items.append(
            {
                "id": f"{src['key']}-{re.sub(r'[^0-9A-Za-z_-]', '', str(it['idx']))[:24]}",
                "cat": cat,
                "source": src["name"],
                "icon": src["icon"],
                "title": it["title"],
                "body": body,
                "url": it["url"],
                "date": it.get("date") or "",
            }
        )

    today = datetime.now(KST).strftime("%Y-%m-%d")
    past = sorted([i for i in feed_items if (i["date"] or "") <= today],
                  key=lambda x: x["date"] or "0000-00-00", reverse=True)
    upcoming = sorted([i for i in feed_items if (i["date"] or "") > today],
                      key=lambda x: x["date"] or "9999-99-99")
    feed_items = past + upcoming
    return feed_items, report


def main() -> int:
    ap = argparse.ArgumentParser(description="안성 공식 사이트 소식 수집 → data/feed.json")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "feed.json"))
    ap.add_argument("--check", action="store_true", help="파일을 쓰지 않고 수집 결과만 검증")
    ap.add_argument("--force", action="store_true", help="내용이 같아도 feed.json을 다시 씀")
    args = ap.parse_args()

    started = datetime.now(KST)
    log(f"== 안모닷컴 소식 수집 시작 {started:%Y-%m-%d %H:%M:%S} KST")

    items, report = collect()

    now = datetime.now(KST)
    payload = {
        "updated": now.isoformat(timespec="seconds"),
        "updatedLabel": f"{now:%Y-%m-%d %H:%M} KST",
        "count": len(items),
        "items": items,
        "sources": report,
    }

    log(f"== 수집 결과: {len(items)}건")
    for it in items:
        log(f"   [{it['date'] or '----------'}] {it['cat']:<6} | {it['source']} | {it['title'][:44]}")

    if args.check:
        log("--check 모드: 파일을 쓰지 않았습니다.")
    else:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # 소식 목록이 그대로면 파일을 건드리지 않는다(불필요한 커밋 방지).
        if out_path.exists() and not args.force:
            try:
                previous = json.loads(out_path.read_text(encoding="utf-8"))
                if previous.get("items") == payload["items"]:
                    log("== 변경된 소식이 없어 feed.json을 그대로 둡니다.")
                    return 0
            except Exception:
                pass
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log(f"== 저장 완료: {out_path}")

    if len(items) < MIN_OK_ITEMS:
        log(f"[ERROR] 수집 건수가 {len(items)}건으로 최소 기준({MIN_OK_ITEMS}건)에 못 미칩니다.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
