"""원천데이터 수집. 동 단위로 저장하고 기한 내 받은 건 건너뛰므로, 끊겨도 다시 돌리면 이어받음.
  PC(국내 IP)   python -m pipeline.fetch seoul+seongnam vworld  → data/seed/{시군구}/*.json.gz (커밋해서 올림)
                 python -m pipeline.fetch test check            → 각 API가 되는지 점검만
  GitHub        python -m pipeline.fetch seeded bldgs          → data/raw/{시군구}/*_bldgs.json"""
import threading
from concurrent.futures import ThreadPoolExecutor, wait
import os, sys, time, json, shutil, subprocess
import numpy as np
import requests
import shapely
from shapely.geometry import shape, mapping
from .common import regions, ROOT, RAW, SEED, rd, wr
from .metrics import agg_owners, unit, LAND

VW = 'https://api.vworld.kr/req/data'
NED = 'https://api.vworld.kr/ned/data/getPossessionAttr'
LU = 'https://api.vworld.kr/ned/data/getLandUseAttr'  # 토지이용계획 (필지별 용도지역·지구·구역: 정비구역 여부 등)
LP = 'https://api.vworld.kr/ned/data/getIndvdLandPriceAttr'  # 개별공시지가 (연도별) → 정비구역 지정 당시 땅값
PRICE_YEARS = (2005, 2008, 2011, 2014, 2017)  # 지정 2003~2015 구역의 지정 당시 값을 쓰기 위한 연도 (가까운 해로 보간)
BH = 'https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo'
VK, DK, DOM = (os.environ.get(k, '') for k in ('VWORLD_KEY', 'DATA_GO_KR_KEY', 'VWORLD_DOMAIN'))
DAYS = dict(dongs=90, parcels=90, zones=90, owners=30, landuse=60, prices=365, bldgs=25)  # 이 기간 안에 받은 파일은 건너뜀
VER = dict(owners=3, landuse=1, prices=1)  # 집계 방식이 바뀌면 올림 → 예전 파일은 기한 내라도 다시 받음
ERR = []


class Stop(Exception):  # 일일 호출 한도 초과 → 오늘은 여기까지, 받은 것만 올림
    pass


def limit(msg):
    if any(k in str(msg) for k in ('OVER_REQUEST_LIMIT', 'LIMIT', '한도', '초과')): raise Stop(str(msg)[:200])


def get(url, **p):
    for i in range(4):
        try:
            r = requests.get(url, params=p, timeout=90)
            r.raise_for_status()
            return r.json()
        except ValueError:  # 빈 응답은 서버가 잠깐 버벅인 것 → 다시 시도, 내용이 있으면 오류 메시지라 바로 중단
            if i == 3 or r.text.strip(): raise RuntimeError(f'JSON 아님: {r.text[:300]}')
        except requests.RequestException:
            if i == 3: raise
        time.sleep(3 * 2 ** i)


def vw(layer, **flt):  # 브이월드 2D 데이터 (연속지적도, 용도지역, 읍면동)
    out, page = [], 1
    while True:
        j = get(VW, service='data', request='GetFeature', data=layer, key=VK, domain=DOM,
                format='json', crs='EPSG:4326', size=1000, page=page, **flt)['response']
        if j['status'] == 'NOT_FOUND': return out
        if j['status'] != 'OK': limit(j.get('error')); raise RuntimeError(f'{layer} {flt}: {j.get("error")}')
        out += j['result']['featureCollection']['features']
        if page >= int(j['page']['total']): return out
        page += 1


def body(j):  # NED 응답의 본문 ({possessions|landUses|...: {field, totalCount}})
    return next((v for v in j.values() if isinstance(v, dict) and ('field' in v or 'totalCount' in v)), j)


