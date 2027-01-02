"""단계별 성공 확률(해제되지 않고 착공까지 갈 확률) — 경쟁위험: 해마다 '다음 단계로 나아갈 비율'과 '해제될 비율'을 따로 재고, 어느 쪽이 먼저 오나
  해제: 서울시 백서(2026-10) 2012~2020년 정비구역 683곳 중 389곳 해제 — 추진위 131 · 조합 17 · 사업시행 11 · 추진 주체 없음 230 (단계별 수는 이투데이 2026-10-16)
  전진: 서울 열린데이터 정비사업 현황의 구역별 추진위·조합·사업시행·관리처분·착공 날짜
  완료돼 현황에서 빠진 구역은 단계 날짜가 없어 조합·사업시행에 2년씩 머문 것으로 침(가정). 2021년 뒤 단계별 해제 수는 공개 집계가 없어 해제 고시를 손으로 세어 씀
  python -m pipeline.survive → 표 출력. 결과는 site/index.html의 PST에 손으로 반영"""
import json
from datetime import date
from .common import OUT, RAW

GONE = {1: 131, 2: 17, 4: 11}      # 2012~2020년 단계별 해제
GONE21 = {1: 3, 2: 4, 4: 0}        # 2021년~ 주택 재개발·단독 재건축: 신수2·정릉506·중화2 등 (합쳐지거나 관리·존치구역인 것은 뺌), 단계는 어림
SURV, MEAN = 683 - 389, 5.2        # 살아남은 구역, 해제까지 걸린 평균(2012년부터, 해제 고시일 평균)
KEY = ((1, 'cm'), (2, 'jo'), (4, 'sa'), (5, 'gc'), (7, 'cs'))


def yr(s):
    return date.fromisoformat(s).toordinal() / 365.25 if s and len(s) == 10 else None


def exposure(P, a, b, now):
    """→ 단계별 머문 구역-해, 다음 단계로 나아간 수 (a~b 사이)"""
    py, ev = {}, {}
    for p in P:
        h = [(k, yr(p.get(c))) for k, c in KEY if yr(p.get(c))]
        for (k, t), nx in zip(h, h[1:] + [(9, now)]):
            if k > 4: continue
            lo, hi = max(t, a), min(nx[1], b)
            if hi > lo: py[k] = py.get(k, 0) + hi - lo
            if nx[0] < 9 and a <= nx[1] < b: ev[k] = ev.get(k, 0) + 1
    return py, ev


def chain(r):
    """r {단계: (전진율, 해제율)} → {단계: 착공까지 갈 확률}. 관리처분 뒤는 .98"""
    q, out = .98, {}
    for k in (4, 2, 1): q *= r[k][0] / (r[k][0] + r[k][1]); out[k] = round(q, 2)
    return out


def table(P, now=None):
    now = now or yr(str(date.today())); A, M = yr('2012-01-01'), yr('2021-01-01')
    alive = sum(any(yr(p.get(c)) and yr(p[c]) < A for c in ('zd', 'cm', 'jo')) for p in P); done = max(SURV - alive, 0)
    e1, e2, gone1, gone2 = exposure(P, A, M, now), exposure(P, M, now, now), GONE, GONE21
    R = {}
    for k in (1, 2, 4):
        x1 = e1[0].get(k, 0) + gone1[k] * MEAN + (done * 2 if k > 1 else 0); n1 = e1[1].get(k, 0) + (done if k > 1 else 0)
        x2, n2 = e2[0].get(k, 0), e2[1].get(k, 0)
        R[k] = dict(a=(n1 / x1, gone1[k] / x1), b=(n2 / x2, max(gone2[k], .5) / x2), c=((n1 + n2) / (x1 + x2), (gone1[k] + gone2[k]) / (x1 + x2)))
    return {s: chain({k: R[k][s] for k in R}) for s in 'abc'}, R, done


def main():
    Z = [f['properties'] for f in json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']]
    P = [p for p in Z if p.get('pp') is not None and not any(w in p['t'] for w in ('공동주택', '아파트지구'))]  # 백서의 683곳에 공동주택재건축은 없음
    T, R, done = table(P)
    for s, n in (('a', '2012~2020년처럼 가면'), ('b', '2021년 뒤처럼 가면'), ('c', '2012년부터 전체 평균')):
        print(n, T[s], {k: tuple(round(v, 3) for v in R[k][s]) for k in R}, flush=True)
    F = json.loads((RAW / 'zone_features.json').read_text(encoding='utf-8')) if (RAW / 'zone_features.json').exists() else []
    for t in ('주택정비형', '재건축'):  # 지정된 구역의 결말 (정비예정구역에서 해제된 것은 뺌)
        q = [x for x in F if x['ty'] == t and 2004 <= (x['ref'] or 0) <= 2017]
        out = sum(x['kind'] == 'released' and x.get('t') not in ('예정', '관리') for x in q); act = [x for x in q if x['kind'] == 'active' and x.get('zd')]
        fin = [x for x in q if x['kind'] == 'done']; odd = sum((x.get('post_hh') or 0) < 100 and (x.get('old_ratio') or 0) > .5 for x in fin); n = out + len(act) + len(fin)
        if n: print(f'{t} 지정 2004~2017년 {n}곳: 해제 {out} · 완료 {len(fin)}(옛 건물이 남아 의심 {odd}) · 진행 {len(act)} → 성공 {1 - (out + odd) / n - sum((x["si"] or 0) < 4 for x in act) / n * .5:.2f}~{1 - out / n:.2f}', flush=True)


if __name__ == '__main__': main()
