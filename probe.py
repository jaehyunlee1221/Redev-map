import requests,re
S=requests.Session();S.headers['User-Agent']='Mozilla/5.0 (redev-map personal research)'
B='https://cleanup.seoul.go.kr'
def g(u):
    try:
        r=S.get(B+u,timeout=40);print('RESP',u,r.status_code,r.url,len(r.text),flush=True);return r.text
    except Exception as e: print('RESP',u,repr(e)[:200]);return ''
t=g('/cleanup/bsnssttus/lscrMainIndx.do?cpage=1&pageSize=100')
for s in re.findall(r'<script[^>]+src="([^"]+)"',t)[:30]:
    j=g(s) if s.startswith('/') else ''
    i=j.find('cafeOpenPopup')
    if i>=0: print('RESP JS',re.sub(r'\s+',' ',j[i:i+700]))
i=t.find('function cafeOpenPopup');print('RESP INL',re.sub(r'\s+',' ',t[i:i+600]) if i>=0 else 'none')
ids=re.findall(r"cafeOpenPopup\('([^']+)'\)",t);print('RESP ids',len(ids),ids[:12])
for x in ids[3:6]:
    a=g('/cafe/'+x);print('RESP cafe',x,re.sub(r'\s+',' ',a[:500]),sorted(set(re.findall(r'cafeId=([^&"\']+)',a)))[:3],re.findall(r'[^"\']*bsnsSumry[^"\']*',a)[:3])
    b=g(f'/cafe/mastr-cleanup-bsnsSumry/execute.do?cafeId={x}&stepSeCode=103&div=sumry')
    c=re.sub(r'<[^>]+>|\s+',' ',b);i=c.find('소유자 수');print('RESP sum',re.sub(' +',' ',c[i-500:i+120]) if i>=0 else 'none')
