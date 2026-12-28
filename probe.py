import requests,re
from concurrent.futures import ThreadPoolExecutor
H={'User-Agent':'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'}
P='/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do'
def dec(b):return max((b.decode(e,'ignore') for e in('utf-8','euc-kr')),key=lambda z:len(re.findall('공고|고시|검색|번호',z)))
def em(h):
    s='http' if 'dongjak' in h else 'https';o=[h]
    for enc in ('utf-8','euc-kr'):
        try:
            d=dict(pageIndex='1',jndinm='OfrNotAncmtEJB',context='NTIS',method='selectListOfrNotAncmt',methodnm='selectListOfrNotAncmtHomepage',homepage_pbs_yn='Y',subCheck='Y',ofr_pageSize='50',not_ancmt_se_code='01,02,03,04,05,06,07',title='',cha_dep_code_nm='',initValue='N',countYn='Y',list_gubun='A',not_ancmt_sj='리모델링',not_ancmt_cn='',dept_nm='',cgg_code='',yyyy='',not_ancmt_reg_no='',Key='B_Subject',temp='리모델링')
            r=requests.post(f'{s}://{h}{P}',data={k:v.encode(enc) for k,v in d.items()},headers=H,timeout=40)
            t=dec(r.content);t=re.sub(r'<script.*?</script>|<style.*?</style>|<!--.*?-->','',t,flags=re.S)
            rows=[re.sub(r'\s+',' ',re.sub('<[^>]+>',' ',x)).strip() for x in re.findall(r'<tr.*?</tr>',t,flags=re.S)]
            hit=[x for x in rows if '리모델링' in x and len(x)<400]
            o.append((enc,r.status_code,len(r.content),len(rows),len(hit)));o+=['   '+x[:170] for x in hit[:40]]
            if hit:break
        except Exception as e:o.append((enc,repr(e)[:80]))
    return o
with ThreadPoolExecutor(5) as ex:
    for o in ex.map(em,[f'eminwon.{g}.go.kr' for g in 'jungnang gangbuk ep sdm mapo guro dongjak gwanak seocho'.split()]+['eminwon.junggu.seoul.kr']):
        for x in o:print('EM',x,flush=True)
