import os,re,json,time,requests,collections
from concurrent.futures import ThreadPoolExecutor
K=os.environ.get('SEOUL_API_KEY','');S='vBigJtrHsrgst'
def pg(a):
    e=''
    for t in range(4):
        try:
            j=requests.get(f'http://openapi.seoul.go.kr:8088/{K}/json/{S}/{a}/{a+999}/',timeout=60).json()
            if S in j: return j[S]['list_total_count'],j[S]['row']
            e=str(j)[:150]
        except Exception as x: e=type(x).__name__
        time.sleep(3)
    print('실패',a,e.replace(K,'*'));return 0,[]
t0=time.time();n,r=pg(1);R=list(r);print('key?',n)
with ThreadPoolExecutor(6) as ex:
    for _,x in ex.map(pg,range(1001,n+1,1000)): R+=x
print('받음',len(R),round(time.time()-t0),'초')
print('승인연도',sorted(collections.Counter(str(x['APRV_YMD'])[:4] for x in R).items())[-14:])
print('구분',collections.Counter(x['STRCT_CD_NM'] for x in R).most_common(20)); print('지목',collections.Counter(x['USG_CD_NM'] for x in R).most_common(5))
print('구',collections.Counter(x['SGG_CD_NM'] for x in R).most_common(30))
f=lambda v: float(v or 0)
def s(x): return [x['PLAT_PLC'][6:],x['BLDG_NM'],x['STRCT_CD_NM'],f(x['GFA']),f(x['TOL_HH_CNT']),x['MBLD_CNT'],x['APRV_YMD'],x['BGNCST_YMD'],x['USE_INSP_YMD'],x['HSRG_SN']]
B=[s(x) for x in R if f(x['GFA'])>=5000 or f(x['TOL_HH_CNT'])>=50 or '리모델링' in str(x['BLDG_NM'])]
print('큰 것',len(B))
for k in ('문정동 104','반포동 46','답십리동 464-1','잠원동 59-12','목동 327','청담동 134-38','광장동 145','이촌동 301-160','둔촌동 30','오금동 165','자양동 579','행당동 346'):
    L=[s(x) for x in R if re.search(re.escape(k)+r'(\s|$|번지)',x['PLAT_PLC'])];L.sort(key=lambda z:(-z[3],str(z[6])));print('##',k,len(L),L[:5])
print('RM',[b for b in B if '리모델링' in str(b[1])][:40])
D=[[b[0],b[1],round(b[3]),int(b[4]),b[6],b[7],b[8],b[9]] for b in B if b[3]>=5000 and str(b[6])>='2005']
for a in range(0,len(D),60): print('JSON',json.dumps(D[a:a+60],ensure_ascii=False,separators=(',',':')))
