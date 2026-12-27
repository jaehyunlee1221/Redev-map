"""서울시 정비사업 정보몽땅 → 사업장별 공식 숫자 (토지등소유자 수·조합원 수·구역 면적)
  조합·추진위가 직접 올리는 '사업개요'라 가장 믿을 만하지만, 아직 추진위가 없는 초기 구역은 없고 빈칸·0명인 곳도 있음
  RAW/cleanup.json = {사업장 주소: {d: 받은 날, gu, k: 사업구분, n: 이름, a: 대표지번, s: 단계, ow, mb, ba}}"""
import html, json, math, re, sys, time, threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from .common import RAW

BASE, DAYS = 'https://cleanup.seoul.go.kr', 60
DEAD = ('해산', '청산')
txt = lambda s: re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()
num = lambda s: float(re.sub(r'[^\d.]', '', s) or 0) if s else 0


def rows(page):
    """사업장검색 표 → [(주소, 구, 사업구분, 이름, 대표지번, 단계)]"""
    out = []
    for tr in re.findall(r'<tr>(.*?)</tr>', page, re.S):
        m, td = re.search(r"cafeOpenPopup\('([^']+)'\)", tr), re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)
        if m and len(td) >= 6: out.append((m[1], *(txt(t) for t in td[1:6])))
    return out


def summary(page):
    """사업개요 → dict(ow 토지등소유자, mb 조합원, ba 면적㎡). 0이나 빈칸은 뺌"""
    c = {}
    for th, td in re.findall(r'<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>', page, re.S): c.setdefault(re.sub(r'\s', '', txt(th)), txt(td))
    g = lambda k: num(re.split(r'명|\*', c.get(k, ''))[0])
    o = dict(ow=int(g('토지등소유자수')), mb=int(g('조합원수')), ba=num(c.get('정비구역면적(㎡)', '')))
    return {k: v for k, v in o.items() if v}


