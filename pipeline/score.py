"""재개발·재건축 진행 가능성 등급 (지도 팝업용) — 로지스틱 회귀 + 변수별 기여 사유
  학습: 지정 2003~2015 구역, 건축심의~사업시행 단계(good: 이주·철거 전이라 옛 건물이 남아 있음) vs 해제(bad). 모두 같은 방식(대표 지번 + 같은 면적의 원)
  점수: 사업시행 전(구역지정~조합설립) 구역 + 신통기획 등 후보 → 유형(재개발·재건축)별 상대 5등급
  2026-12 재검증으로 바꾼 것
    - 성능은 구(區)를 통째로 빼고 잰 AUC로 (같은 구 이웃 구역이 학습·검증에 섞이면 0.77로 부풀려짐, 구 단위로는 0.65)
    - 시세·공시지가 변수 제외: 학습 때와 지금 수준이 너무 달라(PSI 1.4~2.5, 76%가 학습 최댓값 초과) 등급이 의미 없어짐. 위치(도심 거리)도 빼도 성능 같음
    - LightGBM → 로지스틱: 표본 170여 개라 단순한 쪽이 다른 구에서 더 잘 맞음
    - 등급을 안 매기는 것: 도시정비형(구분력 없음), 소규모정비(채점 대상 절반이 학습의 '정체' 표본과 같은 구역), 관리처분 도달(구 단위 AUC 0.44)
  python -m pipeline.score  → site/data/zscore.json"""
import json
import numpy as np, pandas as pd
from .common import RAW, OUT

FEATS = ['old_ratio', 'age_mean', 'bldg_per_ha', 'hh_per_ha', 'units_ref_per_ha', 'jiphap_ratio', 'new5_before_ref', 'small_ratio', 'dae_ratio',
         'road_ratio', 'pub_ratio', 'far_room', 'far_now', 'z1', 'z2', 'z3', 'zcom', 'lu_heritage', 'log_area', 'station_m', 'k_rebuild',
         'lt_apt', 'lt_house', 'lt_nbhd', 'lt_comm', 'has_relig', 'has_school']
