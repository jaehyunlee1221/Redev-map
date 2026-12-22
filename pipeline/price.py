"""구역별 평당가: 최근 36개월 실거래로 '대지 평당가'(빌라)·'전용 평당가'를 중위값·표본 수와 함께
  - 대지 평당가 = 거래금액 ÷ (대지권 면적 ÷ 3.3058). 전용 평당가 = 거래금액 ÷ (전용면적 ÷ 3.3058). 단위 만원/평
  - 오래된 거래는 구별 실거래 지수로 지금 시세에 맞춘 뒤 중위값을 냄 (pipeline/index.py)
  - 해제(취소) 신고된 거래는 빼고, 건물 연차는 '거래한 해' 기준. 대표값은 준공 11년 이상만 (신축 빌라는 땅값이 아니라 새집 값이라 섞으면 부풀려짐)
  - 구역 밖 비교: 경계에서 300m 안이면서 어느 구역에도 들지 않는 같은 조건 거래 → 사업 기대가 얼마나 얹혔는지
  - 신뢰도 q: 2 = 경계 확실 + 10건 이상 / 1 = 5건 이상 / 0 = 그 미만이거나 경계 추정에 10건 미만
  python -m pipeline.price → site/data/zprice.json"""
import json, statistics
from datetime import date
from shapely.geometry import shape, Point
from shapely import STRtree
from .common import RAW, OUT
from .rules import is_apt

MONTHS, OLD, RING, PY = 36, 11, 300, 3.3058
num = lambda v: float(str(v or '').replace(',', '') or 0)
med = lambda v: round(statistics.median(v)) if v else None


def ym_back(n, t=None):
    t = t or date.today()
    y, m = divmod(t.year * 12 + t.month - 1 - n, 12)
    return y * 100 + m + 1


def row(r, ym, up=1.0):
    """실거래 한 건 → [연월, 일, 금액, 전용, 대지지분|None, 준공연도|None, 층, 이름, 동 지번, 대지 평당|None, 전용 평당]. 금액·전용이 없으면 None
    평당가는 지금 시세로 환산한 값(up=pipeline/index.py 배율), 맨 뒤 두 칸은 환산 전 [대지 평당, 전용 평당]"""
    pr, ex, la = num(r.get('dealAmount')), num(r.get('excluUseAr')), num(r.get('landAr'))
    if not pr or not ex: return None
    la = la if 5 <= la <= 200 else None
    return [ym, int(num(r.get('dealDay'))), round(pr), ex, la, int(num(r.get('buildYear'))) or None, r.get('floor') or '', (r.get('mhouseNm') or r.get('aptNm') or '').strip()[:14],
            f"{r.get('umdNm', '')} {r.get('jibun', '')}".strip(), round(pr * up / (la / PY)) if la else None, round(pr * up / (ex / PY)), round(pr / (la / PY)) if la else None, round(pr / (ex / PY))]


age = lambda t: t[0] // 100 - t[5] if t[5] else None


def summarize(ts, ring, rough, apt, hd=None):
    """거래 목록 → 요약. l/x = 대표 대지·전용 평당가 [중위, 하위 25%, 상위 25%, 건수]"""
    k = 10 if apt else 9  # 아파트 실거래에는 대지지분이 없어 전용 평당가만
    old = [t for t in ts if t[k] and (apt or (age(t) or 0) >= OLD)]
    def q(v):
        if len(v) < 3: return None
        a = statistics.quantiles(v, n=4, method='inclusive')
        return [med(v), round(a[0]), round(a[2]), len(v)]
    n, now = len(old), ym_back(12)
    o = dict(n=n, q=(0 if n < 5 else 1 if n < 10 else 2) if not rough else int(n >= 10), x=q([t[10] for t in old]))
    if not apt: o['l'] = q([t[9] for t in old])
    o['g'] = [[nm, med([t[k] for t in g]) if len(g) >= 3 else None, len(g)] for nm, g in
              (('10년 이하', [t for t in ts if t[k] and age(t) is not None and age(t) < OLD]), ('11~30년', [t for t in ts if t[k] and OLD <= (age(t) or 0) <= 30]), ('31년 이상', [t for t in ts if t[k] and (age(t) or 0) > 30]))]
    raw = lambda t: t[k + 2] if len(t) > 11 else t[k]
    o['y'] = [[nm, med(v) if len(v) >= 3 else None, len(v)] for nm, v in
              (('최근 1년', [raw(t) for t in old if t[0] >= now]), ('1~2년 전', [raw(t) for t in old if ym_back(24) <= t[0] < now]), ('2~3년 전', [raw(t) for t in old if t[0] < ym_back(24)]))]  # 환산 전 값으로 (얼마나 올랐는지)
    rg = [t[k] for t in ring if t[k] and (apt or (age(t) or 0) >= OLD)]
    if len(rg) >= 5: o['r'] = [med(rg), len(rg)]
    if hd and len(hd) >= 7 and int(hd[:4]) * 100 + int(hd[5:7]) >= min([t[0] for t in old], default=0):  # 기준일이 자료 시작보다 앞이면 비교할 '전'이 없음  # 우선공급 기준일 앞뒤 (도심복합): 기준일 뒤 거래는 대부분 새 집을 못 받는 값
        c = int(hd[:4]) * 100 + int(hd[5:7])
        dd = int(hd[8:10]) if len(hd) >= 10 else 31
        a, b = [t[k] for t in old if (t[0], t[1]) <= (c, dd)], [t[k] for t in old if (t[0], t[1]) > (c, dd)]
        o['h'] = [med(a) if len(a) >= 3 else None, len(a), med(b) if len(b) >= 3 else None, len(b)]
    o['t'] = [t[:11] for t in sorted(ts, key=lambda t: (t[0], t[1]), reverse=True)[:8]]
    return {a: b for a, b in o.items() if b is not None}


