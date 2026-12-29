import re,requests,json,time
s=requests.Session();s.headers['User-Agent']='Mozilla/5.0 (redev-map; personal research)'
B='https://urban.seoul.go.kr'
h=s.get(B+'/view/html/PMNU4030100001',timeout=30).text
s.headers.update({'X-CSRF-TOKEN':re.search(r'csrf_value" content="([^"]+)',h)[1],'Content-Type':'application/json; charset=UTF-8','X-Requested-With':'XMLHttpRequest','Referer':B+'/view/html/PMNU4030100001'})
def post(u,q):
    r=s.post(B+u,data=json.dumps(q),timeout=60);r.encoding='utf-8'
    try:return r.json()
    except Exception:print('ERR',u,q,r.text[:100])
base=dict(pubSiteCode='',organCode='',bgnDate='',endDate='',srchType='title',noticeCode='')
G={}
for kw in ('정비계획','정비구역'):
    for p in range(1,60):
        j=post('/ntfc/getNtfcList.json',{**base,'pageNo':p,'pageSize':15,'keywordList':[kw]})
        if not j: break
        C=j['content']
        if p==1: print('Q',kw,j.get('totalElements'),[c['noticeDate'] for c in C[:4]])
        for v in C: G[v['noticeCode']]=v
        time.sleep(.4)
        if not C or all(str(c['noticeDate'])[:4]<'2023' and not str(c['noticeDate']).isdigit() for c in C): break
        if str(C[-1]['noticeDate']).isdigit() and C[-1]['noticeDate']<1672531200000: break
    print('쪽',p,len(G))
v=next(iter(G.values()));print('ONE',json.dumps({k:x for k,x in v.items() if x not in(None,'',False,[])},ensure_ascii=False)[:1500])
d=post('/ntfc/getNtfcDt.json',dict(noticeCode=v['noticeCode'],statusCode=v.get('noticeStatus')))
print('DT',json.dumps({k:x for k,x in d.items() if x not in(None,'',False,[]) and k!='content'},ensure_ascii=False)[:2500])
for v in G.values(): print('L',v['noticeCode'],v['noticeDate'],v['noticeNo'],(v.get('organ')or{}).get('insttName'),v['title'])