# 현재 소유정보(소유자 수·법인·국공유 비율)는 뺌: 사업이 진행되면 조합·신탁사(법인)가 땅을 사들여 바뀜 → 지정 당시 건물로 추정한 소유 단위(units_ref_per_ha)
TYPES = ('주택정비형', '재건축')
SLOPE = {'주택정비형': .5, '재건축': 1.0}  # 점수 1점이 실제 해제 승산을 바꾸는 정도. 구를 통째로 빼고 잰 기울기(재개발 .60, 재건축 1.41)를 표본이 작아 낮춰 씀
STAGE = {'구역지정': 0, '추진위': 1, '조합설립': 2, '건축심의': 3, '사업시행': 4, '관리처분': 5, '이주': 6, '착공': 7, '준공': 8}
pct = lambda v: f'{v:.0%}'
LABEL = {  # 변수 → (이름, 값 표시)
    'old_ratio': ('노후 건물 비율', pct), 'age_mean': ('평균 건물 연령', lambda v: f'{v:.0f}년'), 'bldg_per_ha': ('건물 밀도', lambda v: f'{v:.0f}동/ha'),
    'hh_per_ha': ('세대 밀도', lambda v: f'{v:.0f}세대/ha'), 'owners_per_ha': ('소유자 밀도', lambda v: f'{v:.0f}명/ha'),
    'jiphap_ratio': ('집합건물(아파트·빌라) 비율', pct), 'new5_before_ref': ('지정 전 5년 내 신축 비율', pct), 'small_ratio': ('과소필지 비율', pct),
    'dae_ratio': ('대지 비율', pct), 'road_ratio': ('도로 비율', pct), 'pub_ratio': ('국공유지 비율', pct),
    'far_room': ('용적률 여유', lambda v: f'{v:.0f}%p'), 'far_now': ('현재 용적률', lambda v: f'{v:.0f}%'),
    'z1': ('1종주거 비율', pct), 'z2': ('2종주거 비율', pct), 'z3': ('3종주거 비율', pct), 'zcom': ('상업·준주거 비율', pct),
    'lu_heritage': ('문화재·경관 규제 비율', pct), 'log_area': ('구역 면적', lambda v: f'{np.exp(v):.1f}ha'),
    'log_gj': ('공시지가 중위', lambda v: f'{np.exp(v) / 1e4:,.0f}만원/㎡'), 'station_m': ('지하철역 거리', lambda v: f'{v:,.0f}m'),
    'cityhall_km': ('시청 거리', lambda v: f'{v:.1f}km'), 'gangnam_km': ('강남역 거리', lambda v: f'{v:.1f}km'), 'yeouido_km': ('여의도 거리', lambda v: f'{v:.1f}km'),
    'apt_gu': ('구 아파트 시세(지정 당시)', lambda v: f'{v:,.0f}만원/㎡'), 'price_gap': ('신축 시세/공시지가', lambda v: f'{v:.1f}배'),
    'lt_apt': ('공동주택 부지 비율', pct), 'lt_house': ('단독주택 부지 비율', pct), 'lt_nbhd': ('근린생활시설 부지 비율', pct),
    'lt_comm': ('상업·업무시설 부지 비율', pct), 'lt_vacant': ('나대지 비율', pct), 'has_relig': ('종교시설', lambda v: '있음' if v else '없음'),
    'has_school': ('학교', lambda v: '있음' if v else '없음'), 'ow_ind': ('개인 소유 면적 비율', pct), 'ow_corp': ('법인 소유 면적 비율', pct),
    'ow_pub': ('국공유지 면적 비율', pct), 'ow_clan': ('종중·종교단체 소유 비율', pct),
    'units_ref_per_ha': ('소유 단위 밀도(지정 당시 추정)', lambda v: f'{v:.0f}/ha'),
    'feas': ('추정 사업성(비례율 근사)', lambda v: f'{v * 100:.0f}%'), 'gfa_per_owner': ('소유자당 지을 수 있는 연면적', lambda v: f'{v:.0f}㎡'),
    'apt_dong_new': ('동 신축 아파트 시세(지정 당시)', lambda v: f'{v:,.0f}만원/㎡'),
    'apt_dong_rel': ('동 신축 시세 (그해 서울 중간=100)', lambda v: f'{v * 100:.0f}'), 'apt_gu_rel': ('구 신축 시세 (그해 서울 중간=100)', lambda v: f'{v * 100:.0f}'),
    'k_rebuild': ('사업 유형', lambda v: '재건축' if v else '재개발'), 'k_dosi': ('도시정비형', lambda v: '예' if v else '아니오'),
}
def load(path):
    d = pd.DataFrame(json.load(open(path, encoding='utf-8')))
    d['log_area'] = np.log(d['area_ha'].clip(lower=0.1))
    d['log_gj'] = np.log(d['gj_med'].where(d['gj_med'] > 0))
    d['si'] = d['s'].map(STAGE) if 's' in d else np.nan
    if 'psi' in d: d.loc[d.kind.isin(['plus_c', 'small_c']), 'si'] = d.loc[d.kind.isin(['plus_c', 'small_c']), 'psi']  # 서울플랜+ 사업은 단계 이름이 달라 redev.plus_si 값 (후보·기획 -1)
    tt = d['ty'].astype(str) if 'ty' in d else d['t'].astype(str)  # features.ty: 출처와 무관하게 같은 기준의 유형
    d['k_rebuild'] = (tt == '재건축').astype(int)
    d['k_dosi'] = (tt == '도시정비형').astype(int)
    for k, c in (('has_relig', 'n_relig'), ('has_school', 'n_school')): d[k] = (d[c].fillna(0) > 0).astype(int) if c in d else np.nan
    d['seoul_ne'] = ((d.cx > 127.0) & (d.cy > 37.57)).astype(int)   # 동북권 대략
    d['seoul_sw'] = ((d.cx < 126.95) & (d.cy < 37.53)).astype(int)  # 서남권 대략
    return d