def rows_of(j):  # 목록은 보통 field, 대지권등록부처럼 같은 이름(…VOList)이 한 겹 더 있는 자료도 있음
    v = j.get('field') or next((v for k, v in j.items() if isinstance(v, (list, dict)) and 'list' in k.lower()), None) or []
    return [v] if isinstance(v, dict) else v


def ned(pnu, url=NED, **extra):  # 토지소유정보·토지이용계획·공시지가 (PNU 앞자리로 조회)
    out, page = [], 1
    while True:
        j = body(get(url, key=VK, domain=DOM, pnu=pnu, format='json', numOfRows=1000, pageNo=page, **extra))
        if 'field' not in j and 'totalCount' not in j: limit(j); raise RuntimeError(f'{url.rsplit("/", 1)[-1]} {pnu}: {str(j)[:300]}')
        rows = rows_of(j)
        if not rows and page == 1 and int(j.get('totalCount') or 0): raise RuntimeError(f'{url.rsplit("/", 1)[-1]} {pnu}: 목록을 못 읽음 {str(j)[:300]}')
        out += rows
        if not rows or len(out) >= int(j['totalCount']): return out  # 페이지당 건수가 요청보다 적어도 끝까지
        page += 1


def bh_page(sgg, bjd, page):
    """건축물대장 표제부 한 쪽(100건) → (전체 건수, 행)"""
    b = get(BH, serviceKey=DK, sigunguCd=sgg, bjdongCd=bjd, numOfRows=100, pageNo=page, _type='json')['response']
    if b['header']['resultCode'] not in ('00', '0'): limit(b['header']); raise RuntimeError(f'건축물대장 {sgg}{bjd}: {b["header"]}')
    items = (b['body'].get('items') or {}).get('item') or []
    return int(b['body']['totalCount']), items if isinstance(items, list) else [items]


PAGES, PAGE_WORKERS, UNTIL = None, 12, float('inf')  # 쪽 요청을 나눠 받는 스레드 묶음 (여러 동이 같이 씀), 멈출 시각


