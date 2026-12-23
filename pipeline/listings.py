"""집 PC의 네이버 매물 기록(C:\\naver-watcher\\deals.sqlite3) → 구역별 지금 나온 매물 → 암호화해서 GitHub 'listings' 가지에 올림 → 지도에서 열쇠가 있는 브라우저만 읽음
  - 이 저장소와 지도는 공개라서 매물 정보는 그대로 올리지 않음 (AES-256-GCM, 열쇠는 PC .env의 LISTINGS_KEY에만)
  - DB는 읽기 전용으로 엶. 수집은 급매 봇(naver-watcher)이 하고 여기서는 읽기만
  - 단지 ↔ 구역 연결: 지도가 만든 zinvest.json의 cx(구역 안 아파트의 법정동·이름·준공연도)와 이름·연도가 맞는 네이버 단지
  - 가지는 커밋 하나로 덮어써서 기록이 쌓이지 않음
  python -m pipeline.listings          (listings.bat / 예약 작업이 실행)
  매물 한 줄: [단지, 전용㎡, 층, 동, 호가 만원, 처음 본 날, 처음 호가, 인하 횟수, 마지막 인하일, 매물 번호]"""
import base64, json, os, re, secrets, sqlite3, subprocess, sys, tempfile, time
from difflib import SequenceMatcher
from pathlib import Path
from .common import ROOT

SITE = 'https://jaehyunlee1221.github.io/Redev-map/'
FRESH = 3  # 며칠 안에 본 매물만


def key_name(s):
    s = re.sub(r'\(.*?\)|아파트|\s', '', str(s or '')).lower()
    return re.sub(r'[^가-힣a-z0-9]', '', re.sub(r'제(?=\d)', '', s))


def same(a, ya, b, yb):
    """단지 이름 a(준공 ya) = b(준공 yb)? 준공연도 ±1년 + 이름이 비슷. 숫자(차수·단지)가 다르면 다른 단지"""
    if ya and yb and abs(ya - yb) > 1: return False
    x, y = key_name(a), key_name(b)
    if not x or not y: return False
    if x == y: return True
    if re.findall(r'\d+', x) != re.findall(r'\d+', y): return False
    return x in y or y in x or SequenceMatcher(None, x, y).ratio() >= .7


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


def by_zone(C, R, Z):
    """→ {구역 이름표 '구|이름': 매물들(싼 순)}. Z = {이름표: [[법정동, 단지 이름, 준공연도], …]}"""
    dong, out = {}, {}
    for no, (d, n, y) in C.items(): dong.setdefault(d, []).append((no, n, y))
    L = {}
    for no, r in R: L.setdefault(no, []).append(r)
    for z, cx in Z.items():
        hit = {no: n for d, a, ya in cx for no, n, y in dong.get(str(d), []) if no in L and same(a, ya, n, y)}
        v = sorted(([n, *r] for no, n in hit.items() for r in L[no]), key=lambda r: r[4])
        if v: out[z] = v[:60]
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
    key, new = get_key()
    upload(seal(dict(at=time.strftime('%Y-%m-%d %H:%M'), z=out), key))
    print(f'네이버 매물 {len(R)}건 중 정비구역 안 {sum(map(len, out.values()))}건 ({len(out)}/{len(Z)}곳) 올림', flush=True)
    link = f"{SITE}#k={os.environ['LISTINGS_KEY']}"
    (ROOT / 'my_map_link.txt').write_text('휴대폰·PC 브라우저에서 이 주소를 한 번만 열면 매물이 보입니다. 남에게 보내지 마세요.\n' + link + '\n', encoding='utf-8')
    if new: print('처음 실행: my_map_link.txt에 있는 주소를 휴대폰에서 한 번 여세요', flush=True)


if __name__ == '__main__':
    main()
