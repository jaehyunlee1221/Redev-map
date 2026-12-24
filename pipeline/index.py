"""구별 실거래 지수: 오래된 거래를 지금 시세로 맞추는 배율 (시점수정)
  같은 건물·같은 전용면적의 거래끼리만 비교(건물 고정효과)해 달마다 얼마나 올랐는지 계산 → 구별 값은 거래가 적은 달일수록 서울 전체 쪽으로 당기고 앞뒤 달과 평균
  감정평가(시점수정)와 같은 생각. 층·상태 차이는 못 고침"""
import json, math
from datetime import date
from collections import defaultdict
import numpy as np
from .common import RAW

MONTHS, SHRINK = 36, 10  # 최근 몇 달, 이만큼 거래가 있어야 구 값과 서울 값을 반반
# SHRINK는 단지를 반으로 나눠 안 쓴 단지로 검증해 정함 (2026-12): 100이면 강남 +9%·서초 +7% 부풀고, 10이면 +3%·+2%. 3은 거래 적은 구가 불안정


def rows(kind):
    """→ {구: [(건물·면적, 연월, log 금액)]}"""
    out, files = defaultdict(list), sorted((RAW / kind).glob('*/*.json'))
    y, m = divmod(date.today().year * 12 + date.today().month - 1 - MONTHS, 12)
    for p in files:
        if int(p.stem) < y * 100 + m + 1: continue
        for r in json.loads(p.read_text(encoding='utf-8')):
            try: a, ar = float(str(r['dealAmount']).replace(',', '')), float(r['excluUseAr'])
            except (ValueError, KeyError): continue
            if r.get('cdealType') or a <= 0: continue
            out[p.parent.name].append(('|'.join((p.parent.name, r.get('umdNm') or '', r.get('jibun') or '', r.get('aptNm') or r.get('mhouseNm') or '', str(round(ar)))), int(p.stem), math.log(a)))
    return out


def fit(L, mi):
    """건물 고정효과 + 달 효과 → (달 효과(마지막 달=0), 달별 거래 수). 두 달 이상 거래된 건물만"""
    u = defaultdict(list)
    for k, m, y in L: u[k].append((mi[m], y))
    U = [v for v in u.values() if len({a for a, _ in v}) > 1]
    if sum(map(len, U)) < 100: return None
    j, a, y = (np.array(x) for x in zip(*((j, a, y) for j, v in enumerate(U) for a, y in v)))
    e, n = np.zeros(len(mi)), np.bincount(a, minlength=len(mi))
    for _ in range(40):
        f = np.bincount(j, y - e[a]) / np.bincount(j)
        e = np.bincount(a, y - f[j], minlength=len(mi)) / np.maximum(n, 1)
    return e, n


def build(kind):
    """→ f(구, 연월) = 지금 시세로 바꾸는 배율. 거래가 모자라면 항상 1"""
    R = rows(kind)
    ms = sorted({m for v in R.values() for _, m, _ in v})
    mi = {m: k for k, m in enumerate(ms)}
    base = fit([x for v in R.values() for x in v], mi) if len(ms) >= 6 else None
    if base is None: return lambda g, ym: 1.0
    E = {}
    for g, v in [(None, None), *R.items()]:
        r = base if g is None else fit(v, mi)
        w = 1 if g is None else r[1] / (r[1] + SHRINK) if r else 0
        e = w * r[0] + (1 - w) * base[0] if r else base[0].copy()
        e = np.convolve(np.pad(e, 1, 'edge'), [.25, .5, .25], 'valid')
        E[g] = e - e[-2:].mean()  # 마지막 달은 신고가 덜 끝나 적으므로 두 달 평균을 지금으로
    print(f"{kind} 지수: {ms[0]} 거래 → 지금 서울 {math.exp(-E[None][0]) - 1:+.0%} (구별 {min(math.exp(-e[0]) - 1 for e in E.values()):+.0%} ~ {max(math.exp(-e[0]) - 1 for e in E.values()):+.0%})", flush=True)
    def f(g, ym):
        k = mi.get(int(ym), 0 if int(ym) < ms[0] else len(ms) - 1)
        return round(math.exp(-float(E.get(g, E[None])[k])), 4)
    return f
