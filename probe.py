import re,requests,json
s=requests.Session();s.headers['User-Agent']='Mozilla/5.0 (redev-map; personal research)'
B='https://urban.seoul.go.kr'
t=s.get(B+'/content/js/PMNU4030100001.js',timeout=30).text
x=s.get(B+'/static/script/commonNew.js',timeout=30).text;k=x.find('fnAjaxSubmit');print('AJ',x[k-50:k+2500].replace('\n',' ').replace('\t',''));c=s.get(B+'/static/script/csrf.js',timeout=30).text;print('CS',c[:1800].replace('\n',' ').replace('\t',''))
i=t.find('"onRowClick"');print('ROW',t[i:i+3500].replace('\n',' ').replace('\t',''))
h=s.get(B+'/view/html/PMNU4030100001',timeout=30).text
m=re.search(r'csrf_value\W+content=.([^"]+)',h);print('TOK',bool(m),re.findall(r'<meta[^>]*csrf[^>]*>',h)[:3]);tok=m[1] if m else ''
s.headers.update({'X-CSRF-TOKEN':tok,'Content-Type':'application/json; charset=UTF-8','X-Requested-With':'XMLHttpRequest','Referer':B+'/view/html/PMNU4030100001'})

import itertools
base=dict(pageNo=1,pageSize=5,keywordList=['정비계획'],pubSiteCode='',organCode='',bgnDate='',endDate='',srchType='title',noticeCode='')
def go(tag,q,**k):
    r=s.post(B+'/ntfc/getNtfcList.json',data=json.dumps(q),timeout=60,**k);print('T',tag,r.status_code,r.text[:300].replace('\n',' '))
go('기본',base)
go('_csrf 헤더',base,headers={'_csrf':tok})
go('_csrf 쿼리',base,params={'_csrf':tok})
go('본문',{**base,'_csrf':tok})
go('날짜',{**base,'noticeBgnDt':'2025-01-01','noticeEndDt':'2026-12-29'})
for f in ('all','common','commonNew'):
    x=s.get(B+f'/static/script/{f}.js',timeout=30).text
    for m in re.finditer('fnAjaxSubmit *=|function fnAjaxSubmit',x): print('AJDEF',f,re.sub(r'\s+',' ',x[m.start():m.start()+1800]))
