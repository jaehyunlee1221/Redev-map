"""정비사업(재개발·재건축) 구역 → site/data/zones.geojson (구역별 대표 지번 위치에 점 + 단계·일자·세대수)
  서울: 열린데이터광장 '서울특별시 도시정비사업 통계'(OA-22856, API TbSeoulRedevStatus, 분기 갱신). 키 SEOUL_API_KEY (없으면 sample=5건)
  위치: 대표 지번(JIBUN_ADDR) → 우리가 받은 필지(PNU)의 대표점. 아직 수집 안 된 구는 건너뜀 → 구를 받을 때마다 늘어남
  python -m pipeline.redev"""
import os, re, json, sys, math, datetime
import requests
from shapely.prepared import prep
from shapely.geometry import shape, mapping, Point
from shapely.ops import unary_union
from shapely import STRtree, set_precision
from .common import OUT, RAW, ROOT, rd, regions

URL = 'http://openapi.seoul.go.kr:8088/{key}/json/TbSeoulRedevStatus/{a}/{b}/'
STAGES = ('구역지정', '추진위', '조합설립', '건축심의', '사업시행', '관리처분', '이주', '착공', '준공')
DATES = dict(zd='ZONE_DESIGNATION_INIT_YMD', cm='PROMOTION_COMMITTEE_YMD', jo='ASSOCIATION_ESTABLISHMENT_YMD',
             sa='BIZ_IMPLEMENTATION_INIT_YMD', gc='MGMT_DISPOSITION_INIT_YMD', ij='MIGRATION_START_YMD', cs='CONSTRUCTION_START_YMD')


def fetch_seoul():
    key, out, a = os.environ.get('SEOUL_API_KEY') or 'sample', [], 1
    while True:
        r = requests.get(URL.format(key=key, a=a, b=a + (4 if key == 'sample' else 999)), timeout=60)  # 예시 키는 5건까지만
        try: d = r.json()
        except ValueError: raise RuntimeError(f'JSON 아님 (HTTP {r.status_code}): {r.text[:200]}')
        x = d.get('TbSeoulRedevStatus')
        if not x:
            if (d.get('RESULT') or {}).get('CODE') == 'INFO-200': return out
            raise RuntimeError(f"서울 API: {d.get('RESULT') or str(d)[:200]}")
        out += x.get('row') or []
        if key == 'sample' or len(out) >= int(x['list_total_count']) or not x.get('row'): return out
        a += 1000


def parse_addr(s, gus):
    """'서울특별시 서초구 잠원동 60-3번지 일대' / '양천구목동903' / '쌍문2동 81' → (구, 동, 본번, 부번). 산·실패는 본번 None"""
    s = re.sub(r'\s+', '', s or '')
    s = re.sub(r'^(서울특별시|서울시|서울)', '', s)
    gu = next((g for g in gus if s.startswith(g)), None)
    if gu: s = s[len(gu):]
    s = re.sub(r'([가-힣])\d+동', r'\1동', s)  # 행정동 번호 → 법정동 ('쌍문2동' → '쌍문동')
    m = re.match(r'([가-힣]+?(?:[로동]\d+가|\d+가|동|가|로))(산)?(\d+)?(?:-(\d+))?', s)
    if not m: return gu, None, None, None
    return gu, m.group(1), None if m.group(2) or not m.group(3) else int(m.group(3)), int(m.group(4) or 0)


def date(v):
    v = re.sub(r'\D', '', v or '')
    return f'{v[:4]}-{v[4:6]}-{v[6:8]}' if len(v) == 8 and v[:2] in ('19', '20') else None


def num(v):
    v = re.sub(r'[^\d]', '', str(v or ''))
    return int(v) if v else None


HDONG = {'중계본동': '중계동', '망우본동': '망우동', '청구동': '신당동', '미성동': '신림동', '조원동': '신림동', '보라매동': '봉천동'}  # 서울시 통계에 행정동으로 적힌 곳 → 법정동


class Locator:
    """동 이름·지번 → 필지 대표점. dongs.geojson(빌드 결과)의 동 이름과 필지 파일을 씀"""
    def __init__(self):
        p = OUT / 'dongs.geojson'
        fs = json.loads(p.read_text(encoding='utf-8'))['features'] if p.exists() else []
        self.dong = {}  # (구, 동) → p10
        for f in fs:
            w = f['properties']['n'].split()
            if len(w) >= 3: self.dong[(w[-2], w[-1])] = f['properties']['c']
        for sgg in regions('seeded'):  # 빌드 결과가 없어도 seed의 동 이름으로
            for d in rd(sgg, 'dongs.json') or []:
                w = (d['properties'].get('full_nm') or '').split()
                if len(w) >= 3: self.dong.setdefault((w[-2], w[-1]), d['properties']['emd_cd'] + '00')
        self.gus = sorted({g for g, _ in self.dong}, key=len, reverse=True)
        self.cache = {}

    def parcels(self, p10):
        if p10 not in self.cache:
            self.cache[p10] = {f['properties']['pnu']: f for f in rd(p10[:5], f'{p10}_parcels.json') or []}
        return self.cache[p10]

    def split(self, district, addr):
        """주소 → (구, p10, 산여부, 본번, 부번). 동 이름은 그 구의 실제 법정동 목록에서 가장 긴 것으로 (행정동 번호·'성수1가1동' 형태 보정)"""
        s = re.sub(r'\s+', '', addr or '')
        s = re.sub(r'^(서울특별시|서울시|서울|경기도|성남시)+', '', s)
        gu = next((g for g in self.gus if s.startswith(g)), None)
        if gu: s = s[len(gu):]
        gu = gu or district
        for a, b in HDONG.items():  # 행정동 이름으로 적힌 주소
            if s.startswith(a): s = b + s[len(a):]; break
        names = [d for g, d in self.dong if g == gu] if gu else [d for _, d in self.dong]
        heads = [s, re.sub(r'^([가-힣]+?)(\d+)가[\d,·.]*동', r'\1동\2가', s), re.sub(r'^([가-힣]+?)[\d,·.]+동', r'\1동', s), re.sub(r'^([가-힣]+?)(산?\d)', r'\1동\2', s)]  # 마지막은 '서소문58-7'처럼 '동'이 빠진 주소
        for h in heads:
            nm = max((n for n in names if h.startswith(n)), key=len, default=None)
            if nm:
                if not gu: gu = next(g for g, d in self.dong if d == nm)
                m = re.match(r'(?:번지)?(산)?(\d+)(?:-(\d+))?', h[len(nm):])
                return gu, self.dong.get((gu, nm)), bool(m and m.group(1)), int(m.group(2)) if m else None, int(m.group(3) or 0) if m else 0
        return gu, None, False, None, 0

    def find(self, district, addr):
        gu, p10, san, bun, ji = self.split(district, addr)
        if not p10 or bun is None: return None, None
        ps = self.parcels(p10)
        t = '2' if san else '1'
        pnu = f'{p10}{t}{bun:04d}{ji:04d}'
        if pnu in ps: hit, how = ps[pnu], '정확'
        else:  # 같은 본번 → 가장 가까운 본번
            same = [k for k in ps if k[10] == t and int(k[11:15]) == bun]
            near = same or sorted((k for k in ps if k[10] == t), key=lambda k: abs(int(k[11:15]) - bun))[:1]
            if not near: return None, None
            hit, how = ps[min(near)], '근처'
        pt = shape(hit['geometry']).representative_point()
        return [round(pt.x, 6), round(pt.y, 6)], how