def usable(d, cols):
    """값이 있는 변수만 (예: 소유자 유형은 PC에서 소유정보 v3를 다시 받기 전엔 비어 있음)"""
    return [c for c in cols if c in d and d[c].notna().mean() > 0.5]


def samples(d):
    """(코호트, 해제, 진행, 완료확인) — 지정 2003~2015"""
    coh = d[(d.ref >= 2003) & (d.ref <= 2015) & (d.n_bldg.fillna(0) >= 3)]
    bad = coh[(coh.kind == 'released') & ~coh.t.isin(['예정', '관리'])].assign(y=1)
    act = coh[coh.kind == 'active_c']
    done = coh[(coh.kind == 'done') & (coh.post_hh.fillna(0) >= 100)]
    return coh, bad, act, done


def fit(X, y):
    """학습 분포 1~99%로 값을 자르고(학습 범위 밖으로 늘어나지 않게) 표준화 → 로지스틱. → (예측 함수, 기여도 함수) — 둘 다 log-odds"""
    from sklearn.linear_model import LogisticRegression
    med, lo, hi = X.median(), X.quantile(.01), X.quantile(.99)
    prep = lambda d: d.fillna(med).clip(lo, hi, axis=1)
    mu, sd = prep(X).mean(), prep(X).std().replace(0, 1)
    m = LogisticRegression(C=0.1, max_iter=3000).fit(((prep(X) - mu) / sd).values, y)
    contrib = lambda d: (prep(d) - mu) / sd * m.coef_[0]
    return lambda d: contrib(d).sum(axis=1) + m.intercept_[0], contrib


def cv_auc(tr, cols, repeats=5):
    """구를 통째로 뺀 5-fold × repeats → (AUC 평균, 표준편차, 유형별 AUC). 구가 5개 미만이면 일반 층화 CV"""
    from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold
    from sklearn.metrics import roc_auc_score
    X, y, g = tr[cols].astype(float), tr.y.values.astype(int), tr['sgg'].astype(str) if 'sgg' in tr else pd.Series('', index=tr.index)
    grp, res, by = g.nunique() >= 5, [], {t: [] for t in TYPES}
    for s in range(repeats):
        p = np.zeros(len(y))
        sp = StratifiedGroupKFold(5, shuffle=True, random_state=s).split(X, y, g) if grp else StratifiedKFold(5, shuffle=True, random_state=s).split(X, y)
        for a, b in sp: p[b] = fit(X.iloc[a], y[a])[0](X.iloc[b])
        res.append(roc_auc_score(y, p))
        for t in TYPES:
            k = (tr.ty == t).values
            if min(y[k].sum(), (1 - y[k]).sum()) >= 10: by[t].append(roc_auc_score(y[k], p[k]))
    return round(float(np.mean(res)), 3), round(float(np.std(res)), 3), {t: round(float(np.mean(v)), 2) for t, v in by.items() if v}


def psi(a, b):
    """학습(a) 5분위 기준 점수 대상(b)의 분포 변화"""
    a, b = a.dropna(), b.dropna()
    q = np.unique(np.quantile(a, np.linspace(0, 1, 6)))
    if len(q) < 3 or not len(b): return 0.0
    q[0], q[-1] = -np.inf, np.inf
    e, n = np.histogram(a, q)[0] / len(a) + 1e-3, np.histogram(b, q)[0] / len(b) + 1e-3
    return round(float(((n - e) * np.log(n / e)).sum()), 2)