def plan_rows(page):
    """신속통합기획 추진현황 표 → [(구, 구역명, 면적㎡, 단계)]"""
    out = []
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        td = [txt(t) for t in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
        if len(td) >= 5 and td[0].isdigit() and re.fullmatch(r'[가-힣]{1,3}구', td[1]) and num(td[3]):
            st = next((t for t in td[4:] if re.search('[가-힣]', t) and num(t) < 1000), '')
            out.append((td[1], td[2], num(td[3]), st))
    return out


def plan_dates(page):
    """신속통합기획 추진현황 표의 구역지정 고시일 → {(구, 구역명): (고시일, 단계)}"""
    out = {}
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        td = [txt(t) for t in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
        if len(td) >= 6 and td[0].isdigit() and re.fullmatch(r'\d{4}-\d\d-\d\d', td[-1]): out[td[1], td[2]] = (td[-1], td[-2])
    return out


def upgrade(p, zd, st):
    """서울시 통계보다 앞선 공식 단계면 올림 (내리지는 않음)"""
    si, s = (2, '조합설립') if '조합' in st else (1, '추진위') if '추진위' in st else (0, '구역지정')
    ch = not p.get('zd') or p.get('si', -1) < si
    if not p.get('zd'): p['zd'] = zd
    if p.get('si', -1) < si: p.update(s=s, si=si)
    return ch


def sintong(feats, loc):
    """정보몽땅 '신속통합기획 추진현황'에는 있는데 서울시 통계·서울플랜+에 아직 없는 후보지 → 새 구역 점 (c=신통기획). 못 받으면 지난번 것, 그것도 없으면 data/seed/sintong.json"""
    from .common import SEED
    p, L, ZD, up = RAW / 'sintong.json', [], {}, []
    try:
        import requests
        r = requests.get(BASE + '/cleanup/view/publicIntgrPlanSttn.do', timeout=40, headers={'User-Agent': 'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'})
        r.raise_for_status(); r.encoding = 'utf-8'; L = plan_rows(r.text); ZD = plan_dates(r.text)
        if len(L) >= 80: p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(L, ensure_ascii=False), encoding='utf-8')
    except Exception as e: print(f'신속통합기획 현황 받기 실패: {type(e).__name__} {str(e)[:100]}', flush=True)
    src = f'이번에 {len(L)}곳'
    if len(L) < 80:
        q = p if p.exists() else SEED / 'sintong.json'
        L, src = (json.loads(q.read_text(encoding='utf-8')) if q.exists() else []), f'{src} → 저장본({q.name}) 사용'
    big = [f for f in feats if f['properties'].get('c') in (None, '신통기획', '정비사업')]
    new, lost = [], []
    for gu, nm, ba, st in L:
        m = re.search(r'([가-힣]+\d*(?:동|가)(?:\d가)?)\s*(\d+(?:-\d+)?)', nm)
        if not m: continue  # '면목8'처럼 구역 번호만 있는 곳은 이미 통계에 있음
        a = f'{m[1]} {m[2]}'
        xy, how = loc.find(gu, a)
        if not xy: lost.append(f'{gu} {nm}'); continue
        def same(f):
            q = f['properties']; x, y = f['geometry']['coordinates']; d = ((x - xy[0]) * 88300) ** 2 + ((y - xy[1]) * 110540) ** 2
            return d < 60 ** 2 or (d < 700 ** 2 and q.get('ba') and abs(q['ba'] / ba - 1) < .02) or (q.get('gu') == gu and re.search(rf'(?<![\d-]){re.escape(m[2])}(?![\d-])', f"{q.get('a') or ''} {q['n']}") and d < 700 ** 2)
        hit = [f for f in big + new if same(f)]
        if hit:
            zd = ZD.get((gu, nm)); ok = [f['properties'] for f in hit if f['properties'].get('ba') and abs(f['properties']['ba'] / ba - 1) < .02]
            if zd and len(ok) == 1 and upgrade(ok[0], *zd): up.append(f"{ok[0]['n']} {zd[1]} {zd[0]}")
            continue
        new.append(dict(type='Feature', geometry=dict(type='Point', coordinates=xy), properties=dict(
            n=f'{a} 일대', gu=gu, c='신통기획', t='신속통합기획', s='대상지선정' if '선정' in st or not st else f'기획 중({st})', si=-1, a=a, loc=how, ba=round(ba))))
    if ZD: print(f'신통기획 구역지정일 {len(ZD)}곳 · 통계보다 앞서 고친 구역 {len(up)}곳 {up}', flush=True)
    print(f"신속통합기획 현황 {src} → 지도에 없던 후보지 {len(new)}곳 추가: {[f['properties']['n'] for f in new]} · 위치 못 찾음 {lost}", flush=True)
    return new


def collect(minutes=20):
    import requests
    p, S = RAW / 'cleanup.json', requests.Session()
    S.headers['User-Agent'] = 'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'
    have = json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
    until, err, lock = time.time() + minutes * 60, Counter(), threading.Lock()

    def get(path, **q):
        for k in range(3):
            try:
                r = S.get(BASE + path, params=q, timeout=40); r.raise_for_status(); r.encoding = 'utf-8'; return r.text
            except Exception as e: x = e; time.sleep(2 * k + 1)
        raise x
    L, pg, miss = {}, 1, 0
    while pg <= 40:
        R = rows(get('/cleanup/bsnssttus/lscrMainIndx.do', cpage=pg, pageSize=100))
        new = [r for r in R if r[0] not in L]
        if not new and miss < 3: miss += 1; time.sleep(5 * miss); continue  # 가끔 중간 쪽이 빈 채로 옴 → 몇 번 다시 받아 보고 끝으로 봄
        if not new: break
        miss = 0
        L.update({r[0]: r for r in new}); pg += 1
    if len(L) < 500: raise RuntimeError(f'정보몽땅 사업장 목록이 {len(L)}곳뿐')
    todo = [r for u, r in L.items() if not any(w in r[5] for w in DEAD) and (u not in have or time.time() - have[u]['d'] > DAYS * 86400 or have[u].get('s') != r[5])]
    print(f'정보몽땅 사업장 {len(L)}곳 · 이번에 받을 곳 {len(todo)}', flush=True)

    def save(): p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(have, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')

    def one(r):
        if time.time() > until: return
        try:
            m = re.search(r'cafeId=([0-9A-Za-z]+)', get('/cafe/mainIndx.do', cafeUrl=r[0]))
            o = summary(get('/cafe/mastr-cleanup-bsnsSumry/execute.do', cafeId=m[1], stepSeCode='103', div='sumry')) if m else {}
            with lock:
                have[r[0]] = dict(d=int(time.time()), gu=r[1], k=r[2], n=r[3], a=r[4], s=r[5], **o)
                if len(have) % 200 == 0: save()
        except Exception as e:
            with lock: err[type(e).__name__] += 1
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, todo))
    save()
    print(f"정보몽땅: 보관 {len(have)}곳 · 토지등소유자 수 있음 {sum('ow' in v for v in have.values())} · 조합원 수 있음 {sum('mb' in v for v in have.values())} · 실패 {dict(err)}", flush=True)