def zone(r, loc):
    xy, how = loc.find((r.get('DISTRICT') or '').strip(), r.get('JIBUN_ADDR'))
    if not xy: return None
    st = (r.get('BIZ_STAGE') or '').strip()
    p = dict(n=(r.get('ZONE_NM') or '').strip(), gu=(r.get('DISTRICT') or '').strip(), t=(r.get('BIZ_TYPE') or '').strip(),
             s=st, si=STAGES.index(st) if st in STAGES else -1,
             pp=(r.get('BIZ_METHOD_PUBLIC_PRIVATE') or '').strip(), gp=(r.get('BIZ_METHOD_GENERAL_PROMOTED') or '').strip(),
             eh=num(r.get('EXISTING_HOUSEHOLDS')), bh=num(r.get('TOT_BUILT_HOUSEHOLDS')),
             sh=num(r.get('SALE_BUILT_HOUSEHOLDS')), rh=num(r.get('RENT_BUILT_HOUSEHOLDS')),
             a=(r.get('JIBUN_ADDR') or '').strip(), loc=how, **{k: date(r.get(v)) for k, v in DATES.items()})
    return dict(type='Feature', geometry=dict(type='Point', coordinates=xy), properties={k: v for k, v in p.items() if v not in (None, '')})


LU_KIND = {  # 토지이용계획 이름 → 경계 종류. 시장·환경정비구역, 정비예정구역은 제외
    '정비구역': '정비', '정비구역기타': '정비', '정비구역미분류': '정비', '재개발구역': '정비', '재개발구역기타': '정비',
    '소규모주택정비 관리지역': '모아타운', '소규모주택정비사업의 사업시행구역': '소규모', '소규모재개발사업 시행예정구역': '소규모',
    '도심 공공주택 복합지구': '도심복합'}
KIND_LABEL = {'정비': '정비구역', '모아타운': '모아타운 관리지역', '소규모': '소규모정비 사업구역', '도심복합': '도심 공공주택 복합지구'}


LU_KIND.update({'개발행위허가제한지역': '제한', '건축허가·착공제한지역': '제한', '재정비촉진지구': '촉진', '재정비촉진지구기타': '촉진'})  # 고시 경계가 없는 구역의 범위 추정용 (fill_polys)


def lu_parcels(loc):
    """토지이용계획 → 경계 종류별 필지 도형 {종류: [shape]} (3=접합(경계에 닿기만) 제외)"""
    out = {}
    for sgg in regions('seeded'):
        for d in rd(sgg, 'dongs.json') or []:
            p10 = d['properties']['emd_cd'] + '00'
            lu = rd(sgg, f'{p10}_landuse.json')
            if not lu: continue
            kind = {c: LU_KIND[n] for c, n in lu.get('_c', {}).items() if n in LU_KIND}
            if not kind: continue
            par = loc.parcels(p10)
            for k, v in lu.items():
                if k.startswith('_') or k not in par: continue
                for kd in {kind[c] for c, a in v if c in kind and a != '3'}: out.setdefault(kd, []).append(shape(par[k]['geometry']))
    return out


def zone_polys(feats, ps, areas=None, label='정비구역', near=1e-3):
    """필지 도형(ps) → 붙어 있는 것끼리 묶어 경계. 점(feats)과 매칭(같은 덩어리에 여러 점이면 가까운 점으로 나눔)
    → (경계 features, 매칭된 점 index별 경계)"""
    if not ps: return [], {}
    from .released import norm
    from .features import circle, m_per_deg
    blobs = unary_union([g.buffer(3e-5) for g in ps])  # 도로 하나 정도 떨어진 건 같은 덩어리 (~3m)
    blobs = list(getattr(blobs, 'geoms', [blobs]))
    pts = [Point(f['geometry']['coordinates']) for f in feats]
    bt, out, rep = STRtree(blobs), [], {}
    member = {}
    for i, pt in enumerate(pts):  # 점 → 덩어리 (안에 있거나 near 이내 가장 가까운 것)
        j = bt.nearest(pt)
        if blobs[j].distance(pt) < near: member.setdefault(int(j), []).append(i)
    pt_tree = {j: STRtree([pts[i] for i in m]) for j, m in member.items()}
    groups = {}
    for g in ps:
        hit = bt.query(g.representative_point(), predicate='within')
        j = int(hit[0]) if len(hit) else int(bt.nearest(g))
        k = member[j][int(pt_tree[j].nearest(g.representative_point()))] if j in member else ('x', j)
        groups.setdefault(k, []).append(g)
    for k, gs in groups.items():
        u = set_precision(unary_union([g.buffer(2e-6) for g in gs]).buffer(-2e-6).simplify(2e-6), 1e-6)
        if u.is_empty: continue
        pr = {x: feats[k]['properties'][x] for x in ('n', 's', 'si', 'gu', 't', 'c') if x in feats[k]['properties']} if isinstance(k, int) else dict(n=label, si=-1)
        if isinstance(k, int) and areas:  # 큰 덩어리(도심 도시정비형 등)를 가까운 점으로만 나누면 고시 면적보다 훨씬 커짐 → 고시 면적 1.5배 원으로 잘라냄
            a = areas.get(norm(feats[k]['properties'].get('n')))
            kx, ky = m_per_deg(u.centroid.y)
            if a and u.area * kx * ky > 2 * a:
                v = u.intersection(circle(*feats[k]['geometry']['coordinates'], a * 1.5))
                if not v.is_empty and v.area > 0: u = set_precision(v, 1e-6); pr['cut'] = 1
        if isinstance(k, int): pr['zi'] = k; rep[k] = u
        out.append(dict(type='Feature', geometry=mapping(u), properties=pr))
    return out, rep


