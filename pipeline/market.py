"""모델 변수용 시장·입지 데이터 (GitHub에서 수집, data/raw 캐시)
  - 아파트 매매 실거래 (국토부 RTMS, DATA_GO_KR_KEY에 '아파트 매매 실거래가 상세 자료' 활용신청 필요): 구·월별
  - 지하철역 위치 (서울 열린데이터광장 subwayStationMaster, SEOUL_API_KEY)
  python -m pipeline.market [API별 최대 호출수] [최대 분]"""
import os, sys, re, json, time, statistics, threading
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from datetime import date
import requests
from .common import RAW, regions

RT = 'https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev'
ST = 'http://openapi.seoul.go.kr:8088/{key}/json/subwayStationMaster/{a}/{b}/'
DK, SK = os.environ.get('DATA_GO_KR_KEY', ''), os.environ.get('SEOUL_API_KEY', '')
WORKERS = 4  # 동시 요청 수
FIELDS = ('aptNm', 'buildYear', 'dealAmount', 'dealYear', 'dealMonth', 'dealDay', 'excluUseAr', 'umdNm', 'jibun', 'cdealType', 'floor')
# 투자 계산용 추가 실거래 (같은 DATA_GO_KR_KEY, 각각 data.go.kr 활용신청 필요) — 이름: (경로, 필드, 시작 연월)
EXTRA = {'rh': ('RTMSDataSvcRHTrade/getRTMSDataSvcRHTrade',  # 연립·다세대 매매 (대지권 면적 landAr 포함)
                ('mhouseNm', 'houseType', 'buildYear', 'dealAmount', 'dealYear', 'dealMonth', 'dealDay', 'excluUseAr', 'landAr', 'umdNm', 'jibun', 'cdealType', 'floor'), (2021, 1)),
         'rhrent': ('RTMSDataSvcRHRent/getRTMSDataSvcRHRent',  # 연립·다세대 전월세 (갭 = 매매 - 전세)
                    ('mhouseNm', 'buildYear', 'deposit', 'monthlyRent', 'dealYear', 'dealMonth', 'dealDay', 'excluUseAr', 'umdNm', 'jibun', 'floor', 'contractType'), (2023, 1)),
         'aptrent': ('RTMSDataSvcAptRent/getRTMSDataSvcAptRent',  # 아파트 전월세 (재건축 아파트 갭)
                     ('aptNm', 'buildYear', 'deposit', 'monthlyRent', 'dealYear', 'dealMonth', 'dealDay', 'excluUseAr', 'umdNm', 'jibun', 'floor', 'contractType'), (2023, 1)),
         'silv': ('RTMSDataSvcSilvTrade/getRTMSDataSvcSilvTrade',  # 분양권·입주권 전매 → 관리처분 이후 실제 프리미엄
                  ('aptNm', 'ownershipGbn', 'dealAmount', 'dealYear', 'dealMonth', 'dealDay', 'excluUseAr', 'umdNm', 'jibun', 'floor', 'cdealType'), (2021, 1))}


def months(start=(2006, 1)):
    y, m, t = *start, date.today()
    while (y, m) < (t.year, t.month):
        yield f'{y}{m:02d}'
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def rtms(sgg, ym, url=RT, fields=FIELDS):
    out, page = [], 1
    while True:
        for i in range(3):  # 서버가 가끔 응답이 늦음 → 재시도
            try: r = requests.get(url, params=dict(serviceKey=DK, LAWD_CD=sgg, DEAL_YMD=ym, numOfRows=1000, pageNo=page), timeout=40); break
            except requests.RequestException:
                if i == 2: raise
                time.sleep(5 * (i + 1))
        try: x = ET.fromstring(r.content)
        except ET.ParseError: raise RuntimeError(f'XML 아님 (HTTP {r.status_code}): {r.text[:200]}')
        code = x.findtext('.//resultCode') or x.findtext('.//returnReasonCode')
        if code not in ('00', '000'):
            raise RuntimeError(f"실거래 {sgg} {ym}: {code} {x.findtext('.//resultMsg') or x.findtext('.//returnAuthMsg')}")
        items = x.findall('.//item')
        out += [{k: (it.findtext(k) or '').strip() for k in fields} for it in items]
        if not items or len(out) >= int(x.findtext('.//totalCount') or 0): return out
        page += 1


def order(ms):
    """받는 순서: 최근 24개월(시세·투자 계산에 바로 쓰임) 먼저, 그다음 오래된 달부터. 모든 구를 같은 달씩 돌아 특정 구만 비지 않게"""
    return ms[-24:][::-1] + ms[:-24]


