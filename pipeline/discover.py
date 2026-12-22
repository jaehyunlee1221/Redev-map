"""아직 정비사업이 없는 동네 중 재개발 지정 요건을 채우는 곳 찾기 → site/data/cands.geojson
  1) 정비사업·모아타운 등 기존 구역 안 필지, 아파트 단지, 도로·공원·학교, 주거지역이 아닌 곳을 뺌
     진행 중인 사업의 점이 블록 안에 있거나, 재정비촉진지구(뉴타운) 안이면서 진행 중인 사업이 가까우면 뺌 — 한남처럼 촉진지구는 정비구역 표시가 없음
  2) 남은 필지를 폭 약 8m 이하 골목은 이어 붙여 블록으로 묶음. 12ha 넘으면 6ha 안팎으로 나눔 (경계는 대략 범위)
  3) 서울시 도시정비 조례 6조: 면적 1만㎡ 이상 + 노후 동수 60% 이상 + (과소필지 40% 이상 또는 호수밀도 60 이상)
     주택접도율(40% 이하)은 도로 폭 자료가 없어 계산하지 않음 → 접도율로만 되는 곳은 빠짐
  공식 후보지가 아니라 숫자로 추린 목록. 등급은 features·score가 kind='cand'로 매김
  python -m pipeline.discover"""
import json, math, re
import numpy as np
from shapely import STRtree, buffer, set_precision, union_all
from shapely.geometry import shape, mapping, Point
from .common import CFG, OUT, RAW, rd, regions

SKIP_JM = {'도로', '하천', '구거', '공원', '학교용지', '철도용지', '임야', '제방', '유지', '수도용지', '체육용지', '종교용지', '묘지', '전', '답'}
JOIN_M, BIG_HA, UNIT_HA, TOP = 4, 12, 6, 400
MIN_HA, MIN_BLD = 1.0, 30
MAX_FAR = 300  # 지금 용적률이 이보다 높으면 헐고 새로 지을 여지가 거의 없음
SMALL_M2, AGING = CFG['rules']['small_parcel_m2'], CFG['rules']['aging_threshold']


def usable(p):
    return ('주거' in (p.get('z') or '') or '준공업' in (p.get('z') or '')) and p.get('jm') not in SKIP_JM \
        and max(p.get('hh', 0), p.get('ho', 0)) < 100 and not p.get('dp')


def split(g, pts):
    """큰 블록은 필지 위치로 k-평균 → 필지 번호 묶음"""
    k = max(1, round(g / UNIT_HA)) if g > BIG_HA else 1
    if k == 1 or len(pts) < k * 10: return np.zeros(len(pts), int)
    from sklearn.cluster import KMeans
    return KMeans(k, n_init=3, random_state=0).fit_predict(pts * [0.793, 1])  # 경도 1도가 위도보다 짧은 것 보정


def metrics(ps, ha):
    """재개발 요건 지표"""
    s = lambda k: sum(p.get(k, 0) or 0 for p in ps)
    nb, dae = s('nb'), [p for p in ps if p.get('jm') == '대' and p.get('ar')]  # 면적을 모르는 필지는 과소필지 비율에서 뺌
    if not nb or not dae: return None
    m = dict(ha=round(ha, 2), nb=nb, r=round(s('no') / nb, 3), hd=round(s('hd') / ha, 1), sm=round(sum(p['ar'] < SMALL_M2 for p in dae) / len(dae), 3),
             ow=s('ol'), nw=round(s('nn') / nb, 3), np=len(ps))
    ar = s('ar')
    m['fr'] = round(sum(p.get('va', 0) or 0 for p in ps) / ar * 100) if ar else None
    return m


def ok(m):
    return m['ha'] >= MIN_HA and m['nb'] >= MIN_BLD and m['r'] >= AGING and (m['fr'] or 0) <= MAX_FAR and (m['sm'] >= .4 or m['hd'] >= 60)


def taken(g, promo, sites):
    """이미 사업 중인 곳인지: 블록 안에 사업 점이 있거나, 촉진지구이면서 사업 반경(계획 세대수로 추정) + 300m 안에 사업 점이 있음"""
    ky = 110540
    return any(g.distance(q) * ky < (300 + r if promo > 0.5 else 1) for q, r in sites)