DOSIM_ST = ('후보지', '예정지구', '지구지정', '계획승인', '보상', '이주', '철거', '착공', '준공')
DOSIM_SI = dict(zip(DOSIM_ST, (-1, -1, 0, 4, 5, 6, 6, 7, 8)))  # 도심복합 단계 → 지도 단계 색(STAGES 번호)


def year_later(d):
    return f'{int(d[:4]) + 1}{d[4:]}'.replace('-02-29', '-02-28')


def split_poly(g, cs):
    """붙어 있어 한 덩어리로 잡힌 지구를 나눔. cs=[(x, y, 공고 면적㎡)] → 조각들. 두 지구 사이 선은 거리² − 반지름²이 같은 곳(면적이 큰 쪽이 더 넓게)"""
    from shapely.geometry import Polygon
    from .features import m_per_deg
    kx, ky = m_per_deg(g.centroid.y)
    L, out = 5e4, []
    for i, (xi, yi, ai) in enumerate(cs):
        h = g
        for j, (xj, yj, aj) in enumerate(cs):
            if i == j: continue
            dx, dy = (xj - xi) * kx, (yj - yi) * ky
            d = math.hypot(dx, dy) or 1
            t = (d * d + (ai - aj) / math.pi) / (2 * d)  # i에서 j쪽으로 t m까지가 i의 몫
            ux, uy = dx / d, dy / d
            q = [(t * ux - L * uy, t * uy + L * ux), (t * ux + L * uy, t * uy - L * ux), ((t - L) * ux + L * uy, (t - L) * uy - L * ux), ((t - L) * ux - L * uy, (t - L) * uy + L * ux)]
            h = h.intersection(Polygon([(xi + a / kx, yi + b / ky) for a, b in q]))
        out.append(h)
    return out


def around(xy, area, known):
    """추정 원에서 이미 고시된 다른 구역을 빼고, 빠진 만큼 키움 (후보지는 기존 구역과 겹치지 않음). 반쪽도 못 채우면 그냥 원"""
    from shapely.ops import unary_union
    from .features import m_per_deg, circle
    kx, ky = m_per_deg(xy[1])
    big = circle(*xy, area * 3, 8)
    near = [g for g in known if g.intersects(big)]
    if not near: return circle(*xy, area, 8)
    u = unary_union(near)
    for k in (1, 1.2, 1.5, 1.8, 2.2, 2.6, 3):
        g = circle(*xy, area * k, 8).difference(u)
        if g.area * kx * ky >= .97 * area: return g
    return g if g.area * kx * ky > area / 2 else circle(*xy, area, 8)


def add_dosim(pp, feats, loc):
    """도심복합지구: data/dosim.json(고시·공고·보도 정리)의 사업마다 점을 만들고 토지이용계획 경계(pp)를 붙임.
    경계가 없으면(후보지 등) 공고 면적의 추정 원은 main()에서. 경계만 있고 사업을 모르면 '단계 확인 필요'"""
    from .features import m_per_deg, circle
    sites = json.loads((ROOT / 'data' / 'dosim.json').read_text(encoding='utf-8'))['sites']
    dp = OUT / 'dongs.geojson'
    ds = [(f['properties']['n'].split(), shape(f['geometry'])) for f in json.loads(dp.read_text(encoding='utf-8'))['features']] if dp.exists() else []
    m2 = lambda g: g.area * m_per_deg(g.centroid.y)[0] * m_per_deg(g.centroid.y)[1]
    geo, own, miss, i0 = [shape(f['geometry']) for f in pp], {}, [], {}
    for s in sites:
        xy = loc.find(s['gu'], s['j'])[0] if loc and s.get('j') else None
        if xy and s.get('x') and Point(xy).distance(Point(s['x'], s['y'])) * 1e5 > 300: print(f"  [확인] {s['n']}: 지번 위치와 정리해 둔 좌표가 300m 넘게 다름 → 지번 기준", flush=True)
        xy = xy or ([s['x'], s['y']] if s.get('x') else None)
        if not xy: miss.append(s['n']); continue
        q = Point(xy)
        k = min(range(len(geo)), key=lambda k: geo[k].distance(q), default=None)
        if k is not None and geo[k].distance(q) * 1e5 < 60: own.setdefault(k, []).append((s, xy))
        how = '대략 위치' if s.get('near') else '지번'
        ev = {n.split(' (')[0]: d for d, n, *_ in s['nt']}
        pre = ev.get('예정지구 지정')
        p = dict(n=s['n'], gu=s['gu'], c='도심복합', t=f"도심 공공주택 복합사업 ({s['k']})", s=s['s'], si=DOSIM_SI[s['s']], ds=DOSIM_ST.index(s['s']), ba=s.get('ar'), bh=s.get('hh'),
                 a=' '.join(x for x in (s['gu'], s.get('j')) if x), loc=how, cp=s.get('cp'), ok=s.get('ok'), hd=s.get('hd'), op=s.get('op'), nx=s.get('nx'), nt=s['nt'],
                 dl=year_later(pre) if s['s'] == '예정지구' and pre and len(pre) == 10 else None)
        i0[s['n']] = len(feats)
        feats.append(dict(type='Feature', geometry=dict(type='Point', coordinates=[round(xy[0], 6), round(xy[1], 6)]), properties={k: v for k, v in p.items() if v not in (None, '')}))
    hit, none, extra = 0, 0, []
    tag = lambda f, i: f['properties'].update({k: feats[i]['properties'][k] for k in ('n', 's', 'si', 'gu')}, c='도심복합', zi=i)
    for k, (f, g) in enumerate(zip(pp, geo)):
        L = own.get(k) or []
        if len(L) > 1:  # 붙어 있는 지구 여러 곳 → 공고 면적 비율로 나눔 (추정 분할)
            for (s, xy), h in zip(L[1:], split_poly(g, [(*xy, s.get('ar') or m2(g) / len(L)) for s, xy in L])[1:]):
                if h.is_empty: continue
                n = dict(type='Feature', geometry=mapping(set_precision(h, 1e-6)), properties=dict(cut=1)); tag(n, i0[s['n']]); extra.append(n); hit += 1
            g = split_poly(g, [(*xy, s.get('ar') or m2(g) / len(L)) for s, xy in L])[0]
            f['geometry'] = mapping(set_precision(g, 1e-6)); f['properties']['cut'] = 1
        if L:
            s, xy = L[0]; i = i0[s['n']]
            if s.get('ar') and m2(g) > 1.8 * s['ar']:  # 다른 지구가 붙어 있는데 이름을 모름 → 공고 면적 1.5배 원으로 잘라냄
                v = g.intersection(circle(*xy, s['ar'] * 1.5))
                if not v.is_empty: f['geometry'] = mapping(set_precision(v, 1e-6)); f['properties']['cut'] = 1
            elif not s.get('ar'): feats[i]['properties']['ba'] = round(m2(g)); feats[i]['properties']['bae'] = 1  # 공고 면적을 몰라 경계로 잰 값
            tag(f, i); hit += 1; continue
        if m2(g) < 2000: f['properties']['c'] = KIND_LABEL['도심복합']; continue  # 자투리 필지
        c = g.representative_point()
        nm = next((n for n, d in ds if d.contains(c)), ['', ''])
        feats.append(dict(type='Feature', geometry=dict(type='Point', coordinates=[round(c.x, 6), round(c.y, 6)]),
                          properties=dict(n=f'{nm[-1]} 도심복합지구', gu=nm[-2] if len(nm) > 1 else '', c='도심복합', t='도심 공공주택 복합사업', s='단계 확인 필요', si=0, ba=round(m2(g)), bae=1, a=' '.join(nm[1:]), loc='경계')))
        tag(f, len(feats) - 1); none += 1
    pp += extra
    print(f'  도심복합 사업 {len(i0)}곳 (토지이용계획 경계 {hit}곳) · 이름 모르는 경계 {none} · 위치 모름 {miss}', flush=True)


