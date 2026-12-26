"""집 PC의 네이버 매물 기록(C:\\naver-watcher\\deals.sqlite3) → 구역별 지금 나온 매물 → 암호화해서 GitHub 'listings' 가지에 올림 → 지도에서 열쇠가 있는 브라우저만 읽음
  - 이 저장소와 지도는 공개라서 매물 정보는 그대로 올리지 않음 (AES-256-GCM, 열쇠는 PC .env의 LISTINGS_KEY에만)
  - DB는 읽기 전용으로 엶. 수집은 급매 봇(naver-watcher)이 하고 여기서는 읽기만
  - 단지 ↔ 구역 연결: 지도가 만든 zinvest.json의 cx(구역 안 아파트의 법정동·이름·준공연도)와 이름·연도가 맞는 네이버 단지
  - 가지는 커밋 하나로 덮어써서 기록이 쌓이지 않음
  python -m pipeline.listings          (listings.bat / 예약 작업이 실행)
  - 빌라: 봇의 villa.sqlite3를 읽어 위치(위도·경도)가 구역 경계 안인 매물만. 파일이 없으면 아파트만 올림
  매물 한 줄: [단지, 전용㎡, 층, 동, 호가 만원, 처음 본 날, 처음 호가, 인하 횟수, 마지막 인하일, 매물 번호]
  빌라는 뒤에 [준공연도, 대지지분㎡, 경계 근처면 1(추정 경계면 2), 1(빌라 표시), 낀 보증금 만원, 공시가격 만원, 공시연도, 대지지분이 대지권등록부 값이면 1, 경고(비트: 1 설명에 근생, 2 임대사업자 승계, 4 현금청산, 8 위반, 16 무허가, 32 주택이 시작되는 층보다 아래 = 근생·오피스텔 의심, 64 공시가격 없음), 중개사 설명]이 더 붙음"""
import base64, json, os, re, secrets, sqlite3, subprocess, sys, tempfile, time
from difflib import SequenceMatcher
from pathlib import Path
from .common import ROOT

SITE = 'https://jaehyunlee1221.github.io/Redev-map/'
FRESH = 3  # 며칠 안에 본 매물만
NEW = int(time.strftime('%Y')) - 15  # 이보다 새 아파트는 정비 대상이 아님


def parts(s):
    """단지 이름 → [(숫자를 뺀 이름, 차수·단지 번호들)]. 괄호 안 한글 이름은 다른 이름으로도 봄 ('삼익맨션(삼익가든)')"""
    s = str(s or '')
    out = []
    for t in [re.sub(r'\(.*?\)', '', s), *[x for x in re.findall(r'\((.*?)\)', s) if re.search('[가-힣]{3}', x) and not re.search('주상복합|도시형|동$', x)]]:
        t = re.sub(r'아파트|\s|제(?=\d)', '', re.sub(r'(\d+동[,~\-\s]*)+$', '', t)).lower()
        n = {int(x) for x in re.findall(r'\d+', t)}
        t = re.sub(r'[^가-힣a-z]', '', re.sub(r'\d+(차|단지)?', '', t))
        if t: out.append((t, n))
    return out


def same(a, ya, b, yb):
    """단지 이름 a(준공 ya) = b(준공 yb)? 이름이 비슷하고, 차수가 겹치면 준공 ±2년, 한쪽만 차수가 있으면 준공연도가 같아야. 0 = 다름, 2 = 이름 같음, 1 = 비슷"""
    d = abs(ya - yb) if ya and yb else 0
    for x, m in parts(a):
        for y, n in parts(b):
            if m and n and not m & n: continue
            if d > (2 if m & n else 0 if m or n else 1): continue
            if x == y or sorted(x) == sorted(y): return 2
            if x in y or y in x or SequenceMatcher(None, x, y).ratio() >= .7: return 1
    return 0


