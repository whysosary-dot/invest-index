"""Index 탭 지표별 「마지막 갱신일」 기록 — index.html 의 `const IND_UPDATED = {...};` 를 갱신.
사용: from ind_stamp import stamp; new_html = stamp(old_html, new_html)
old 와 new 에서 지표(id)별 구간을 비교해, 데이터가 바뀐(또는 새로 생긴) 지표만 오늘 날짜로 기록한다. (2026-12-24)
"""
import re, json, datetime
_ID = re.compile(r'(?:"id":\s*"|\bid:\s*")([A-Za-z0-9_]+)"')
def _segs(h):
    a = h.find('const INDICATORS'); a = 0 if a < 0 else a
    ms = [m for m in _ID.finditer(h) if m.start() > a]
    out = {}
    for k, m in enumerate(ms):
        end = ms[k + 1].start() if k + 1 < len(ms) else len(h)
        c = h.find('\nconst ', m.start())
        if c != -1: end = min(end, c)
        out.setdefault(m.group(1), h[m.start():end])
    return out
def stamp(old, new, today=None):
    m = re.search(r'const IND_UPDATED = (\{.*?\});', new)
    if not m: return new
    today = today or (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).strftime('%Y-%m-%d')
    try: cur = json.loads(m.group(1))
    except Exception: cur = {}
    so, sn = _segs(old), _segs(new)
    ch = [i for i, s in sn.items() if so.get(i) != s]
    if not ch: return new
    for i in ch: cur[i] = today
    return new[:m.start(1)] + json.dumps(cur, ensure_ascii=False, sort_keys=True) + new[m.end(1):]
