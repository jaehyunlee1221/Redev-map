"""서울시 주택인허가 기본개요(열린데이터광장 OA-22413, 매일 갱신)를 주 1회 읽음 → data/raw/hsrgst.json {d: 받은 때, n: [[구, 동, 본번, 부번, 건물명, 연면적, 세대수, 승인일, 실제착공일, 사용검사일], ...]}
  - 25개 구 전부(구청 고시공고를 못 읽는 강남·용산 등 포함) 약 14만 건. 대부분 집 안 수리·시설 교체라 연면적 5천㎡ 이상·2015년 이후만 남김
  - 무슨 공사인지 적힌 칸이 없음 → remodel()·rebuild()로 가려냄
  SEOUL_API_KEY=... python -m pipeline.hsrgst"""
import json, os, re, time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import requests
from .common import RAW

K, S, DAYS = os.environ.get('SEOUL_API_KEY', ''), 'vBigJtrHsrgst', 6
PAGE = 'https://data.seoul.go.kr/dataList/OA-22413/S/1/datasetView.do'


def fnum(v):
    try: return float(v or 0)
    except ValueError: return 0.0


def row(x):
    m = re.match(r'서울특별시 (\S+구) (\S+) (산)?\s*(\d+)(?:-(\d+))?', x.get('PLAT_PLC') or '')
    if not m or m[3] or not 5000 <= fnum(x.get('GFA')) < 3e6 or not '2015' <= (x.get('APRV_YMD') or '') < '2100': return None  # 연면적에 소수점이 빠진 줄(천 배)도 뺌
    return [m[1], m[2], int(m[4]), int(m[5] or 0), (x.get('BLDG_NM') or '').strip(), round(fnum(x['GFA'])), int(fnum(x.get('TOL_HH_CNT'))), x['APRV_YMD'], x.get('BGNCST_YMD') or '', x.get('USE_INSP_YMD') or '']


def page(a):
    err = ''
    for _ in range(4):
        try:
            j = requests.get(f'http://openapi.seoul.go.kr:8088/{K}/json/{S}/{a}/{a + 999}/', timeout=60).json()
            if S in j: return j[S]['list_total_count'], j[S]['row']
            err = str(j)[:150]
        except Exception as e: err = type(e).__name__
        time.sleep(3)
    raise RuntimeError(f'{a}번째부터 실패: ' + err.replace(K or '-', '***'))


def load():
    """→ {(구, 동, 본번, 부번): [줄...]}"""
    p = RAW / 'hsrgst.json'; out = defaultdict(list)
    for r in json.loads(p.read_text(encoding='utf-8'))['n'] if p.exists() else []: out[tuple(r[:4])].append(r)
    return out


def rebuild(X):
    """재건축·재개발 사업시행인가로 보이는 가장 최근 줄(이름에 적혀 있고 세대수가 있음)"""
    return max((x for x in X if re.search('재건축|재개발|정비사업', x[4]) and x[6] > 0), key=lambda x: x[7], default=None)


def remodel(X, ta, n, known):
    """리모델링 허가로 보이는 가장 최근 줄. ta: 지금 연면적(건축물대장), known: 0 추진 확인 안 됨, 1 추진 확인, 2 허가·이주·착공까지 확인.
    연면적이 1.7배 이상이면 추진만 확인돼도 인정. 1.25~1.7배는 지하주차장까지 적은 수리 허가일 수 있어 known=2이고 예전부터 있던 연면적이 아닐 때만"""
    if not ta: return None
    base = lambda x: any(o is not x and abs(o[5] / x[5] - 1) < .01 and (o[9] or abs(int(o[7][:4]) - int(x[7][:4])) >= 4) for o in X)
    ok = lambda x: known and x[5] >= ta * 1.7 or known == 2 and not base(x) or '리모델링' in x[4]
    Z = [x for x in X if x[7] >= '2018' and not x[9] and ta * 1.25 <= x[5] < ta * 4 and not re.search('재건축|재개발|정비사업', x[4]) and ok(x)]
    return max(Z, key=lambda x: (x[5] >= ta * 1.7, x[7]), default=None)