def read(folder, today=None):
    """→ (단지 {번호: (법정동 10자리, 이름, 준공연도)}, 매물 [(단지 번호, 행)])"""
    folder = Path(folder)
    cat = json.loads((folder / 'complexes.json').read_text(encoding='utf-8'))
    C = {str(x['no']): (str(k), x['name'], int(str(x.get('approve') or '')[:4] or 0)) for k, v in cat.items() for x in v['list']}
    db = sqlite3.connect(f"{(folder / 'deals.sqlite3').resolve().as_uri()}?mode=ro", uri=True, timeout=60)
    since = time.strftime('%Y-%m-%d', time.localtime((today or time.time()) - FRESH * 86400))
    R = db.execute('SELECT complex_no, area, floor, bldg, last_price, first_seen, first_price, cuts, last_cut, article_no FROM unit WHERE gone IS NULL AND last_seen >= ?', (since,)).fetchall()
    db.close()
    return C, [(str(r[0]), [r[1], r[2] or '', r[3] or '', r[4], r[5], r[6], r[7] or 0, r[8], str(r[9] or '')]) for r in R if r[4] and r[1]]


# 중개사가 매물 설명에 적은 말 → 경고 (비트). 뒤에 없음·아님·x가 붙은 말은 뺌
NO = r'(?!\s*(건축물?)?\s*(이슈\s*)?(없|아님|아닌|아니|안\s|x|무관))'
WORDS = [(1, r'근생' + NO + r'|근린\s*(생활|주택)|공부상?\s*(으로)?\s*[:：]?\s*(상가|사무|근|소매|op|오피)'),   # 상가·사무실로 등록된 집 → 원칙은 입주권 없음
         (2, r'임대\s*사업자?\s*(물건|매물|승계|포괄|조건|지위|양도|양수|간|에게|만|끼리)|주\s*임\s*사|임사\s*(자|조건|승계|간|만|포괄|끼리)|포괄\s*(양|승|매)'),   # 등록 임대주택: 임대사업자만 사서 의무를 이어받음
         (4, r'(현금\s*청산|청산\s*(대상|물건|매물))' + NO),
         (8, r'(위반|불법)' + NO + r'|이행\s*강제금' + NO),
         (16, r'무허가|뚜껑')]


def flags(desc):
    d = re.sub(r'\s+', ' ', str(desc or '')).lower()
    return sum(b for b, w in WORDS if re.search(w, d))


OLD = 10  # 빌라는 동마다 3일에 한 번 모아서 '사라진 날'이 비어 있으면 지금 매물로 봄. 봇이 오래 멈춘 경우만 대비해 이보다 오래 못 본 것은 뺌


def read_villa(folder, today=None):
    """봇의 villa.sqlite3 (형식은 프로젝트 문서 claude/naver-villa-db.md) → [매물 dict]. 파일이 없으면 None"""
    p = Path(folder) / 'villa.sqlite3'
    if not p.exists(): return None
    since = time.strftime('%Y-%m-%d', time.localtime((today or time.time()) - OLD * 86400))
    db = sqlite3.connect(f'{p.resolve().as_uri()}?mode=ro', uri=True, timeout=60); db.row_factory = sqlite3.Row
    try: R = [dict(r) for r in db.execute('SELECT * FROM villa WHERE gone IS NULL AND last_seen >= ?', (since,))]
    finally: db.close()
    return [r for r in R if r['lat'] and r['lng'] and r['area'] and r['price'] and '단독' not in (r['type'] or '')]


def same_floor(a, b):
    """'4/5'와 '고/5'처럼 한쪽이 저·중·고면 같은 층일 수 있다고 봄"""
    x, y = a.split('/')[0], b.split('/')[0]
    return x == y or not x or not y or (x in '저중고') != (y in '저중고')


ZNAME = re.compile(r'^([가-힣]{2,6}(?:\d동)?)\s*제?(\d{1,2}(?:-\d{1,2})?)(?=\s|구역|주택|재정비|$)')


