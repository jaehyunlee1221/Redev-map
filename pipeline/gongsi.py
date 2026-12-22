"""공동주택 공시가격: 투자 계산에 나오는 거래(구역 안 최근 거래)의 지번만 브이월드 '공동주택가격 속성조회'에서 받음
  고시문의 종전자산 추정이 '공동주택 공시가격 × 보정률'이라 빌라 권리가액 계산에 쓰고, 아파트는 시세와 나란히 보여 줌
  브이월드는 국내 IP만 받으므로 PC(collect.bat)가 받음: 지도에 올라간 목록(gongsi_want.json) → data/seed/gongsi.json.gz → 커밋
  건축물대장 '주택가격'은 빌라가 거의 비어 있어 쓰지 않음 (2026-12 확인: 빌라 2,354개 지번 중 0건)
  gongsi.json = {pnu: {'d': 받은 날, 'u': [[전용㎡, 층, 공시가격 만원, 기준연도], …]}}"""
import re, time, threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from .common import SEED, rd, wr

API, LIST = 'https://api.vworld.kr/ned/data/getApartHousingPriceAttr', 'https://jaehyunlee1221.github.io/Redev-map/data/gongsi_want.json'
DAYS, EMPTY = 150, 30  # 다시 받는 기간(일). 비어 있던 지번은 더 자주
num = lambda v: float(str(v or 0).replace(',', '') or 0)


def floor(v):
    """'3', '3층', '지하1', 'B1', '-1' → 정수 (지하는 음수)"""
    m = re.search(r'\d+', str(v or ''))
    return (-1 if re.search(r'지|B|b|-', str(v)) else 1) * int(m[0]) if m else 0


def units(rows):
    """공동주택가격 행 → [[전용㎡, 층, 공시가격 만원, 기준연도]] (호마다 가장 최근 공시만)"""
    P = {}
    for r in rows:
        k, y, v, a = (r.get('dongNm'), r.get('hoNm'), r.get('prvuseAr')), int(num(r.get('stdrYear'))), num(r.get('pblntfPc')), num(r.get('prvuseAr'))
        if a and v and y >= P.get(k, (0,))[0]: P[k] = (y, a, floor(r.get('floorNm')), v)
    return sorted([a, f, round(v / 1e4), y] for y, a, f, v in P.values())


def match(us, ex, fl):
    """전용면적(±0.6㎡)이 같은 집의 공시가격 → (만원, 연도). 같은 층이 있으면 같은 층만. 여러 집이면 중간값. 오래된(3년 넘은) 공시는 버림"""
    if not us: return None
    top = max(u[3] for u in us)
    c = [u for u in us if abs(u[0] - ex) <= .6 and u[3] >= max(top - 1, time.localtime().tm_year - 3)]
    f = [u for u in c if u[1] == floor(fl)]
    c = sorted(f or c, key=lambda u: u[2])
    return (c[len(c) // 2][2], c[len(c) // 2][3]) if c else None


@lru_cache(1)
def seed():
    return rd('', 'gongsi.json') or {}


def load(pnu):
    return (seed().get(pnu) or {}).get('u') or []


def collect(minutes=30):
    """PC에서: 목록을 받아 아직 없거나 오래된 지번만. 100곳마다 저장하므로 끊겨도 이어 받음"""
    from .fetch import get, ned, Stop, ERR
    try: want = get(LIST)
    except Exception as e: return print(f'공시가격 목록을 못 받음 (다음에 다시): {str(e)[:120]}', flush=True)
    have, path = dict(rd('', 'gongsi.json') or {}), SEED / 'gongsi.json.gz'
    old = lambda k: k not in have or time.time() - have[k]['d'] > (DAYS if have[k]['u'] else EMPTY) * 86400
    todo, until, st, err, stop, lock, y = [k for k in want if old(k)], time.time() + minutes * 60, Counter(), Counter(), [], threading.Lock(), time.localtime().tm_year
    print(f'공동주택 공시가격: 받을 지번 {len(todo)}곳 / 목록 {len(want)}곳', flush=True)

    def one(k):
        if stop or time.time() > until: return
        try:
            rows = ned(k, API, stdrYear=y) or ned(k, API, stdrYear=y - 1)  # 올해 공시(4월 말) 전이면 작년 것
            us = units(rows)
            with lock:
                have[k] = dict(d=int(time.time()), u=us); st['받음'] += 1; st['가격 있음'] += bool(us)
                if st['받음'] <= 2 or rows and not us and st['가격 있음'] < 3: print('  예시', k, len(rows), rows[:1], '→', us[:2], flush=True)
                if st['받음'] % 100 == 0: wr(path, have); print(f"  {st['받음']}/{len(todo)}", flush=True)
        except Stop as e: stop.append(str(e))
        except Exception as e:
            with lock:
                err[re.sub(r'key=[^&\s]+', 'key=…', str(e))[:120]] += 1
                if sum(err.values()) >= 20 and not st['받음']: stop.append('계속 실패')
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, todo))
    if st['받음']: wr(path, have)
    if err: ERR.append(f'공시가격 {sum(err.values())}곳 실패: {err.most_common(1)}')
    print(f'공동주택 공시가격 {dict(st)} · 실패 {sum(err.values())} {err.most_common(2)} {stop[:1]}', flush=True)
    return st['받음']