def main():
    d = load(RAW / 'zone_features.json')
    _, bad, act, _ = samples(d)
    tr = pd.concat([bad, act[act.si.between(3, 4)].assign(y=0)])
    tr = tr[tr.ty.isin(TYPES)].reset_index(drop=True)
    a = d[d.kind.isin(['active_c', 'plus_c']) & (d.si.fillna(-1) <= 2) & d.ty.isin(TYPES)].drop_duplicates('id', keep='first')
    if tr.y.sum() < 30 or (1 - tr.y).sum() < 20: return print('표본 부족 → 등급 생략', flush=True)
    cols = usable(tr, FEATS)
    auc, sd, by = cv_auc(tr, cols)
    score, contrib = fit(tr[cols].astype(float), tr.y.values.astype(int))
    Xa = a[cols].astype(float)
    sa = score(Xa); odd = -(sa - sa.groupby(a.ty).transform('mean')) * a.ty.map(SLOPE); odd = odd.clip(-1.2, 1.2)  # 같은 유형 평균보다 성공 쪽으로 얼마나 기우나 (log-odds). 지도의 성공 확률에 더함
    rank = sa.groupby(a.ty).rank(pct=True)  # 재개발은 재개발끼리, 재건축은 재건축끼리 (섞으면 재건축이 상위를 다 차지)
    raw = contrib(Xa)
    c = raw - raw.groupby(a.ty).transform('mean')  # 상대 등급이므로 사유도 '같은 유형 초기 구역 평균과 비교해' 무엇이 등급을 올리고 내렸는지
    why = lambda v, r: [f'{LABEL[j][0]} {LABEL[j][1](r[j])}' for j in v.index][:3]
    out = {}
    for k, r in a.iterrows():
        s = c.loc[k].where(r[cols].notna()).dropna().sort_values()
        out[str(int(r.id))] = dict(g=min(int(rank[k] * 5) + 1, 5), p=round(float(rank[k]), 3), o=round(float(odd[k]), 2), up=why(s[s > 0.05][::-1], r), dn=why(s[s < -0.05], r))
    cd, cand = d[d.kind == 'cand'], {}  # 구역 밖 요건 충족 블록: 지금 초기 재개발 구역들 사이에 놓으면 몇 번째인지
    re_ = a.ty == '주택정비형'
    if len(cd) and re_.any():
        Xc, base = cd[cols].astype(float), np.sort(score(Xa[re_]).values)
        pos, cc = np.searchsorted(base, score(Xc).values) / len(base), contrib(Xc) - raw[re_].mean()
        for (k, r), p in zip(cd.iterrows(), pos):
            s = cc.loc[k].where(r[cols].notna()).dropna().sort_values()
            cand[r.id] = dict(g=min(int(p * 5) + 1, 5), p=round(float(p), 3), up=why(s[s > 0.05][::-1], r), dn=why(s[s < -0.05], r))
    meta = dict(model='로지스틱 회귀', target='사업시행 단계 도달 vs 해제 (지정 2003~2015)', n_scored=len(out), auc=auc, auc_sd=sd, auc_ty=by, n_ty={t: int((a.ty == t).sum()) for t in TYPES},
                n_bad=int(tr.y.sum()), n_good=int((1 - tr.y).sum()))
    own = {str(int(r.id)): [int(r.owners or 0), int(r.owners_hi or 0)] for r in d[d.kind == 'active'].itertuples() if r.owners}  # 경계 안 추정 토지등소유자 (팝업: 분양분과 비교)
    (OUT / 'zscore.json').write_text(json.dumps(dict(meta=meta, z=out, own=own, c=cand), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"진행 가능성 등급 {len(out)}개 구역 · 학습 해제 {meta['n_bad']} vs 사업시행 도달 {meta['n_good']} · 구 단위 CV AUC {auc} ± {sd} · 유형별 {by}", flush=True)
    imp = contrib(tr[cols].astype(float)).abs().mean().sort_values(ascending=False)
    print('  평균 영향 상위:', ', '.join(f'{LABEL[k][0]} {v:.2f}' for k, v in imp.head(8).items()), flush=True)
    ps = {k: psi(tr[k].astype(float), a[k].astype(float)) for k in cols}
    print('  PSI 0.25 넘는 변수 (학습 → 점수 대상):', {LABEL[k][0]: v for k, v in sorted(ps.items(), key=lambda t: -t[1]) if v > 0.25}, flush=True)


if __name__ == '__main__':
    main()