def said_zone(desc, names):
    """중개사가 설명에 적은 구역 이름 → 이름표. names {(동네, 번호): 이름표}. '옆·인근' 같은 말이 있으면 안 봄"""
    d = re.sub(r'\s+', '', str(desc or ''))
    if re.search(r'옆|인근|근처|인접|부근|주변|맞은편', d): return None
    for (a, b), z in names.items():
        m = re.search(re.escape(a) + r'제?(\d{1,2}(?:[-의]\d{1,2})?)(?:구역|재개발|촉진)', d)
        if m and m[1].replace('의', '-') == b: return z
    return None


def villa_by_zone(V, polys, edge=.0002, home=None):
    """polys [(구역 이름표, shapely 경위도 경계, 추정 경계인가)] → {이름표: 매물들(싼 순)}
    home {매물 번호: 필지 경계}가 있으면 그 필지가 절반 넘게 들어간 구역만 (2026-12-26: 20m 밖까지 넣던 때는 43%가 구역 밖 집이었음).
    12번 칸: 0 안, 1 필지를 몰라 확인 필요, 2 추정 경계 안, 3 추정 경계 바로 밖 20m (경계가 고시되면 들어갈 수도 있음). 필지를 모르면: 위치가 경계 안이거나 바깥 약 20m까지. 경계 앞뒤 20m와 추정 경계는 '경계 근처' 표시 (네이버 좌표가 조금 어긋남). 같은 자리(또는 같은 값)·면적·층을 여러 중개사가 올리면 가장 싼 것만"""
    from shapely import STRtree, points
    out, seen, moved = {}, {}, set()
    if not V or not polys: return out
    V = sorted(V, key=lambda r: r['price'])
    G, N = {}, {}
    for j, (z, g, _) in enumerate(polys):
        G.setdefault(z, j); gu, _, n = z.partition('|'); m = ZNAME.match(n)
        if m: N.setdefault(gu, {})[m[1], m[2]] = z
    for a, b in sorted(zip(*STRtree([p for _, p, _ in polys]).query(points([(r['lng'], r['lat']) for r in V]), predicate='dwithin', distance=edge))):
        r, (z, g, ap) = V[a], polys[b]
        w2 = said_zone(r.get('desc'), N.get(z.partition('|')[0], {})) if ap == 1 else None
        if w2 and w2 != z and polys[G[w2]][1].distance(points(r['lng'], r['lat'])) < .003:  # 추정 경계 안이지만 중개사는 300m 안의 다른 구역이라고 적음 → 그 구역으로 (2026-12-27 마천1 추정 경계가 마천3 매물을 가져가던 것)
            if (a, w2) in moved: continue
            moved.add((a, w2)); z, g, ap, said = w2, polys[G[w2]][1], 1, True
        else: said = False
        h = (home or {}).get(str(r['article_no'])); inn = h.intersection(g).area >= h.area / 2 if h is not None else None
        if inn is False and not ap: continue
        if said: inn = None
        fl, k = str(r['floor'] or ''), (z, round(r['lat'], 4), round(r['lng'], 4), round(r['area'], 1))
        ks = [k, (z, r['price'], round(r['area'], 1))]  # 좌표가 조금 달라도 같은 구역에서 값·면적·층이 같으면 같은 집
        w = flags(r.get('desc')) | (128 if r.get('tenant') else 0)  # 128 = 설명에 세입자·전세 낌
        dup = next((o for q in ks for f, o in seen.setdefault(q, []) if same_floor(fl, f)), None)
        if dup is not None: dup[18] |= w; continue  # 같은 집을 올린 다른 중개사가 근생이라고 밝혔으면 그것도 붙임
        y = re.match(r'(19|20)\d\d', str(r['built'] or ''))
        land = r['land'] if r['land'] and r['land'] <= r['area'] * 1.2 else None  # 네이버 대지면적은 건물 전체 땅인 경우가 많아 지분처럼 보이는 값만
        near = 2 if said else 3 if inn is False else 2 if ap == 1 else 0 if inn else g.boundary.distance(points(r['lng'], r['lat'])) < edge
        out.setdefault(z, []).append([str(r['name'] or r['type'] or '빌라')[:20], round(r['area'], 2), fl, str(r['bldg'] or ''), r['price'], r['first_seen'], r['first_price'] or r['price'],
                                      r['cuts'] or 0, r['last_cut'], str(r['article_no']), int(y[0]) if y else None, land, int(near), 1, r['warranty'] or 0, None, None, 0, w, re.sub(r'\s+', ' ', str(r.get('desc') or '')).strip()[:60]])
        for q in ks: seen[q].append((fl, out[z][-1]))
    return out