def fill_polys(polys, feats, ps, loc, areas, n0):
    """고시 경계가 없는(또는 의심스러운) 구역에 근거 있는 경계를 붙임. fs='단지'|'제한'|'촉진' → 채운 수
      단지: 아파트 재건축 → 주소 지번의 필지 (세대당 대지 25~200㎡일 때만. 작으면 단지 일부 필지)
      제한: 후보지로 뽑히면 지정하는 개발행위·건축허가 제한지역 (기존 경계와 겹치는 필지는 뺌)
      촉진: 뉴타운(재정비촉진지구)에서 다른 구역을 뺀 나머지
      제한·촉진은 공고 면적의 0.6~1.6배일 때만. 여러 구역이 한 덩어리면 면적 비율로 나눔(cut). 면적을 모르면 구역이 하나뿐인 0.5~20ha 덩어리만"""
    from .released import norm
    from .rules import is_apt, SMALL
    from .features import m_per_deg
    m2 = lambda g: g.area * m_per_deg(g.centroid.y)[0] * m_per_deg(g.centroid.y)[1]
    of = {f['properties']['zi']: f for f in polys if 'zi' in f['properties']}
    need = [i for i, f in enumerate(feats) if f['properties'].get('si', -1) < 7 and f['properties'].get('c') not in SMALL and f['properties'].get('loc') != '대략 위치'
            and (i not in of or any(of[i]['properties'].get(k) for k in ('sus', 'approx')))]
    A = lambda i: feats[i]['properties'].get('ba') or (sane(areas.get(norm(feats[i]['properties'].get('n'))), feats[i]['properties']) if i < n0 else None)
    cnt, done = {}, set()

    def put(i, g, fs, cut=False):
        p = feats[i]['properties']
        n = dict(type='Feature', geometry=mapping(set_precision(g, 1e-6)), properties={**{k: p[k] for k in ('n', 's', 'si', 'gu', 't', 'c') if k in p}, 'zi': i, 'fs': fs, **({'cut': 1} if cut else {})})
        if i in of: polys[next(k for k, f in enumerate(polys) if f is of[i])] = n
        else: polys.append(n)
        done.add(i); cnt[fs] = cnt.get(fs, 0) + 1
    for i in need:
        p = feats[i]['properties']
        if not is_apt(p) or not (p.get('eh') or p.get('rb')) or not p.get('a'): continue
        G = []
        for a in re.split(r'[,·]| 외', p['a'].replace(p.get('gu', '') + ' ', '')):
            _, p10, san, bun, ji = loc.split(p.get('gu'), a if re.search('[가-힣]', a) else re.split(r'\d', p['a'].replace(p.get('gu', '') + ' ', ''))[0] + a)
            f = loc.parcels(p10).get(f'{p10}{"2" if san else "1"}{bun:04d}{ji or 0:04d}') if p10 and bun else None
            if f: G.append(shape(f['geometry']))
        if G and (25 <= m2(u := unary_union(G)) / p['eh'] <= 200 if p.get('eh') else not p.get('ba') or .85 <= m2(u := unary_union(G)) / p['ba'] <= 1.18): put(i, unary_union(G), '단지')
    known = [shape(f['geometry']) for f in polys if not any(f['properties'].get(k) for k in ('approx', 'sus'))]
    kt = STRtree(known) if known else None
    for fs in ('제한', '촉진'):
        L = [g for g in ps.get(fs, []) if kt is None or not len(kt.query(g.representative_point(), predicate='within'))]
        if not L: continue
        bl = unary_union([g.buffer(3e-5) for g in L]); bl = list(getattr(bl, 'geoms', [bl])); bt = STRtree(bl)
        grp = {}
        for i in need:
            if i in done: continue
            pt = Point(feats[i]['geometry']['coordinates']); j = int(bt.nearest(pt))
            if bl[j].distance(pt) * 1e5 <= 40: grp.setdefault(j, []).append(i)
        for j, I in grp.items():
            g = bl[j]; xy = [feats[i]['geometry']['coordinates'] for i in I]; ar = [A(i) for i in I]
            if len(I) == 1 and not ar[0]:
                eh = feats[I[0]]['properties'].get('eh')
                if fs == '제한' and 5000 <= m2(g) <= 200000 and (not eh or 40 <= eh / (m2(g) / 1e4) <= 900): put(I[0], g, fs)
                continue
            if not all(ar): continue
            for i, a, h in zip(I, ar, split_poly(g, [(*c, a) for c, a in zip(xy, ar)]) if len(I) > 1 else [g]):
                if not h.is_empty and .6 <= m2(h) / a <= 1.6: put(i, h, fs, len(I) > 1)
    left = [feats[i]['properties']['n'] for i in need if i not in done]
    print(f"경계 채움 {cnt} · 아직 고시 경계 없음 {len(left)}곳 (원으로 표시하거나 점만)", flush=True)
    return len(done)


