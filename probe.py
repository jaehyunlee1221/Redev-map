import requests
from concurrent.futures import ThreadPoolExecutor
from pipeline import gosi as G
import urllib.robotparser as RP
def t(h):
    o=[h]
    for s in ('https','http'):
        try:
            r=requests.get(f'{s}://{h}/robots.txt',headers=G.H,timeout=15);ok=True
            if r.status_code==200 and 'user-agent' in r.text.lower():
                p=RP.RobotFileParser();p.parse(r.text.splitlines());ok=p.can_fetch('*',G.P)
            o.append((s,'robots허용' if ok else 'robots금지',r.status_code,r.url[:60]))
            if not ok:break
            d=dict(pageIndex=1,jndinm='OfrNotAncmtEJB',context='NTIS',method='selectListOfrNotAncmt',methodnm='selectListOfrNotAncmtHomepage',homepage_pbs_yn='Y',subCheck='Y',ofr_pageSize=50,not_ancmt_se_code='01,02,03,04,05,06,07',title='',cha_dep_code_nm='',initValue='N',countYn='Y',list_gubun='A',not_ancmt_sj='리모델링',not_ancmt_cn='',dept_nm='',cgg_code='',yyyy='',Key='B_Subject',temp='리모델링')
            q=requests.post(f'{s}://{h}{G.P}',data=d,headers=G.H,timeout=40);R=G.rows(G.decode(q.content));o.append((q.status_code,len(q.content),len(R),[x[:2] for x in R if '조합' in x[1]][:5]));break
        except Exception as e:o.append((s,repr(e)[:70]))
    return o
g='dongjak songpa gwangjin yongsan ydp yangcheon gangdong gangnam gangseo nowon dobong seongbuk sb jongno junggu sd seongdong geumcheon gangbuk'.split()
with ThreadPoolExecutor(6) as ex:
    for o in ex.map(t,[f'{x}.eminwon.seoul.kr' for x in g]):print('T',*o,flush=True)
