#!/usr/bin/env python3
"""엔키AX 탑툰챗 지표 3개(enki_chat_daily · enki_top_char_views · enki_chat_comments_m)를
제3자 트래커(github.com/yunhee2368/toptoon-tracker) CSV 로 전부 다시 계산해 index.html 의 해당 줄만 교체한다.

사용: python3 scripts/enki_update.py <tracker 클론 경로> [index.html 경로]
- 매번 전체 재계산(멱등). 메타데이터(source·warn·color 등)는 기존 줄을 그대로 쓰고 data·products·desc 숫자만 새로 만든다.
- 변경 없으면 "엔키AX 변경 없음", 있으면 "엔키AX 갱신: ..." 출력. 형식이 깨지면 예외로 멈춘다(index.html 미수정).
"""
import csv, json, sys, re, subprocess, os
from collections import defaultdict
from datetime import datetime

SRC = 'https://github.com/yunhee2368/toptoon-tracker'
TR = sys.argv[1]
IDX = sys.argv[2] if len(sys.argv) > 2 else 'index.html'
REG_LBL = {'JP': 'JP', 'KR': 'KR', 'TW': 'TW'}

def rows(name):
    with open(os.path.join(TR, 'data', name), encoding='utf-8') as f:
        return list(csv.DictReader(f))

# ── 스냅샷: (region,date) -> ts, {(kind,id): (chat, view, name)}
snap = defaultdict(dict); ts_of = {}
for r in rows('daily_items.csv'):
    k = (r['region'], r['date']); ts_of[k] = r['ts']
    snap[k][(r['kind'], r['id'])] = (int(r['chatCount']), int(r['viewCount']), r['name'])

def dates(reg):
    return sorted(d for (g, d) in snap if g == reg)

def daily_new(reg):
    out = []; ds = dates(reg)
    for a, b in zip(ds, ds[1:]):
        A, B = snap[(reg, a)], snap[(reg, b)]
        h = (datetime.fromisoformat(ts_of[(reg, b)]) - datetime.fromisoformat(ts_of[(reg, a)])).total_seconds() / 3600
        if h <= 0: continue
        common = [k for k in B if k in A]
        new = len([k for k in B if k not in A])
        d = sum(B[k][0] - A[k][0] for k in common)
        out.append((b, round(d * 24 / h), h, new))
    return out

def top_char(reg):
    last = snap[(reg, dates(reg)[-1])]
    key = max((k for k in last if k[0] == 'character'), key=lambda k: last[k][0])  # 대화 수 1위
    ser = []
    for d in dates(reg):
        v = snap[(reg, d)].get(key)
        if v: ser.append((d, v[1], v[0], v[2]))
    return ser

