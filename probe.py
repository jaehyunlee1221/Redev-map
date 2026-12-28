import requests,re,os,urllib.parse as U
from concurrent.futures import ThreadPoolExecutor
G='jongno yongsan sd gwangjin ddm jungnang seongbuk sb gangbuk dobong nowon ep sdm mapo yangcheon gangseo guro geumcheon ydp dongjak gwanak seocho gangnam songpa gangdong'.split()
H={'User-Agent':'Mozilla/5.0 (Redev-map personal research; weekly)'}
D=[f'eminwon.{g}.go.kr' for g in G]+['eminwon.junggu.seoul.kr','eminwon.junggu.seoul.go.kr']
def one(h):
    o=[h]
    for s in ('https','http'):
        try:
            r=requests.get(f'{s}://{h}/robots.txt',headers=H,timeout=15,verify=True);o.append(('robots',s,r.status_code,re.sub(r'\s+',' ',r.text)[:120] if 'text/plain' in r.headers.get('content-type','') else r.headers.get('content-type')))
            q='method=selectListOfrNotAncmt&methodnm=selectListOfrNotAncmtHomepage&homepage_pbs_yn=Y&subCheck=Y&ofr_pageSize=50&not_ancmt_se_code=01,02,03,04,05,06&title=&initValue=N&countYn=Y&list_gubun=A&Key=B_Subject&temp='+U.quote('리모델링'.encode('euc-kr'))+'&not_ancmt_sj='+U.quote('리모델링'.encode('euc-kr'))
            if 'Disallow: /' in r.text and 'Allow' not in r.text and r.status_code==200 and re.search(r'Disallow:\s*/\s*($|\n)',r.text): o.append('ROBOTS차단');break
            r=requests.get(f'{s}://{h}/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?'+q,headers=H,timeout=25)
            r.encoding=r.apparent_encoding if 'charset' not in r.headers.get('content-type','') else r.encoding
            t=re.sub(r'<script.*?</script>|<style.*?</style>','',r.text,flags=re.S);t=re.sub(r'\s+',' ',re.sub('<[^>]+>',' ',t))
            o.append((s,r.status_code,len(r.text),'리모델링' in t,[t[max(0,m.start()-60):m.end()+50] for m in re.finditer('리모델링',t)][:4] or t[:200]));break
        except Exception as e:o.append((s,type(e).__name__,str(e)[:90]))
    return o
with ThreadPoolExecutor(8) as ex:
    for o in ex.map(one,D):print(*o,flush=True)
k=os.environ.get('K','')
for op in ('getHpBasisOulnInfo','getHpDongOulnInfo'):
    try:
        r=requests.get(f'https://apis.data.go.kr/1613000/HsPmsHubService/{op}',params=dict(serviceKey=k,sigunguCd='11440',bjdongCd='12400',numOfRows=5,_type='json'),timeout=30);print(op,r.status_code,r.text[:700].replace(k,'*') if k else r.text[:500])
    except Exception as e:print(op,type(e).__name__)
