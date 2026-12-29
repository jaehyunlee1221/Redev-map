"""서울도시공간포털(urban.seoul.go.kr)의 정비계획 결정고시 원문 PDF → 추정 비례율·조합원 분양가·공시가격 보정률 (매주 새 고시만)
  도시정비법 제9조: 정비계획에는 토지등소유자별 분담금 추산액과 산출근거가 들어가야 함 → 2022년 뒤 고시에는 대부분 적혀 있음
  data/seed/notice.json: 2022-01 ~ 2026-12-29 고시 772건을 읽어 뽑은 것. 새로 읽은 것은 data/raw/notice.json (둘을 합쳐 씀). redev.add_notices가 구역에 붙임
  글자가 없는 스캔본(2023년 전반까지 많음)은 못 읽음 → n=0으로 적어 두고 다시 받지 않음
  python -m pipeline.notice"""
import json, re, statistics, time
from collections import Counter
from datetime import date
from urllib.parse import quote
import requests
from .common import RAW, SEED

B, DAYS, MAX = 'https://urban.seoul.go.kr', 6, 120
KEYS = ('c', 'd', 'no', 'o', 't', 'u')
num = lambda s: float(s.replace(',', ''))
UNIT = {'천원': .1, '백만': 100, '만원': 1, '억': 10000, '원': 1e-4}


def money(n, u): return num(n) * UNIT[u]


PCT = r'(?<![\d.,])(\d{2,3}(?:\.\d+)?)\s*[%％]'


def cand(t):
    """'비례율' 뒤에 적힌 % 값들. 민감도표(값이 줄줄이 나옴)는 앞의 4개까지만"""
    return [float(q) for m in re.finditer(r'비\s*례\s*율', t) for q in re.findall(PCT, t[m.end():m.end() + 260])[:4] if 30 <= float(q) <= 250 and float(q) != 100]


def ratio(t):
    """추정 비례율(%). 되풀이해 적힌 값(권리가액 = 종전자산 × 비례율)을 고름"""
    k, c = Counter(float(x) for x in re.findall(PCT, t)), cand(t)
    return max(c, key=lambda x: (k[x] >= 2, x != int(x), k[x], -c.index(x))) if c else None


AMT = re.compile(r'(?:(\d+)\s*조\s*)?(?<![\d.,])([\d,]{2,20}(?:\.\d+)?)\s*(천원|백만\s*원?|억|만원|원)?')


def triple(t, rs):
    """'(총수입 − 총지출) ÷ 종전자산 = 비례율' 식을 찾아 (수입, 지출, 종전자산 억원, 비례율). 계산이 적힌 비례율과 맞는 것만. 뒤에 나온 것(변경 후)을 씀"""
    best = None  # '(가 − 나) ÷ 다' 모양으로 적힌 것
    loose, A = None, []
    for m in AMT.finditer(t):
        try: x = num(m[2].strip(',')) if m[2].strip(',') else 0
        except ValueError: continue
        u = re.sub(r'\s|(?<=백만)원', '', m[3] or '')
        if m[1] and u == '억': x += int(m[1]) * 10000
        if x >= 100: A.append((x, u, m.start(), m.end()))
    for (a, ua, p, p2), (b, ub, y, y2), (c, uc, q, _) in zip(A, A[1:], A[2:]):
        if q - p > 130 or not a * .1 < b < a: continue
        us = {u for u in (ua, ub, uc) if u}
        if len(us) > 1: continue
        r = (a - b) / c * 100
        k = next((x for x in rs if abs(x - r) < (.06 if '억' in us or x == round(x, 1) != int(x) else .011)), None)  # 우연히 맞는 세 수를 막으려고 소수 둘째 자리까지 봄
        if k is None or k == int(k) and '비례율' not in re.sub(r'\s', '', t[max(0, p - 150):q + 80]): continue
        u = us.pop() if us else '천원'
        f = UNIT[u] / 10000; f = f if 50 < c * f < 300000 else next((y / 10000 for y in UNIT.values() if 50 < c * y / 10000 < 300000), None)
        if not f: continue
        v = (round(a * f, 1), round(b * f, 1), round(c * f, 1), k)
        if re.search(r'[-–－−\xad─―­]', t[p2:y]) and re.search('[÷/／]', t[y2:q]): best = v
        elif not loose and k != int(k) and '비례율' in re.sub(r'\s', '', t[max(0, p - 150):q + 80]): loose = v
    return best or loose


