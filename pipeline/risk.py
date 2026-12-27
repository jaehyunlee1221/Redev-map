"""구역이 엎어질 위험: 법정 해제 기한(일몰제) + 서울시가 공개한 취소 후보지 + 정보몽땅 고시·공지 + 과거 해제 이력
  - sunset(p): 도시정비법 20조 1항 2호. 지정 → 추진위 2년(추진위 없이 가면 조합 3년), 추진위 승인 → 조합설립 신청 2년, 조합설립 → 사업시행계획인가 신청 3년. 2년까지 한 번 연장할 수 있음
    '신청'한 날은 공개 자료에 없어 인가 여부로만 봄 → 기한이 지난 구역은 이미 신청했거나 연장했을 수 있음
  - data/seed/cancel.json: 서울시 '모아타운·신통기획 정비사업 후보지 취소구역 안내' (2026-08-05, 17곳). 후보지는 취소돼도 고시 의무가 없어 이 공지가 유일한 공식 자료
  python -m pipeline.risk  → site/data/zrisk.json {asof, cancel, news, nz {구역: [소식 번호]}, rel {구역: [해제일, 이름]}}"""
import html, json, re
from datetime import date
from .common import OUT, RAW, SEED

BASE = 'https://cleanup.seoul.go.kr'
NEW_LAW = '2012-02-01'  # 이 날 뒤에 처음 정비계획을 세운 구역부터 적용 (옛 구역은 부칙이 달라 계산하지 않음)
SMALL = ('가로주택', '소규모재건축', '소규모재개발', '자율주택', '모아타운', '도심복합', '역세권활성화', '역세권안심주택')


def plus(d, y):
    m = '02-28' if d[5:] == '02-29' else d[5:]
    return f'{int(d[:4]) + y}-{m}'


def sunset(p):
    """→ [무엇의 기한, 법정 기한, 2년 연장했을 때 기한] 또는 None"""
    if not re.search('재개발|재건축|도시정비|신속통합', p.get('t') or '') or p.get('c') in SMALL or p.get('pp') == '공공': return None
    zd, cm, jo, sa = (str(p[k]) if len(str(p.get(k) or '')) == 10 else None for k in ('zd', 'cm', 'jo', 'sa'))
    si = p.get('si', -1)
    if (zd or cm or jo or '9') < NEW_LAW or sa: return None
    if si in (2, 3) and jo and jo >= NEW_LAW: k, b = '사업시행인가 신청', plus(jo, 3)
    elif si == 1 and cm and max(cm, zd or cm) >= NEW_LAW: k, b = '조합설립인가 신청', plus(max(cm, zd or cm), 2)
    elif si == 0 and zd and '도시정비형' not in (p.get('t') or ''): k, b = '조합설립인가 신청', plus(zd, 3)
    else: return None
    return [k, b, plus(b, 2)]


def posts(page):
    """정보몽땅 게시판 목록 → [(날짜, 기관, 제목, 주소)]"""
    out = []
    for m in re.finditer(r'<a[^>]+href="([^"]*bbs/vscr\.do\?[^"]+)"[^>]*>(.*?)</a>', page, re.S):
        t = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', m[2]))).strip()
        q = re.match(r'(.+?)\s*번호\s*:\s*\S+\s*등록일\s*:\s*(\d{4}-\d\d-\d\d)(?:\s*등록기관\s*:\s*(\S+))?', t)
        if q: out.append((q[2], q[3] or '', q[1], html.unescape(m[1])))
    return out


KEY = re.compile(r'취소|해제|실효|일몰|철회|정비구역|정비계획|후보지|추진위원|추진위원회|조합설립|공람|시행자|선거|재개발|재건축|모아')


def tone(t):
    """제목 → 1 해제·취소 소식, 2 해제 기한을 연장했다는 고시, 0 그 밖 (업체 행정처분 취소는 0)"""
    if not re.search('취소|해제|실효|일몰|철회', t) or '행정처분' in t: return 0
    return 2 if '연장' in t else 1


def zone_of(title, gu, Z):
    """제목의 '○○동 123-4' 또는 구역 이름 → 구역 번호들"""
    t, hit = re.sub(r'\s', '', title), []
    a = re.findall(r'([가-힣]+)\d*동(?:\d가)?(?:산)?(\d+(?:-\d+)?)', t)
    for i, p in enumerate(Z):
        if gu.endswith('구') and p.get('gu') != gu: continue
        s, n = f"{p.get('a') or ''} {p['n']}", re.sub(r'\s|아파트$|구역$', '', re.sub(r'\(.*?\)', '', p['n']))
        if any(re.search(rf'{d}[\d가-힣]*동?[\d가]*\s*{b}(?![\d-])', s) for d, b in a) or (len(n) >= 4 and re.search(rf'{re.escape(n)}(?!\d)', t)): hit.append(i)
    return hit if len(hit) <= 3 else []