XSTEP = (('관리처분', 5, '관리처분'), ('사업시행', 4, '사업시행'), ('조합', 2, '조합설립'), ('추진위', 1, '추진위'), ('구역지정', 0, '구역지정'), ('정비계획', -1, '정비계획 수립 중'))
TYP = {'재건축': '공동주택재건축', '재개발(주택정비형)': '주택정비형 재개발', '재개발(도시정비형)': '도시정비형 재개발'}
STEPS = (('이전고시', 8), ('준공', 8), ('분양', 7), ('착공', 7), ('철거', 6), ('이주', 6), ('관리처분', 5), ('사업시행', 4), ('추진위', 1), ('조합', 2), ('구역지정', 0))
step_of = lambda s: next((k for w, k in STEPS if w in s), -1)
nums = lambda s: set(re.findall(r'\d+', s))


def same_site(q, v, d):
    """지도에 이미 있는 구역 q가 정보몽땅 사업장 v와 같은 곳인지 (d=거리 m). 이름 첫 두 글자와 번호가 맞거나, 면적이 같거나, 거의 같은 자리"""
    if ('재건축' in (q.get('t') or '')) != ('재건축' in v['k']) and d > 30 and '신속' not in (q.get('t') or ''): return False
    if d < 30 or (q.get('ba') and d < 500 and abs(q['ba'] / v['ba'] - 1) < .03): return True
    head = re.sub(r'\s', '', re.sub(r'^[\d.\s]+', '', q['n']))[:2]
    return d < 700 and head in v['n'].replace(' ', '') and nums(q['n']) <= nums(v['n'])


def extra(feats, loc):
    """정보몽땅에는 있는데 서울시 통계·서울플랜+에 없는 재개발·재건축 (예: 원효로1가 역세권 2,743세대) → 새 구역 점 (c=정비사업). 이주 전 단계, 5천㎡ 이상만"""
    p, new = RAW / 'cleanup.json', []
    if not p.exists(): return new
    big = [f for f in feats if f['properties'].get('c') in (None, '신통기획', '정비사업')]
    for v in json.loads(p.read_text(encoding='utf-8')).values():
        st = next((x for x in XSTEP if x[0] in v['s']), None)
        if v['k'] not in TYP or not st or re.search('취소|해산|청산|해제', v['s']) or v.get('ba', 0) < 5000 or ('도시환경' in v['n'] and st[1] == 0): continue
        xy, how = loc.find(v['gu'], v['a'])
        if not xy or how != '정확': continue
        near = lambda f: math.hypot((f['geometry']['coordinates'][0] - xy[0]) * 88300, (f['geometry']['coordinates'][1] - xy[1]) * 110540)
        if any(f['properties'].get('ba') and abs(f['properties']['ba'] / v['ba'] - 1) < .01 and near(f) < 300 for f in feats): continue  # 역세권 활성화 등 다른 유형으로 이미 있음
        if any(f['properties'].get('gu') == v['gu'] and same_site(f['properties'], v, near(f)) for f in big + new): continue
        nm = re.sub(r'\s*(정비사업|재개발사업|재건축사업|재개발|재건축)?\s*(조합설립추진위원회|추진위원회|정비사업조합|조합)?$', '', re.sub(r'^[\d.\s]+|\(가칭\)', '', v['n'])).strip() or v['n']
        q = dict(n=nm, gu=v['gu'], c='정비사업', t=TYP[v['k']], s=st[2], si=st[1], a=v['a'], loc=how, ba=v['ba'])
        if '역세권' in v['n'] and '활성화' not in v['n'] and '도시정비' in q['t']: q['yk'] = 1 if '장기전세' in v['n'] else 2
        new.append(dict(type='Feature', geometry=dict(type='Point', coordinates=xy), properties=q))
    print(f"정보몽땅에만 있던 재개발·재건축 {len(new)}곳 추가: {[(f['properties']['gu'], f['properties']['n'], f['properties']['s'], f['properties']['ba']) for f in new]}", flush=True)
    return new


