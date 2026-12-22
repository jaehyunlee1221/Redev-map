import os, requests
K=os.environ['K']
for sv,op in (('RTMSDataSvcSilvTrade','getRTMSDataSvcSilvTrade'),('RTMSDataSvcSHTrade','getRTMSDataSvcSHTrade'),('RTMSDataSvcNrgTrade','getRTMSDataSvcNrgTrade')):
    for ym in ('202610','202505'):
        try:
            r=requests.get(f'https://apis.data.go.kr/1613000/{sv}/{op}',params=dict(serviceKey=K,LAWD_CD='11230',DEAL_YMD=ym,numOfRows=5,pageNo=1),timeout=60)
            print('RESP',op,ym,r.status_code,r.text[:1500].replace('\n',' '))
        except Exception as e: print('RESP',op,type(e).__name__)
