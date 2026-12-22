"""지난번 배포와 비교해 바뀐 구역 목록 → site/data/changes.json, 다음 비교용 상태 → data/raw/state.json (배포 전 점검을 통과한 뒤 tools/store.sh save-state)
  종류: 단계(단계 변경) · 신규(새로 나타난 사업) · 빠짐(목록에서 사라짐: 준공·해제·통합 등) · 해제(해제 고시)
  python -m pipeline.changes"""
import json, datetime
from .common import OUT, RAW

KEEP = 400


def key(p): return '|'.join(str(p.get(k) or '') for k in ('gu', 'c', 'n'))


def snapshot(feats):
    return {key(f['properties']): [f['properties'].get('s') or '', f['properties'].get('si', -1), *f['geometry']['coordinates'], int(bool(f['properties'].get('bx')))] for f in feats}


def diff(old, new, today):
    out = []
    add = lambda t, k, v, **x: out.append(dict(d=today, t=t, gu=k.split('|')[0], c=k.split('|')[1], n=k.split('|', 2)[2], x=v[2], y=v[3], **x))
    for k, v in new.items():
        if k not in old: add('신규', k, v, to=v[0])
        elif old[k][0] != v[0]: add('단계', k, v, fr=old[k][0], to=v[0], up=int(v[1] > old[k][1]), bx=int(v[4] and not old[k][4]))
    for k, v in old.items():
        if k not in new: add('빠짐', k, v, fr=v[0])
    return out


def main():
    today = str(datetime.date.today())
    zs = snapshot(json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features'])
    rel = {f"{r.get('gu') or ''}|해제|{r['n']}": ['해제', -1, r.get('x'), r.get('y'), 0] for r in
           (json.loads((RAW / 'released.json').read_text(encoding='utf-8')) if (RAW / 'released.json').exists() else [])}
    sp = RAW / 'state.json'
    st = json.loads(sp.read_text(encoding='utf-8')) if sp.exists() else None
    log = st['log'] if st else []
    if st and (len(zs) < 0.9 * len(st['z']) or len(rel) < 0.9 * len(st['rel'])):  # 출처 장애로 구역이 뭉텅이로 빠지면 비교하지 않고 지난 상태 유지
        print(f"구역 {len(st['z'])}→{len(zs)}, 해제 {len(st['rel'])}→{len(rel)}: 자료가 덜 받아진 것으로 보고 비교 생략", flush=True)
        zs, rel = st['z'], st['rel']
    elif st:
        new = diff(st['z'], zs, today)
        new += [dict(d=today, t='해제', gu=k.split('|')[0], c='', n=k.split('|', 2)[2], x=v[2], y=v[3]) for k, v in rel.items() if k not in st['rel']]
        log = (new + log)[:KEEP]
        print(f'바뀐 구역 {len(new)}건: ' + ' / '.join(f"{c['t']} {c['n']} {c.get('fr', '')}→{c.get('to', '')}" for c in new[:20]), flush=True)
    else: print('첫 실행 → 기준만 저장, 다음 실행부터 비교', flush=True)
    sp.write_text(json.dumps(dict(z=zs, rel=rel, log=log, since=(st or {}).get('since') or today), ensure_ascii=False), encoding='utf-8')
    (OUT / 'changes.json').write_text(json.dumps(dict(asof=today, since=(st or {}).get('since') or today, log=log), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


if __name__ == '__main__':
    main()