def nz(s):
    """사업 이름 비교용: '서울시 신반포2차아파트 주택재건축정비사업' → '신반포2차'"""
    return re.sub(r'\s|서울특별시|서울시|도시정비형|도시환경|주택|재건축|재개발|소규모|가로|정비|사업|재정비|촉진|구역|조합|공동|신축|공사|아파트|제(?=\d)|일원|일대|번지|공공|\W', '', s or '')


def advance(feats, D=None):
    """사업시행인가(주택법상 사업계획승인으로 봄)가 인허가대장에 있는데 구역 단계가 그 전이면 사업시행으로 올림. 지번이 같거나 세대수가 같고(±3%), 이름도 맞아야 함.
    단계가 뒤처지면 '사업시행인가 기록 없음 → 3년 지연 예외로 승계 가능'이라고 잘못 안내하게 됨"""
    W = [r for r in (rebuild([x]) for L in (load() if D is None else D).values() for x in L) if r and r[7] >= '2020']
    up, hg = [], 0
    for q in (f['properties'] for f in feats):
        if q.get('si', -1) > 6 or q.get('c') in ('모아타운', '도심복합'): continue
        jib = {(d, int(a), int(b or 0)) for d, a, b in re.findall(r'([가-힣]+\d*가?(?:동|가))\s*(\d+)(?:-(\d+))?', q.get('a') or '')}; nq = nz(q['n']); hh = q.get('bh') or q.get('pu') or 0
        kind = lambda s: '소' if re.search('소규모|가로', s) else '재건축' if '재건축' in s else '재개발'
        M = []
        for r in sorted(W, key=lambda r: r[7]):
            if r[0] != q.get('gu') or kind(r[4]) != kind(f"{q.get('c') or ''}{q.get('t') or ''}{q['n']}"): continue
            nr = nz(r[4]); same = len(min(nq, nr, key=len)) >= 2 and (nq in nr or nr in nq); at = tuple(r[1:4]) in jib; eq = hh and abs(r[6] / hh - 1) <= .03
            if (at and (same or eq) or same and eq) and r[7] > str(q.get('jo') or ''): M.append(r)
        if not M: continue
        if hh and abs(M[-1][6] / hh - 1) <= .05: q['hg'] = M[-1][5]; hg += 1  # 승인된 총연면적 → 공사비 계산(rebuild)
        if 1 <= q.get('si', -1) <= 3: up.append((q['gu'], q['n'], q['s'], M[0][7], M[0][6])); q.update(s='사업시행', si=4, sa=M[0][7], hp=1)
    print(f'주택인허가: 승인된 총연면적을 붙인 구역 {hg}곳', flush=True)
    print(f'주택인허가로 단계 올림 {len(up)}곳: {up}', flush=True)


def main():
    p = RAW / 'hsrgst.json'
    if not K: return print('SEOUL_API_KEY 없음 → 주택인허가 건너뜀', flush=True)
    if p.exists() and time.time() - json.loads(p.read_text(encoding='utf-8'))['d'] < DAYS * 86400: return print('주택인허가: 6일 안에 받은 것 그대로 씀', flush=True)
    n, R = page(1)
    with ThreadPoolExecutor(6) as ex:
        for _, x in ex.map(page, range(1001, n + 1, 1000)): R += x
    if len(R) < n * .98: raise RuntimeError(f'{n}건 중 {len(R)}건만 받음')
    L = sorted(filter(None, map(row, R)))
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(dict(d=int(time.time()), n=L), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'주택인허가: {n}건 받음 → {len(L)}건 남김, 최근 승인 {max(x[7] for x in L)}', flush=True)


if __name__ == '__main__': main()
