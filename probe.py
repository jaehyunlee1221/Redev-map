import requests,re,urllib.parse as U,urllib.robotparser as RP
from concurrent.futures import ThreadPoolExecutor
G='ddm jungnang sb gangbuk ep sdm mapo yangcheon guro ydp dongjak gwanak seocho gangdong'.split()
H={'User-Agent':'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'}
P='/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do'
def one(h):
    o=[h];s='http' if 'dongjak' in h else 'https'
    try:
        r=requests.get(f'{s}://{h}/robots.txt',headers=H,timeout=15)
        if r.status_code==200 and 'user-agent' in r.text.lower():
            rp=RP.RobotFileParser();rp.parse(r.text.splitlines())
            if not rp.can_fetch('*',P):return o+['robots 금지']
        kw=U.quote('리모델링'.encode('euc-kr'))
        for tag,x in (('검색',f'&Key=B_Subject&temp={kw}&not_ancmt_sj={kw}&initValue=N'),('전체','&initValue=Y')):
            u=f'{s}://{h}{P}?jndinm=OfrNotAncmtEJB&context=NTIS&method=selectListOfrNotAncmt&methodnm=selectListOfrNotAncmtHomepage&homepage_pbs_yn=Y&subCheck=Y&ofr_pageSize=30&not_ancmt_se_code=01,02,03,04,05,06,07&title=&cha_dep_code_nm=&countYn=Y&list_gubun=A'+x
            r=requests.get(u,headers=H,timeout=30);b=r.content
            t=max((b.decode(e,'ignore') for e in('utf-8','euc-kr')),key=lambda z:len(re.findall('공고|고시',z)))
            t=re.sub(r'<script.*?</script>|<style.*?</style>','',t,flags=re.S);t=re.sub(r'\s+',' ',re.sub('<[^>]+>',' ',t))
            o.append((tag,r.status_code,len(b),[t[max(0,m.start()-50):m.end()+60] for m in re.finditer('리모델링',t)][:5],t[150:420]))
    except Exception as e:o.append((type(e).__name__,str(e)[:90]))
    return o
with ThreadPoolExecutor(7) as ex:
    for o in ex.map(one,[f'eminwon.{g}.go.kr' for g in G]+['eminwon.junggu.seoul.kr']):print(*o,flush=True)
