import requests,re
S=requests.Session();S.headers['User-Agent']='Mozilla/5.0 (redev-map personal research)'
B='https://cleanup.seoul.go.kr'
def g(u):
    try:
        r=S.get(B+u,timeout=40);r.encoding=r.apparent_encoding if 'charset' not in r.headers.get('content-type','') else r.encoding
        print('RESP',u,r.status_code,len(r.text),flush=True);return r.text
    except Exception as e: print('RESP',u,repr(e)[:200]);return ''
print('RESP',g('/robots.txt')[:400].replace('\n',' | '))
t=g('/cleanup/bsnssttus/lscrMainIndx.do?cpage=1&pageSize=100')
i=t.find('개포주공');print('RESP',re.sub(r'\s+',' ',t[i-600:i+1800]))
print('RESP rows',len(set(re.findall(r'\d{12}[A-Za-z]\d\d',t))),sorted(set(re.findall(r'\d{12}[A-Za-z]\d\d',t)))[:5])
t=g('/cafe/mastr-cleanup-bsnsSumry/execute.do?cafeId=710900000178R73&stepSeCode=103&div=sumry')
i=t.find('소유자 수');print('RESP',re.sub(r'\s+',' ',t[i-1500:i+400]))