def collect(name, url, fields, start, cap, until, last=None):
    """RAW/{name}/{구}/{연월}.json. 이미 받은 달은 건너뜀 (최근 두 달은 신고 기한 때문에 다시 받음). cap=최대 호출 수, until=멈출 시각, last=최근 몇 달만
    → (이번에 받은 달 수, 아직 남은 달 수)"""
    ms, sggs = list(months(start))[-last if last else 0:], regions('seeded')
    recent, base = set(ms[-2:]), RAW / name
    todo = [(g, ym) for ym in order(ms) for g in sggs if ym in recent or not (base / g / f'{ym}.json').exists()]
    lock, st = threading.Lock(), dict(ok=0, err=0, stop=None)

    def one(job):
        g, ym = job
        if st['stop']: return
        if time.time() > until: st['stop'] = '시간 한도'; return
        try: rows = rtms(g, ym, url, fields)
        except Exception as e:
            with lock:
                st['err'] += 1  # 실패한 달은 다음 실행 때 다시
                if any(k in str(e) for k in ('LIMIT', 'SERVICE_KEY', 'ACCESS_DENIED', '등록되지')) or st['err'] >= 8: st['stop'] = str(e)[:200]
            return
        p = base / g / f'{ym}.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.tmp'); tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8'); tmp.replace(p)
        with lock: st['ok'] += 1; st['err'] = 0

    with ThreadPoolExecutor(WORKERS) as ex: list(ex.map(one, todo[:cap]))
    left = sum(1 for g in sggs for ym in ms if not (base / g / f'{ym}.json').exists())
    print(f"{name}: {st['ok']}개월분 받음 · 남은 과거분 {left}" + (f" · 중단: {st['stop']}" if st['stop'] else ''), flush=True)
    return st['ok'], left


def fetch_all(cap, minutes):
    """아파트 매매 → 추가 실거래. API별 최대 cap회, 전체 minutes분 안에서 (못 받은 건 다음 실행에 이어받음)"""
    if not DK: return print('DATA_GO_KR_KEY 없음 → 실거래 건너뜀', flush=True)
    until = time.time() + minutes * 60
    A = [('rtms', RT, FIELDS, (2006, 1))] + [(nm, f'https://apis.data.go.kr/1613000/{path}', fields, start) for nm, (path, fields, start) in EXTRA.items()]
    for a in sorted(A, key=lambda a: ('rtms', 'rh', 'rhrent', 'silv', 'aptrent').index(a[0])): collect(*a, cap, until, 24)  # 종류마다 최근 24개월(지도 계산에 바로 쓰임)부터 다 받고
    for i, a in enumerate(A): collect(*a, cap, until - minutes * 30 * (i == 0))  # 남는 시간에 과거분. 아파트 매매가 시간을 다 쓰지 않게


def fetch_stations():
    p = RAW / 'stations.json'
    if p.exists() and time.time() - p.stat().st_mtime < 90 * 86400: return
    if not SK: return print('SEOUL_API_KEY 없음 → 역 위치 건너뜀', flush=True)
    d = requests.get(ST.format(key=SK, a=1, b=1000), timeout=60).json()
    rows = (d.get('subwayStationMaster') or {}).get('row') or []
    if not rows: return print(f'역 위치 실패: {str(d)[:200]}', flush=True)
    k = rows[0].keys()
    lat = next(x for x in k if 'LAT' in x.upper()); lon = next(x for x in k if x.upper() in ('LOT', 'LNG', 'LON', 'CRDNT_X') or 'LOT' in x.upper())
    nm = next((x for x in k if 'NM' in x.upper()), None)
    st = [dict(n=r.get(nm), l=r.get('ROUTE'), x=float(r[lon]), y=float(r[lat])) for r in rows if r.get(lat) and r.get(lon)]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, ensure_ascii=False), encoding='utf-8')
    print(f'지하철역 {len(st)}개', flush=True)


def summary():
    """구·동·연도별 ㎡당 매매가 중위값 (전체 / 준공 10년 이내 신축) → RAW/market.json"""
    agg = {}
    for p in sorted((RAW / 'rtms').glob('*/*.json')):
        for r in json.loads(p.read_text(encoding='utf-8')):
            if r.get('cdealType'): continue  # 계약 해제 건 제외
            try: amt, ar, yr, by = float(r['dealAmount'].replace(',', '')), float(r['excluUseAr']), int(r['dealYear']), int(r['buildYear'] or 0)
            except ValueError: continue
            v = amt / ar  # 만원/㎡
            for key in (f"{p.parent.name}|{yr}", f"{p.parent.name}|{r['umdNm']}|{yr}"):
                a = agg.setdefault(key, ([], []))
                a[0].append(v)
                if by and yr - by <= 10: a[1].append(v)
    out = {k: dict(m=round(statistics.median(a)), n=len(a), mn=round(statistics.median(b)) if len(b) >= 3 else None, nn=len(b)) for k, (a, b) in agg.items()}
    (RAW / 'market.json').write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
    print(f'실거래 요약 {len(out)}개 (구·동·연도)', flush=True)


if __name__ == '__main__':
    try: fetch_stations()
    except Exception as e: print('역 위치 실패:', e, flush=True)
    arg = [int(x) for x in sys.argv[1:]]
    fetch_all(arg[0] if arg else 3000, arg[1] if len(arg) > 1 else 120)
    if (RAW / 'rtms').exists(): summary()
