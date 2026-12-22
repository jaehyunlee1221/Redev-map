"""역세권 장기전세 재개발 · 공공 도심복합사업: 등급 모델 대신 '판단 신호'(좋음 2 / 주의 1 / 나쁨 0 / 모름 null)를 규칙으로
  성공·실패 사례가 적어 모델로 확률을 낼 수 없음 → 무엇을 봐야 하는지 숫자와 함께 보여줌. 기준값은 판단용으로 정한 것 (운영기준에 있는 것은 근거 표시)
  python -m pipeline.special → site/data/zspecial.json {i: {ow, r, ha, hd, st, per, sig: [[이름, 값, 신호, 설명]]}}"""
import json, statistics
from shapely.geometry import shape
from .common import OUT
from .rules import is_shift

CATS = ('역세권장기전세', '도심복합')
kind = lambda p: '도심복합' if p.get('c') == '도심복합' else '역세권장기전세' if is_shift(p) else None
lv = lambda v, good, warn: None if v is None else 2 if good(v) else 1 if warn(v) else 0


def signals(p, m):
    c, si, S = kind(p), p.get('si', -1), []
    add = lambda n, v, s, why: S.append([n, v, s, why])
    if c == '도심복합':
        add('사업 단계', p.get('s') or '모름', None if '확인' in (p.get('s') or '확인') else 2 if si >= 5 else 1, '지구지정 → 복합사업계획 승인 → 보상 → 이주·철거 → 착공. 조합 없이 LH·SH가 시행')
        add('지금 매수', '어려움' if p.get('bx') else '조건부', 0 if p.get('bx') else 1, p.get('bx') or p.get('cv') or '')
    else:
        add('사업 단계', p.get('s') or '모름', 2 if si >= 2 else 1 if si >= 0 else 0, '구역지정 전(사전검토 등)에는 중단되는 경우가 있어 가장 불확실')
        if p.get('bx'): add('지금 매수', '어려움', 0, p['bx'])
        ha = m.get('ha')
        if si < 0: add('구역 면적', f'{ha * 1e4:,.0f}㎡' if ha else '모름', lv(ha, lambda v: .3 <= v <= 2, lambda v: .3 <= v <= 3), '새로 추진하는 곳의 운영기준: 3,000~20,000㎡ (위원회가 인정하면 30,000㎡까지). 이미 지정된 구역에는 적용하지 않음')
        add('역 거리', f"{m['st']:,.0f}m" if m.get('st') is not None else '모름', lv(m.get('st'), lambda v: v <= 250, lambda v: v <= 500), '1차 역세권 250m가 용적률을 가장 많이 받음. 역 중심점에서 잰 직선거리라 승강장 기준과 다를 수 있음')
    r = m.get('r')
    add('노후도', f'{r:.0%}' if r is not None else '모름', lv(r, lambda v: v >= .7, lambda v: v >= .6), '낮으면 신축 소유자 반대가 많고 요건도 빠듯함')
    per = m.get('per')
    add('소유자 1명당 분양 물량', f'{per:.1f}세대' if per is not None else '세대수·소유자 자료 없음', lv(per, lambda v: v >= 1.5, lambda v: v >= 1.0),
        '(전체 − 임대) ÷ 추정 소유자. 1보다 작으면 모두가 새 집을 받기 어렵고, 클수록 일반분양이 많아 분담금이 줄어듦')
    return S


def main():
    from .features import Parcels, circle, dist_m, m_per_deg
    zs = json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
    polys = {}
    for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features']:
        if 'zi' in f['properties']: polys.setdefault(f['properties']['zi'], (shape(f['geometry']), bool(f['properties'].get('approx'))))
    P, out = Parcels(), {}
    for i, z in enumerate(zs):
        p = z['properties']
        if not kind(p) or p.get('si', -1) >= 8: continue
        xy = z['geometry']['coordinates']
        g, rough = polys.get(i) or (circle(*xy, p.get('ba') or 15000), True)
        ps = P.inside(g)
        s = lambda k: sum(q.get(k, 0) or 0 for q in ps)
        nb, ow = s('nb'), s('ol')
        kx, ky = m_per_deg(xy[1])
        ha = (p.get('ba') or 0) / 1e4 or (round(g.area * kx * ky / 1e4, 2) if not rough else None)
        tot = p.get('pu') or p.get('bh')
        rent = p.get('pr') or p.get('rh') or 0
        m = dict(ha=ha, r=round(s('no') / nb, 3) if nb else None, ow=ow or None, nb=nb,
                 st=round(min((dist_m(xy, (t['x'], t['y'])) for t in P.st), default=0)) if P.st else None,
                 per=round((tot - rent) / ow, 2) if tot and ow and ow >= 30 and tot > rent else None, ap=int(rough))
        out[str(i)] = {**{k: v for k, v in m.items() if v is not None}, 'k': kind(p), 'sig': signals(p, m)}
    (OUT / 'zspecial.json').write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    for c in CATS:
        v = [o for i, o in out.items() if o['k'] == c]
        per = [o['per'] for o in v if 'per' in o]
        print(f"{c} {len(v)}곳 · 소유자당 물량 계산 {len(per)}곳" + (f' (중위 {statistics.median(per):.1f})' if per else ''), flush=True)


if __name__ == '__main__':
    main()
