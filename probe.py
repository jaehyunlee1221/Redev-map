import re,requests,json
s=requests.Session();s.headers['User-Agent']='Mozilla/5.0 (redev-map; personal research)'
B='https://urban.seoul.go.kr'
t=s.get(B+'/content/js/PMNU4030100001.js',timeout=30).text
x=s.get(B+'/static/script/commonNew.js',timeout=30).text;k=x.find('fnAjaxSubmit');print('AJ',x[k-50:k+2500].replace('\n',' ').replace('\t',''));c=s.get(B+'/static/script/csrf.js',timeout=30).text;print('CS',c[:1800].replace('\n',' ').replace('\t',''))
i=t.find('"onRowClick"');print('ROW',t[i:i+3500].replace('\n',' ').replace('\t',''))
h=s.get(B+'/view/html/PMNU4030100001',timeout=30).text
m=re.search(r'csrf_value\W+content=.([^"]+)',h);print('TOK',bool(m),re.findall(r'<meta[^>]*csrf[^>]*>',h)[:3]);tok=m[1] if m else ''
s.headers.update({'X-CSRF-TOKEN':tok,'Content-Type':'application/json; charset=UTF-8','X-Requested-With':'XMLHttpRequest','Referer':B+'/view/html/PMNU4030100001'})
for kw in ('정비계획','정비구역','재건축','재개발'):
    q=dict(pageNo=1,pageSize=15,keywordList=[kw],pubSiteCode='',organCode='',bgnDate='2023-01-01',endDate='2026-12-29',noticeBgnDt='2023-01-01',noticeEndDt='2026-12-29',srchType='title',noticeCode='')
    r=s.post(B+'/ntfc/getNtfcList.json',data=json.dumps(q),timeout=60);print('Q',kw,r.status_code,r.headers.get('content-type'),r.text[:300])
    if 'json' in r.headers.get('content-type',''):
        C=r.json()['content']
        for v in C[:6]: print('  ',v['noticeCode'],v['noticeDate'],v['noticeNo'],v['title'],len(v.get('content') or ''))
        if kw=='정비계획': print('ONE',json.dumps(C[0],ensure_ascii=False)[:1800])