def main():
    from .features import dist_m, m_per_deg
    sites = [(Point(f['geometry']['coordinates']), math.sqrt((f['properties'].get('bh') or 1000) / 150 * 1e4 / math.pi)) for f in json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
             if f['properties'].get('c') not in ('모아타운', '자율주택', '역세권활성화', '역세권안심주택')]
    polys = [shape(f['geometry']) for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features']]
    zt = STRtree(polys)
    names = {f['properties']['c']: f['properties']['n'] for f in json.loads((OUT / 'dongs.geojson').read_text(encoding='utf-8'))['features']}
    js = lambda f: json.loads((RAW / f).read_text(encoding='utf-8')) if (RAW / f).exists() else []
    st, rel = js('stations.json'), [r for r in js('released.json') if r.get('x')]
    out, nblk, ndrop = [], 0, 0
    for sgg in regions('seeded'):
        for d in rd(sgg, 'dongs.json') or []:
            p10 = d['properties']['emd_cd'] + '00'
            pf = OUT / 'p' / f'{p10}.json'
            if not pf.exists(): continue
            ps = [p for p in json.loads(pf.read_text(encoding='utf-8')) if usable(p)]
            if len(ps) < MIN_BLD: continue
            inz = set(zt.query([Point(p['cx'], p['cy']) for p in ps], predicate='within')[0].tolist())
            ps = [p for i, p in enumerate(ps) if i not in inz]
            if len(ps) < MIN_BLD: continue
            geo = {f['properties']['pnu']: f['geometry'] for f in rd(sgg, f'{p10}_parcels.json') or []}
            ps = [p for p in ps if p['p'] in geo]
            kx, ky = m_per_deg(ps[0]['cy'])
            gs = np.array([shape(geo[p['p']]) for p in ps], dtype=object)
            bg = buffer(gs, JOIN_M / math.sqrt(kx * ky), quad_segs=1)
            blobs = union_all(bg)
            blobs = list(getattr(blobs, 'geoms', [blobs]))
            lu = rd(sgg, f'{p10}_landuse.json') or {}
            pc = {c for c, n in lu.get('_c', {}).items() if '재정비촉진지구' in n}
            promo = np.array([any(a[0] in pc for a in lu.get(p['p'], [])) for p in ps])
            pts = np.array([[p['cx'], p['cy']] for p in ps])
            pi, bi = STRtree(blobs).query([Point(*c) for c in pts], predicate='within')
            for b in np.unique(bi):
                idx = pi[bi == b]
                ha = blobs[b].area * kx * ky / 1e4
                if ha < MIN_HA or len(idx) < MIN_BLD: continue
                lab = split(ha, pts[idx])
                for k in np.unique(lab):
                    ii = idx[lab == k]
                    g = union_all(bg[ii])
                    if g.geom_type == 'MultiPolygon': g = max(g.geoms, key=lambda x: x.area)
                    nblk += 1
                    m = metrics([ps[i] for i in ii], g.area * kx * ky / 1e4)
                    if not m or not ok(m): continue
                    cj = promo[ii].mean()
                    if taken(g, cj, sites): ndrop += 1; continue
                    c = g.representative_point()
                    near = min((dist_m((c.x, c.y), (s['x'], s['y'])) for s in st), default=None)
                    old = [r for r in rel if g.contains(Point(r['x'], r['y']))]
                    big = max((ps[i] for i in ii), key=lambda p: p.get('ar', 0))
                    nm = names.get(p10, p10).split()
                    out.append(dict(type='Feature', geometry=mapping(set_precision(g.simplify(1e-5), 1e-6)), properties={
                        **m, 'n': f"{nm[-1]} {re.sub(r'[^0-9산-]', '', big.get('j') or '')} 일대", 'gu': nm[-2] if len(nm) > 1 else '',
                        **({'cj': 1} if cj > .5 else {}), **({'st': round(near)} if near is not None else {}), **({'rel': f"{old[0]['n']} ({old[0]['rd'][:4]}년 해제)"} if old else {})}))
    # 요건을 넉넉히 넘는 순으로 (노후도 + 밀집도) TOP개
    out.sort(key=lambda f: -(f['properties']['r'] + min(f['properties']['hd'] / 60, 2) * .3 + f['properties']['sm'] * .3))
    print(f'블록 {nblk}개 중 재개발 요건 충족 {len(out) + ndrop}곳 → 이미 사업 중 {ndrop}곳 빼고 {len(out)}곳 (해제 이력 {sum("rel" in f["properties"] for f in out)}) → 상위 {min(len(out), TOP)}곳 저장', flush=True)
    out = out[:TOP]
    for i, f in enumerate(out): f['properties']['i'] = i
    if out:
        q = lambda k: sorted(f['properties'][k] for f in out)[len(out) // 2]
        print(f"  중위: 면적 {q('ha')}ha · 노후도 {q('r'):.0%} · 호수밀도 {q('hd')} · 과소필지 {q('sm'):.0%}", flush=True)
    (OUT / 'cands.geojson').write_text(json.dumps(dict(type='FeatureCollection', features=out), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


if __name__ == '__main__':
    main()
