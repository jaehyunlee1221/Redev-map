"""서울시 정비사업 정보몽땅 → 사업장별 공식 숫자 (토지등소유자 수·조합원 수·구역 면적)
  조합·추진위가 직접 올리는 '사업개요'라 가장 믿을 만하지만, 아직 추진위가 없는 초기 구역은 없고 빈칸·0명인 곳도 있음
  RAW/cleanup.json = {사업장 주소: {d: 받은 날, gu, k: 사업구분, n: 이름, a: 대표지번, s: 단계, ow, mb, ba}}"""
import html, json, re, sys, time, threading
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
            for k in ('ow', 'mb'):
                if v.get(k, 0) > (5 if k == 'ow' else 1): q[k] = v[k]
            if v.get('ba', 0) > 500 and not q.get('ba'): q['ba'] = v['ba']
    print(f"정보몽땅 {len(D)}곳 → 구역 {len(got)}곳에 붙임 · 공식 토지등소유자 수 {sum('ow' in f['properties'] for f in feats)}곳", flush=True)


if __name__ == '__main__':
    collect(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
