"""구청 고시공고(새올전자민원창구)에서 리모델링·재건축 진단 공고를 주 1회 읽음 → data/raw/gosi.json {구: {d: 받은 때, n: [[날짜, 제목, 부서, 관리번호], ...]}}
  - 근거: 구청장은 리모델링주택조합을 인가(설립·변경·해산)하면 홈페이지에 공고해야 함 (주택법 시행령 제20조)
  - robots.txt가 막은 구(강남·강서·금천·성동)는 읽지 않음. 해외에서 접속이 끊기는 구가 있어 실패하면 지난번 것을 그대로 씀
  python -m pipeline.gosi"""
import json, re, time
import urllib.robotparser as RP
from concurrent.futures import ThreadPoolExecutor
import requests
from .common import RAW, SEED

HOST = {**{g: f'eminwon.{h}.go.kr' for g, h in (('중랑구', 'jungnang'), ('강북구', 'gangbuk'), ('은평구', 'ep'), ('서대문구', 'sdm'), ('마포구', 'mapo'), ('양천구', 'yangcheon'), ('구로구', 'guro'),
                                                  ('영등포구', 'ydp'), ('관악구', 'gwanak'), ('서초구', 'seocho'), ('강동구', 'gangdong'), ('동대문구', 'ddm'))},
        **{g: f'{h}.eminwon.seoul.kr' for g, h in (('동작구', 'dongjak'), ('송파구', 'songpa'), ('광진구', 'gwangjin'), ('도봉구', 'dobong'), ('종로구', 'jongno'))}}
P = '/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do'
H = {'User-Agent': 'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'}
WORDS, DAYS = ('리모델링', '안전진단', '재건축진단'), 6
url = lambda gu, no: f"https://{HOST[gu]}{P}?jndinm=OfrNotAncmtEJB&context=NTIS&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_mgt_no={no}"


def decode(b): return max((b.decode(e, 'ignore') for e in ('utf-8', 'euc-kr')), key=lambda z: len(re.findall('공고|고시|검색|번호', z)))


def rows(page):
    """목록 화면 → [[날짜, 제목, 부서, 관리번호]]"""
    page = re.sub(r'<script.*?</script>|<style.*?</style>|<!--.*?-->', '', page, flags=re.S); out = []
    for tr in re.findall(r'<tr.*?</tr>', page, flags=re.S):
        no = re.search(r"searchDetail\(\s*'?(\d+)'?", tr); c = [re.sub(r'\s+', ' ', re.sub('<[^>]+>|&nbsp;', ' ', x)).strip() for x in re.findall(r'<td.*?</td>', tr, flags=re.S)]
        full = re.search(r'title="([^"]{6,300})"', tr)
        dt = next((re.match(r'\d{4}-\d\d-\d\d', x).group(0) for x in c if re.match(r'\d{4}-\d\d-\d\d', x)), None)
        if not no or not dt or len(c) < 3: continue
        i = next(j for j, x in enumerate(c) if x.startswith(dt))
        t = max(c[:max(i - 1, 1)], key=len) if i >= 2 else c[0]
        out.append([dt, full.group(1).strip() if full and t.rstrip('. …')[:8] in full.group(1) else t, c[i - 1], no.group(1)])
    return out