def price(t, a):
    """전용 a㎡ 조합원(권리자) 분양가 만원. 단위가 표 머리글에만 있으면 바로 앞의 단위를, 그래도 말이 안 되면 2.5억~60억이 되는 단위를 씀"""
    for m in re.finditer(rf'(?<![\d.,])(?:전용?\s*)?{a}(?:\.\d+)?\s*(?:㎡|m2|m²)?\s*[A-Z]{{0,2}}\s*(?:형|타입)?\s*[A-Z]?\s*(?:\(\s*공급[^)]*\))?\s*[:：]?\s*(?:(?:\d{{2}}|{a}\.\d+|\d{{2,3}}\.\d+|\d{{2}}\s*평형?)\s+)*(?:약\s*)?(\d{{1,3}}(?:,\d{{3}})+|\d{{1,2}}(?:\.\d+)?(?=\s*억)|\d{{3,4}}(?=\s*백만))\s*(천원|백만|억|만원|원)?', t):
        x, u = num(m[1]), m[2]
        if u: x *= UNIT[u]
        else:
            h = re.findall(r'(천원|백만원|만원|원)\s*[)）]', t[max(0, m.start() - 700):m.start()])
            us = ([h[-1].replace('백만원', '백만')] if h else []) + ['천원', '만원', '원']
            x = next((x * UNIT[u] for u in us if 25000 <= x * UNIT[u] <= 600000), 0)
        if m[2] == '억':
            q = re.match(r'\s*([\d,]+)\s*만', t[m.end():m.end() + 12]); x += num(q[1]) if q else 0
        if 25000 <= x <= 600000: return round(x)


def rates(t, what):
    """'공동주택 공시가격 × 보정률(1.60~2.10)' → 가운데 값"""
    for m in re.finditer(what + r'[^×xX*]{0,60}[×xX*][^\d]{0,40}보정[률율]\s*[(:：]?\s*(\d\.\d+)(?:\s*배)?(?:\s*[~∼–-]\s*(\d\.\d+))?', t):
        a, b = float(m[1]), float(m[2] or m[1])
        if 1 <= a <= b <= 4: return round((a + b) / 2, 3)
    m = re.search(what + r'.{0,60}?보정[률율](?:\((?:평형별)?|을|\s)*\s*(\d\.\d+)(?:\s*[~∼–-]\s*(\d\.\d+))?', t)
    if m and 1 <= float(m[1]) <= float(m[2] or m[1]) <= 4: return round((float(m[1]) + float(m[2] or m[1])) / 2, 3)


def parse(t):
    """고시문 글 → {r 비례율, inc·exp·old 총수입·총지출·종전자산(억), s59·s84 조합원 분양가(만원), kh·kl 공동주택 공시가격·공시지가 보정률, py 공시 기준연도}.
    inc·exp·old는 (수입−지출)÷종전자산이 적힌 비례율과 맞을 때만 넣음 = 읽은 값이 확실함"""
    t = re.sub(r'[\t\xa0]+', ' ', t); o = {}
    i = [m.start() for m in re.finditer(r'분담금\s*추산|추정\s*분담금|비\s*례\s*율', t)]
    if not i: return o
    s = t[max(0, i[0] - 300):i[-1] + 3000]
    rs = list(dict.fromkeys(cand(s)))
    k = triple(s, rs); r = k[3] if k else ratio(s)
    if r: o['r'] = round(r, 2)
    if k: o.update(inc=k[0], exp=k[1], old=k[2])
    m = list(re.finditer(r'분양가', s)); z = s[m[0].start():] if m else ''
    for a in (59, 84):
        x = price(z, a)
        if x: o[f's{a}'] = x
    if 's59' in o and 's84' in o and not 1.05 < o['s84'] / o['s59'] < 1.9: del o['s59'], o['s84']
    x = rates(s, r'공동주택\s*공시가격(?:\([^)]*\))?'); y = rates(s, r'공시지가(?:\([^)]*\))?')
    if x: o['kh'] = x
    if y: o['kl'] = y
    m = re.search(r'(20\d\d)\s*년?\s*(?:도\s*)?(?:기준\s*)?(?:공동주택\s*공시가격|개별공시지가)|개별공시지가\s*\((20\d\d)', s)
    if m: o['py'] = int(m[1] or m[2])
    return o


