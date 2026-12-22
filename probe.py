from pipeline.cleanup import collect
from pipeline.common import RAW
import gzip,base64
collect(12)
b=base64.b64encode(gzip.compress((RAW/'cleanup.json').read_bytes(),9)).decode()
for i in range(0,len(b),4000): print('RESPD',b[i:i+4000])
