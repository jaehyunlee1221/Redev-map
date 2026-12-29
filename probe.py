import re,requests
s=requests.Session();s.headers['User-Agent']='Mozilla/5.0 (redev-map; personal research)'
B='https://urban.seoul.go.kr'
r=s.get(B+'/robots.txt',timeout=30);print('robots',r.status_code,r.text[:80].replace('\n',' '))
x=s.get(B+'/view/html/PMNU4030100001',timeout=30);print(x.status_code,len(x.text))
js=re.findall(r'src="([^"]+\.js[^"]*)"',x.text);print(js)
for m in re.finditer(r'(?:url|URL)\s*[:=]\s*["\'`]([^"\'`]+)',x.text): print('H',m[1])
i=x.text.find('ajax');print(x.text[max(0,i-200):i+1500])
for j in js:
    if 'jquery' in j or 'swiper' in j or j.startswith('http') and 'urban' not in j: continue
    t=s.get(B+j if j.startswith('/') else j,timeout=30).text
    for m in re.finditer(r'["\'`](/[A-Za-z0-9_/.]*(?:[nN]tfc|Archive|[Ll]ist|\.json)[A-Za-z0-9_/.]*)["\'`]',t): print('J',j[-40:],m[1])