def places(t):
    """제목·첫머리의 지번 → ['상도동279', ...]"""
    return list(dict.fromkeys(d + n for d, n in re.findall(r'([가-힣]{1,5}\d?(?:동\d가|동|가))\s*(?:산\s*)?(\d{1,4}(?:-\d{1,4})?)\s*(?=번지|일대|일원|외|[),]|\s)', t)))[:4]


def useful(t): return not re.search('주거환경개선|관리형|소단위', t or '') and re.search('재개발|재건축|정비구역|정비계획', t or '')


GU = {'11110': '종로구', '11140': '중구', '11170': '용산구', '11200': '성동구', '11215': '광진구', '11230': '동대문구', '11260': '중랑구', '11290': '성북구', '11305': '강북구', '11320': '도봉구', '11350': '노원구', '11380': '은평구', '11410': '서대문구', '11440': '마포구',
      '11470': '양천구', '11500': '강서구', '11530': '구로구', '11545': '금천구', '11560': '영등포구', '11590': '동작구', '11620': '관악구', '11650': '서초구', '11680': '강남구', '11710': '송파구', '11740': '강동구'}
kind = lambda s: '재건축' if '재건축' in s else '재개발'


def session():
    s = requests.Session(); s.headers['User-Agent'] = 'Mozilla/5.0 (redev-map; personal research)'
    h = s.get(B + '/view/html/PMNU4030100001', timeout=30).text
    s.headers.update({'X-CSRF-TOKEN': re.search(r'csrf_value" content="([^"]+)', h)[1], 'Content-Type': 'application/json; charset=UTF-8', 'X-Requested-With': 'XMLHttpRequest', 'Referer': B + '/view/html/PMNU4030100001'})
    return s


def post(s, u, q):
    for k in range(3):
        try: r = s.post(B + u, data=json.dumps(q), timeout=60); r.encoding = 'utf-8'; return r.json()
        except Exception as e:
            if k == 2: raise RuntimeError(f'{u}: {type(e).__name__}')
            time.sleep(4)


def listing(s, have):
    """새 고시 목록. 날짜 내림차순이고 고시가 늦게 올라오기도 하므로 이미 읽은 것만 있는 쪽이 3번 이어지면 멈춤"""
    G = {}
    for kw in ('정비계획', '정비구역'):
        old = 0
        for p in range(1, 25):
            C = post(s, '/ntfc/getNtfcList.json', dict(pageNo=p, pageSize=15, keywordList=[kw], pubSiteCode='', organCode='', bgnDate='', endDate='', srchType='title', noticeCode=''))['content']
            new = [v for v in C if v['noticeCode'] not in have]; G.update({v['noticeCode']: v for v in new}); old = 0 if new else old + 1
            if not C or old >= 3: break
            time.sleep(.4)
    return list(G.values())


def read(s, v):
    import fitz
    o = dict(c=v['noticeCode'], d=v['noticeDate'][:10], no=v['noticeNo'], o=(v.get('organ') or {}).get('insttName') or '', t=v['title'] or '')
    if not useful(o['t']): return o
    im = post(s, '/ntfc/getNtfcDt.json', dict(noticeCode=v['noticeCode'], statusCode=v.get('noticeStatus'))).get('tnNtfcImage') or {}
    if not im.get('aImageName'): return o
    o['u'] = f"{B}/{im['aImagePath'].strip('/')}/{quote(im['aImageName'])}"; x = s.get(o['u'], timeout=120)
    if x.content[:4] != b'%PDF': return o
    t = '\n'.join(p.get_text() for p in fitz.open(stream=x.content, filetype='pdf')); o['n'] = len(t); o['j'] = places(o['t']); o.update(parse(t))
    return o