def fit_blocks(polys, feats, loc, areas, n0):
    """경계가 없는 사업(신통 대상지·초기 구역·가로주택 등): 면적을 알면 대표 지번 둘레 필지를 면적만큼 모아 '추정 범위'로 (approx=1, bk=1).
    필지로 못 맞추면 같은 면적의 원 (지도에는 둘 다 점선·연하게)"""
    from .block import grow, Near
    from .released import norm
    from .rules import is_apt
    from .features import circle
    dp = OUT / 'dongs.geojson'
    near = Near(loc, [(f['properties']['c'], shape(f['geometry'])) for f in json.loads(dp.read_text(encoding='utf-8'))['features']]) if dp.exists() else None
    of = {f['properties']['zi']: f for f in polys if 'zi' in f['properties']}
    todo, est, adj = [], {}, set()
    for i, f in enumerate(feats):
        pr = f['properties']
        a = pr.get('ba') or (sane(areas.get(norm(pr.get('n'))), pr) if i < n0 else None)
        hs = 0
        if not a and i not in of and (pr.get('bh') or 0) >= 100:  # 면적을 모르면 계획 세대수로 어림 (경계를 아는 구역의 세대당 구역 면적 중위)
            a = pr['bh'] * (45 if is_apt(pr) else 54 if '도시정비' in (pr.get('t') or '') else 60); hs = 1
        if (i in of and not of[i]['properties'].get('approx')) or not a or (pr.get('si', -1) >= 7 and i not in of): continue  # 착공 이후는 이미 공사장
        todo.append((a, i)); est[i] = hs
    solid = [shape(f['geometry']) for f in polys if not any(f['properties'].get(k) for k in ('approx', 'sus'))]
    tree, extra, n = STRtree(solid), [], dict(필지=0, 원=0)
    for a, i in sorted(todo):  # 작은 구역부터. 먼저 맞춘 범위와도 겹치지 않게
        pr, xy = feats[i]['properties'], feats[i]['geometry']['coordinates']
        big = circle(*xy, max(a * 8, 40000), 8)
        # 모아타운·촉진지구처럼 구역을 품는 넓은 경계 안에 있으면 그 경계는 빼지 않음
        kn = [g for g in [solid[j] for j in tree.query(big, predicate='intersects')] + [g for g in extra if g.intersects(big)] if not g.contains(Point(xy))]
        old = of.get(i) or {}
        its, lim, part = near(xy, a) if near else [], old.pop('_lim', None), old.pop('_in', None)
        if lim is not None:
            pl = prep(lim.buffer(1e-6)); its = [x for x in its if pl.contains(x[0].representative_point())]; kn = [g for g in kn if g.intersection(lim).area < .3 * g.area]
        g = grow(xy, a, its, kn, is_apt(pr) and lim is None, part) if near else None
        if lim is not None and g is not None: adj.add(i)
        n['필지' if g is not None else '원'] += 1
        if g is not None: extra.append(g)
        else: g = around(xy, a, solid) if pr.get('ds') in (0, 1) else circle(*xy, a, 8)
        new = dict(type='Feature', geometry=mapping(set_precision(g, 1e-6)), properties={**{k: pr[k] for k in ('n', 's', 'si', 'gu', 't', 'c') if k in pr}, 'zi': i, 'approx': 1, **({'bk': 1} if g is (extra[-1] if extra else None) else {}), **({'hs': 1} if est[i] else {}), **({'aj': 1} if i in adj else {})})
        if i in of: polys[next(k for k, f in enumerate(polys) if f is of[i])] = new
        else: polys.append(new)
    for f in polys: f.pop('_in', None)
    print(f'  경계 없는 사업 {len(todo)}곳의 추정 범위: 필지 모음 {n["필지"]} · 원 {n["원"]} (면적을 몰라 세대수로 어림 {sum(est.values())}곳)', flush=True)


def add_notices(feats, loc=None):
    """정비계획 고시문의 사업성 추정(비례율·조합원 분양가·보정률)을 이름으로 구역에 붙임 → properties.of"""
    hit = []
    for n in json.loads((ROOT / 'data' / 'notices.json').read_text(encoding='utf-8'))['n']:
        c = [f['properties'] for f in feats if f['properties'].get('gu') == n['gu'] and f['properties'].get('si', -1) < 8 and re.search(n['m'], f"{f['properties']['n']} {f['properties'].get('a', '')}".replace('  ', ' '))]
        xy = loc.find(n['gu'], n['j'])[0] if loc and n.get('j') else None
        if xy: c = [f['properties'] for f in feats if f['properties'] in c and Point(f['geometry']['coordinates']).distance(Point(xy)) * 1e5 < 600]  # 이름만 비슷한 먼 구역은 뺌
        for p in c:
            p['of'] = {k: n[k] for k in ('r', 's59', 's84', 'kh', 'kl', 'py', 'mk', 'd', 'no', 'u', 'nw') if k in n}
            if n.get('jo') and p.get('si', -1) < 2: p.update(s='조합설립', si=2, jo=n['jo'])  # 서울시 통계보다 앞서 구청이 알린 조합설립인가
            if n.get('hh') and not p.get('pu'): p['pu'] = n['hh']; p.update({'pr': n['rh']} if n.get('rh') else {})
            if n.get('ow'): p['ow'] = n['ow']  # 조합설립 때 구청이 밝힌 토지등소유자 수
            if n.get('ar'): p['ba'] = n['ar']  # 고시 면적이 사업 현황 자료보다 정확함
        hit.append(f"{n['m'].split('|')[0]}→{[p['n'] for p in c]}")
    print('고시문 사업성 추정 연결:', hit, flush=True)
    from .notice import attach
    attach(feats)


def sane(a, pr):
    """고시 이력에서 온 면적이 계획 세대수와 말이 안 되면(ha당 60 미만·1,500 초과) 안 씀 → 면적 또는 None"""
    return a if a and ((pr.get('bh') or 0) < 100 or 60 <= pr['bh'] / (a / 1e4) <= 1500) else None


def bad_ba(p):
    """정보몽땅에 적힌 구역 면적이 계획 세대수·용적률과 말이 안 되는가 (자릿수를 틀리거나 일부 필지만 적은 것). 세대당 연면적 85㎡로 잡아 계획 용적률의 1.3배를 넘거나(모르면 주택 350%, 도시정비형 1,300%), ha당 40세대 미만이면서 용적률의 1/4도 안 되면 틀린 값"""
    a, h, f = p.get('ba'), p.get('bh') or 0, p.get('pf') or 0
    if not a or h < 100: return False
    x = h * 85 / a * 100
    return x > ((max(f, 500) if f else 1300) if '도시정비' in (p.get('t') or '') or p.get('c') else f if 100 <= f <= 600 else 350) * 1.3 or (h / a * 1e4 < 40 and (not f or x < f / 4))


