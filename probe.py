import os,re,json,requests
K=os.environ.get('SEOUL_API_KEY','');print('key?',len(K))
for i in range(22412,22423):
    for t in 'AS':
        try:
            r=requests.get(f'https://data.seoul.go.kr/dataList/OA-{i}/{t}/1/datasetView.do',timeout=30);x=r.text
            ti=re.search(r'<title>(.*?)</title>',x,re.S);sv=set(re.findall(r'(?:json|xml)/([A-Za-z]\w+)/\d',x))|set(re.findall(r'(?:serviceNm|srvNm|SERVICE)\W+([A-Za-z]\w{5,})',x))
            print(i,t,r.status_code,ti and ti.group(1).strip()[:60],sv)
            if sv: break
        except Exception as e: print(i,t,type(e).__name__)
    for s in sv:
        if not K: break
        try:
            q=requests.get(f'http://openapi.seoul.go.kr:8088/{K}/json/{s}/1/2/',timeout=40).text.replace(K,'***');print('  ',s,q[:2500])
        except Exception as e: print('  ',s,type(e).__name__)