def saved():
    """{고시 코드: 줄}"""
    D = {}
    for p in (SEED / 'notice.json', RAW / 'notice.json'):
        if p.exists(): D.update({r['c']: r for r in json.loads(p.read_text(encoding='utf-8'))['n']})
    return D


def attach(feats, D=None):
    """고시를 구역에 붙임 → properties.of {r, s59, s84, kh, kl, py, inc, exp, old, d, no, u}. 구와 재개발/재건축이 같고, 구역 이름이 고시 제목에 있거나 제목의 지번이 구역 대표 지번과 같아야 함.
    한 고시에 세 구역 넘게 걸리면(촉진지구 등) 어느 구역 것인지 몰라 뺌. 손으로 넣은 것(data/notices.json)보다 새 고시면 바꾸고, 아니면 빈 값만 채움"""
    from .hsrgst import nz
    P = [(q, nz(q['n']), {d + a + (f'-{b}' if b else '') for d, a, b in re.findall(r'([가-힣]+\d*가?(?:동|가))\s*(\d+)(?:-(\d+))?', q.get('a') or '')}) for q in (f['properties'] for f in feats) if q.get('si', -1) < 8]
    n, many, since = set(), [], str(date.today().year - 3) + str(date.today())[4:]  # 3년 넘은 추정은 공사비가 너무 달라져 안 씀
    for r in sorted((saved() if D is None else D).values(), key=lambda r: r['d']):
        if not any(k in r for k in ('r', 's84', 's59')) or r['d'] < since or not 40 <= r.get('r', 100) <= 170: continue
        t = nz(r['t']); gu = GU.get(r['c'][:5]) or next((g for g in GU.values() if g in r['o'] + r['t']), None)
        M = [q for q, nm, jb in P if (gu is None or q.get('gu') == gu) and kind(f"{q.get('t') or ''}{q['n']}") == kind(r['t']) and (jb & set(r.get('j') or []) or len(nm) >= 3 and re.search(re.escape(nm) + r'(?!\d)', t) and not re.match(r'^[가-힣]{1,3}동?$', nm))]
        if not M: continue
        if len(M) > 2 or gu is None and len(M) > 1: many.append((r['t'][:20], len(M))); continue
        for q in M:
            old = q.get('of') or {}; new = {k: r[k] for k in ('r', 's59', 's84', 'kh', 'kl', 'py', 'inc', 'exp', 'old') if k in r}
            src = dict(d=r['d'], no=f"{r['o']}고시 제{r['no']}호", u=r['u'])
            if (old.get('d') or '') < r['d'] and ('r' in new or 'r' not in old): q['of'] = {**{k: v for k, v in old.items() if k not in ('nw', 'mk', 'inc', 'exp', 'old')}, **new, **src}
            else: q['of'] = {**new, **old}
            n.add(id(q))
    print(f'고시문 자동 연결: 구역 {len(n)}곳 (비례율 {sum(bool((q.get("of") or {}).get("r")) for q, *_ in P)}곳, 조합원 분양가 {sum(bool((q.get("of") or {}).get("s84")) for q, *_ in P)}곳) · 여러 구역이 걸려 뺀 고시 {len(many)} {many[:12]}', flush=True)


def main():
    p = RAW / 'notice.json'; D = saved(); mine = json.loads(p.read_text(encoding='utf-8')) if p.exists() else dict(d=0, n=[])
    if time.time() - mine['d'] < DAYS * 86400: return print('정비계획 고시: 6일 안에 읽은 것 그대로 씀', flush=True)
    s = session(); L = listing(s, D); add, bad = [], []
    for v in L[:MAX]:
        try: add.append(read(s, v))
        except Exception as e: bad.append((v['noticeCode'], type(e).__name__))
        time.sleep(.5)
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(dict(d=int(time.time()), n=mine['n'] + add), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'정비계획 고시: 새 고시 {len(L)}건 중 {len(add)}건 읽음, 비례율 {sum("r" in r for r in add)}건, 글자 없는 스캔본 {sum(r.get("n", 999) < 500 for r in add)}건, 실패 {bad[:5]}', flush=True)


if __name__ == '__main__': main()
