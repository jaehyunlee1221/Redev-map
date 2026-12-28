import json,requests
from pipeline import gosi
gosi.main()
D=json.load(open(gosi.RAW/'gosi.json'))
for g,v in D.items():
    for r in v['n']:
        if any(__import__('re').search(s[0],r[1]) for s in gosi.STEP):print('ROW',g,*r)
r=D.get('서초구',{}).get('n',[])
if r:
    q=requests.get(gosi.url('서초구',r[0][3]),headers=gosi.H,timeout=30);print('DETAIL',q.status_code,r[0][1][:20] in gosi.decode(q.content),gosi.url('서초구',r[0][3]))
print('JSON',json.dumps(D,ensure_ascii=False))
