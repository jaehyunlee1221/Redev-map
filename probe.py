import re,requests,json
s=requests.Session();s.headers['User-Agent']='Mozilla/5.0 (redev-map; personal research)'
B='https://urban.seoul.go.kr'
t=s.get(B+'/content/js/PMNU4030100001.js',timeout=30).text
i=t.find('"onRowClick"');print('ROW',t[i:i+3500].replace('\n',' ').replace('\t',''))
h=s.get(B+'/view/html/PMNU4030100001',timeout=30).text
tok=re.search(r'csrf_value" content="([^"]+)',h)[1]
s.headers.update({'X-CSRF-TOKEN':tok,'Content-Type':'application/json; charset=UTF-8','X-Requested-With':'XMLHttpRequest','Referer':B+'/view/html/PMNU4030100001'})
for kw in ('정비계획','정비구역','재건축','재개발'):
    q=dict(pageNo=1,pageSize=15,keywordList=[kw],pubSiteCode='',organCode='',bgnDate='2023-01-01',endDate='2026-12-29',noticeBgnDt='2023-01-01',noticeEndDt='2026-12-29',srchType='title',noticeCode='')
    r=s.post(B+'/ntfc/getNtfcList.json',data=json.dumps(q),timeout=60);print('Q',kw,r.status_code,r.text[:200] if r.status_code!=200 else r.json().get('totalElements'))
    if r.ok:
        C=r.json()['content']
        for v in C[:6]: print('  ',v['noticeCode'],v['noticeDate'],v['noticeNo'],v['title'],len(v.get('content') or ''))
        if kw=='정비계획': print('ONE',json.dumps(C[0],ensure_ascii=False)[:1800])