def attach(feats, loc):
    """공식 숫자를 구역에 붙임 (같은 구 + 대표지번이 같거나 이름이 같음) → ow 토지등소유자, mb 조합원, oc 사업장 주소. 면적을 모르던 구역은 ba도"""
    from .released import norm
    p = RAW / 'cleanup.json'
    if not p.exists(): return print('정보몽땅 자료 없음 → 소유자 수는 추정만', flush=True)

    def pnu(gu, a):
        _, d, san, b, j = loc.split(gu, a or '')
        return f'{d}{"2" if san else "1"}{b:04d}{j or 0:04d}' if d and b is not None else None
    by, nm, got = {}, {}, {}
    for f in feats:
        q = f['properties']
        k = pnu(q.get('gu'), q.get('a'))
        if k: by.setdefault(k, []).append(q)
        nm.setdefault((q.get('gu'), norm(q.get('n'))), []).append(q)
    # 재건축 사업장이 같은 지번의 모아타운에 붙지 않게 유형을 맞춤
    kind = lambda q: '소규모' if q.get('c') in ('가로주택', '소규모재건축', '소규모재개발', '자율주택') else '넓은계획' if q.get('c') in ('모아타운', '역세권활성화', '역세권안심주택') else '정비'
    D = json.loads(p.read_text(encoding='utf-8'))
    for u, v in sorted(D.items(), key=lambda kv: ('mb' in kv[1], 'ow' in kv[1], kv[1]['d'])):  # 조합원 수까지 있는 것이 마지막(우선)
        if v['k'] in ('지역주택', '리모델링'): continue
        w = '소규모' if v['k'] in ('가로주택정비', '소규모재건축', '소규모재개발') else '정비'
        for q in [q for q in by.get(pnu(v['gu'], v['a'])) or nm.get((v['gu'], norm(v['n']))) or [] if kind(q) == w]:
            q['oc'] = u; got[id(q)] = 1
            c = step_of(v['s'])  # 정보몽땅의 '현재단계'가 앱보다 앞이면 기록 (진행 중인 단계도 이렇게 적혀 있어 인가 전일 수 있음)
            if c > q.get('si', -1) and not (q.get('si') == 3 and c <= 3) and not re.search('취소|해산|청산|해제', v['s']): q['mst'] = [v['s'], c]
            for k in ('ow', 'mb'):
                if v.get(k, 0) > (5 if k == 'ow' else 1): q[k] = v[k]
            if v.get('ba', 0) > 500 and not q.get('ba'): q['ba'] = v['ba']
    print(f"정보몽땅 {len(D)}곳 → 구역 {len(got)}곳에 붙임 · 공식 토지등소유자 수 {sum('ow' in f['properties'] for f in feats)}곳", flush=True)


HSTEP = {'정비구역지정': (0, '구역지정', 'zd'), '조합설립추진위원회승인': (1, '추진위', 'cm'), '조합설립인가': (2, '조합설립', 'jo'), '사업시행인가': (4, '사업시행', 'sa'),
         '관리처분인가': (5, '관리처분', 'gc'), '이주': (6, '이주', 'ij'), '철거신고': (6, '이주', 'ij'), '착공신고': (7, '착공', 'cs')}


