"""집 PC의 네이버 매물 기록(C:\\naver-watcher\\deals.sqlite3) → 구역별 지금 나온 매물 → 암호화해서 GitHub 'listings' 가지에 올림 → 지도에서 열쇠가 있는 브라우저만 읽음
  - 이 저장소와 지도는 공개라서 매물 정보는 그대로 올리지 않음 (AES-256-GCM, 열쇠는 PC .env의 LISTINGS_KEY에만)
  - DB는 읽기 전용으로 엶. 수집은 급매 봇(naver-watcher)이 하고 여기서는 읽기만
  - 단지 ↔ 구역 연결: 지도가 만든 zinvest.json의 cx(구역 안 아파트의 법정동·이름·준공연도)와 이름·연도가 맞는 네이버 단지
  - 가지는 커밋 하나로 덮어써서 기록이 쌓이지 않음
  python -m pipeline.listings          (listings.bat / 예약 작업이 실행)
  - 빌라: 봇 DB의 villa 표(규격은 VILLA)를 읽어 위치(위도·경도)가 구역 경계 안인 매물만. 표가 없으면 아파트만 올림
  매물 한 줄: [단지, 전용㎡, 층, 동, 호가 만원, 처음 본 날, 처음 호가, 인하 횟수, 마지막 인하일, 매물 번호]
  빌라는 뒤에 [준공연도, 대지지분㎡, 경계 근처면 1, 1(빌라 표시)]가 더 붙음"""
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


# 봇의 villa 표 열 이름 → 여기서 쓰는 이름. 앞에 적힌 것이 규격, 뒤는 비슷한 이름도 받아줌
VILLA = dict(article_no=['article_no'], name=['name', 'article_name'], kind=['kind', 'type'], lat=['lat'], lng=['lng', 'lon'], area=['area', 'exclusive'], land=['land', 'land_area'],
             floor=['floor'], price=['last_price', 'price'], first_price=['first_price'], first_seen=['first_seen'], last_seen=['last_seen'], cuts=['cuts'], last_cut=['last_cut'], gone=['gone'], built=['built', 'approve'])


def read_villa(folder, today=None):
    """→ [{규격 이름: 값}] 최근 FRESH일 안에 본 빌라 매물. 표가 없으면 None"""
    since = time.strftime('%Y-%m-%d', time.localtime((today or time.time()) - FRESH * 86400))
    db = sqlite3.connect(f"{(Path(folder) / 'deals.sqlite3').resolve().as_uri()}?mode=ro", uri=True, timeout=60)
    try:
        have = {r[1] for r in db.execute('PRAGMA table_info(villa)')}
        if not have: return None
        col = {k: next((c for c in v if c in have), None) for k, v in VILLA.items()}
        lack = [k for k in ('lat', 'lng', 'area', 'price', 'last_seen') if not col[k]]
        if lack: print(f'빌라 표에 꼭 필요한 열이 없음: {lack}', flush=True); return []
        ks = [k for k in col if col[k]]
        q = f"SELECT {','.join(col[k] for k in ks)} FROM villa WHERE {col['last_seen']} >= ?" + (f" AND {col['gone']} IS NULL" if col['gone'] else '')
        L = [dict(zip(ks, r)) for r in db.execute(q, (since,))]
    finally: db.close()
    num = lambda v: float(v) if str(v or '').replace('.', '', 1).isdigit() else 0
    out = []
    for r in L:
        r.update({k: num(r.get(k)) for k in ('lat', 'lng', 'area', 'land', 'price')})
        if '단독' in str(r.get('kind') or '') or not (r['lat'] and r['lng'] and r['area'] and r['price']): continue
        out.append(r)
    return out


def villa_by_zone(V, polys, edge=20):
    """polys [(구역 이름표, shapely 경위도 경계, 추정 경계인가)] → {이름표: 매물들(싼 순)}. 네이버 빌라 위치는 어림일 수 있어 경계에서 edge m 안쪽이면 표시. 같은 집을 여러 중개사가 올리면 가장 싼 것만"""
    from shapely import STRtree, points
    out, best = {}, {}
    if not V or not polys: return out
    for a, b in zip(*STRtree([p for _, p, _ in polys]).query(points([(r['lng'], r['lat']) for r in V]), predicate='within')):
        r, (z, g, ap) = V[a], polys[b]
        k = (z, round(r['lat'], 4), round(r['lng'], 4), round(r['area']), str(r.get('floor') or ''))
        if k in best and best[k][4] <= r['price']: continue
        near = ap or g.exterior.distance(points(r['lng'], r['lat'])) * 1e5 < edge if g.geom_type == 'Polygon' else 1  # 1도 ≈ 10만 m (어림)
        p, y = round(r['price']), re.match(r'(19|20)\d\d', str(r.get('built') or ''))
        best[k] = [str(r.get('name') or r.get('kind') or '빌라')[:20], round(r['area'], 2), str(r.get('floor') or ''), '', p, str(r.get('first_seen') or r['last_seen'])[:10], round(float(r.get('first_price') or p)),
                   int(r.get('cuts') or 0), r.get('last_cut'), str(r.get('article_no') or ''), int(y[0]) if y else None, round(r['land'], 2) or None, int(bool(near)), 1]
    for k, r in best.items(): out.setdefault(k[0], []).append(r)
    for v in out.values(): v.sort(key=lambda r: r[4])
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
    C, R = read(folder)
    out = by_zone(C, R, Z)
    V = read_villa(folder)
    if V:
        from shapely.geometry import shape
        zp = requests.get(SITE + 'data/zonepoly.geojson', timeout=120).json()['features']
        pl = [(f"{P[f['properties']['zi']]['gu']}|{P[f['properties']['zi']]['n']}", shape(f['geometry']).buffer(0), bool(f['properties'].get('approx'))) for f in zp if f['properties'].get('zi') is not None]
        vz = villa_by_zone(V, pl)
        for z, v in vz.items(): out[z] = out.get(z, []) + v
        print(f'빌라 매물 {len(V)}건 중 정비구역 안 {sum(map(len, vz.values()))}건 ({len(vz)}곳)', flush=True)
    elif V is None: print('빌라 표(villa)가 아직 없음 → 아파트만', flush=True)
    key, new = get_key()
    upload(seal(dict(at=time.strftime('%Y-%m-%d %H:%M'), z=out), key))
    print(f'네이버 매물 {len(R)}건 중 정비구역 안 {sum(map(len, out.values()))}건 ({len(out)}/{len(Z)}곳) 올림', flush=True)
    link = f"{SITE}#k={os.environ['LISTINGS_KEY']}"
    (ROOT / 'my_map_link.txt').write_text('휴대폰·PC 브라우저에서 이 주소를 한 번만 열면 매물이 보입니다. 남에게 보내지 마세요.\n' + link + '\n', encoding='utf-8')
    if new: print('처음 실행: my_map_link.txt에 있는 주소를 휴대폰에서 한 번 여세요', flush=True)


if __name__ == '__main__':
    main()