def drop_ba(feats):
    B = [f['properties'] for f in feats if bad_ba(f['properties'])]
    print(f"면적 오기 버림 {len(B)}곳 {[f"{p['n']} {p['ba']}㎡ {p.get('bh')}세대" for p in B]}", flush=True)
    for p in B: p.pop('ba')


def small(polys, feats):
    """고시 경계인데 고시 면적의 90%도 안 되면 sm=1: 경계가 일부 빠졌을 수 있어, 바로 바깥 매물을 '구역 밖'이라고 단정하지 않게 함"""
    n = 0
    for f in polys:
        q = f['properties']; q.pop('sm', None); a = feats[q['zi']]['properties'].get('ba') if q.get('zi') is not None else None
        if a and not q.get('approx') and shape(f['geometry']).area * 88300 * 110540 < .9 * a: q['sm'] = 1; n += 1
    print(f'고시 면적보다 작은 경계 {n}곳', flush=True)


def drop_twins(feats, n0):
    """이름만 다르고 구·유형·면적·대표 지번이 같은 사업은 하나만 (세대수 등 정보가 많은 쪽). 통계 목록(n0 앞)은 건드리지 않음"""
    at, out = {}, []
    for i, f in enumerate(feats):
        p = f['properties']; m = re.search(r'\d+(?:-\d+)?', re.sub(r'\d동', '동', p.get('a') or ''))
        if i < n0 or not p.get('ba') or not m: continue
        k = (p.get('gu'), p.get('c'), round(p['ba']), m[0])
        if k in at:
            a, b = at[k], i; w = lambda x: (len(feats[x]['properties']), -len(feats[x]['properties']['n']))
            if w(b) > w(a): a, b = b, a
            at[k] = a; out.append(b)
        else: at[k] = i
    if out: print(f"이름만 다른 같은 사업 {len(out)}곳 뺌 {[feats[i]['properties']['n'] for i in out]}", flush=True)
    for i in sorted(out, reverse=True): del feats[i]


def check_polys(polys, feats, n0, areas):
    """찾은 경계가 고시 면적과 다르면(0.7배 미만·1.35배 초과) 필지를 다시 모아 면적을 맞추게 하고(fit_blocks),
    옆에 붙은 옛 정비구역(이미 새 아파트)이 한 덩어리로 잡히는 일이 많음.
    고시 면적을 모르는데 계획 세대 밀도가 말이 안 되면(ha당 60 미만·1,500 초과) sus=1 '경계 의심' 표시 → 바꾼 이름 목록"""
    from .released import norm
    from .features import circle, m_per_deg
    fixed, sus = [], []
    for f in polys:
        i = f['properties'].get('zi')
        if i is None: continue
        pr, g = feats[i]['properties'], shape(f['geometry'])
        kx, ky = m_per_deg(g.centroid.y)
        ar = g.area * kx * ky
        a = pr.get('ba') or (sane(areas.get(norm(pr.get('n'))), pr) if i < n0 else None)
        if a and (pr.get('si', -1) < 7 or not 0.4 <= ar / a <= 2.5) and not 0.7 <= ar / a <= 1.35:
            f['_in' if ar < a else '_lim'] = g  # 일부만 있으면 반드시 넣고, 너무 넓으면 그 안에서만 고름
            f['geometry'] = mapping(set_precision(circle(*feats[i]['geometry']['coordinates'], a, 8), 1e-6)); f['properties']['approx'] = 1
            fixed.append(f"{pr.get('n')} {ar / 1e4:.1f}→{a / 1e4:.1f}ha")
        elif not a and (pr.get('bh') or 0) >= 100 and not 60 <= pr['bh'] / (ar / 1e4) <= 1500:
            f['properties']['sus'] = 1; sus.append(f"{pr.get('n')} {ar / 1e4:.1f}ha {pr['bh']}세대")
    print(f'경계 점검: 고시 면적과 달라 다시 맞춤 {len(fixed)}곳 {fixed[:20]} · 의심 표시 {len(sus)}곳 {sus[:20]}', flush=True)
    return fixed


# 서울플랜+ 사업 현황 (정비사업·소규모정비·역세권) → 서울시 정비사업 통계에 없는 사업 유형(신통기획, 모아타운, 가로주택, 역세권 활성화 등)
PLUS = ('vnBsnsNmtn', 'vnBsnsSmalNmtn', 'vnBsnsSttAr')
CAT = {'신속통합기획': '신통기획', '모아타운': '모아타운', '가로주택정비사업': '가로주택', '소규모재건축사업': '소규모재건축', '소규모재개발사업': '소규모재개발',
       '자율주택정비사업': '자율주택', '역세권 활성화': '역세권활성화', '장기전세주택': '역세권장기전세', '청년안심주택': '역세권안심주택',
       '신혼부부안심주택': '역세권안심주택', '어르신안심주택': '역세권안심주택'}
CAT_POLY = {'모아타운': '모아타운', '가로주택': '소규모', '소규모재건축': '소규모', '소규모재개발': '소규모', '자율주택': '소규모'}


def plus_si(st):
    """서울플랜+ 추진단계 → 지도 단계 색(STAGES index). 후보·기획 단계는 -1"""
    st = st or ''
    for i, ws in ((8, ('준공', '입주', '사용승인')), (7, ('착공',)), (5, ('관리처분',)), (4, ('사업시행', '사업계획승인')), (3, ('건축심의', '건축허가')),
                  (2, ('조합설립인가',)), (1, ('추진위', '조합설립추진', '조합설립인가 추진', '주민합의체')), (0, ('구역지정', '관리지역고시'))):
        if any(w in st for w in ws) and not (i == 2 and '추진' in st): return i
    return -1


