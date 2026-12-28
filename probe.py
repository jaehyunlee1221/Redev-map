import requests,re,html,urllib.parse as U,urllib.robotparser as RP
from concurrent.futures import ThreadPoolExecutor
H={'User-Agent':'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'}
P='/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do'
def dec(b):return max((b.decode(e,'ignore') for e in('utf-8','euc-kr')),key=lambda z:len(re.findall('공고|고시|검색',z)))
def rob(b,path):
    r=requests.get(b+'/robots.txt',headers=H,timeout=15)
    if r.status_code==200 and 'user-agent' in r.text.lower():
        rp=RP.RobotFileParser();rp.parse(r.text.splitlines());return rp.can_fetch('*',b+path)
    return True
def form(t):
    o=[]
    for f in re.findall(r'<form.*?</form>',t,flags=re.S):
        o.append((re.search(r'<form[^>]*>',f).group(0)[:160],re.findall(r'<(?:input|select)[^>]*name=["\']?([\w.]+)["\']?[^>]*?(?:value=["\']([^"\']*)["\'])?',f)[:30]))
    return o
def em(h):
    s='http' if 'dongjak' in h else 'https';o=[h]
    try:
        u=f'{s}://{h}{P}?jndinm=OfrNotAncmtEJB&context=NTIS&method=selectListOfrNotAncmt&methodnm=selectListOfrNotAncmtHomepage&homepage_pbs_yn=Y&subCheck=Y&ofr_pageSize=10&not_ancmt_se_code=01,02,03,04,05,06,07&title=&cha_dep_code_nm=&countYn=Y&list_gubun=A&initValue=Y'
        t=dec(requests.get(u,headers=H,timeout=30).content);o.append(form(t)[:2]);o.append(re.findall(r'function\s+\w*[sS]earch\w*.*?\}',t,flags=re.S)[:2]);o.append(re.findall(r'searchDetail\([^)]*\)',t)[:2])
    except Exception as e:o.append(repr(e)[:90])
    return o
def hp(b):
    o=[b]
    try:
        r=requests.get(b,headers=H,timeout=25);t=dec(r.content);base=r.url
        L=[]
        for h,x in re.findall(r'<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',t,flags=re.S):
            x=re.sub(r'\s+','',re.sub('<[^>]+>','',x))
            if '고시' in x and len(x)<14 and not h.startswith(('#','javascript')):L.append((x,U.urljoin(base,html.unescape(h))))
        L=list(dict.fromkeys(L))[:3];o.append(L)
        for x,u in L[:1]:
            q=U.urlparse(u);ok=rob(f'{q.scheme}://{q.netloc}',q.path);o.append(('robots',ok))
            if ok:
                t=dec(requests.get(u,headers=H,timeout=30).content);o.append([f for f in form(t) if '검색' in str(f) or 'earch' in str(f)][:3]);y=re.sub(r'\s+',' ',re.sub('<[^>]+>',' ',t));i=y.find('공고 제');o.append(y[max(0,i-100):i+200])
    except Exception as e:o.append(repr(e)[:120])
    return o
with ThreadPoolExecutor(6) as ex:
    for o in ex.map(em,[f'eminwon.{g}.go.kr' for g in 'jungnang gangbuk ep sdm mapo guro dongjak gwanak seocho'.split()]):print('EM',*o,flush=True)
    for o in ex.map(hp,[f'https://www.{g}.go.kr' for g in 'gwangjin songpa ydp yongsan gangnam gangdong yangcheon sd nowon dobong gangseo ddm seongbuk jongno geumcheon'.split()]+['https://www.junggu.seoul.kr']):print('HP',*o,flush=True)