def fetch_posts():
    import requests
    S, L = requests.Session(), []
    S.headers['User-Agent'] = 'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'
    for q, pages in ((dict(bbsClCode=100, ctgryClCode=100), 5), (dict(bbsClCode=1000), 2)):
        for k in range(1, pages + 1):
            r = S.get(BASE + '/cleanup/bbs/lscr.do', params=dict(q, cpage=k, pageSize=100), timeout=40); r.raise_for_status(); r.encoding = 'utf-8'
            x = posts(r.text); new = [y for y in x if y not in L]
            if not new: break
            L += new
    return sorted(set(L), reverse=True)


def main():
    from .redev import Locator
    loc = Locator()
    Z = [f for f in json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']]
    P = [f['properties'] for f in Z]
    C, lost = [], []
    for c in json.loads((SEED / 'cancel.json').read_text(encoding='utf-8')):
        xy, how = loc.find(c['gu'], c['a'])
        if xy: C.append(dict(c, x=round(xy[0], 6), y=round(xy[1], 6)))
        else: lost.append(c['n']); C.append(c)
    keep, L = RAW / 'posts.json', []
    try:
        L = fetch_posts()
        if len(L) >= 100: keep.parent.mkdir(parents=True, exist_ok=True); keep.write_text(json.dumps(L, ensure_ascii=False), encoding='utf-8')
    except Exception as e: print(f'정보몽땅 게시판 받기 실패: {type(e).__name__} {str(e)[:100]}', flush=True)
    src = f'{len(L)}건'
    if len(L) < 100 and keep.exists(): L = [tuple(x) for x in json.loads(keep.read_text(encoding='utf-8'))]; src += f' → 저장본 {len(L)}건'
    since, news, nz = plus(str(date.today()), -2), [], {}
    for d, g, t, u in L:
        if d < since or not KEY.search(t): continue
        zi = zone_of(t, g, P); bad = tone(t)
        if not zi and not bad: continue
        for i in zi: nz.setdefault(str(i), []).append(len(news))
        news.append([d, g, t[:120], u if u.startswith('http') else BASE + u, bad])
    rel, rp = {}, RAW / 'released.json'
    if rp.exists():
        R = [r for r in json.loads(rp.read_text(encoding='utf-8')) if r.get('x') and r.get('rd')]
        for i, f in enumerate(Z):
            x, y = f['geometry']['coordinates']; p = P[i]
            if p.get('si', -1) >= 4 or p.get('c') in SMALL[:4]: continue
            q = [r for r in R if ((r['x'] - x) * 88300) ** 2 + ((r['y'] - y) * 110540) ** 2 < 120 ** 2 and (not p.get('zd') or r['rd'] < p['zd'])]
            if q: r = max(q, key=lambda r: r['rd']); rel[str(i)] = [r['rd'], r['n']]
    near = [(c['n'], p['n']) for c in C if c.get('x') for f, p in zip(Z, P) if ((f['geometry']['coordinates'][0] - c['x']) * 88300) ** 2 + ((f['geometry']['coordinates'][1] - c['y']) * 110540) ** 2 < 150 ** 2]
    (OUT / 'zrisk.json').write_text(json.dumps(dict(asof=str(date.today()), cancel=C, news=news, nz=nz, rel=rel), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    T = str(date.today()); S = [p['sd'] for p in P if p.get('sd')]
    print(f"취소 후보지 {len(C)}곳 (위치 못 찾음 {lost}) · 150m 안의 구역 {near}", flush=True)
    print(f"정보몽땅 게시판 {src} → 구역에 이은 소식 {len(news)}건·구역 {len(nz)}곳 · 취소·해제 소식 {[n[:3] for n in news if n[4]][:12]}", flush=True)
    print(f"법정 해제 기한이 있는 구역 {len(S)}곳: 연장 기한도 지남 {sum(s[2] < T for s in S)} · 기한 지남 {sum(s[1] < T <= s[2] for s in S)} · 1년 안 {sum(T <= s[1] < plus(T, 1) for s in S)} · 전에 해제된 적 있는 자리 {len(rel)}곳", flush=True)
    late = [n for n in news if n[4] and '취소구역' in n[2] and n[0] > max(c['pub'] for c in C)]
    if late: print(f'::warning::서울시 취소구역 공지가 새로 올라옴 → data/seed/cancel.json 갱신 필요: {late}', flush=True)


if __name__ == '__main__':
    main()
