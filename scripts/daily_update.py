#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
invest-index 일일 업데이트 스크립트 (SKILL.md 로직의 스크립트판 — 기능 동일)

명령:
  python3 scripts/daily_update.py last
      → 모든 지표의 마지막 label 출력 (Claude가 index.html을 읽을 필요 없음)

  python3 scripts/daily_update.py auto
      → 완전 자동 지표 일괄 수집·반영: pubg, jmtba, palm_pals, 카지노 3사, 클락슨 신조선가(t.me 웹)
        + DATA_UPDATED 갱신 + JS 3단계 검증. (DRAM/NAND, clarksons는 별도)

  python3 scripts/daily_update.py append <indicator_id> <label> <value> [--note "..."] [--src "..."] [--product N]
      → 지표 데이터 1건 추가 (DRAM/NAND 등 수동 수집분 반영용) + 검증 + DATA_UPDATED 갱신
        중복 label은 자동 skip. --product N 은 products[N].data 에 추가.

  python3 scripts/daily_update.py verify
      → JS 검증만 (이중콤마 + node 문법)

모든 변경은 저장 전 검증을 통과해야 하며, 실패 시 원본 유지 + exit 1.
"""
import json, os, re, sys, subprocess, tempfile, time
from datetime import datetime, timedelta

IDX = os.environ.get('IDX_PATH', 'index.html')
DART_KEY = 'b6953d1daadfdbcd0bbf4790f21aa23b7fd08794'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
      'Accept': 'text/html,application/xhtml+xml'}

# ───────────────────── index.html 구조 파서 ─────────────────────

def load():
    with open(IDX, encoding='utf-8') as f:
        return f.read()

def indicator_span(content, iid):
    m = re.search(r'id:\s*"' + re.escape(iid) + r'"', content)
    if not m:
        return None
    start = m.start()
    nxt = re.search(r'\n\s*id:\s*"', content[m.end():])
    end = m.end() + nxt.start() if nxt else len(content)
    return (start, end)

def data_array_span(content, iid, product=None):
    """해당 지표(또는 products[N])의 data 배열 내부 (open_idx, close_idx) — '[' 다음 ~ ']' 위치"""
    span = indicator_span(content, iid)
    if not span:
        return None
    s, e = span
    seg_start = s
    if product is not None:
        pm = re.search(r'products\s*:\s*\[', content[s:e])
        if not pm:
            return None
        pos = s + pm.end()
        # products 안에서 N번째 data: [ 찾기
        count = -1
        while True:
            dm = re.search(r'data\s*:\s*\[', content[pos:e])
            if not dm:
                return None
            count += 1
            pos_open = pos + dm.end()
            if count == product:
                open_idx = pos_open
                break
            pos = pos_open
    else:
        dm = re.search(r'data\s*:\s*\[', content[s:e])
        if not dm:
            return None
        open_idx = s + dm.end()
    depth = 1
    i = open_idx
    while i < len(content):
        c = content[i]
        if c == '[':
            depth += 1
        elif c == ']':
            depth -= 1
            if depth == 0:
                return (open_idx, i)
        i += 1
    return None

def last_label(content, iid, product=None):
    span = data_array_span(content, iid, product)
    if not span:
        return None
    seg = content[span[0]:span[1]]
    labels = re.findall(r'label:\s*"([^"]+)"', seg)
    return labels[-1] if labels else None

def has_label(content, iid, label, product=None):
    span = data_array_span(content, iid, product)
    if not span:
        return False
    return f'label: "{label}"' in content[span[0]:span[1]] or f'label:"{label}"' in content[span[0]:span[1]]

def append_point(content, iid, label, value, note=None, src=None, product=None):
    """data 배열 끝에 항목 추가. 중복 label이면 그대로 반환(None flag)."""
    if has_label(content, iid, label, product):
        return content, False
    span = data_array_span(content, iid, product)
    if not span:
        raise RuntimeError(f'지표 {iid} (product={product}) data 배열을 찾지 못함')
    open_idx, close_idx = span
    # 닫는 ] 직전에 '// ↑ 새 데이터를 여기에 추가' 마커가 있으면 그 줄 앞에 삽입
    seg = content[open_idx:close_idx]
    insert_at = close_idx
    marker = re.search(r'\n([ \t]*// ↑ 새 데이터를[^\n]*)\s*$', seg)
    if marker:
        insert_at = open_idx + marker.start()
    before = content[:insert_at].rstrip()
    comma = ',' if before.endswith('}') else ''
    parts = [f'label: "{label}"', f'value: {value}']
    if src:
        parts.append('src: "' + src.replace('"', '\\"') + '"')
    if note:
        parts.append('note: "' + note.replace('"', '\\"') + '"')
    entry = '            { ' + ', '.join(parts) + ' },'
    tail = content[insert_at:]
    if marker:
        # tail은 '\n// ↑ 새 데이터를...' 마커 줄부터 시작
        return before + comma + '\n' + entry + tail, True
    # tail은 ']' 부터 시작 — 닫는 괄호 들여쓰기 복원
    return before + comma + '\n' + entry + '\n        ' + tail, True

def bump_data_updated(content):
    today = datetime.now().strftime('%Y-%m-%d')
    return re.sub(r'const DATA_UPDATED = "[^"]*";', f'const DATA_UPDATED = "{today}";', content)

def verify(content):
    scripts = re.findall(r'<script[^>]*>(.*?)</script>', content, re.DOTALL)
    biggest = max(scripts, key=len)
    for i, l in enumerate(biggest.split('\n')):
        if ',,' in l:
            print(f'❌ Step B 실패 — 이중 콤마 line {i+1}: {l.strip()[:100]}')
            return False
    with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as t:
        t.write(biggest); tmp = t.name
    r = subprocess.run(['node', '--check', tmp], capture_output=True, text=True)
    os.unlink(tmp)
    if r.returncode != 0:
        print('❌ Step C 실패 — JS 문법 오류:\n' + r.stderr[:500])
        return False
    print('✅ JS 검증 통과 (이중콤마 없음 + 문법 OK)')
    return True

def save(content):
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from ind_stamp import stamp
        content = stamp(load(), content)   # 2026-12-24: 지표별 마지막 갱신일 기록(IND_UPDATED)
    except Exception as e:
        print('IND_UPDATED 기록 생략:', e)
    if not verify(content):
        print('원본 유지, exit 1'); sys.exit(1)
    with open(IDX, 'w', encoding='utf-8') as f:
        f.write(content)

# ───────────────────── 자동 수집기 ─────────────────────

def fetch_pubg(content, changes):
    """PUBG 스팀 동접 일별 스냅샷 (Steam API) — 현행 데이터 패턴(일별 label)과 동일"""
    import requests
    try:
        label = datetime.now().strftime('%Y-%m-%d')
        if has_label(content, 'pubg', label):
            print('  pubg: 오늘 스냅샷 이미 존재 — skip')
            return content
        r = requests.get('https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid=578080', timeout=15)
        val = r.json()['response']['player_count']
        hh = datetime.now().strftime('%H:00')
        content, ok = append_point(content, 'pubg', label, int(val), note=f'스팀 동접 스냅샷 ({hh} KST)')
        if ok:
            changes.append(f'pubg {label} = {val:,}')
    except Exception as e:
        print(f'  pubg skip: {e}')
    return content

def fetch_clarksons_web(content, changes, days_back=60):
    """클락슨 신조선가 — 강경태 텔레그램(@enc210406) '공개 웹 미리보기'(t.me/s/…) 를 HTTPS 로 읽는다.
    MTProto 가 막힌 클라우드에서도 동작 (2026-10-19). Mac 의 fetch_clarksons.py 와 같은 정규식·검증.
    메시지 하나에 '최근 4주 간 지수' 가 함께 실리므로 그 값도 같이 채운다."""
    import requests, html as _html
    from datetime import timezone, timedelta
    KST = timezone(timedelta(hours=9))
    DV = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일.*?신조선가\s*지수.*?(\d{2,4}\.\d{1,3})\s*p?t?", re.DOTALL)
    RECENT = re.compile(r"(\d{2,3}\.\d{1,3})\s*pt\s*\((\d{2})년\s*(\d{1,2})월\s*(\d{1,2})일\)")
    last = last_label(content, 'clarksons_newbuild') or '0000-00-00'
    cutoff = datetime.now(KST) - timedelta(days=days_back)
    found = {}
    before = None
    try:
        for _ in range(6):   # 20개 메시지/페이지 × 6 ≈ 2~3개월
            url = 'https://t.me/s/enc210406' + (f'?before={before}' if before else '')
            r = requests.get(url, headers={'User-Agent': UA['User-Agent']}, timeout=20)
            r.raise_for_status()
            page = r.text
            posts = re.findall(r'data-post="enc210406/(\d+)"', page)
            if not posts:
                break
            blocks = re.findall(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', page, re.S)
            oldest = None
            for t in re.findall(r'<time datetime="([^"]+)"', page):
                try:
                    dt = datetime.fromisoformat(t.replace('Z', '+00:00'))
                    oldest = dt if oldest is None or dt < oldest else oldest
                except Exception:
                    pass
            for b in blocks:
                txt = _html.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<br\s*/?>', '\n', b)))
                if '신조선가' not in txt:
                    continue
                m = DV.search(txt)
                if m:
                    y, mo, d, v = m.groups(); v = float(v)
                    if 50 <= v <= 500:
                        found.setdefault(f'{int(y):04d}-{int(mo):02d}-{int(d):02d}', v)
                for v, yy, mo, d in RECENT.findall(txt):
                    v = float(v)
                    if 50 <= v <= 500:
                        found.setdefault(f'20{yy}-{int(mo):02d}-{int(d):02d}', v)
            before = min(int(x) for x in posts)
            if oldest and oldest < cutoff:
                break
    except Exception as e:
        print(f'  clarksons(web) skip: {e}')
        return content
    added = 0
    for label in sorted(found):
        if label <= last:
            continue
        content, ok = append_point(content, 'clarksons_newbuild', label, found[label], note='강경태 텔레그램')
        if ok:
            changes.append(f'clarksons_newbuild {label} = {found[label]}'); added += 1
    print(f'  clarksons(web): 메시지에서 {len(found)}개 날짜 확인, 마지막 label {last} 이후 {added}개 추가')
    return content

def fetch_jmtba(content, changes):
    """Trading Economics meta description"""
    import requests
    try:
        r = requests.get('https://tradingeconomics.com/japan/machine-tool-orders', headers=UA, timeout=20)
        m = re.search(r'(\d+)\s*JPY Million in (\w+) from (\d+)\s*JPY Million in (\w+) of (\d{4})', r.text)
        if m:
            month_map = {'January':1,'February':2,'March':3,'April':4,'May':5,'June':6,'July':7,
                         'August':8,'September':9,'October':10,'November':11,'December':12}
            val_mn = int(m.group(1))
            mon_to, mon_from, from_year = m.group(2), m.group(4), int(m.group(5))
            if mon_to in month_map and mon_from in month_map:
                # to월이 from월보다 앞이면(12→1 래핑) 연도 +1
                year = from_year + 1 if month_map[mon_to] < month_map[mon_from] else from_year
                label = f'{year}-{month_map[mon_to]:02d}'
                value = round(val_mn / 100, 1)  # 百万円 → 億円
                content, ok = append_point(content, 'jmtba', label, value,
                                           src='https://tradingeconomics.com/japan/machine-tool-orders',
                                           note=f'Trading Economics ({val_mn:,}百万円)')
                if ok:
                    changes.append(f'jmtba {label} = {value}억엔')
    except Exception as e:
        print(f'  jmtba skip: {e}')
    return content

def fetch_palm_pals(content, changes):
    """Google Trends 주간 (pytrends) — 마지막 label 7일 이상 경과 시에만"""
    try:
        last = last_label(content, 'palm_pals')
        if not last:
            return content
        if len(last) == 7:  # YYYY-MM → 해당 월 마지막 일요일
            y, m = int(last[:4]), int(last[5:7])
            d = datetime(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
            while d.weekday() != 6:
                d -= timedelta(days=1)
            cutoff = d
        else:
            cutoff = datetime.strptime(last, '%Y-%m-%d')
        if (datetime.today() - cutoff).days < 7:
            print('  palm_pals: 7일 미경과 — skip')
            return content
        from pytrends.request import TrendReq
        start_date = (cutoff + timedelta(days=7)).strftime('%Y-%m-%d')
        end_date = datetime.today().strftime('%Y-%m-%d')
        pytrends = TrendReq(hl='en-US', tz=360)
        time.sleep(10)
        pytrends.build_payload(['palm pals'], cat=0, timeframe=f'{start_date} {end_date}', geo='US', gprop='')
        df = pytrends.interest_over_time()
        if df is not None and not df.empty:
            for idx, row in df.iterrows():
                val = int(row['palm pals'])
                label = idx.strftime('%Y-%m-%d')
                if val > 0 and label > cutoff.strftime('%Y-%m-%d'):
                    content, ok = append_point(content, 'palm_pals', label, val, note='Google Trends US (weekly)')
                    if ok:
                        changes.append(f'palm_pals {label} = {val}')
    except Exception as e:
        print(f'  palm_pals skip: {e}')
    return content

CASINOS = [
    ('lotte_casino',    '00231372', '드롭액', lambda nm: ('잠정' in nm and '영업' in nm)),
    ('gkl_casino',      '00557508', '드롭액', lambda nm: ('잠정' in nm and '영업' in nm and '연결재무제표기준' not in nm)),
    ('paradise_casino', '00171265', '드랍액', lambda nm: ('잠정' in nm and '영업' in nm)),
]

def parse_dart_doc(rcept_no):
    """DART document.xml → 태그 제거·공백 정규화된 텍스트"""
    import requests, zipfile, io
    r = requests.get('https://opendart.fss.or.kr/api/document.xml',
                     params={'crtfc_key': DART_KEY, 'rcept_no': rcept_no}, timeout=30)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    text = ''
    for n in z.namelist():
        raw = z.read(n)
        for enc in ('utf-8', 'euc-kr', 'cp949'):
            try:
                text += raw.decode(enc); break
            except Exception:
                continue
    text = re.sub(r'<[^>]+>', ' ', text)
    return re.sub(r'\s+', ' ', text)

def extract_period(text, rcept_dt):
    m = re.search(r'당기실적\s+(\d{4})-(\d{2})-\d{2}\s*~', text)
    if m:
        return f'{m.group(1)}-{m.group(2)}'
    m = re.search(r'당기실적\((\d{2})년(\d{2})월\)', text)
    if m:
        return f'20{m.group(1)}-{m.group(2)}'
    m = re.search(r'\((\d{4})년\s*(\d{1,2})월\)', text)
    if m:
        return f'{m.group(1)}-{int(m.group(2)):02d}'
    d = datetime.strptime(rcept_dt, '%Y%m%d')
    prev = d.replace(day=1) - timedelta(days=1)
    return prev.strftime('%Y-%m')

def fetch_casinos(content, changes):
    import requests
    for iid, corp, drop_kw, name_filter in CASINOS:
        try:
            last = last_label(content, iid)
            if not last:
                continue
            y, m = int(last[:4]), int(last[5:7])
            bgn = (datetime(y, m, 1) + timedelta(days=32)).replace(day=1).strftime('%Y%m%d')
            end = datetime.now().strftime('%Y%m%d')
            if bgn > end:
                continue
            disclosures, page = [], 1
            while True:
                r = requests.get('https://opendart.fss.or.kr/api/list.json',
                                 params={'crtfc_key': DART_KEY, 'corp_code': corp, 'bgn_de': bgn,
                                         'end_de': end, 'page_count': 100, 'page_no': page}, timeout=20).json()
                disclosures += r.get('list', [])
                if page >= int(r.get('total_page', 1)):
                    break
                page += 1
            cands = [d for d in disclosures if name_filter(d.get('report_nm', ''))]
            by_month = {}
            for d in cands:
                by_month.setdefault(d['rcept_dt'][:6], []).append(d)
            for month, ds in sorted(by_month.items()):
                ds.sort(key=lambda x: x['rcept_no'])
                if iid == 'paradise_casino':
                    try_list = [ds[0], ds[-1]] if len(ds) > 1 else ds
                else:
                    ds2 = [d for d in ds if '기재정정' not in d['report_nm']] or ds
                    try_list = [ds2[-1]]
                for d in try_list:
                    text = parse_dart_doc(d['rcept_no'])
                    if drop_kw not in text and d is not try_list[-1]:
                        continue
                    label = extract_period(text, d['rcept_dt'])
                    # 유효성: 공시일 기준 1~2달 이내
                    ld = datetime.strptime(label + '-01', '%Y-%m-%d')
                    rd = datetime.strptime(d['rcept_dt'], '%Y%m%d')
                    gap = (rd.year - ld.year) * 12 + rd.month - ld.month
                    if gap < 1 or gap > 2:
                        continue
                    mm = re.search(r'카지노\s*매출액\s+([\d,]+)', text)
                    if not mm:
                        continue
                    sales = int(mm.group(1).replace(',', ''))
                    drop = None
                    kpos = text.find(drop_kw)
                    if kpos >= 0:
                        window = text[kpos:kpos + 700]
                        dm = re.search(r'대비\s*증감율\s*\(%\)\s+([\d,]{5,})', window) or re.search(r'=+\s+([\d,]{5,})', window)
                        if dm:
                            v = int(dm.group(1).replace(',', ''))
                            if v >= 30000:
                                drop = v
                    value = round(sales / 100, 1)
                    if drop:
                        hold = round(sales / drop * 100, 2)
                        note = f'드롭 {drop/100:.0f}억 | 홀드율 {hold}%'
                    else:
                        note = f'순매출 {sales/100:.0f}억 (드롭 미공시)'
                    content, ok = append_point(content, iid, label, value, note=note)
                    if ok:
                        changes.append(f'{iid} {label} = {value}억')
                    break
        except Exception as e:
            print(f'  {iid} skip: {e}')
    return content

# ───────────────────── main ─────────────────────

# 게임 매출 순위 (2026-12-24 추가) — 애플 앱스토어 게임 매출 순위 피드(국가별 TOP100)에서 순위를 읽어 매일 한 점씩 쌓는다.
# 100위 밖인 날은 점을 찍지 않는다(그래프가 끊기는 것이 정상). main 계열 = order[0] 국가, 나머지는 products[N].
APPSTORE_GAMES = {
    'bd2_ios_rank':   {'ids': {'6450099588'}, 'order': ['tw', 'hk', 'kr', 'jp', 'us']},                 # 브라운더스트2 (네오위즈)
    'nikke_ios_rank': {'ids': {'1585915174', '1630883882'}, 'order': ['jp', 'kr', 'tw', 'hk', 'us']},   # 승리의 여신: 니케 (시프트업) — 대만·홍콩은 앱이 따로
    'rblx_ios_rank':  {'ids': {'431946152'}, 'order': ['us', 'jp', 'kr', 'tw', 'hk']},                  # 로블록스 (2026-12-26 추가)
}
APPSTORE_CN = {'kr': '한국', 'jp': '일본', 'tw': '대만', 'hk': '홍콩', 'us': '미국'}

def fetch_appstore_ranks(content, changes):
    import urllib.request
    label = os.environ.get('AS_LABEL') or datetime.now().strftime('%Y-%m-%d')
    games = {g: o for g, o in APPSTORE_GAMES.items() if indicator_span(content, g)}
    if not games:
        print('  앱스토어 순위: 대상 지표 없음 — skip'); return content
    ranks = {g: {} for g in games}
    for cc in APPSTORE_CN:
        try:
            rq = urllib.request.Request(f'https://itunes.apple.com/{cc}/rss/topgrossingapplications/limit=200/genre=6014/json', headers={'User-Agent': UA['User-Agent']})
            feed = json.loads(urllib.request.urlopen(rq, timeout=20).read().decode('utf-8'))
            entries = feed.get('feed', {}).get('entry', [])
            if len(entries) < 50:
                print(f'  앱스토어 {cc}: 항목 {len(entries)}개뿐 — 이 나라는 건너뜀'); continue
            for i, e in enumerate(entries, 1):
                aid = e.get('id', {}).get('attributes', {}).get('im:id')
                for g, o in games.items():
                    if aid in o['ids'] and cc not in ranks[g]:
                        ranks[g][cc] = i
        except Exception as e:
            print(f'  앱스토어 {cc} skip: {e}')
    for g, o in games.items():
        got = []
        for n, cc in enumerate(o['order']):
            if cc not in ranks[g]:
                continue
            try:
                content, ok = append_point(content, g, label, ranks[g][cc], note=f'앱스토어 {APPSTORE_CN[cc]} 게임 매출 {ranks[g][cc]}위', product=(None if n == 0 else n - 1))
                if ok: got.append(f'{APPSTORE_CN[cc]} {ranks[g][cc]}위')
            except Exception as e:
                print(f'  {g} {cc} skip: {e}')
        if got: changes.append(f'{g} {label}: ' + ', '.join(got))
        else: print(f'  {g}: 오늘 100위 안 없음 또는 이미 기록됨')
    return content

# 구글플레이 게임 매출 순위 (2026-12-24 추가) — scripts/gplay_ranks.py (TOP200). 200위 밖인 날은 점을 찍지 않는다.
GPLAY_GAMES = {
    'bd2_gp_rank':   {'ids': {'com.neowizgames.game.browndust2'}, 'order': ['tw', 'hk', 'kr', 'jp', 'us']},            # 브라운더스트2 (네오위즈)
    'nikke_gp_rank': {'ids': {'com.proximabeta.nikke', 'com.gamamobi.nikke'}, 'order': ['jp', 'kr', 'tw', 'hk', 'us']},  # 니케 (시프트업) — 대만·홍콩은 앱이 따로
    'rblx_gp_rank':  {'ids': {'com.roblox.client'}, 'order': ['us', 'jp', 'kr', 'tw', 'hk']},                       # 로블록스 (2026-12-26 추가)
}

def fetch_gplay_ranks(content, changes):
    label = os.environ.get('AS_LABEL') or datetime.now().strftime('%Y-%m-%d')
    games = {g: o for g, o in GPLAY_GAMES.items() if indicator_span(content, g)}
    if not games:
        print('  구글플레이 순위: 대상 지표 없음 — skip'); return content
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from gplay_ranks import top_grossing_games
    except Exception as e:
        print(f'  구글플레이 순위 skip(모듈): {e}'); return content
    ranks = {g: {} for g in games}
    for cc in APPSTORE_CN:
        try:
            ids = top_grossing_games(cc)
            if len(ids) < 50:
                print(f'  구글플레이 {cc}: 항목 {len(ids)}개뿐 — 이 나라는 건너뜀'); continue
            for i, aid in enumerate(ids, 1):
                for g, o in games.items():
                    if aid in o['ids'] and cc not in ranks[g]:
                        ranks[g][cc] = i
        except Exception as e:
            print(f'  구글플레이 {cc} skip: {e}')
    for g, o in games.items():
        got = []
        for n, cc in enumerate(o['order']):
            if cc not in ranks[g]:
                continue
            try:
                content, ok = append_point(content, g, label, ranks[g][cc], note=f'구글플레이 {APPSTORE_CN[cc]} 게임 매출 {ranks[g][cc]}위', product=(None if n == 0 else n - 1))
                if ok: got.append(f'{APPSTORE_CN[cc]} {ranks[g][cc]}위')
            except Exception as e:
                print(f'  {g} {cc} skip: {e}')
        if got: changes.append(f'{g} {label}: ' + ', '.join(got))
        else: print(f'  {g}: 오늘 200위 안 없음 또는 이미 기록됨')
    return content

# 선종별 신조선가 (2026-12-24 추가) — 강경태 텔레그램 주간 글의 「주목할 선종과 선형」 가격(백만달러).
# 글에 실리지 않은 주는 점이 없고, 차트가 앞뒤 점을 직선으로 잇는다. (지표, products 인덱스 또는 None=대표선, 글 속 선형 이름, 규격 앞부분)
SHIP_PX = [
    ('ship_px_tanker', None, 'VLCC', '315'), ('ship_px_tanker', 0, 'Suezmax', '156'), ('ship_px_tanker', 1, 'Aframax', '113'), ('ship_px_tanker', 2, 'LR1', '73'), ('ship_px_tanker', 3, 'MR', '47'),
    ('ship_px_container', None, 'Neo-panamax', '13-14K'), ('ship_px_container', 0, 'Feeder', '1,800'),   # Feeder 는 2026-12-24 제외 → 2026-12-26 사용자 요청으로 복구
    ('ship_px_gas', None, 'Conventional', '174K'), ('ship_px_gas', 0, 'VLGC', '88'), ('ship_px_gas', 1, 'VLAC', '88'),
]

def parse_ship_prices(texts):
    ENT = re.compile(r'@\s*([^\n(]+?)\s*\(([^)\n]*)\)\s*\n((?:\s*-\s*\d{2}년\s*\d{1,2}월\s*\d{1,2}일\s*:\s*[\d.,]+\s*백만달러\s*\n?)+)')
    PT = re.compile(r'(\d{2})년\s*(\d{1,2})월\s*(\d{1,2})일\s*:\s*([\d.,]+)\s*백만달러')
    out = {}
    for t in texts:
        if '신조선가' not in t or '@' not in t: continue
        for name, spec, body in ENT.findall(t):
            for yy, mo, d, v in PT.findall(body):
                out.setdefault((name.strip(), spec.strip()), {}).setdefault(f'20{yy}-{int(mo):02d}-{int(d):02d}', float(v.replace(',', '')))
    return out

def fetch_ship_prices(content, changes):
    import requests, html as _html
    from urllib.parse import quote
    if not any(indicator_span(content, g) for g, _, _, _ in SHIP_PX):
        print('  선종별 신조선가: 대상 지표 없음 — skip'); return content
    try:
        r = requests.get('https://t.me/s/enc210406?q=' + quote('신조선가 지수'), headers={'User-Agent': UA['User-Agent']}, timeout=25); r.raise_for_status()
        blocks = re.findall(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', r.text, re.S)
        data = parse_ship_prices([_html.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<br\s*/?>', '\n', b))) for b in blocks])
    except Exception as e:
        print(f'  선종별 신조선가 skip: {e}'); return content
    n = 0
    for g, prod, name, spec0 in SHIP_PX:
        if not indicator_span(content, g): continue
        pts = {}
        for (nm, sp), d in data.items():
            if nm == name and sp.startswith(spec0): pts.update(d)
        last = last_label(content, g, product=prod) or '0000-00-00'
        for lab in sorted(pts):
            if lab <= last or not (5 <= pts[lab] <= 2000): continue
            try:
                content, ok = append_point(content, g, lab, pts[lab], note=None if prod is not None else f'{name} · 강경태 텔레그램', product=prod)
                if ok: n += 1; changes.append(f'{g} {name} {lab} = {pts[lab]}')
            except Exception as e:
                print(f'  {g} {name} skip: {e}')
    if not n: print('  선종별 신조선가: 새 주간 값 없음')
    return content

# 신조선가 장기 추이 카드(ship_px_long, 2026-12-26 추가) — 연 1회 과거값(보도 인용) 뒤에 주간 값을 이어 붙인다.
# 주간 값은 따로 받지 않고 ship_px_gas(LNG 174K)·ship_px_tanker(VLCC) 카드에 새로 들어온 점을 그대로 옮긴다.
def sync_ship_long(content, changes):
    if not indicator_span(content, 'ship_px_long'):
        return content
    for src, prod, nm in (('ship_px_gas', None, 'LNG'), ('ship_px_tanker', 0, 'VLCC')):
        try:
            sp = data_array_span(content, src)
            if not sp: continue
            pts = re.findall(r'label:\s*"(\d{4}-\d\d-\d\d)",\s*value:\s*([\d.]+)', content[sp[0]:sp[1]])
            last = last_label(content, 'ship_px_long', prod) or ''
            for lab, v in pts:
                if lab > last:
                    content, ok = append_point(content, 'ship_px_long', lab, float(v), product=prod)
                    if ok: changes.append(f'ship_px_long {nm} {lab} = {v}')
        except Exception as e:
            print(f'  ship_px_long {nm} skip: {e}')
    return content

def fetch_kto_inbound(content, changes):
    """방한 외래관광객 월 통계 (한국관광 데이터랩 국가별 방한현황) — 전체 + 중국·일본·대만·미국(products 0~3)"""
    import urllib.request, urllib.parse
    if not indicator_span(content, 'kto_inbound'):
        return content
    def q(nat):
        d = dict(qid='NAT_07_01_001', BASE_YM1='202401', BASE_YM2='203012', NAT_CD=nat, natCd=nat, srchAreaDate='1')
        if not nat:
            d['ALL_YN'] = 'Y'
        r = urllib.request.Request('https://datalab.visitkorea.or.kr/visualize/getTempleteData.do', data=urllib.parse.urlencode(d).encode(),
            headers={'User-Agent': UA['User-Agent'], 'X-Requested-With': 'XMLHttpRequest', 'Referer': 'https://datalab.visitkorea.or.kr/datalab/portal/nat/getForTourDashForm.do'})
        return {x['BASE_DATE'][:4] + '-' + x['BASE_DATE'][4:6]: int(x['PSON_NUM']) for x in json.loads(urllib.request.urlopen(r, timeout=40).read())['list'] if x.get('PSON_NUM')}
    try:
        series = [(None, q(''))] + [(k, q(n)) for k, n in enumerate(('CN', 'JP', 'TW', 'US'))]
        base = series[0][1]
        for prod, d in series:
            last = last_label(content, 'kto_inbound', prod) or ''
            for m in sorted(d):
                # 전체와 4개국이 모두 올라온 달만 반영 (일부만 먼저 올라오는 경우 대비)
                if m > last and all(m in s for _, s in series) and d[m] > 0 and base[m] >= d[m]:
                    content, ok = append_point(content, 'kto_inbound', m, d[m], product=prod)
                    if ok and prod is None:
                        changes.append(f'kto_inbound {m} = {d[m]:,}')
    except Exception as e:
        print(f'  kto_inbound skip: {e}')
    return content

# 스팀 최고 판매 순위 (2026-12-26 추가) — 스토어 검색 「최고 판매」 목록에서 게임(category1=998)만 세어 위치를 순위로 기록. 1000위 밖인 날은 점을 찍지 않는다.
STEAM_GAMES = {
    'lop_steam_rank': {'appid': '1627720', 'order': [('globaltopsellers', 'us', '글로벌'), ('topsellers', 'kr', '한국'), ('topsellers', 'us', '미국'), ('topsellers', 'jp', '일본'), ('topsellers', 'cn', '중국')]},   # P의 거짓 (네오위즈)
}

def steam_rank(appid, flt, cc, limit=1000):
    import urllib.request
    ids = []
    for st in range(0, limit, 100):
        rq = urllib.request.Request(f'https://store.steampowered.com/search/results/?query&start={st}&count=100&filter={flt}&infinite=1&cc={cc}&l=english&category1=998',
                                    headers={'User-Agent': UA['User-Agent'], 'Accept-Language': 'en-US'})
        j = json.loads(urllib.request.urlopen(rq, timeout=25).read().decode('utf-8', 'replace'))
        a = re.findall(r'data-ds-appid="(\d+)"', j.get('results_html', ''))
        if not a:
            break
        ids += a
        if appid in ids:
            return ids.index(appid) + 1
    if len(ids) < 300:
        raise RuntimeError(f'목록이 {len(ids)}개뿐 — 응답 이상')
    return None

def fetch_steam_ranks(content, changes):
    label = os.environ.get('AS_LABEL') or datetime.now().strftime('%Y-%m-%d')
    for g, o in STEAM_GAMES.items():
        if not indicator_span(content, g):
            continue
        got = []
        for n, (flt, cc, nm) in enumerate(o['order']):
            prod = None if n == 0 else n - 1
            try:
                if has_label(content, g, label, prod):
                    continue
                r = steam_rank(o['appid'], flt, cc)
                if r is None:
                    print(f'  {g} {nm}: 1000위 밖'); continue
                content, ok = append_point(content, g, label, r, note=f'스팀 {nm} 최고 판매 {r}위', product=prod)
                if ok: got.append(f'{nm} {r}위')
            except Exception as e:
                print(f'  {g} {nm} skip: {e}')
        if got: changes.append(f'{g} {label}: ' + ', '.join(got))
    return content

# 로블록스 동시접속자 (2026-12-26 추가) — 로블록스 탐색 차트 「Top Playing Now」(상위 약 100개 게임)의 게임별 접속자 스냅샷.
# 플랫폼 전체 동접은 공식 API 가 없어 상위 게임 합계를 하한 대용치로 쓴다. rblx_ccu_top = 합계, rblx_ccu_conc = 쏠림(비중 %).
def roblox_top_playing():
    import urllib.request
    rq = urllib.request.Request('https://apis.roblox.com/explore-api/v1/get-sort-content?sessionId=1&sortId=top-playing-now', headers={'User-Agent': UA['User-Agent']})
    gs = json.loads(urllib.request.urlopen(rq, timeout=30).read().decode('utf-8', 'replace')).get('games', [])
    gs = sorted([(int(x.get('playerCount') or 0), str(x.get('name') or '')) for x in gs], reverse=True)
    if len(gs) < 80 or gs[0][0] < 50000:
        raise RuntimeError(f'목록 이상 (게임 {len(gs)}개)')
    return gs

def fetch_roblox(content, changes):
    if not (indicator_span(content, 'rblx_ccu_top') or indicator_span(content, 'rblx_ccu_conc')):
        return content
    label = os.environ.get('AS_LABEL') or datetime.now().strftime('%Y-%m-%d')
    try:
        if has_label(content, 'rblx_ccu_top', label) and has_label(content, 'rblx_ccu_conc', label):
            return content
        gs = roblox_top_playing(); tot = sum(c for c, _ in gs); t10 = sum(c for c, _ in gs[:10]); t3 = sum(c for c, _ in gs[:3])
        clean = lambda n: re.sub(r'["\\\n]', '', n)[:40]
        from datetime import timezone
        hh = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime('%H:%M')
        et = (datetime.now(timezone.utc) - timedelta(hours=5)).strftime('%H시')
        names = ' · '.join(f'{clean(n)} {c/10000:.0f}만' for c, n in gs[:3])
        if indicator_span(content, 'rblx_ccu_top'):
            content, ok = append_point(content, 'rblx_ccu_top', label, tot, note=f'{hh} KST(미 동부 약 {et}) 스냅샷 · 게임 {len(gs)}개 합계 · 1~3위: {names}')
            content, _ = append_point(content, 'rblx_ccu_top', label, t10, product=0)
            if ok: changes.append(f'rblx_ccu_top {label} = {tot:,}')
        if indicator_span(content, 'rblx_ccu_conc'):
            content, ok = append_point(content, 'rblx_ccu_conc', label, round(gs[0][0] / tot * 100, 1), note=f'1위 {clean(gs[0][1])} {gs[0][0]:,}명 / 합계 {tot:,}명')
            content, _ = append_point(content, 'rblx_ccu_conc', label, round(t3 / tot * 100, 1), product=0)
            content, _ = append_point(content, 'rblx_ccu_conc', label, round(t10 / tot * 100, 1), product=1)
            if ok: changes.append(f'rblx_ccu_conc {label}: 1위 {gs[0][0]/tot*100:.1f}%')
    except Exception as e:
        print(f'  roblox skip: {e}')
    return content

def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'last'
    content = load()

    if cmd == 'last':
        ids = re.findall(r'id:\s*"(\w+)"', content)
        for iid in dict.fromkeys(ids):
            print(f'{iid}: {last_label(content, iid)}')
            span = indicator_span(content, iid)
            seg = content[span[0]:span[1]]
            pm = re.search(r'products\s*:\s*\[', seg)
            if pm:
                names = re.findall(r'name:\s*"([^"]+)"', seg[pm.end():])
                for i, n in enumerate(names):
                    print(f'  product[{i}] {n}: {last_label(content, iid, product=i)}')
        return

    if cmd == 'verify':
        sys.exit(0 if verify(content) else 1)

    if cmd == 'append':
        iid, label, value = sys.argv[2], sys.argv[3], sys.argv[4]
        note = sys.argv[sys.argv.index('--note') + 1] if '--note' in sys.argv else None
        src = sys.argv[sys.argv.index('--src') + 1] if '--src' in sys.argv else None
        product = int(sys.argv[sys.argv.index('--product') + 1]) if '--product' in sys.argv else None
        content, ok = append_point(content, iid, label, value, note=note, src=src, product=product)
        if not ok:
            print(f'{iid} {label}: 이미 존재 — skip'); return
        content = bump_data_updated(content)
        save(content)
        print(f'✅ {iid} {label} = {value} 추가 완료' + (f' (product {product})' if product is not None else ''))
        return

    if cmd == 'auto':
        changes = []
        print('· PUBG (SteamCharts)...'); content = fetch_pubg(content, changes)
        print('· JMTBA (Trading Economics)...'); content = fetch_jmtba(content, changes)
        print('· Palm Pals (Google Trends)...'); content = fetch_palm_pals(content, changes)
        print('· 카지노 3사 (DART)...'); content = fetch_casinos(content, changes)
        print('· 방한 외래관광객 (한국관광 데이터랩)...'); content = fetch_kto_inbound(content, changes)
        print('· 클락슨 신조선가 (텔레그램 웹 미리보기)...'); content = fetch_clarksons_web(content, changes)
        print('· 선종별 신조선가 (텔레그램 웹 미리보기)...'); content = fetch_ship_prices(content, changes)
        content = sync_ship_long(content, changes)
        print('· 게임 매출 순위 (애플 앱스토어)...'); content = fetch_appstore_ranks(content, changes)
        print('· 게임 매출 순위 (구글플레이)...'); content = fetch_gplay_ranks(content, changes)
        print('· 스팀 최고 판매 순위...'); content = fetch_steam_ranks(content, changes)
        # 로블록스 동시접속자는 미국 저녁 시간대에 맞춰 별도 작업(매일 08:47 KST, _inb/rblx_update.py)이 찍는다 — 여기서는 호출하지 않음
        if not changes:
            print('\n변경 없음 — 저장/커밋 불필요'); return
        content = bump_data_updated(content)
        save(content)
        print('\n===== 변경 요약 =====')
        for c in changes:
            print(' +', c)
        return

    print(__doc__)

if __name__ == '__main__':
    main()
