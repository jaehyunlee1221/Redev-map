import json,requests,re
from pipeline import gosi
gosi.main()
D=json.load(open(gosi.RAW/'gosi.json'))
t=next((r for r in D.get('광진구',{}).get('n',[]) if '우성1' in r[1]),None)
if t:
    x=gosi.decode(requests.get(gosi.url('광진구',t[3]),headers=gosi.H,timeout=30).content);x=re.sub(r'<script.*?</script>|<style.*?</style>','',x,flags=re.S);print('JY',re.sub(r'\s+',' ',re.sub('<[^>]+>',' ',x))[:1500])
print('JSON',json.dumps(D,ensure_ascii=False))