def by_zone(C, R, Z):
    """→ {구역 이름표 '구|이름': 매물들(싼 순)}. Z = {이름표: [[법정동, 단지 이름, 준공연도], …]}"""
    dong, out = {}, {}
    for no, (d, n, y) in C.items(): dong.setdefault(d, []).append((no, n, y))
    L = {}
    for no, r in R: L.setdefault(no, []).append(r)
    for z, cx in Z.items():
        hit = {}
        for d, a, ya in cx:
            if ya and ya >= NEW: continue  # 구역 경계 안에 이미 새로 지은 아파트
            c = [(no, n) for no, n, y in dong.get(str(d), []) if no in L and same(a, ya, n, y)]
            if len(c) > 1 and not parts(a)[0][1]:  # 차수 없는 이름에 1차·2차가 다 걸리면 가장 앞 차수
                num = lambda x: min(parts(x[1])[0][1] or {0})
                c = [x for x in c if num(x) == min(map(num, c))]
            hit.update(c)
        v = sorted(([n, *r] for no, n in hit.items() for r in L[no]), key=lambda r: r[4])
        if v: out[z] = v
    return out


def seal(obj, key):
    """JSON → gzip → AES-256-GCM → base64 (앞 12바이트 nonce)"""
    import gzip
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    n = secrets.token_bytes(12)
    return base64.b64encode(n + AESGCM(key).encrypt(n, gzip.compress(json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode()), None)).decode()


def get_key():
    """.env의 LISTINGS_KEY (없으면 만들어 적음). → (32바이트, 새로 만들었는지)"""
    k = os.environ.get('LISTINGS_KEY')
    if k: return base64.urlsafe_b64decode(k + '=' * (-len(k) % 4)), False
    b = secrets.token_bytes(32); k = base64.urlsafe_b64encode(b).decode().rstrip('=')
    p = ROOT / '.env'; old = p.read_text(encoding='utf-8') if p.exists() else ''
    p.write_text(old.rstrip('\n') + ('\n' if old else '') + f'LISTINGS_KEY={k}\n', encoding='utf-8')
    os.environ['LISTINGS_KEY'] = k
    return b, True


def upload(text):
    """listings 가지를 커밋 하나로 덮어씀 (작업 폴더는 안 건드림)"""
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(tempfile.gettempdir()) / 'redev-listings.index'))
    git = lambda *a, inp=None: subprocess.run(['git', *a], cwd=ROOT, env=env, input=inp, capture_output=True, text=True, encoding='utf-8')
    Path(env['GIT_INDEX_FILE']).unlink(missing_ok=True)
    blob = git('hash-object', '-w', '--stdin', inp=text).stdout.strip()
    git('update-index', '--add', '--cacheinfo', f'100644,{blob},listings.enc')
    c = git('commit-tree', git('write-tree').stdout.strip(), '-m', '매물 (암호화)').stdout.strip()
    tok = os.environ.get('GH_TOKEN')
    url = git('remote', 'get-url', 'origin').stdout.strip()
    if tok: url = url.replace('https://', f'https://x-access-token:{tok}@')
    r = git('push', '-q', '-f', url, f'{c}:refs/heads/listings')
    if r.returncode: sys.exit('매물 업로드 실패: ' + r.stderr.replace(tok or '@@', '***').strip()[:200])


