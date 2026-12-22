import os, requests, json
U='https://apis.data.go.kr/1613000/'
def q(path, **p):
    for i in range(3):
        try:
            r=requests.get(U+path,params=dict(serviceKey=os.environ['K'],_type='json',numOfRows=3,pageNo=1,**p),timeout=60);t=r.text
            try: b=r.json()['response'];return b['header'].get('resultCode'),b.get('body',{}).get('totalCount'),json.dumps(b.get('body',{}).get('items'),ensure_ascii=False)[:900]
            except Exception: return r.status_code,t[:200]
        except Exception as e: x=type(e).__name__
    return x
S='BldRgstHubService/'
for nm,a in (('자양동',dict(sigunguCd='11215',bjdongCd='10500')),('효창동',dict(sigunguCd='11170',bjdongCd='11900'))):
    for op in ('getBrHsprcInfo','getBrExposPubuseAreaInfo','getBrExposInfo'): print(nm,op,q(S+op,**a),flush=True)
for bun,ji in (('0005','0477'),('0127','0012'),('0005','0207')):
    for op in ('getBrTitleInfo','getBrHsprcInfo','getBrExposPubuseAreaInfo'): print(bun,ji,op,q(S+op,sigunguCd='11170',bjdongCd='11900',platGbCd='0',bun=bun,ji=ji),flush=True)
print('무구분',q(S+'getBrExposPubuseAreaInfo',sigunguCd='11170',bjdongCd='11900',bun='0005',ji='0477'))
