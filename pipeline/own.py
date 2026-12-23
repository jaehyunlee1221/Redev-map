"""구역별 토지등소유자 수 → site/data/zown.json
  1) 공식: 정비사업 정보몽땅에 조합·추진위가 올린 수 (pipeline/cleanup.py)
  2) 추정: 경계 안 토지소유정보의 소유 단위 합 (공유는 1명, 국공유·도로·하천 제외) × 보정
     보정 배율과 오차 범위는 공식 수가 있는 구역에서 실행 때마다 다시 계산 (유형별 · 경계가 확실한지에 따라). 한 사람이 여러 채를 가진 것은 배율로만 반영됨
  zown.json = {z: {구역 번호: {o: 공식, m: 조합원, u: 사업장, e: 추정, l: 낮게, h: 높게, b: 경계 의심}}, bt: {묶음: [구역 수, 중위 오차, 배율]}}"""
import json, statistics
from shapely.geometry import shape
from .common import OUT

ROAD = {'도로', '구거', '하천', '제방', '공원', '철도용지'}


def count(ps):
    return sum(p.get('ol', 0) or 0 for p in ps if p.get('jm') not in ROAD)


def main():
    from .features import Parcels, m_per_deg
    from .rules import SMALL, is_apt
    zs = json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
    P, raw, out = Parcels(), {}, {}
    for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features']:
        i, g = f['properties'].get('zi'), shape(f['geometry'])
        if i is None: continue
        p = zs[i]['properties']
        kx, ky = m_per_deg(g.centroid.y)
        n, r = count(P.inside(g)), g.area * kx * ky / p['ba'] if p.get('ba') else 1
        ty = '재건축' if is_apt(p) else '소규모' if p.get('c') in SMALL else '재개발'
        if ty == '재건축' and p.get('eh') and not .8 <= n / p['eh'] <= 1.25: n = p['eh']  # 아파트는 기존 세대수가 소유자 수와 거의 같음 (여러 필지에 같은 호가 겹치거나 소유정보가 빈 단지)
        raw[i] = (n, f"{ty}|{'확실' if not f['properties'].get('approx') and not f['properties'].get('sus') and .85 <= r <= 1.18 else '추정'}")
    S = {}
    for i, (n, k) in raw.items():  # 이주(6) 뒤에는 조합·신탁 명의가 섞여 비교에서 뺌
        p = zs[i]['properties']
        if p.get('ow') and n > 5 and p.get('si', -1) < 6: S.setdefault(k, []).append(p['ow'] / n)
    B = {}
    for k in {k for _, k in raw.values()}:
        v = sorted(S.get(k, []))
        if len(v) < 15: v = sorted(x for kk, w in S.items() if kk.split('|')[1] == k.split('|')[1] for x in w)
        q = (lambda a: v[min(int(len(v) * a), len(v) - 1)]) if len(v) >= 15 else (lambda a: {.15: .7, .5: 1, .85: 1.4}[a])
        B[k] = (max(min(q(.5), 1.3), .7), q(.15), q(.85), len(v), statistics.median(abs(x / q(.5) - 1) for x in v) if v else None)
    for i, z in enumerate(zs):
        p, o = z['properties'], {}
        if p.get('ow'): o['o'] = p['ow']
        if p.get('mb'): o['m'] = p['mb']
        if p.get('oc'): o['u'] = p['oc']
        if raw.get(i, (0,))[0]:
            n, k = raw[i]
            m, lo, hi = B[k][:3]
            o.update(e=round(n * m), l=round(n * min(lo, m)), h=round(n * max(hi, m)))
        if o.get('o', 0) >= 30 and 'e' in o and p.get('si', -1) < 6 and not .4 <= o['e'] / o['o'] <= 2.5: o['b'] = 1  # 공식 소유자 수와 너무 다름 → 경계가 잘못됐을 수 있음
        if o: out[str(i)] = o
    bt = {k: [b[3], round(b[4], 3) if b[4] is not None else None, round(b[0], 2)] for k, b in sorted(B.items())}
    (OUT / 'zown.json').write_text(json.dumps(dict(z=out, bt=bt), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"소유자 수: 공식 {sum('o' in o for o in out.values())}곳 · 추정만 {sum('o' not in o for o in out.values())}곳 · 경계 의심 {sum('b' in o for o in out.values())}곳 · 공식 수와 비교 [구역 수, 중위 오차, 배율] {bt}", flush=True)


if __name__ == '__main__':
    main()