def main():
    from . import fetch  # noqa: F401  .env를 읽어 둠
    import requests
    folder = os.environ.get('NAVER_DIR', r'C:\naver-watcher')
    if not (Path(folder) / 'deals.sqlite3').exists(): return print(f'매물 기록이 없음: {folder} (다른 폴더면 .env에 NAVER_DIR=… )', flush=True)
    zi, zs = (requests.get(SITE + 'data/' + f, timeout=60).json() for f in ('zinvest.json', 'zones.geojson'))
    P = [f['properties'] for f in zs['features']]
    Z = {f"{P[int(i)]['gu']}|{P[int(i)]['n']}": v['cx'] for i, v in zi['z'].items() if v.get('cx')}
    key, new = get_key()
    send = lambda o: upload(seal(dict(at=time.strftime('%Y-%m-%d %H:%M'), z=o), key))
    C, R = read(folder)
    out = by_zone(C, R, Z)
    V = read_villa(folder)
    if V:
        from shapely.geometry import shape
        zp = requests.get(SITE + 'data/zonepoly.geojson', timeout=120).json()['features']
        pl = [(f"{P[f['properties']['zi']]['gu']}|{P[f['properties']['zi']]['n']}", shape(f['geometry']).buffer(0), 1 if f['properties'].get('approx') else 2 if f['properties'].get('sm') else 0) for f in zp if f['properties'].get('zi') is not None]
        from .unit import homes
        try: H = homes(V)
        except Exception as e: H = {}; print('매물 필지를 못 찾음:', str(e)[:150], flush=True)
        vz = villa_by_zone(V, pl, home=H)
        for z, v in vz.items(): out[z] = out.get(z, []) + v
        send(out)  # 먼저 올리고, 대지지분·공시가격은 받은 뒤 다시 올림
        from .unit import enrich
        inside = {r[9] for v in vz.values() for r in v}
        try: E = enrich([r for r in V if str(r['article_no']) in inside])
        except Exception as e: E = {}; print('빌라 상세를 못 붙임:', str(e)[:150], flush=True)
        for v in vz.values():
            for r in v:
                e = E.get(r[9])
                if e: r[11], r[15], r[16], r[17] = e[0] or r[11], e[1], e[2], int(bool(e[0])); r[18] |= e[3]
        A = [r[18] for v in vz.values() for r in v]
        print(f'빌라 매물 {len(V)}건 중 정비구역 안 {len(A)}건 ({len(vz)}곳) · 경고: ' + ', '.join(f'{n} {sum(bool(a & b) for a in A)}' for b, n in ((1, '설명에 근생'), (32, '대장상 주택층 아래'), (64, '공시가격 없음'), (2, '임대사업자 승계'), (4, '현금청산'), (8, '위반건축물'), (16, '무허가'), (256, '대장에 없는 면적'))) + f" · 추정 경계 바로 밖 {sum(r[12] == 3 for v in vz.values() for r in v)}건", flush=True)
    elif V is None: print('빌라 기록(villa.sqlite3)이 아직 없음 → 아파트만', flush=True)
    send(out)
    print(f'네이버 매물 {len(R)}건 중 정비구역 안 {sum(map(len, out.values()))}건 ({len(out)}/{len(Z)}곳) 올림', flush=True)
    link = f"{SITE}#k={os.environ['LISTINGS_KEY']}"
    (ROOT / 'my_map_link.txt').write_text('휴대폰·PC 브라우저에서 이 주소를 한 번만 열면 매물이 보입니다. 남에게 보내지 마세요.\n' + link + '\n', encoding='utf-8')
    if new: print('처음 실행: my_map_link.txt에 있는 주소를 휴대폰에서 한 번 여세요', flush=True)


if __name__ == '__main__':
    main()