def main():
    from .redev import Locator
    loc = Locator()
    gu = {p10[:5]: g for (g, _), p10 in loc.dong.items()}
    where, src, cnt, have = {}, {}, {}, {}
    since = ym_back(MONTHS)
    from .index import build
    up = {k: build(k) for k in ('rh', 'rtms')}
    for kind in ('rh', 'rtms'):
        L, c = [], dict(전체=0, 해제=0, 위치모름=0)
        for f in (RAW / kind).glob('*/*.json'):
            if int(f.stem) < since: continue
            have[kind, f.parent.name] = have.get((kind, f.parent.name), 0) + 1
            for r in json.loads(f.read_text(encoding='utf-8')):
                c['전체'] += 1
                if r.get('cdealType'): c['해제'] += 1; continue
                k = (f.parent.name, r.get('umdNm', ''), r.get('jibun', ''))
                if k not in where: where[k] = loc.find(gu.get(k[0]), f'{k[1]} {k[2]}')
                xy, how = where[k]
                if not xy or how != '정확': c['위치모름'] += 1; continue  # 지번이 정확히 맞는 거래만 (옆 필지로 넘겨짚지 않음)
                t = row(r, int(f.stem), up[kind](f.parent.name, f.stem))
                if t: L.append((Point(xy), t))
        src[kind], cnt[kind] = L, c
    print('최근 36개월 실거래:', cnt, flush=True)
    zs = json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
    polys, rough, allp = {}, set(), []
    for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features']:
        q, g = f['properties'], shape(f['geometry'])
        allp.append(g)
        if 'zi' in q:
            polys.setdefault(q['zi'], g)
            if any(q.get(k) for k in ('approx', 'sus', 'cut')) or q.get('fs') in ('제한', '촉진'): rough.add(q['zi'])
    trees = {k: STRtree([p for p, _ in L]) for k, L in src.items() if L}
    ptree = STRtree(allp) if allp else None
    out, code = {}, {g: p10[:5] for (g, _), p10 in loc.dong.items()}
    for i, f in enumerate(zs):
        p, g = f['properties'], polys.get(i)
        apt = is_apt(p); kind = 'rtms' if apt else 'rh'
        if g is None or p.get('si', -1) >= 8 or kind not in trees: continue
        L = src[kind]
        ts = [L[k][1] for k in trees[kind].query(g, predicate='contains')]
        if not ts: continue
        ring = [L[k][1] for k in trees[kind].query(g.buffer(RING / 1e5)) if not len(ptree.query(L[k][0], predicate='within')) and g.distance(L[k][0]) * 1e5 <= RING]
        out[str(i)] = dict(k='apt' if apt else 'villa', cv=have.get((kind, code.get(p.get('gu'))), 0), **summarize(ts, ring, i in rough, apt, p.get('hd')))
    meta = dict(asof=str(date.today()), since=since, months=MONTHS, old=OLD, ring=RING, cnt=cnt)
    (OUT / 'zprice.json').write_text(json.dumps(dict(meta=meta, z=out), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    v = [o['l'][0] for o in out.values() if o.get('l')]
    print(f"평당가 {len(out)}곳 (신뢰도 높음 {sum(o['q'] == 2 for o in out.values())} · 보통 {sum(o['q'] == 1 for o in out.values())} · 부족 {sum(o['q'] == 0 for o in out.values())})"
          + (f' · 대지 평당 중위 {med(v):,}만원' if v else ''), flush=True)


if __name__ == '__main__':
    main()
