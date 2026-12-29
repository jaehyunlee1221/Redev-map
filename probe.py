import re,requests,json,time,os,gzip,threading
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
import fitz
fitz.TOOLS.mupdf_display_errors(False)
s=requests.Session();s.headers['User-Agent']='Mozilla/5.0 (redev-map; personal research)'
B='https://urban.seoul.go.kr';os.makedirs('out',exist_ok=True)
h=s.get(B+'/view/html/PMNU4030100001',timeout=30).text
s.headers.update({'X-CSRF-TOKEN':re.search(r'csrf_value" content="([^"]+)',h)[1],'Content-Type':'application/json; charset=UTF-8','X-Requested-With':'XMLHttpRequest','Referer':B+'/view/html/PMNU4030100001'})
def post(u,q):
    for _ in range(3):
        try:
            r=s.post(B+u,data=json.dumps(q),timeout=60);r.encoding='utf-8';return r.json()
        except Exception as e: err=str(e)[:80];time.sleep(3)
    print('ERR',u,err)
base=dict(pubSiteCode='',organCode='',bgnDate='',endDate='',srchType='title',noticeCode='')
G={}
for kw in ('정비계획','정비구역'):
    for p in range(1,70):
        j=post('/ntfc/getNtfcList.json',{**base,'pageNo':p,'pageSize':15,'keywordList':[kw]})
        if not j or not j['content']: break
        for v in j['content']: G[v['noticeCode']]=v
        time.sleep(.3)
        if j['content'][-1]['noticeDate'][:4]<'2022': break
L=[v for v in G.values() if v['noticeDate'][:4]>='2022'];print('목록',len(L),flush=True)
out=[];seen=0
def one(v):
    r=dict(c=v['noticeCode'],d=v['noticeDate'][:10],no=v['noticeNo'],o=(v.get('organ')or{}).get('insttName'),t=v['title'])
    d=post('/ntfc/getNtfcDt.json',dict(noticeCode=v['noticeCode'],statusCode=v.get('noticeStatus'))) or {}
    im=d.get('tnNtfcImage') or {};r['f']=im.get('aImageName');r['p']=im.get('aImagePath');r['ic']=im.get('aImageCode')
    if not r['f']: r['e']='파일 없음';return r
    cand=[f"{B}/{(r['p'] or '').strip('/')}/{quote(r['f'])}",f"{B}/{(r['p'] or '').strip('/')}/{v['noticeCode']}/{quote(r['f'])}"]
    for u in cand:
        for _ in range(2):
            try:
                x=s.get(u,timeout=120)
                if x.content[:4]==b'%PDF':
                    r['u']=u;r['sz']=len(x.content);D=fitz.open(stream=x.content,filetype='pdf');r['pg']=len(D);T='\n'.join(p.get_text() for p in D);r['n']=len(T)
                    W=[]
                    for m in re.finditer(r'비\s*례\s*율|보\s*정\s*률|분담금\s*추산|추정\s*분담',T):
                        a,b=max(0,m.start()-1500),m.end()+1500
                        if W and a<=W[-1][1]: W[-1][1]=b
                        else: W.append([a,b])
                    r['w']=[T[a:b] for a,b in W][:8]; r['h']=T[:1500]
                    return r
                r['e']=f'{x.status_code} {x.headers.get("content-type")}';break
            except Exception as e: r['e']=type(e).__name__;time.sleep(2)
    return r
t0=time.time()
with ThreadPoolExecutor(3) as ex:
    for i,r in enumerate(ex.map(one,L)):
        out.append(r)
        if i%50==0:
            print(i,round(time.time()-t0),r.get('e'),r.get('n'),r.get('p'),r.get('f'),flush=True);json.dump(out,open('out/n.json','w'),ensure_ascii=False)
json.dump(out,open('out/n.json','w'),ensure_ascii=False)
print('끝',len(out),'읽음',sum(1 for r in out if r.get('u')),'글자 없음',sum(1 for r in out if r.get('u') and r['n']<500),'비례율 등',sum(1 for r in out if r.get('w')))
