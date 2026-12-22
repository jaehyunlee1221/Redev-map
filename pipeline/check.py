"""배포 전 점검: 빠지거나 텅 빈 파일이 있으면 실패 → 배포를 멈추고 지난번 지도를 그대로 둠
  python -m pipeline.check"""
import json, sys
from .common import OUT


def problems(out=OUT):
    bad = []
    def js(name, pick):
        try: return pick(json.loads((out / name).read_text(encoding='utf-8')))
        except Exception as e: bad.append(f'{name}: {type(e).__name__}'); return None
    tiles = out / 'parcels.pmtiles'
    if not tiles.exists() or tiles.stat().st_size < 1_000_000: bad.append('parcels.pmtiles: 필지 타일이 없거나 너무 작음')
    ds = js('dongs.geojson', lambda d: [f['properties'] for f in d['features']])
    if ds is not None:
        empty = sum(1 for p in ds if not p.get('nb'))
        if not ds or empty > 0.1 * len(ds): bad.append(f'dongs.geojson: 건물 정보 없는 동 {empty}/{len(ds)}')
    for name, key, least in (('zones.geojson', 'features', 1500), ('zonepoly.geojson', 'features', 300), ('zvalue.json', 'z', 500), ('zinvest.json', 'z', 200), ('zscore.json', 'z', 100)):
        n = js(name, lambda d: len(d[key]))
        if n is not None and n < least: bad.append(f'{name}: {n}건뿐 (최소 {least})')
    js('version.json', lambda d: d['v'])
    return bad


if __name__ == '__main__':
    b = problems()
    if b: sys.exit('배포 중단 (지난번 지도 유지)\n' + '\n'.join(b))
    print('배포 전 점검 통과')
