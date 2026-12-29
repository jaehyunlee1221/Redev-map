import re,requests
s=requests.Session();s.headers['User-Agent']='Mozilla/5.0 (redev-map; personal research)'
B='https://urban.seoul.go.kr'
for j in ('/content/js/PMNU4030100001.js','/static/script/csrf.js'):
    t=s.get(B+j,timeout=30).text;print('LEN',j,len(t));print(t[:16000])