def plus_programs(loc, feats):
    """서울플랜+ → 새 사업 점 목록. 서울시 정비사업 통계에 이미 있는 구역(이름이 같거나 대표 지번이 같은 곳)은 정보만 덧붙임"""
    from .released import fetch, norm
    names = {norm(f['properties']['n']): i for i, f in enumerate(feats)}
    tree = STRtree([Point(f['geometry']['coordinates']) for f in feats]) if feats else None
    out, att, moved, dup = [], 0, [], []
    for f in feats:  # 서울시 통계의 역세권 재개발 → 역세권 목록에도 (장기전세인지는 이름으로만 추정)
        p = f['properties']
        if '역세권' in p['n'] and '활성화' not in p['n'] and '도시정비' in (p.get('t') or ''): p['yk'] = 2
    last = max((v for f in feats for k, v in f['properties'].items() if k in DATES and v <= str(datetime.date.today())), default='9999')  # 서울시 통계가 담고 있는 마지막 날짜 (분기 갱신)
    for sv in PLUS:
        for r in fetch(sv):
            cl, st, nm = (r.get('CLASSIFY_L_NM') or '').strip(), (r.get('PROPEL_CD_NM') or '').strip(), (r.get('BSNS_NAME') or '').strip()
            if sv == 'vnBsnsNmtn' and cl.startswith('주거환경개선'): continue  # 주거환경개선(관리형 등)은 대부분 준공된 마을 단위 사업
            c = CAT.get(cl, '정비사업')
            dt = (r.get('PROPEL_DT') or '')[:10]
            info = {k: v for k, v in dict(pf=r.get('FLAR_RT') or None, pu=int(r.get('SUPLY_HSHLD') or 0) or None, pr=int(r.get('RENTAL') or 0) or None,
                                          fl=(r.get('FLOOR') or '').strip() or None, url=(r.get('CLEANUP_BSNS_URL') or '').strip() or None,
                                          zb=(r.get('SPFC_PREV') or '').strip() or None, za=(r.get('SPFC_AFTER') or '').strip() or None).items() if v}
            xy, how = loc.find((r.get('SITE_CODE_NM') or '').strip(), r.get('BSNS_ADDR'))
            if sv == 'vnBsnsNmtn':  # 정비사업·신통: 기존 구역이면 덧붙임
                i = names.get(norm(nm))
                if i is None and xy and tree is not None:
                    j = int(tree.nearest(Point(xy)))
                    if Point(xy).distance(Point(feats[j]['geometry']['coordinates'])) < 5e-5: i = j  # 같은 대표 지번일 때만 (옆 구역과 섞이지 않게)
                if i is not None:
                    p = feats[i]['properties']; att += 1
                    si2 = plus_si(st)  # 통계 이후에 단계가 올라간 구역: 이름이 같을 때만 서울플랜+ 단계로
                    if norm(nm) in names and dt > last and p['si'] < si2 < len(STAGES):
                        moved.append(f"{p['n']} {p['s']}→{STAGES[si2]} {dt}")
                        p.update(s=STAGES[si2], si=si2, pd=dt)
                    if c == '신통기획': p['st'] = f'{st} {dt[:7]}'.strip()
                    for k, v in info.items(): p.setdefault(k, v)
                    continue
            if sv == 'vnBsnsSttAr':  # 같은 구역이 서울시 통계에도 있으면 점을 또 찍지 않고 정보만 덧붙임
                i = names.get(norm(nm))
                if i is None and xy and tree is not None:
                    j = int(tree.nearest(Point(xy)))
                    if Point(xy).distance(Point(feats[j]['geometry']['coordinates'])) < 5e-5: i = j
                if i is not None:
                    p = feats[i]['properties']; dup.append(f"{nm}={p['n']}")
                    if c == '역세권장기전세': p['yk'] = 1
                    elif p.get('yk') == 2: p.pop('yk')  # 다른 역세권 사업(활성화·안심주택)으로 확인됨
                    if r.get('SBW_STT'): p.setdefault('sbw', r['SBW_STT'].strip())
                    for k, v in info.items(): p.setdefault(k, v)
                    continue
            if not xy: continue
            if c == '모아타운' and tree is not None:  # 모아타운 후보였다가 재개발 구역이 된 곳 (같은 대표 지번) → 재개발만 남김
                j = int(tree.nearest(Point(xy)))
                if Point(xy).distance(Point(feats[j]['geometry']['coordinates'])) < 5e-6 and '재개발' in feats[j]['properties'].get('t', ''): dup.append(f"{nm}={feats[j]['properties']['n']}"); continue
            p = dict(n=nm, gu=(r.get('SITE_CODE_NM') or '').strip(), c=c, t=cl, s=st or '미상', si=plus_si(st), pd=dt or None,
                     a=(r.get('BSNS_ADDR') or '').strip(), loc=how, ba=round(r.get('BSNS_AREA') or 0) or None, sbw=(r.get('SBW_STT') or '').strip() or None, **info)
            out.append(dict(type='Feature', geometry=dict(type='Point', coordinates=xy), properties={k: v for k, v in p.items() if v not in (None, '')}))
    where = {}  # 신통기획과 정비사업 목록에 같은 곳이 둘 다 있으면(같은 대표 지번) 단계가 앞선 쪽만 남기고 신통 정보를 붙임
    for f in out:
        if f['properties']['c'] in ('신통기획', '정비사업'): where.setdefault(tuple(f['geometry']['coordinates']), []).append(f)
    for L in where.values():
        st, etc = [f for f in L if f['properties']['c'] == '신통기획'], [f for f in L if f['properties']['c'] == '정비사업']
        if len(st) == 1 and len(etc) == 1:
            a, b = st[0]['properties'], etc[0]['properties']
            b['st'] = f"{a.get('s', '')} {a.get('pd', '')[:7]}".strip(); b.setdefault('ba', a.get('ba')); out.remove(st[0]); dup.append(f"{a['n']}={b['n']}")
            if b['ba'] is None: b.pop('ba')
    from collections import Counter
    print(f'서울시 통계 마지막 날짜 {last} → 이후 서울플랜+에서 단계 갱신 {len(moved)}곳: {moved[:30]}', flush=True)
    print(f"역세권: 서울시 통계 구역 {sum('yk' in f['properties'] for f in feats)}곳을 역세권 목록에 포함 · 두 출처에 다 있는 곳 {len(dup)}: {dup[:30]}", flush=True)
    print(f'서울플랜+ 사업 {len(out)}개 추가 · 기존 정비구역에 정보 덧붙임 {att}개 · 유형 {dict(Counter(f["properties"]["c"] for f in out))}', flush=True)
    return out


