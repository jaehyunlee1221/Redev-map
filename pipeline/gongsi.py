"""공동주택 공시가격: 투자 계산에 나오는 빌라 거래(구역 안 최근 거래)의 지번만 골라 건축물대장 '주택가격'·'전유공용면적'에서 받음
  고시문의 종전자산 추정이 '공동주택 공시가격 × 보정률'이라 권리가액 계산에 씀. 아파트는 세대가 많아 받지 않음(실거래 시세로 계산)
  RAW/gongsi/{pnu}.json = {'d': 받은 날, 'u': [[전용㎡, 층, 공시가격 만원, 기준연도], …]}
  python -m pipeline.gongsi [분]   → 받은 게 있으면 투자 숫자를 다시 만듦"""
import json, sys, time, threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from .common import RAW, wr

API, DIR, DAYS = 'https://apis.data.go.kr/1613000/BldRgstHubService/', RAW / 'gongsi', 200
num = lambda v: float(str(v or 0).replace(',', '') or 0)


def units(price, area):
    """주택가격 행 + 전유공용면적 행 → [[전용㎡, 층, 공시가격 만원, 기준연도]] (전유부마다 가장 최근 공시만)"""
    A = {}
    for r in area:
        if str(r.get('exposPubuseGbCd')) == '1' and num(r.get('area')): A[str(r.get('mgmBldrgstPk'))] = (num(r['area']), int(num(r.get('flrNo'))) * (-1 if str(r.get('flrGbCd')) == '10' else 1))
    P = {}
    for r in price:
        k, d, v = str(r.get('mgmBldrgstPk')), str(r.get('stdDay') or r.get('crtnDay') or ''), num(r.get('hsprc'))
        if k in A and v and d >= P.get(k, ('', 0))[0]: P[k] = (d, v)
    return [[A[k][0], A[k][1], round(v / 1e4), int(d[:4] or 0)] for k, (d, v) in P.items()]


def match(us, ex, fl):
    """전용면적(±0.6㎡)이 같은 집의 공시가격 → (만원, 연도). 같은 층이 있으면 같은 층만. 여러 집이면 중간값. 오래된(3년 넘은) 공시는 버림"""
    if not us: return None
    top = max(u[3] for u in us)
    c = [u for u in us if abs(u[0] - ex) <= .6 and u[3] >= max(top - 1, time.localtime().tm_year - 3)]
    f = [u for u in c if str(u[1]) == str(fl or '').strip()]
    c = sorted(f or c, key=lambda u: u[2])
    return (c[len(c) // 2][2], c[len(c) // 2][3]) if c else None


def load(pnu):
    p = DIR / f'{pnu}.json'
    return json.loads(p.read_text(encoding='utf-8'))['u'] if p.exists() else []


def pages(op, pnu, most=12):
    from .fetch import get, limit, DK
    out, n = [], 1
    while n <= most:
        b = get(API + op, serviceKey=DK, sigunguCd=pnu[:5], bjdongCd=pnu[5:10], platGbCd='1' if pnu[10] == '2' else '0', bun=pnu[11:15], ji=pnu[15:19], numOfRows=100, pageNo=n, _type='json')['response']
        if b['header']['resultCode'] not in ('00', '0'): limit(b['header']); raise RuntimeError(str(b['header'])[:200])
        items = (b['body'].get('items') or {}).get('item') or []
        out += items if isinstance(items, list) else [items]
        if n * 100 >= int(b['body']['totalCount']): break
        n += 1
    return out


def main(minutes=25):
    from .fetch import Stop, DK
    wf = RAW / 'gongsi_want.json'
    if not DK or not wf.exists(): return print('공시가격: 받을 목록이나 키가 없음', flush=True)
    DIR.mkdir(parents=True, exist_ok=True)
    fresh = lambda k: (p := DIR / f'{k}.json').exists() and time.time() - json.loads(p.read_text())['d'] < DAYS * 86400
    todo = [k for k in json.loads(wf.read_text(encoding='utf-8')) if not fresh(k)]
    until, st, lock = time.time() + minutes * 60, Counter(), threading.Lock()
    err, stop = Counter(), []

    def one(k):
        if stop or time.time() > until: return
        try:
            pr = pages('getBrHsprcInfo', k)
            ar = pages('getBrExposPubuseAreaInfo', k) if pr else []
            us = units(pr, ar)
            wr(DIR / f'{k}.json', dict(d=int(time.time()), u=us))
            with lock:
                st['받음'] += 1; st['가격 있음'] += bool(us); st['가격 행만'] += bool(pr and not us)
                if st['받음'] <= 2 or (pr and not us and st['가격 행만'] <= 2): print(' 예시', k, '가격', len(pr), pr[:1], '면적', len(ar), ar[:1], '→', us[:3], flush=True)
        except Stop as e: stop.append(str(e))
        except Exception as e:
            with lock: err[type(e).__name__ + ' ' + str(e)[:80].split('serviceKey')[0]] += 1
            if sum(err.values()) >= 40 and st['받음'] == 0: stop.append('계속 실패')
    with ThreadPoolExecutor(10) as ex: list(ex.map(one, todo))
    print(f'공시가격: 받을 지번 {len(todo)}곳 중 {dict(st)} · 실패 {sum(err.values())} {err.most_common(3)} {stop[:1]}', flush=True)
    if st['가격 있음']:
        from . import invest
        invest.main()


if __name__ == '__main__':
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 25)
