"""quickjs 기반 페이지 스크립트 검증 하네스 (로컬 테스트 전용)."""
import json, re, sys
import quickjs

html = open(__file__.replace('tests/check_page.py','index.html'), encoding='utf-8').read()
script = re.search(r'<script>(.*)</script>', html, re.S).group(1)
feed = json.load(open(__file__.replace('tests/check_page.py','data/feed.json'), encoding='utf-8'))

PRELUDE = r"""
function El(id) {
  this.id = id; this._html = ''; this._text = ''; this.value = '';
  this.style = {}; this.href = ''; this.dataset = {};
  var own = {};
  this.classList = {
    add: function(c){ own[c] = 1; },
    remove: function(c){ delete own[c]; },
    toggle: function(c, on){ if (on === undefined) { if (own[c]) delete own[c]; else own[c] = 1; } else if (on) own[c] = 1; else delete own[c]; },
    contains: function(c){ return !!own[c]; }
  };
  this.parentElement = { querySelectorAll: function(){ return []; } };
}
Object.defineProperty(El.prototype, 'innerHTML', {
  get: function(){ return this._html; }, set: function(v){ this._html = String(v); }
});
Object.defineProperty(El.prototype, 'textContent', {
  get: function(){ return this._text; }, set: function(v){ this._text = String(v); }
});
El.prototype.getAttribute = function(n){ return this[n] === undefined ? null : String(this[n]); };
El.prototype.setAttribute = function(n, v){ this[n] = v; };
El.prototype.removeAttribute = function(n){ delete this[n]; };
El.prototype.querySelectorAll = function(){ return []; };

var __els = {};
var document = {
  getElementById: function(id){ if (!__els[id]) __els[id] = new El(id); return __els[id]; },
  querySelectorAll: function(){ return []; },
  querySelector: function(){ return null; },
  addEventListener: function(){},
  body: new El('body')
};
var __store = {};
var localStorage = {
  getItem: function(k){ return __store[k] === undefined ? null : __store[k]; },
  setItem: function(k, v){ __store[k] = String(v); },
  removeItem: function(k){ delete __store[k]; },
  key: function(i){ return Object.keys(__store)[i]; },
  get length(){ return Object.keys(__store).length; }
};
var console = { log: function(){}, warn: function(){}, error: function(){} };
var __feedPayload = null;
function fetch(url) {
  if (String(url).indexOf('data/feed.json') >= 0) {
    if (!__feedPayload) return Promise.reject(new Error('404'));
    return Promise.resolve({ ok: true, status: 200, json: function(){ return Promise.resolve(__feedPayload); } });
  }
  return Promise.reject(new Error('offline'));
}
var AbortController = function(){ this.signal = {}; this.abort = function(){}; };
function setTimeout(fn, ms){ return 0; }
function clearTimeout(){}
"""

STEP_A = "__feedPayload = JSON.parse(__FEED__); loadFeed(); loadWeather();"

STEP_B = r"""
var __result = {};
var grid = document.getElementById('feedGrid').innerHTML;
var pager = document.getElementById('feedPagination').innerHTML;
__result.cards = (grid.match(/class="feed-card"/g) || []).length;
__result.hasThumb = grid.indexOf('<svg') >= 0;
__result.hasMeta = grid.indexOf('feed-meta') >= 0;
__result.pagerButtons = (pager.match(/page-btn/g) || []).length;
__result.label = document.getElementById('feedUpdated').textContent;
__result.firstTitle = (grid.match(/<h3 class="feed-title">([^<]*)<\/h3>/) || [])[1];
__result.firstTitleMatchesData = __result.firstTitle === escapeHtml(FEED_CARDS[0].title);
__result.total = FEED_CARDS.length;
__result.weatherPill = document.getElementById('weatherPill').textContent;
openDetail(FEED_CARDS[0].id);
var origin = document.getElementById('modalLinkOrigin');
__result.modalTitle = document.getElementById('modalTitle').textContent;
__result.modalMeta = document.getElementById('modalMeta').textContent;
__result.modalOriginHref = origin.href;
__result.modalOriginActive = origin.classList.contains('active');
__result.modalBody = document.getElementById('modalBody').textContent;
filterFeedCat('문화·관광', null);
__result.cultureCards = (document.getElementById('feedGrid').innerHTML.match(/class="feed-card"/g) || []).length;
filterFeedCat('all', null);
"""

STEP_C = r"""
__feedPayload = null;
FEED_CARDS = FEED_BUILTIN.slice();
renderFeed();
__result.builtinCards = (document.getElementById('feedGrid').innerHTML.match(/class="feed-card"/g) || []).length;
__result.builtinPager = (document.getElementById('feedPagination').innerHTML.match(/page-btn/g) || []).length;
openDetail('f2');
__result.builtinOrigin = document.getElementById('modalLinkOrigin').href;
__result.builtinMeta = document.getElementById('modalMeta').textContent;
__result.builtinThumb = (document.getElementById('feedGrid').innerHTML.indexOf('<svg') >= 0);
__result.escaped = escapeHtml('a"b<c');
JSON.stringify(__result);
"""

ctx = quickjs.Context()
ctx.eval(PRELUDE)
ctx.eval(script)           # 구문 오류·최상위 런타임 오류를 여기서 잡는다
ctx.set('__FEED__', json.dumps(feed))
ctx.eval(STEP_A)
for _ in range(100):       # loadFeed()/loadWeather()의 프라미스 체인 진행
    if not ctx.execute_pending_job():
        break
ctx.eval(STEP_B)
data = json.loads(ctx.eval(STEP_C))
print(json.dumps(data, ensure_ascii=False, indent=1)[:1400])

checks = {
    '카드 4건 렌더': data['cards'] == 4,
    '썸네일 SVG': data['hasThumb'],
    '카드 날짜 메타': data['hasMeta'],
    '4페이지 페이지네이션': data['pagerButtons'] == 4,
    '자동 수집 라벨': '공식 소식 16건' in data['label'] and '자동 수집' in data['label'],
    '16건 로드': data['total'] == 16,
    '첫 카드 제목(데이터와 일치)': data['firstTitleMatchesData'] and bool(data['firstTitle']),
    '모달 원문 링크': data['modalOriginHref'].startswith('https://www.anseong.go.kr'),
    '모달 원문 버튼 활성': data['modalOriginActive'],
    '모달 본문': len(data['modalBody']) > 20,
    '모달 날짜·분류': '2026' in data['modalMeta'] or '.' in data['modalMeta'],
    '문화·관광 필터': data['cultureCards'] >= 1,
    '내장 폴백 4건': data['builtinCards'] == 4 and data['builtinPager'] == 4,
    '내장 원문 링크': data['builtinOrigin'] == 'https://on.anseong.go.kr/main/web/index',
    '내장 썸네일': data['builtinThumb'],
    'HTML 이스케이프': data['escaped'] == 'a&quot;b&lt;c',
    '날씨 폴백 문구': '안성 날씨' in data['weatherPill'],
}
for k, v in checks.items():
    print(('  OK  ' if v else ' FAIL ') + k)
ok = all(checks.values())
print('\nRESULT:', 'PASS' if ok else 'FAIL')
sys.exit(0 if ok else 1)