def main():
    cache = RAW / 'redev_seoul.json'
    try:
        rows = fetch_seoul()
        cache.parent.mkdir(parents=True, exist_ok=True)
        if len(rows) > 5 or not cache.exists(): cache.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    except Exception as e:
        print(f'서울 정비사업 API 실패 → 지난번 받은 것 사용: {e}', flush=True)
        rows = json.loads(cache.read_text(encoding='utf-8')) if cache.exists() else []
    if rows and len(rows) <= 5: print('SEOUL_API_KEY 없음 → 예시 5건만 (GitHub Secrets에 SEOUL_API_KEY 등록 필요)', flush=True)
    if rows:
        print('예시 행:', json.dumps(rows[0], ensure_ascii=False)[:800], flush=True)
        from collections import Counter
        print('단계별:', dict(Counter((r.get('BIZ_STAGE') or '').strip() for r in rows).most_common()), flush=True)
        print('유형별:', dict(Counter((r.get('BIZ_TYPE') or '').strip() for r in rows).most_common()), flush=True)
        if os.environ.get('DUMP'):  # 분석용: 원본 행을 압축해 로그로 (공개 데이터)
            import gzip, base64
            print('RAWDUMP', base64.b64encode(gzip.compress(json.dumps(rows, ensure_ascii=False).encode())).decode(), flush=True)
    loc = Locator()
    feats = [z for z in (zone(r, loc) for r in rows) if z]
    lost = [f"{r.get('DISTRICT')} {r.get('ZONE_NM')} ({r.get('JIBUN_ADDR')})" for r in rows if not loc.find((r.get('DISTRICT') or '').strip(), r.get('JIBUN_ADDR'))[0]]
    print(f'서울시 통계 {len(rows)}곳 중 위치를 못 찾아 지도에서 빠진 곳 {len(lost)}: {lost}', flush=True)
    n0 = len(feats)  # 앞쪽 n0개 = 서울시 정비사업 통계 (모델·구역 변수는 이것만), 뒤 = 서울플랜+ 추가 사업 (c 속성)
    OUT.mkdir(parents=True, exist_ok=True)
    from .released import fetch
    from .features import zone_areas
    for sv in ('upisRebuild', 'upisNewtown'): fetch(sv)  # 구역 고시 면적 (경계 보정용)
    prog = plus_programs(loc, feats)
    feats += prog
    from .cleanup import sintong
    feats += sintong(feats, loc)
    from .rebuild import add as add_rebuild
    feats += add_rebuild(feats, loc)
    from .cleanup import extra
    feats += extra(feats, loc)
    drop_twins(feats, n0)
    ps = lu_parcels(loc)
    print('토지이용계획 경계 필지:', {k: len(v) for k, v in ps.items()}, flush=True)
    polys, rep = zone_polys(feats[:n0], ps.get('정비', []), zone_areas())
    for k, u in rep.items():  # 점이 경계 밖이면(주소가 '근처'였던 것) 경계 안으로 옮김
        if not u.buffer(1e-5).contains(Point(feats[k]['geometry']['coordinates'])):
            pt = u.representative_point()
            feats[k]['geometry']['coordinates'] = [round(pt.x, 6), round(pt.y, 6)]; feats[k]['properties']['loc'] = '경계'
    print(f'정비구역 경계 {len(polys)}개 (사업 정보와 매칭 {len(rep)}개)', flush=True)
    from .released import norm
    for kd in ('모아타운', '소규모', '도심복합'):  # 소규모정비·모아타운·도심복합 경계 → 같은 종류 사업 점과 매칭
        idx = [i for i in range(n0, len(feats)) if CAT_POLY.get(feats[i]['properties']['c']) == kd]
        sub = [feats[i] for i in idx]
        ar = {norm(f['properties']['n']): f['properties']['ba'] for f in sub if f['properties'].get('ba')}
        pp, rp = zone_polys(sub, ps.get(kd, []), ar, label=KIND_LABEL[kd], near=5e-4)
        for f in pp:
            if 'zi' in f['properties']: f['properties']['zi'] = idx[f['properties']['zi']]
            elif kd != '도심복합': f['properties']['c'] = KIND_LABEL[kd]
        if kd == '도심복합': add_dosim(pp, feats, loc)
        polys += pp
        print(f'  {KIND_LABEL[kd]} 경계 {len(pp)}개 (사업과 매칭 {len(rp)}개)', flush=True)
    from .features import circle, zone_areas as _za
    from .cleanup import attach
    attach(feats, loc)
    from .cleanup import confirm
    confirm(feats)
    from .hsrgst import advance
    advance(feats)
    add_notices(feats, loc)
    drop_ba(feats)
    from .rules import REG
    for gu, key, v in REG.get('zone_fix') or []:
        hit = [f['properties'] for f in feats if f['properties'].get('gu') == gu and key.replace(' ', '') in f"{f['properties'].get('n')} {f['properties'].get('a')}".replace(' ', '')]
        for p in hit: p.update(v)
        print(f'발표 자료로 고침: {key} {len(hit)}곳', flush=True)
    fixed = check_polys(polys, feats, n0, _za())
    fill_polys(polys, feats, ps, loc, _za(), n0)
    from .permit import shares, fill
    fill(polys, feats, loc)
    fit_blocks(polys, feats, loc, _za(), n0)
    small(polys, feats)
    print(f'토지거래허가구역 확인: 경계가 있는 구역 {shares(feats, polys, loc)}곳', flush=True)
    from .rules import mark
    sg = {g: c[:5] for (g, _), c in loc.dong.items()}
    for f in feats:  # 매수 제한·토지거래허가 표시 (지도 팝업·투자 추천)
        pr = f['properties']; s = sg.get(pr.get('gu'), '11')  # 정비사업 출처가 모두 서울시라 구를 모르면 서울로
        mark(pr, s)
        for gu, key, nm in REG.get('aliases') or []:
            if pr.get('gu') == gu and key.replace(' ', '') in f"{pr.get('n')} {pr.get('a')}".replace(' ', ''): pr['al'] = nm
    late = [(f['properties']['gu'], f['properties']['n'], f['properties']['s'], f['properties']['mst'][0]) for f in feats if f['properties'].get('mst')]
    print(f"정보몽땅 단계가 앞선 곳 {len(late)} · 그 때문에 매수 확인 표시 {[x for x, f in zip(late, [f for f in feats if f['properties'].get('mst')]) if '정보몽땅' in (f['properties'].get('bx') or '')]}", flush=True)
    print(f"매수 제한 {sum('bx' in f['properties'] for f in feats)}곳 · 토지거래허가 {sum('pm' in f['properties'] for f in feats)}곳 / {len(feats)}", flush=True)
    (OUT / 'zonepoly.geojson').write_text(json.dumps(dict(type='FeatureCollection', features=polys), ensure_ascii=False,
                                                      separators=(',', ':')), encoding='utf-8')
    (OUT / 'zones.geojson').write_text(json.dumps(dict(type='FeatureCollection', features=feats), ensure_ascii=False,
                                                  separators=(',', ':')), encoding='utf-8')
    print(f'정비사업 {len(rows)}개 중 {n0}개 지도에 표시 (나머지는 아직 수집 안 된 구이거나 지번 불명) + 서울플랜+ {len(prog)}개', flush=True)


if __name__ == '__main__':
    main()