def history(page):
    """추진경과 화면 → {단계: [(날짜, 일)]}. 예: 조합설립인가 [('2026-08-12', '(변경)인가신청'), ('2026-09-10', '(변경)인가')]"""
    out = {}
    for li in page.split('foldings-li')[1:]:
        n = re.search(r'<span>(.*?)</span>', li, re.S)
        ev = [(re.sub(r'\s', '', d), txt(t)) for d, t in re.findall(r'<h3 class="tit">(.*?)</h3>\s*\[(.*?)\]', li, re.S)]
        ev = [e for e in ev if re.fullmatch(r'\d{4}-\d\d-\d\d', e[0])]
        if n and ev: out[re.sub(r'\s', '', txt(n[1]))] = ev
    return out


def approved(h, today=None):
    """이력 → {단계 번호: (이름, 날짜 칸, 처음 인가된 날)}. 신청·총회·공람은 인가로 치지 않음"""
    today, out = today or time.strftime('%Y-%m-%d'), {}
    for k, ev in h.items():
        if k not in HSTEP: continue
        d = [a for a, t in ev if re.search('인가|승인|고시|지정|신고|이주|착공|철거', t) and not re.search('신청|총회|공람|접수|취소|반려|예정', t) and '1990' < a <= today]
        si, nm, col = HSTEP[k]
        if d and (si not in out or min(d) < out[si][2]): out[si] = (nm, col, min(d))
    return out


def confirm(feats, days=6, minutes=12):
    """정보몽땅 단계가 앱보다 앞선 구역만(140곳쯤) 추진경과의 인가일을 확인 → 인가일이 있으면 단계를 올리고, 없으면 mst에 0을 붙임(진행 중).
    한 곳씩 1초 쉬며 받고 6일 동안 다시 안 받음"""
    f = RAW / 'cleanup_dates.json'
    H = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
    L = [q for q in (x['properties'] for x in feats) if q.get('mst') and q.get('oc')]
    todo, end, err, lab = [u for u in dict.fromkeys(q['oc'] for q in L) if time.time() - H.get(u, {}).get('d', 0) > days * 86400], time.time() + minutes * 60, Counter(), Counter()
    odd, n0 = [], len(todo)
    if todo:
        import requests
        S = requests.Session(); S.headers['User-Agent'] = 'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'
        def get(path, **q): r = S.get(BASE + path, params=q, timeout=40); r.raise_for_status(); r.encoding = 'utf-8'; return r.text
        for u in todo:
            if time.time() > end or sum(v for k, v in err.items() if k != '화면 다름') >= 5: break  # 접속 오류가 이어지면 그만
            try:
                c = H.get(u, {}).get('c')
                if not c: m = re.search(r'cafeId=(\d{12}\w+)', get('/cafe/mainIndx.do', cafeUrl=u)); c = m and m[1]; time.sleep(1)
                p = get('/cafe/mainIndx/cleanup-prtnelapse/vscr.do', cafeId=c, bsnsPk=f'11{c[:3]}-{c[3:12]}') if c else ''
                if 'foldings-li' not in p: err['화면 다름'] += 1; H[u] = dict(d=int(time.time()), c=c); odd.append(u); continue
                H[u] = dict(d=int(time.time()), c=c, h=history(p)); time.sleep(1)
            except Exception as e: err[type(e).__name__] += 1
        f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(H, ensure_ascii=False), encoding='utf-8')
    up, wait = [], []
    for q in L:
        h = H.get(q['oc'], {}).get('h')
        if h is None: continue
        A = approved(h); lab.update((k, t) for k, ev in h.items() for _, t in ev)
        for si in sorted(A):
            nm, col, d = A[si]
            if si > q.get('si', -1) and not (q.get('si') == 3 and si < 3): up.append((q['n'], q['s'], nm, d)); q.update({'s': nm, 'si': si, col: d})
        if q['mst'][1] > q.get('si', -1): q['mst'] = q['mst'][:2] + [0]; wait.append(q['n'])
    print(f'정보몽땅 인가일: 확인 대상 {len(L)}곳 · 이력 있음 {sum('h' in H.get(q['oc'], {}) for q in L)}곳 (이번에 받을 것 {n0}) · 화면 다름 {odd} · 오류 {dict(err)} · 단계 올림 {len(up)}곳 {up}', flush=True)
    print(f'  인가일이 아직 없는 곳 {len(wait)}: {wait}', flush=True)
    print('  이력에 나온 말:', lab.most_common(60), flush=True)


if __name__ == '__main__':
    collect(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