def detail(page):
    """인가 공고 본문 → {조합원 수, 동의율}. 변경 공고는 '전 → 후'라 마지막 값"""
    t = re.sub(r'<script.*?</script>|<style.*?</style>', '', page, flags=re.S); t = re.sub(r'\s+', ' ', re.sub('<[^>]+>|&nbsp;', ' ', t)); o = {}
    m = re.search(r'조합원\s*(?:의\s*)?수\s*[:：]?(.{0,60})', t); q = re.findall(r'([\d,]+)\s*(?:명|인)', m.group(1)) if m else []
    if q: o['mb'] = int(q[-1].replace(',', ''))
    m = re.search(r'동의율(.{0,120})', t); q = re.findall(r'(\d{2,3}(?:\.\d+)?)\s*%', m.group(1)) if m else []
    if q: o['ag'] = float(q[-1])
    m = re.search(r'설립\s*인가일?\s*[:：]?\s*(\d{4})\s*[.\-년]\s*(\d{1,2})\s*[.\-월]\s*(\d{1,2})', t)
    j = [d + n for d, n in re.findall(r'([가-힣]{1,5}\d?(?:동\d가|동|가))\s*(\d{1,4}(?:-\d{1,4})?)(?=\s*(?:번지|일대|일원|외|[(,)]|$|\s))(?!\s*(?:호|동|층|명))', t)]
    if j: o['ad'] = list(dict.fromkeys(j))[:5]
    if m: o['ok'] = '%s-%02d-%02d' % (m.group(1), int(m.group(2)), int(m.group(3)))
    return o


def name_of(t):
    """공고 제목 → 단지 이름. '신도림우성3차 리모델링주택조합 설립(변경)인가 공고' → '신도림우성3차'"""
    t = re.sub(r'\[[^\]]*\]|[「」\'"“”]|\(아\)', ' ', t)
    m = re.search(r'([가-힣A-Za-z0-9·,\-() ]+?)\s*(?:아파트|APT)?\s*(?:리모델링|재건축\s*(?:진단|판정|안전진단)|(?:정밀)?안전진단)', t)
    if not m: return ''
    w = [x for x in m.group(1).split('(' if m.group(1).count('(') > m.group(1).count(')') else '\0')[-1].split() if x not in ('아파트', '공동주택', '주택건설공사', '감리자', '모집', '공고', '정정', '정밀', '재건축')]
    if len(w) > 1 and re.fullmatch(r'[가-힣]+\d*가?동', w[0]): w = w[1:]
    return re.sub(r'아파트$', '', ''.join(w[-2:] if len(w) > 1 and len(w[-1]) < 3 else w[-1:]))


STEP = (  # (제목에 있는 말, 순위, 보여줄 말, 상태 k: r 리모델링, x 중단, b 재건축). 순위가 높을수록 뒤 단계
    (r'리모델링.*(해산인가|인가\s*취소|설립인가취소)', 9, '리모델링 조합 해산·인가 취소', 'x'), (r'리모델링.*(착공|감리자|안전점검)|(감리자|안전점검).*리모델링', 5, '리모델링 착공 준비(감리자·안전점검 공고)', 'r'),
    (r'리모델링\s*(행위)?허가|리모델링.*사업계획\s*(변경)?승인', 4, '리모델링 허가·사업계획승인', 'r'), (r'리모델링.*(지구단위|도시관리계획|환경영향평가|교통영향평가)', 3, '리모델링 도시계획·환경 절차 진행', 'r'),
    (r'리모델링.*변경\)?\s*인가', 2, '리모델링 조합 변경인가', 'r'), (r'리모델링.*(설립)?\s*인가', 1, '리모델링 조합설립인가', 'r'),
    (r'(재건축진단|안전진단).*(결과|통과|완료)', 1.5, '재건축 안전진단 결과 공고', 'b'), (r'재건축진단|재건축.*안전진단', 1, '재건축 안전진단 용역 공고', 'b'))


def status(L):
    """한 단지의 공고들 → [문구, k, 날짜, 관리번호]. 가장 뒤 단계의 최근 공고. 해산 뒤에 새 인가가 있으면 새 인가가 이김"""
    E = []
    for dt, t, dep, no, *_ in L:
        s = next((x for x in STEP if re.search(x[0], t)), None)
        if s: E.append((s[1], dt, s[2], s[3], no))
    if not E: return None
    x = max((e for e in E if e[3] == 'x'), key=lambda e: e[1], default=None)
    live = [e for e in E if e[3] != 'x' and (not x or e[1] > x[1])]
    b = max(live, key=lambda e: (e[0], e[1])) if live else x
    more = {}
    for r in sorted(L):
        if len(r) > 4 and r[4]: more.update(r[4])
    return [b[2], b[3], b[1], b[4], more]