def bh(sgg, bjd):
    """한 동의 건축물대장. 여러 쪽을 동시에 받고, 받은 쪽은 RAW/bldg_parts에 남겨 끊기면 다음 실행에 이어받음 (다 받으면 지움)"""
    d = RAW / 'bldg_parts' / f'{sgg}{bjd}'

    def one(page):
        global UNTIL
        f = d / f'{page}.json'
        if f.exists() and time.time() - f.stat().st_mtime < DAYS['bldgs'] * 86400: return json.loads(f.read_text(encoding='utf-8'))
        if time.time() > UNTIL: raise TimeoutError('시간 한도')
        try: r = bh_page(sgg, bjd, page)
        except Stop: UNTIL = 0; raise  # 호출 한도 → 남은 쪽도 더 부르지 않음
        tmp = f.with_suffix('.tmp'); wr(tmp, r); tmp.replace(f)
        return list(r)

    d.mkdir(parents=True, exist_ok=True)
    total, rows = one(1)
    n = -(-total // 100)
    if PAGES: res = [t.result() for t in as_completed_all([PAGES.submit(one, p) for p in range(2, n + 1)])]
    else: res = [one(p) for p in range(2, n + 1)]
    if any(t != total for t, _ in res):  # 받는 사이 건수가 바뀜 → 쪽이 밀렸을 수 있으니 이 동은 처음부터 다시
        shutil.rmtree(d); raise RuntimeError(f'건축물대장 {sgg}{bjd}: 받는 중 전체 건수가 바뀜')
    out = rows + [x for _, r in res for x in r]
    shutil.rmtree(d)
    if len(out) < total: raise RuntimeError(f'건축물대장 {sgg}{bjd}: {total}건 중 {len(out)}건만 받음')
    return out


def as_completed_all(ts):
    """전부 끝날 때까지 기다린 뒤 순서대로 돌려줌 (하나가 실패해도 나머지 쪽은 받아서 남김)"""
    wait(ts)
    return ts


def feat(f, nd=7, **props):  # 좌표 반올림 + 필요한 속성만 남김
    g = shapely.transform(shape(f['geometry']), lambda c: np.round(c, nd))
    return dict(type='Feature', geometry=mapping(g), properties=props)


def owners(p10):
    """원본 행은 저장하지 않고 필지별 집계만 남김.
    아파트 단지가 여러 필지에 걸치면 필지마다 같은 호가 다 나옴 → 호가 가장 많은 필지에만 세고, 나머지는 dp=대표필지"""
    rows = {}
    for r in ned(p10): rows.setdefault(r['pnu'], []).append(r)
    out, owner_of = {'_v': VER['owners']}, {}
    for pnu, rs in sorted(rows.items(), key=lambda kv: -len({unit(r) for r in kv[1]})):
        us = {unit(r) for r in rs} - {LAND}
        hit = {}
        for u in us:
            if u in owner_of: hit[owner_of[u]] = hit.get(owner_of[u], 0) + 1
        main = max(hit, key=hit.get) if hit else None
        o = agg_owners(rs)
        if main and hit[main] >= 0.8 * len(us):
            o.update(ol=0, oh=0, dp=main)
        else:
            for u in us: owner_of.setdefault(u, pnu)
        out[pnu] = o
    return out


def landuse(p10):
    """필지별 [코드, 저촉여부] 목록 + 코드표. 원본은 필지당 여러 줄(용도지역·지구·구역마다 한 줄)"""
    out, names = {'_v': VER['landuse']}, {}
    for r in ned(p10, LU):
        c = r.get('prposAreaDstrcCode') or ''
        names[c] = r.get('prposAreaDstrcCodeNm') or ''
        out.setdefault(r['pnu'], []).append([c, r.get('cnflcAt') or ''])
    out['_c'] = names
    return out


def prices(p10):
    """필지별 연도별 개별공시지가(원/㎡) → {_v, _y: [연도], pnu: [값...]} (없으면 0)"""
    ys = list(PRICE_YEARS)
    out = {'_v': VER['prices'], '_y': ys}
    for i, y in enumerate(ys):
        for r in ned(p10, LP, stdrYear=str(y)):
            v = int(float(r.get('pblntfPclnd') or 0))
            if r.get('pnu') and v: out.setdefault(r['pnu'], [0] * len(ys))[i] = v
    return out


def run(path, fn, days, ver=None):
    if path.exists() and time.time() - path.stat().st_mtime < days * 86400:
        if ver is None or rd(path.parent.name, path.name.removesuffix('.gz')).get('_v') == ver: return '-'
    print(f'  {path.name} 받는 중…', end='', flush=True)
    t0 = time.time()
    try:
        data = fn()
        print(f' {len(data)}건, {time.time() - t0:.0f}초', flush=True)
        wr(path, data)
        return len(data)
    except Stop: raise
    except Exception as e:
        ERR.append(f'{path.name}: {e}')
        return 'ERR'


def bldgs_all(sggs, minutes):
    """건축물대장: 6개 동씩, 쪽은 12개까지 동시에, 정한 시간 안에서만. 한 번도 못 받은 동부터 → 못 받은 건 다음 실행에 이어받음 (예전 파일이 있으면 그걸로 지도를 만듦)"""
    global PAGES, UNTIL
    until, st, lock = time.time() + minutes * 60, dict(ok=0, stop=None), threading.Lock()
    UNTIL, todo = until, []
    for sgg in sggs:
        for f in rd(sgg, 'dongs.json') or []:
            emd = f['properties']['emd_cd']
            p = RAW / sgg / f'{emd}00_bldgs.json'
            age = time.time() - p.stat().st_mtime if p.exists() else float('inf')
            if age >= DAYS['bldgs'] * 86400: todo.append((-age, sgg, emd, p))
    todo.sort(key=lambda t: t[0])
    print(f'건축물대장 받을 동 {len(todo)}개 (처음 {sum(t[0] == float("-inf") for t in todo)})', flush=True)

    def one(t):
        _, sgg, emd, p = t
        if st['stop']: return
        if time.time() > until: st['stop'] = f'시간 한도 {minutes}분'; return
        t0 = time.time()
        try: data = bh(sgg, emd[5:] + '00')
        except Stop as e: st['stop'] = f'일일 호출 한도 ({e})'; return
        except TimeoutError: st['stop'] = f'시간 한도 {minutes}분'; return
        except Exception as e:
            with lock: ERR.append(f'{p.name}: {e}')
            return
        wr(p, data)
        with lock: st['ok'] += 1; print(f"  {st['ok']}/{len(todo)} {p.name} {len(data)}건, {time.time() - t0:.0f}초", flush=True)

    with ThreadPoolExecutor(PAGE_WORKERS) as PAGES, ThreadPoolExecutor(6) as ex: list(ex.map(one, todo))
    PAGES = None
    print(f"건축물대장 {st['ok']}/{len(todo)}개 동 받음 · 실패 {len(ERR)}" + (f" · 중단: {st['stop']}" if st['stop'] else ''), flush=True)
    return st['ok'], st['stop']


def push(sgg):
    """PUSH=1이면 구 하나 끝날 때마다 올림 → 지도가 구 단위로 바로바로 갱신"""
    if not os.environ.get('PUSH'): return
    git = lambda *a: subprocess.run(['git', *a], cwd=ROOT, capture_output=True, text=True)
    git('add', 'data/seed')
    if git('diff', '--cached', '--quiet').returncode: git('commit', '-q', '-m', f'브이월드 데이터 갱신: {sgg}')
    git('pull', '--rebase', '-q')
    tok = os.environ.get('GH_TOKEN')  # 선택: .env에 GH_TOKEN=... 넣으면 로그인 창 없이 올림
    url = git('remote', 'get-url', 'origin').stdout.strip().replace('https://', f'https://x-access-token:{tok}@') if tok else 'origin'
    r = git('push', '-q', url, 'HEAD:main')  # 지난번에 못 올린 것도 같이 올라감
    if r.returncode == 0: return print(f'{sgg} 업로드 완료', flush=True)
    ERR.append(f'GitHub 업로드 실패: {r.stderr.replace(tok or "@@", "***").strip()[:200]}')
    print(f'{sgg} 업로드 실패 → 받은 데이터는 PC에 남아 있고 다음 실행 때 다시 올림', flush=True)


def check(sgg):
    """API별로 한두 건만 불러보고 결과 출력"""
    print(f"브이월드 키: {VK[:4]}…{VK[-4:]} ({len(VK)}자, 보통 36자) / 도메인: {DOM or '(없음)'}", flush=True)
    def t(name, fn):
        try: print(f'[OK] {name}: {fn()}', flush=True)
        except Exception as e: print(f'[실패] {name}: {str(e)[:300]}', flush=True)
    ds = []
    t('읍면동 목록', lambda: len(ds.extend(vw('LT_C_ADEMD_INFO', attrFilter=f'emd_cd:like:{sgg}')) or ds))
    if not ds: return
    p10 = ds[0]['properties']['emd_cd'] + '00'
    box = 'BOX({},{},{},{})'.format(*shape(ds[0]['geometry']).bounds)
    one = get(VW, service='data', request='GetFeature', data='LP_PA_CBND_BUBUN', key=VK, domain=DOM, format='json',
              size=1, attrFilter=f'pnu:like:{p10}')['response']
    t(f'연속지적도 ({p10})', lambda: f"{one['status']}, 총 {one.get('record', {}).get('total')}건")
    t('용도지역', lambda: f"{len(vw('LT_C_UQ111', geomFilter=box))}개 구역")
    pnu = one['result']['featureCollection']['features'][0]['properties']['pnu'] if one['status'] == 'OK' else p10
    for q in (p10, pnu):
        t(f'토지소유정보 pnu={q}', lambda: (lambda j: f"총 {j.get('totalCount')}건, 예시 {(j.get('field') or [{}])[0]}")(
            body(get(NED, key=VK, domain=DOM, pnu=q, format='json', numOfRows=1, pageNo=1))))
    t(f'토지이용계획 pnu={pnu}', lambda: (lambda j: f"총 {j.get('totalCount')}건, 예시 {(j.get('field') or [])[:3]}")(
        body(get(LU, key=VK, domain=DOM, pnu=pnu, format='json', numOfRows=20, pageNo=1))))
    t(f'개별공시지가 pnu={p10} 2008년', lambda: (lambda j: f"총 {j.get('totalCount')}건, 예시 {(j.get('field') or [{}])[0]}")(
        body(get(LP, key=VK, domain=DOM, pnu=p10, stdrYear='2008', format='json', numOfRows=1, pageNo=1))))
    if DK: t('건축물대장', lambda: f"{len(bh(sgg, p10[5:]))}건")


def main(arg, mode):
    if os.name == 'nt':  # 윈도우: 수집 중 절전 방지
        import ctypes; ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    if mode == 'check': return check(regions(arg)[0])
    try: collect(arg, mode)
    except Stop as e:
        print(f'일일 호출 한도에 걸려 오늘은 여기까지 받습니다 → 내일 이어서 받음 ({e})', flush=True)
        if mode == 'vworld': push('일부')
        return
    if ERR: sys.exit(f'{len(ERR)}건 실패 (다시 실행하면 실패한 것만 다시 받음)\n' + '\n'.join(ERR[:20]))


def collect(arg, mode):
    if mode == 'bldgs': return bldgs_all(regions(arg), int(os.environ.get('BLDGS_MINUTES', 190)))
    if mode == 'vworld' and arg != '99999':  # 투자 계산에 쓰는 빌라·아파트의 공시가격 먼저 (몇 분)
        from . import gongsi
        if gongsi.collect(): push('공시가격')
    for sgg in regions(arg):
        if mode == 'vworld':
            run(SEED / sgg / 'dongs.json.gz', lambda: [feat(f, 6, **{k: f['properties'].get(k, '') for k in ('emd_cd', 'full_nm', 'emd_kor_nm')})
                                                       for f in vw('LT_C_ADEMD_INFO', attrFilter=f'emd_cd:like:{sgg}')
                                                       if f['properties']['emd_cd'].startswith(sgg)], DAYS['dongs'])
        ds = rd(sgg, 'dongs.json') or []
        print(sgg, f'{len(ds)}개 동', flush=True)
        for f in ds:
            emd = f['properties']['emd_cd']
            p10, box = emd + '00', 'BOX({},{},{},{})'.format(*shape(f['geometry']).bounds)
            base, ext = SEED / sgg, '.json.gz'
            jobs = dict(parcels=lambda: [feat(x, pnu=x['properties']['pnu'], jibun=x['properties'].get('jibun', ''))
                                         for x in vw('LP_PA_CBND_BUBUN', attrFilter=f'pnu:like:{p10}')
                                         if x['properties']['pnu'].startswith(p10)],
                        zones=lambda: [feat(x, 6, uname=x['properties'].get('uname', '')) for x in vw('LT_C_UQ111', geomFilter=box)],
                        owners=lambda: owners(p10),
                        landuse=lambda: landuse(p10),
                        prices=lambda: prices(p10))
            res = {k: run(base / f'{p10}_{k}{ext}', fn, DAYS[k], VER.get(k)) for k, fn in jobs.items()}
            print(sgg, emd, f['properties'].get('emd_kor_nm', ''), res, flush=True)
        if mode == 'vworld': push(sgg)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'test', sys.argv[2] if len(sys.argv) > 2 else 'vworld')