def main():
    lines = open(IDX, encoding='utf-8').read().split('\n')
    pos = {}
    for i, l in enumerate(lines):
        m = re.match(r'\s+\{"id": "(enki_chat_daily|enki_top_char_views|enki_chat_comments_m)"', l)
        if m: pos[m.group(1)] = i
    assert len(pos) == 3, f'엔키AX 지표 줄을 못 찾음: {list(pos)}'
    old = {k: json.loads(lines[i].strip().rstrip(',')) for k, i in pos.items()}
    new = {k: dict(v) for k, v in old.items()}
    chg = []

    # ① 일일 신규 대화
    jp = daily_new('JP'); kr = dict((d, v) for d, v, *_ in daily_new('KR')); tw = dict((d, v) for d, v, *_ in daily_new('TW'))
    o = new['enki_chat_daily']
    o['data'] = [{'label': d, 'value': v, 'note': f'JP · 전일 스냅샷 대비 대화수 증가를 24시간으로 환산(간격 {h:.1f}시간) · 신규 등록 {n}개 제외', 'derived': True, 'src': SRC} for d, v, h, n in jp]
    o['products'] = [{'name': o['chartLines'][0], 'data': [{'label': d, 'value': kr[d]} for d in sorted(kr)]},
                     {'name': o['chartLines'][1], 'data': [{'label': d, 'value': tw[d]} for d in sorted(tw)]}]
    last7 = [d for d, *_ in jp][-7:]
    jp7 = sum(v for d, v, *_ in jp if d in last7) / len(last7); kr7 = sum(kr[d] for d in last7 if d in kr) / max(1, len([d for d in last7 if d in kr]))
    o['desc'] = re.sub(r'일일 대화량이 한국의 [^(]*?따라옴', f'최근 7일 평균 일일 대화량이 한국의 {jp7 / kr7 * 100:.0f}% 수준(일본 {jp7:,.0f}건 · 한국 {kr7:,.0f}건)', o['desc'])

    # ② 1위 캐릭터 누적 조회
    j = top_char('JP'); k = top_char('KR'); o = new['enki_top_char_views']
    o['data'] = [{'label': d, 'value': round(v / 1e4, 1), 'note': f'{nm} · 누적 조회 {v:,}회 · 누적 대화 {c:,}건', 'src': SRC} for d, v, c, nm in j]
    o['products'] = [{'name': o['chartLines'][0], 'data': [{'label': d, 'value': round(v / 1e4, 1)} for d, v, c, nm in k]}]
    if j[-1][3].replace(' ', '') not in o['mainName'].replace(' ', '') or k[-1][3] not in o['chartLines'][0]:
        chg.append(f'★대화 수 1위 캐릭터 바뀜: 일본 {j[-1][3]} · 한국 {k[-1][3]} (이름표 확인 필요)')
    g = lambda s: (s[-1][1] / s[0][1] - 1) * 100
    o['desc'] = re.sub(r'\d+주 동안 .*? — ', f'{j[0][0][5:]}~{j[-1][0][5:]} {j[-1][3]} {g(j):+.0f}%({j[0][1]/1e4:,.0f}만 → {j[-1][1]/1e4:,.0f}만 회), {k[-1][3]} {g(k):+.0f}%({k[0][1]/1e4:,.0f}만 → {k[-1][1]/1e4:,.0f}만 회) — ', o['desc'])

    # ③ 월간 댓글 (진행 중인 달 제외)
    cur = datetime.utcnow().strftime('%Y-%m') if False else __import__('time').strftime('%Y-%m', __import__('time').gmtime(__import__('time').time() + 9 * 3600))  # 진행 중인 달(KST)
    cm = defaultdict(dict)
    for r in rows('comments_monthly.csv'):
        if r['month'] < cur: cm[r['region']][r['month']] = int(r['comments'])
    o = new['enki_chat_comments_m']
    o['data'] = [{'label': m, 'value': v, 'src': SRC, 'note': '월간 댓글 수 (트래커)'} for m, v in sorted(cm['JP'].items())]
    o['products'] = [{'name': o['chartLines'][0], 'data': [{'label': m, 'value': v} for m, v in sorted(cm['KR'].items())]}]
    J = sorted(cm['JP'].items()); K = sorted(cm['KR'].items()); pk = max(K, key=lambda x: x[1]); mo = lambda m: f'{int(m[5:])}월'
    o['desc'] = re.sub(r'일본 댓글은 .*$', f'일본 댓글은 {mo(J[1][0])} {J[1][1]:,}건 → {mo(J[-1][0])} {J[-1][1]:,}건, 한국은 {mo(pk[0])} {pk[1]:,}건이 정점이고 {mo(K[-1][0])} {K[-1][1]:,}건(Claude 판단: 한국은 정체, 일본은 성장 초기 — 월마다 자동 갱신되는 숫자이니 판단은 숫자와 함께 다시 볼 것).', o['desc'])

    for kk in pos:
        if new[kk] != old[kk]:
            chg.append(f"{kk} 최신 {new[kk]['data'][-1]['label']}={new[kk]['data'][-1]['value']}")
            lines[pos[kk]] = '    ' + json.dumps(new[kk], ensure_ascii=False) + ','
    if not [c for c in chg if not c.startswith('★')]:
        print('엔키AX 변경 없음', *chg); return
    txt = '\n'.join(lines)
    txt = re.sub(r"(DATA_UPDATED\s*=\s*['\"])[^'\"]*", lambda m: m.group(1) + datetime.now().strftime('%Y-%m-%d'), txt, count=1)
    # JS 문법 검사
    scr = '\n'.join(re.findall(r'<script>(.*?)</script>', txt, re.S))
    p = '/tmp/enki_chk_%d.js' % os.getpid(); open(p, 'w').write(scr)
    r = subprocess.run(['node', '--check', p], capture_output=True, text=True); os.remove(p)
    assert r.returncode == 0, 'JS 문법 오류: ' + r.stderr[:300]
    open(IDX, 'w', encoding='utf-8').write(txt)
    print('엔키AX 갱신:', ' · '.join(chg))

main()
