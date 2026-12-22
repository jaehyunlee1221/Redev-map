import os, requests, json, collections
from concurrent.futures import ThreadPoolExecutor as T
U='https://apis.data.go.kr/1613000/BldRgstHubService/getBrHsprcInfo'
def q(n=100,pg=1,**p):
    for i in range(5):
        try:
            b=requests.get(U,params=dict(serviceKey=os.environ['K'],_type='json',numOfRows=n,pageNo=pg,sigunguCd='11170',bjdongCd='11900',**p),timeout=60).json()['response']['body']
            it=(b.get('items') or {}); it=it.get('item',[]) if isinstance(it,dict) else []
            return int(b['totalCount']), it if isinstance(it,list) else [it]
        except Exception as e: x=repr(e)[:80]
    return -1,[]
for k in (dict(platGbCd='0',bun='0003',ji='0003'),dict(bun='0003',ji='0003'),dict(platGbCd='0',bun='0003')):
    n,i=q(**k); print('getBr',k,n,len(i))
n,_=q(); 
with T(10) as ex: R=list(ex.map(lambda p:q(pg=p)[1],range(1,n//100+2)))
R=[x for r in R for x in r]
print('getBr rows',n,len(R)); lots=collections.defaultdict(set)
pk=collections.defaultdict(dict)
for x in R:
    pk[x['mgmBldrgstPk']][str(x['stdDay'])[:4]]=x['hsprc']; lots[(x['bun'],x['ji'])].add(str(x['stdDay'])[:4])
print('getBr lots',len(lots),'units',len(pk),'latest per unit',collections.Counter(max(v) for v in pk.values()).most_common(12))
print('getBr years',sorted(collections.Counter(str(x['stdDay'])[:4] for x in R).items()))
print('getBr sample lots',sorted(lots)[:40], ('0005','0477') in lots, ('0127','0012') in lots)