def saved():
    """지금까지 모은 것. 아직 못 읽은 구는 처음 모아 둔 것(data/seed/gosi.json)으로"""
    D = json.loads((SEED / 'gosi.json').read_text(encoding='utf-8')) if (SEED / 'gosi.json').exists() else {}; p = RAW / 'gosi.json'
    return {**D, **(json.loads(p.read_text(encoding='utf-8')) if p.exists() else {})}


def load():
    """→ {구: {단지 이름: [공고...]}}. 어린이집·경로당 공사 같은 건 뺌"""
    D = saved(); out = {}
    for gu, v in D.items():
        for r in v['n']:
            if not any(re.search(s[0], r[1]) for s in STEP) or re.search('어린이집|경로당|주민센터|청사|도서관|체육관|복지|미술관|백화점|근린생활|센터|빈집|활성화|학교|회관', r[1]): continue
            n = name_of(r[1])
            if len(n) >= 2: out.setdefault(gu, {}).setdefault(n, []).append(r)
    return out


def one(gu, old):
    b = f'https://{HOST[gu]}'; S = requests.Session(); S.headers.update(H); got = {r[3]: r for r in old}
    r = S.get(b + '/robots.txt', timeout=20)
    if r.status_code == 200 and 'user-agent' in r.text.lower():
        rp = RP.RobotFileParser(); rp.parse(r.text.splitlines())
        if not rp.can_fetch('*', P): raise RuntimeError('robots.txt가 막음')
    for w in WORDS:
        for pg in range(1, 2 if old else 5):
            d = dict(pageIndex=pg, jndinm='OfrNotAncmtEJB', context='NTIS', method='selectListOfrNotAncmt', methodnm='selectListOfrNotAncmtHomepage', homepage_pbs_yn='Y', subCheck='Y', ofr_pageSize=50, not_ancmt_se_code='01,02,03,04,05,06,07',
                     title='', cha_dep_code_nm='', initValue='N', countYn='Y', list_gubun='A', not_ancmt_sj=w, not_ancmt_cn='', dept_nm='', cgg_code='', yyyy='', not_ancmt_reg_no='', Key='B_Subject', temp=w)
            q = S.post(b + P, data=d, timeout=45); q.raise_for_status(); R = [x for x in rows(decode(q.content)) if w in x[1] or w[:2] in x[1]]
            for x in R: got.setdefault(x[3], x)
            time.sleep(1)
            if len(R) < 50: break
    todo = [x for x in got.values() if len(x) == 4 and '리모델링' in x[1]]
    for x in sorted(todo, reverse=True)[:60]:  # 리모델링 공고 본문에서 지번·조합원 수·동의율
        try: x.append(detail(decode(S.get(url(gu, x[3]), timeout=30).content)))
        except Exception: pass
        time.sleep(1)
    return sorted(got.values(), key=lambda x: x[0], reverse=True)


def main():
    p = RAW / 'gosi.json'; D = saved(); log = {}
    todo = [g for g in HOST if time.time() - D.get(g, {}).get('d', 0) > DAYS * 86400]
    def go(g):
        for k in range(2):
            try: return g, one(g, D.get(g, {}).get('n', [])), ''
            except Exception as e: err = f'{type(e).__name__}: {str(e)[:60]}'
            if 'robots' in err: break
            time.sleep(5)
        return g, None, err
    with ThreadPoolExecutor(5) as ex:
        for g, L, err in ex.map(go, todo):
            if L is None: log[g] = err
            else: D[g] = dict(d=int(time.time()), n=L)
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(D, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    X = load(); print(f"구청 고시공고: {len(todo)}개 구 확인, 지금까지 읽은 구 {len(D)} ({', '.join(f'{g} {len(v['n'])}' for g, v in D.items())}) · 못 읽은 구 {log}", flush=True)
    print('  단지별:', [(g, n, *status(L)[:3]) for g, m in X.items() for n, L in m.items() if status(L)], flush=True)


if __name__ == '__main__': main()
