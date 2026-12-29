import pytest
import json
from pipeline import build, common, fetch, metrics
from pipeline.metrics import agg_bldgs, agg_owners, is_old, pnu_of, YEAR

sq = lambda x, y, s=0.0003: {'type': 'Polygon', 'coordinates': [[[x, y], [x + s, y], [x + s, y + s], [x, y + s], [x, y]]]}
B = lambda bun, y, st='철근콘크리트구조', **k: {**dict(sigunguCd='99999', bjdongCd='10100', platGbCd='0', bun=bun, ji='0000',
                                                 useAprDay=y, strctCdNm=st, mainAtchGbCd='0', totArea='100'), **k}


def test_old_rules():
    assert is_old(B('1', f'{YEAR-30}0101')) and not is_old(B('1', f'{YEAR-29}0101'))
    assert is_old(B('1', f'{YEAR-20}0101', '벽돌구조'))           # 비RC 20년
    assert is_old(B('1', '')) is None and is_old(B('1', '0000')) is None
    assert pnu_of(B('12', '')) == '9999910100100120000'


def test_owner_estimate():
    rows = [dict(pnu='x', cnrsPsnSn='1', cnrsPsnCo='2', posesnSeCodeNm='개인', lndpclAr='80', lndcgrCodeNm='대'),
            dict(pnu='x', cnrsPsnSn='2', cnrsPsnCo='2', posesnSeCodeNm='개인'),
            dict(pnu='x', cnrsPsnSn='1', buldDongNm='A', buldHoNm='101', posesnSeCodeNm='개인'),
            dict(pnu='x', cnrsPsnSn='1', posesnSeCodeNm='국유지')]
    o = agg_owners(rows)
    assert (o['ol'], o['oh'], o['pub']) == (2, 3, 0)               # 공유 대표1 + 101호 / 공유 2 + 101호
    assert agg_owners([dict(posesnSeCodeNm='시·도유지')])['pub'] == 1
    assert agg_owners([]) is None


def test_bldg_agg():
    a = agg_bldgs([B('1', '19800101'), B('1', '', hoCnt='8', regstrGbCdNm='집합'), B('1', f'{YEAR-1}0101', hhldCnt='4'),
                   B('1', '19700101', mainAtchGbCd='1')])
    assert (a['nb'], a['no'], a['nu'], a['nn'], a['ho'], a['hh'], a['y0']) == (3, 1, 1, 1, 8, 4, 1980)


def test_end_to_end(tmp_path, monkeypatch):
    """PC 수집(vworld) → GitHub 수집(bldgs) → build. API는 가짜 응답으로 대체"""
    raw, seed, out = tmp_path / 'raw', tmp_path / 'seed', tmp_path / 'out'
    for m in (common, fetch): monkeypatch.setattr(m, 'RAW', raw); monkeypatch.setattr(m, 'SEED', seed)
    monkeypatch.setattr(build, 'OUT', out); monkeypatch.setattr(build, 'SEED', seed)
    F = lambda g, **p: dict(type='Feature', geometry=g, properties=p)
    layers = {'LT_C_ADEMD_INFO': [F(sq(127, 37.5, 0.01), emd_cd='99999101', full_nm='테스트동', emd_kor_nm='테스트동', x='버림'),
                                  F(sq(128, 37.5, 0.01), emd_cd='88888101')],                       # 다른 구 → 제외
              'LP_PA_CBND_BUBUN': [F(sq(127.001 + i * 0.001, 37.501), pnu=f'99999101001{i:04d}0000', jibun=f'{i}대', bonbun='x')
                                   for i in (1, 2, 3)],
              'LT_C_UQ111': [F(sq(127, 37.5, 0.01), uname='제2종일반주거지역')]}
    monkeypatch.setattr(fetch, 'vw', lambda layer, **k: layers[layer])
    LU = [dict(pnu='9999910100100010000', prposAreaDstrcCode='UQA122', prposAreaDstrcCodeNm='제2종일반주거지역', cnflcAt='1'),
          dict(pnu='9999910100100010000', prposAreaDstrcCode='UBA100', prposAreaDstrcCodeNm='정비구역', cnflcAt='1')]
    LPR = lambda y: [dict(pnu='9999910100100010000', pblntfPclnd=str(1000 * int(y)))]
    monkeypatch.setattr(fetch, 'ned', lambda p, url=fetch.NED, **kw: LU if url == fetch.LU else LPR(kw['stdrYear']) if url == fetch.LP else [
        dict(pnu='9999910100100010000', cnrsPsnSn='1', cnrsPsnCo='2', posesnSeCodeNm='개인', lndpclAr='70', lndcgrCodeNm='대'),
        dict(pnu='9999910100100010000', cnrsPsnSn='2', posesnSeCodeNm='개인')])
    monkeypatch.setattr(fetch, 'bh', lambda s, b: [B('0001', '19800101'), B('0002', '20250101', hoCnt='6', regstrGbCdNm='집합')])

    fetch.main('99999', 'vworld')
    assert sorted(p.name for p in (seed / '99999').iterdir()) == ['9999910100_landuse.json.gz', '9999910100_owners.json.gz', '9999910100_parcels.json.gz',
                                                                  '9999910100_prices.json.gz', '9999910100_zones.json.gz', 'dongs.json.gz']
    pr = common.rd('99999', '9999910100_prices.json')
    assert pr['_y'] == list(fetch.PRICE_YEARS) and pr['9999910100100010000'][1] == 2008000
    lu = common.rd('99999', '9999910100_landuse.json')
    assert lu['9999910100100010000'] == [['UQA122', '1'], ['UBA100', '1']] and lu['_c']['UBA100'] == '정비구역'
    assert not raw.exists()
    own = common.rd('99999', '9999910100_owners.json')
    assert list(own) == ['_v', '9999910100100010000'] and own['9999910100100010000']['oh'] == 2   # 원본 행 아닌 필지별 집계
    assert common.rd('99999', '9999910100_parcels.json')[0]['properties'] == dict(pnu='9999910100100010000', jibun='1대')
    m = (seed / '99999' / 'dongs.json.gz').stat().st_mtime
    fetch.main('99999', 'vworld')                                                                  # 기한 내 → 건너뜀
    assert (seed / '99999' / 'dongs.json.gz').stat().st_mtime == m

    fetch.main('seeded', 'bldgs')
    assert [p.name for p in (raw / '99999').iterdir()] == ['9999910100_bldgs.json']

    build.main('seeded')
    fs = {p['p'][-8:-4]: p for p in json.loads((out / 'p' / '9999910100.json').read_text())}
    nd = [json.loads(l) for l in (out / 'parcels.ndjson').read_text().splitlines()]
    assert len([f for f in nd if 'tippecanoe' not in f]) == 3 and nd[0]['geometry']['type'] == 'Polygon'
    assert fs['0001']['z'] == '제2종일반주거지역' and fs['0001']['no'] == 1 and fs['0001']['ol'] == 1 and fs['0001']['oh'] == 2
    assert 'oe' not in fs['0001']
    assert fs['0002']['ol'] == 6 and fs['0002']['oe'] == 1 and fs['0002']['jm'] == '대'   # 소유정보 없음 → 집합 호수
    assert fs['0003']['nb'] == 0 and 60 < fs['0003']['ar'] < 1000
    assert json.loads((out / 'version.json').read_text())['v']
    dg = json.loads((out / 'dongs.geojson').read_text())['features'][0]['properties']
    assert (dg['n'], dg['nb'], dg['no'], dg['r'], dg['oe']) == ('테스트동', 2, 1, 0.5, 2)


def test_regions():
    assert common.regions('test') == ['11650']
    assert common.regions('seoul+seongnam')[-3:] == ['41131', '41133', '41135'] and len(common.regions('seoul,seongnam')) == 28


def test_owner_real_format():
    """브이월드 실제 응답 형식: 없는 값은 '0000', 집합건물은 agbldgSn·층·호로 구분"""
    R = lambda sn, ag='0000', fl='0000', ho='0000', co='0', se='개인': dict(
        pnu='x', cnrsPsnSn=sn, agbldgSn=ag, buldDongNm='0000', buldFloorNm=fl, buldHoNm=ho, buldRoomNm='0000',
        cnrsPsnCo=co, posesnSeCodeNm=se, lndpclAr='59.97', lndcgrCodeNm='대', pblntfPclnd='11780000', ownshipChgDe='2015-01-05')
    o = agg_owners([R('000001', '0160', '4', '401'), R('000002', '0160', '4', '401'),   # 401호 부부 공동
                    R('000003', '0161', '4', '401'),                                    # 다른 동 건물의 401호
                    R('000004', '0160', '5', '501'), R('000005', se='시,도유지')])
    assert (o['ol'], o['oh'], o['pub'], o['gj'], o['cg']) == (3, 4, 0, 11780000, '2015-01')


def test_paging(monkeypatch):
    """페이지당 건수가 요청보다 적게 와도 끝까지 받음 / 한도 초과면 Stop"""
    pages = {1: ['a'] * 300, 2: ['b'] * 300, 3: ['c'] * 50}
    monkeypatch.setattr(fetch, 'get', lambda url, **p: {'possessions': {'totalCount': '650', 'field': pages[p['pageNo']]}})
    assert len(fetch.ned('1165010600')) == 650
    monkeypatch.setattr(fetch, 'get', lambda url, **p: {'response': {'status': 'ERROR', 'error': {'code': 'OVER_REQUEST_LIMIT'}}})
    try: fetch.vw('LT_C_UQ111'); assert False
    except fetch.Stop: pass


def test_apartment_multi_parcel(monkeypatch):
    """아파트 호별 행의 공유인수(대지 전체 공유자 수)는 무시 / 여러 필지에 걸친 단지는 대표 필지에만 셈"""
    R = lambda pnu, ho, sn='000001', co='48': dict(pnu=pnu, cnrsPsnSn=sn, cnrsPsnCo=co, agbldgSn='0001', buldDongNm='101',
                                                   buldFloorNm='1', buldHoNm=ho, buldRoomNm='0000', posesnSeCodeNm='개인')
    big = [R('A', h) for h in ('101', '102', '103', '104', '105')] + [R('A', '101', '000002')]
    small = [R('B', h) for h in ('101', '102', '103', '104')]
    land = [dict(pnu='C', cnrsPsnSn='1', cnrsPsnCo='3', posesnSeCodeNm='개인')]
    monkeypatch.setattr(fetch, 'ned', lambda p: small + land + big)
    o = fetch.owners('x')
    assert (o['A']['ol'], o['A']['oh']) == (5, 6) and o['B'] == {**o['B'], 'ol': 0, 'oh': 0, 'dp': 'A'}
    assert o['C']['oh'] == 3 and o['_v'] == fetch.VER['owners']


def test_redev_addr():
    from pipeline.redev import parse_addr
    G = ['서초구', '양천구', '중구']
    assert parse_addr('서울특별시 서초구 잠원동 60-3번지 일대', G) == ('서초구', '잠원동', 60, 3)
    assert parse_addr('양천구목동903', G) == ('양천구', '목동', 903, 0)
    assert parse_addr('쌍문2동 81번지', G) == (None, '쌍문동', 81, 0)
    assert parse_addr('중구 충무로1가 24-1', G) == ('중구', '충무로1가', 24, 1)
    assert parse_addr('서초구 방배동 산108-1', G)[2] is None


def test_zone_polys(tmp_path, monkeypatch):
    """토지이용계획 정비구역 필지 → 경계, 정비사업 점과 매칭. 붙은 덩어리에 점이 둘이면 가까운 점으로 나눔"""
    import gzip
    from pipeline import redev
    seed = tmp_path / 'seed'; monkeypatch.setattr(common, 'SEED', seed); monkeypatch.setattr(common, 'RAW', tmp_path / 'raw')
    d = seed / '99999'; d.mkdir(parents=True)
    w = lambda n, x: (d / n).write_bytes(gzip.compress(json.dumps(x).encode()))
    w('dongs.json.gz', [dict(type='Feature', geometry=sq(127, 37.5, 0.01), properties=dict(emd_cd='99999101'))])
    pn = lambda i: f'99999101001{i:04d}0000'
    w('9999910100_parcels.json.gz', [dict(type='Feature', geometry=sq(127.001 + i * 0.0003, 37.501), properties=dict(pnu=pn(i))) for i in range(6)])
    w('9999910100_landuse.json.gz', {'_v': 1, '_c': {'A': '정비구역', 'B': '제2종일반주거지역', 'M': '소규모주택정비 관리지역'},
                                     **{pn(i): [['B', '1'], ['A', '1']] for i in range(4)}, pn(4): [['B', '1'], ['A', '3']], pn(5): [['M', '1']]})
    P = lambda x: dict(type='Feature', geometry=dict(type='Point', coordinates=[x, 37.50115]), properties=dict(n=f'z{x}', s='추진위', si=1, loc='정확'))
    feats = [P(127.00115), P(127.00205), P(127.1)]
    ps = redev.lu_parcels(redev.Locator())
    assert len(ps['정비']) == 4 and len(ps['모아타운']) == 1                # 접합(3)은 제외
    polys, rep = redev.zone_polys(feats, ps['정비'])
    assert sorted(rep) == [0, 1] and len(polys) == 2                      # 4필지 덩어리 하나 → 두 구역으로 나뉨, 먼 점은 매칭 안 됨
    assert round(sum(shape_area(p) for p in polys) / (0.0003 ** 2)) == 4


def shape_area(f):
    from shapely.geometry import shape
    return shape(f['geometry']).area


def test_released():
    from pipeline.released import released, norm
    assert norm('신길6재정비촉진구역 주택재개발') == '신길6' == norm('신길제6구역')

    class L:
        gus = ['영등포구']
        def find(self, gu, a): return ([126.9, 37.5], '정확') if gu == '영등포구' else (None, None)
    row = lambda c, t, n, a='영등포구 신길동 510', s='주택재개발사업구역': dict(RPT_MNG_CD=c, RPT_TYPE=t, RGN_NM=n, PSTN_NM=a, LOGVM='서울특별시',
                                                                           SCLSF=s, AREA_EXS='36266', AREA_CHG='')
    rows = [row('11000AGZ200811270001', '신설', '신길6재정비촉진구역'), row('11000AGZ201710160001', '폐지', '신길6재정비촉진구역'),
            row('11000AGZ201710200001', '폐지', '신길6 재정비촉진구역'),  # 같은 해 중복
            row('11000AGZ201501010001', '폐지', '창신숭인', '종로구 창신동', '주거지형재정비촉진지구'),  # 지구 전체 → 제외
            row('11000AGZ198204260001', '폐지', '옛구역')]  # 2010년 이전 → 제외
    out = released(rows, L())
    assert len(out) == 1 and out[0]['zd'] == '2008-11-27' and out[0]['rd'] == '2017-10-16' and out[0]['ref'] == 2008
    assert out[0]['x'] == 126.9 and out[0]['area'] == 36266 and out[0]['kind'] == '촉진'


def test_locator_split():
    from pipeline.redev import Locator
    L = Locator.__new__(Locator)
    L.dong = {('성동구', '성수동1가'): '1120011400', ('서대문구', '북가좌동'): '1141012000', ('동작구', '상도동'): '1159010200'}
    L.gus = ['서대문구', '성동구', '동작구']
    assert L.split(None, '성동구 성수1가1동 72-10번지') == ('성동구', '1120011400', False, 72, 10)
    assert L.split(None, '서대문구 북가좌동 340-30번지 일대') == ('서대문구', '1141012000', False, 340, 30)
    assert L.split('동작구', '상도4동 산 65번지 일대') == ('동작구', '1159010200', True, 65, 0)


def test_score(tmp_path, monkeypatch):
    import json, random
    from pipeline import score
    random.seed(0)
    cols = [c for c in score.FEATS if c not in ('log_area', 'k_rebuild', 'has_relig', 'has_school')]
    rows = []
    for i in range(260):
        k = 'released' if i < 120 else 'active_c'
        r = {c: random.random() for c in cols}
        r.update(kind=k, id=i, ref=2008, n_bldg=20, area_ha=2, gj_med=3e6, cx=127, cy=37.5, post_hh=0, t='재개발', ty='주택정비형',
                 s='사업시행' if i < 200 else '조합설립')
        if k == 'released': r['units_ref_per_ha'] += 1
        rows.append(r)
    rows += [dict(rows[-1], kind='plus_c', id=900, s='기획완료', psi=-1), dict(rows[-1], kind='plus_c', id=901, s='착공', psi=7),
             dict(rows[-1], id=902, ty='도시정비형'), dict(rows[-1], kind='small_c', id=903, s='조합설립추진중', psi=1)]
    monkeypatch.setattr(score, 'RAW', tmp_path); monkeypatch.setattr(score, 'OUT', tmp_path)
    (tmp_path / 'zone_features.json').write_text(json.dumps(rows))
    score.main()
    z = json.loads((tmp_path / 'zscore.json').read_text())
    assert z['meta']['n_bad'] == 120 and len(z['z']) == 61 and '900' in z['z'] and not {'901', '902', '903'} & set(z['z'])  # 조합설립 이전 + 신통 후보(착공은 제외)
    v = next(iter(z['z'].values()))
    assert 1 <= v['g'] <= 5 and isinstance(v['up'], list)


def test_far():
    from pipeline.build import far
    p = dict(p='x', ar=500, va=150000, pa=40000, vr=249); far(p); assert p['fr'] == 249 and 'pa' not in p  # 아파트: 대장 용적률
    p = dict(p='x', ar=500, va=150000, pa=60000, vr=0); far(p); assert p['fr'] == 250  # 대지면적으로
    p = dict(p='x', ar=500, va=150000, pa=0, vr=0); far(p); assert 'fr' not in p        # 말이 안 되는 값은 표시 안 함
    p = dict(p='x', ar=200, va=300, pa=0, vr=0); far(p); assert p['fr'] == 150          # 일반 필지


def test_plus_si():
    from pipeline.redev import plus_si
    assert [plus_si(s) for s in ('대상지선정', '기획완료', '관리지역고시', '조합설립인가 추진중(연번부여)', '조합설립인가', '사업시행계획인가',
                                  '관리처분계획인가', '착공', '입주', '건축허가')] == [-1, -1, 0, 1, 2, 4, 5, 7, 8, 3]


def test_land_owner_type():
    from pipeline.build import land_type
    from pipeline.metrics import owner_class
    assert land_type('도로', '', 0) == '도로' and land_type('대', '공동주택', 3) == '공동주택' and land_type('대', '', 0) == '나대지'
    assert land_type('대', '제2종근린생활시설', 1) == '근린생활' and land_type('종교용지', '', 0) == '종교' and land_type('대', '교육연구시설', 1) == '학교'
    assert [owner_class(v) for v in ('개인', '법인', '국유지', '시,도유지', '종중', '종교단체', '외국인', '기타단체')] == ['개인', '법인', '국공유', '국공유', '종중', '종교단체', '개인', '기타']


def test_value(tmp_path, monkeypatch):
    import json
    from datetime import date
    from pipeline import value
    y = date.today().year
    (tmp_path / 'rtms' / '11290').mkdir(parents=True)
    ym = f'{y}01' if date.today().month > 1 else f'{y - 1}12'
    rows = [dict(aptNm='새단지', buildYear=str(y - 3), dealAmount='168,000', excluUseAr='84', umdNm='길음동', jibun='1', cdealType='')] * 3 \
         + [dict(aptNm='헌단지', buildYear='1990', dealAmount='80,000', excluUseAr='84', umdNm='길음동', jibun='2', cdealType='')] * 3
    (tmp_path / 'rtms' / '11290' / f'{ym}.json').write_text(json.dumps(rows))
    class L:
        dong = {('성북구', '길음동'): '1129013400'}
        def find(self, gu, a): return ([127.02, 37.60], '정확') if gu == '성북구' else (None, None)
        def split(self, gu, a): return gu, None, False, None, 0
    monkeypatch.setattr(value, 'RAW', tmp_path); monkeypatch.setattr(value, 'OUT', tmp_path); monkeypatch.setattr(value, 'Locator', L)
    (tmp_path / 'zones.geojson').write_text(json.dumps(dict(features=[dict(geometry=dict(coordinates=[127.021, 37.601]), properties={})])))
    value.main()
    z = json.loads((tmp_path / 'zvalue.json').read_text())['z']['0']
    assert z['ppm'] == 2000 and z['v84'] == 168000 and z['comps'][0][0] == '새단지'   # 헌단지(10년 넘음)는 제외


def test_invest_latest_same_size(tmp_path, monkeypatch):
    """매수는 가장 최근 거래가 기본, 전세는 같은 건물·같은 전용(±3㎡) 최근 것, 완공 가치는 같은 평형 최근 거래 중간값"""
    import json
    from datetime import date
    from pipeline import invest, value
    t = date.today()
    ym1, ym2 = (t.year - 1) * 100 + t.month, t.year * 100 + (t.month - 1 if t.month > 1 else 1)
    for kind, rows in {'rh': {ym1: [dict(dealAmount='30,000', excluUseAr='40', landAr='20', umdNm='길음동', jibun='5', cdealType='')],
                              ym2: [dict(dealAmount='35,000', excluUseAr='60', landAr='30', umdNm='길음동', jibun='5', cdealType='', dealDay='3')]},
                       'rhrent': {ym2: [dict(deposit='20,000', monthlyRent='0', excluUseAr='41', umdNm='길음동', jibun='5'),
                                        dict(deposit='25,000', monthlyRent='0', excluUseAr='59', umdNm='길음동', jibun='5')]},
                       'rtms': {ym1: [dict(aptNm='새단지', buildYear=str(t.year - 2), dealAmount='150,000', excluUseAr='84.9', umdNm='길음동', jibun='1', cdealType='')],
                                ym2: [dict(aptNm='새단지', buildYear=str(t.year - 2), dealAmount='160,000', excluUseAr='84.9', umdNm='길음동', jibun='1', cdealType=''),
                                      dict(aptNm='새단지', buildYear=str(t.year - 2), dealAmount='120,000', excluUseAr='59.9', umdNm='길음동', jibun='1', cdealType='')]}}.items():
        for ym, rr in rows.items():
            (tmp_path / kind / '11290').mkdir(parents=True, exist_ok=True)
            (tmp_path / kind / '11290' / f'{ym}.json').write_text(json.dumps(rr))
    class L:
        dong = {('성북구', '길음동'): '1129013400'}
        def find(self, gu, a): return ([127.02, 37.60], '정확')
        def split(self, gu, a): return gu, '1129013400', False, int(a.split()[-1]), 0
    (tmp_path / 'p').mkdir()
    (tmp_path / 'p' / '1129013400.json').write_text(json.dumps([dict(p='1129013400100050000', gj=3000000)]))
    zone = dict(type='Feature', geometry=dict(type='Point', coordinates=[127.02, 37.60]), properties=dict(si=2, t='재개발', c='정비구역'))
    (tmp_path / 'zones.geojson').write_text(json.dumps(dict(features=[zone])))
    (tmp_path / 'zonepoly.geojson').write_text(json.dumps(dict(features=[])))
    for m in (invest, value):
        monkeypatch.setattr(m, 'RAW', tmp_path); monkeypatch.setattr(m, 'OUT', tmp_path); monkeypatch.setattr(m, 'Locator', L)
    monkeypatch.setattr(value, 'rd', lambda *a: [])
    value.main()
    v = json.loads((tmp_path / 'zvalue.json').read_text())['z']['0']
    assert v['v84'] == 155000 and v['v59'] == 120000  # 같은 평형 최근 거래들의 중간값
    invest.main()
    z = json.loads((tmp_path / 'zinvest.json').read_text())['z']['0']
    assert z['pr'] == 35000 and z['ex'] == 60 and z['la'] == 30 and z['js'] == 25000 and z['gj'] == 3000000
    assert z['t'][1][2] == 30000 and z['t'][1][8] == 20000 and z['t'][1][10] == 1


def test_rules():
    from pipeline.rules import blocked, permit
    z = lambda t='', si=0, **k: dict(t=t, si=si, **k)
    assert blocked(z('공동주택재건축', 2), '11650') and not blocked(z('공동주택재건축', 1), '11650')
    assert blocked(z('단독주택재건축', 2), '11650')
    assert blocked(z('주택정비형 재개발', 5), '11200') and not blocked(z('주택정비형 재개발', 4), '11200')
    assert blocked(z('가로주택정비사업', 2, c='가로주택'), '11440') and not blocked(z('가로주택정비사업', 1, c='가로주택'), '11440')
    assert not blocked(z('자율주택정비사업', 4, c='자율주택'), '11440') and not blocked(z('모아타운', 5, c='모아타운'), '11440')
    assert not blocked(z('공동주택재건축', 2), '26110')           # 투기과열지구 밖
    assert permit(z('공동주택재건축'), '11650') and permit(z('신속통합기획', -1, c='신통기획'), '11650') and permit(z('주택정비형 재개발', st='후보지'), '11650')
    R = '주택정비형 재개발'  # 필지 자료가 있으면 그걸로
    assert '공공재개발' in permit(z(R, 2, pp='공공', pz=[1, .5, 270]), '11470') and '64%' in permit(z(R, 2, pp='공공', pz=[.64, .3, 332]), '11470') and permit(z(R, 2, pp='공공'), '11470')
    assert permit(z(R, 1, pz=[1, .2, 400]), '11110') and not permit(z(R, 1, gu='종로구', pz=[1, 1, 151]), '11110') and not permit(z(R, 1, pz=[.1, 0, 300]), '11110')
    assert not permit(z(R, 2, st='선정', pz=[0, 0, 143]), '11470') and permit(z('신속통합기획', -1, c='신통기획', pz=[0, 0, 143]), '11470')
    assert not permit(z('가로주택정비사업', 2, c='가로주택', pz=[1, 0, 30]), '11440') and not permit(z(R, 6, pz=[1, 0, 30]), '11440')
    assert not permit(z('주택정비형 재개발'), '11650') and not permit(z('단독주택재건축'), '11650')


def test_rights_dates():
    from pipeline.rules import rights_year, rights_date
    z = lambda g, n, **k: dict(gu=g, n=n, t='주택정비형 재개발', si=2, **k)
    assert rights_year(z('영등포구', '신길1', zd='2007-11-29')) == 2020 and rights_date(z('영등포구', '신길1')) == '2020-09-21'
    assert rights_year(z('양천구', '신월5동77번지일대')) == 2022 and rights_year(z('강서구', '방화2')) == 2021
    assert rights_date(z('강서구', '없는곳')) is None and rights_year(z('강서구', '없는곳')) == 2022


def test_sintong_rows(tmp_path, monkeypatch):
    """공식 신통기획 현황표 → 이미 있는 곳(지번·면적)은 빼고 새 후보지만"""
    import json
    from pipeline import cleanup
    pg = '<tr><td>1</td><td>중랑구</td><td>면목7</td><td>58,401</td><td>1,447</td><td>시행자지정(조합)</td><td>2024-01-11</td></tr>' \
         '<tr><td>2</td><td>용산구</td><td>이태원동 730</td><td>44,035</td><td>신통착수</td><td>-</td></tr><tr><td>3</td><td>마포구</td><td>합정동 444-12일대</td><td>40,736</td><td>후보지선정</td><td>-</td></tr>'
    L = cleanup.plan_rows(pg)
    assert L[0] == ('중랑구', '면목7', 58401.0, '시행자지정(조합)') and L[1][3] == '신통착수'
    monkeypatch.setattr(cleanup, 'RAW', tmp_path); (tmp_path / 'sintong.json').write_text(json.dumps(L))
    import requests
    def no(*a, **k): raise OSError('x')
    monkeypatch.setattr(requests, 'get', no)
    class Loc:
        def find(self, g, a): return [127.0 if '이태원' in a else 126.9, 37.5], '정확'
    old = dict(geometry=dict(coordinates=[127.003, 37.5]), properties=dict(n='이태원 새구역', gu='용산구', ba=44035))
    N = cleanup.sintong([old], Loc())
    assert [f['properties']['n'] for f in N] == ['합정동 444-12 일대'] and N[0]['properties']['s'] == '대상지선정' and N[0]['properties']['ba'] == 40736


def test_market_collect(tmp_path, monkeypatch):
    """모든 구의 최근 달부터, 받은 달은 건너뛰고, 한도 오류면 멈춤"""
    import time
    from pipeline import market
    monkeypatch.setattr(market, 'RAW', tmp_path); monkeypatch.setattr(market, 'regions', lambda a: ['1', '2']); monkeypatch.setattr(market, 'WORKERS', 1)
    ms, calls = list(market.months((2020, 1))), []
    monkeypatch.setattr(market, 'rtms', lambda g, ym, *a: calls.append((g, ym)) or [])
    far = time.time() + 99
    assert market.collect('rtms', '', (), (2020, 1), 4, far)[0] == 4
    assert calls == [(g, ym) for ym in (ms[-1], ms[-2]) for g in '12']
    calls.clear(); market.collect('rtms', '', (), (2020, 1), 6, far)
    assert calls[4:] == [('1', ms[-3]), ('2', ms[-3])]            # 최근 두 달만 다시, 그다음 이어받기
    assert market.collect('rtms', '', (), (2020, 1), 9999, far)[1] == 0
    assert market.collect('x', '', (), (2020, 1), 99, time.time() - 1)[0] == 0
    def lim(*a): calls.append(a); raise RuntimeError('LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS')
    monkeypatch.setattr(market, 'rtms', lim); calls.clear()
    market.collect('y', '', (), (2020, 1), 99, far); assert len(calls) == 1


def test_check(tmp_path):
    from pipeline.check import problems
    w = lambda n, d: (tmp_path / n).write_text(json.dumps(d))
    w('dongs.geojson', dict(features=[dict(properties=dict(nb=0 if i == 0 else 5)) for i in range(20)]))
    for n in ('zones', 'zonepoly'): w(f'{n}.geojson', dict(features=[0] * 1600))
    for n in ('zvalue', 'zinvest', 'zscore'): w(f'{n}.json', dict(z={str(i): 0 for i in range(600)}))
    w('version.json', dict(v='1'))
    assert len(problems(tmp_path)) == 1 and 'pmtiles' in problems(tmp_path)[0]      # 12/6처럼 타일이 빠진 경우
    (tmp_path / 'parcels.pmtiles').write_bytes(b'0' * 1_000_001); assert problems(tmp_path) == []
    (tmp_path / 'zinvest.json').unlink(); assert problems(tmp_path)


def test_rights_year():
    from pipeline.rules import rights_year, mark
    assert rights_year(dict(t='주택정비형 재개발', zd='2010-05-01')) == 2010 and rights_year(dict(t='주택정비형 재개발', zd='2025-05-01')) == 2022
    assert rights_year(dict(c='신통기획', t='신속통합기획')) == 2022 and rights_year(dict(t='공동주택재건축', zd='2010-05-01')) is None
    p = dict(t='공동주택재건축', si=2, ry=2022, c='신통기획'); mark(p, '11650')
    assert 'bx' in p and '아파트' in p['pm'] and 'ry' not in p


def test_irr_size_gj():
    from types import SimpleNamespace as N
    from pipeline.invest import irr, flows
    from pipeline.value import size_adj
    from pipeline.features import gj_at, apt_site
    assert abs(irr([(0, -100), (2, 121)]) - 0.1) < 1e-6 and irr([(0, 5), (1, 5)]) is None
    f = flows(40000, 20000, 58300, 135000, 11.9)
    assert abs(sum(c for _, c in f) - (135000 - 40000 * 1.011 - 58300)) < 1e-6 and 0.06 < irr(f) < 0.08
    assert 0.015 < irr(flows(40000, 20000, 58300, 135000, 11.9, .02)) - irr(f) < 0.05
    assert size_adj(2000, 50, .2) == 1.5 ** .2 and size_adj(None, 50, .2) == 1
    P = N(gh={'a': [100, 200]}, gy=[2014, 2017]); p = dict(p='a', gj=400)
    assert gj_at(P, p, 2015) == 100 and gj_at(P, p, 2017) == 200 and gj_at(P, p, 2010) == 100
    assert gj_at(P, p, YEAR) == 400 and 200 < gj_at(P, p, 2021) < 400
    assert apt_site(dict(lt_apt=.46, n_parcel=41, area_ha=45)) and not apt_site(dict(lt_apt=.45, n_parcel=305, area_ha=5))


def test_plus_stage_update(monkeypatch):
    """서울시 통계보다 나중 날짜의 서울플랜+ 단계만, 이름이 같을 때 반영"""
    from pipeline import redev, released
    mk = lambda n: dict(geometry=dict(coordinates=[127.0, 37.5]), properties=dict(n=n, s='추진위', si=1, zd='2026-06-25'))
    row = lambda n, st, dt: dict(CLASSIFY_L_NM='재건축', PROPEL_CD_NM=st, BSNS_NAME=n, PROPEL_DT=dt)
    fs = [mk('가나다 재건축'), mk('라마바 재건축'), mk('사아자 재건축')]
    monkeypatch.setattr(released, 'fetch', lambda s: [row('가나다 재건축', '조합설립인가', '2026-10-01'), row('라마바 재건축', '조합설립인가', '2026-01-01'),
                                                     row('사아자 재건축', '구역지정', '2026-10-01')] if s == 'vnBsnsNmtn' else [])
    class L:
        def find(self, *a): return None, None
    assert redev.plus_programs(L(), fs) == []
    assert [f['properties']['si'] for f in fs] == [2, 1, 1] and fs[0]['properties']['s'] == '조합설립'


def test_bldgs_all(tmp_path, monkeypatch):
    """처음 받는 동부터, 최근 받은 동은 건너뛰고, 시간·호출 한도면 멈춤"""
    import os, time
    from pipeline import fetch
    monkeypatch.setattr(fetch, 'RAW', tmp_path); monkeypatch.setattr(fetch, 'ERR', [])
    monkeypatch.setattr(fetch, 'rd', lambda g, n: [dict(properties=dict(emd_cd=f'{g}10{i}')) for i in range(4)])
    (tmp_path / '11110').mkdir()
    new, old = tmp_path / '11110' / '1111010000_bldgs.json', tmp_path / '11110' / '1111010100_bldgs.json'
    new.write_text('[]'); old.write_text('[]'); os.utime(old, (1, 1))
    calls = []
    monkeypatch.setattr(fetch, 'bh', lambda g, b: calls.append(b) or [1])
    assert fetch.bldgs_all(['11110'], 0) == (0, '시간 한도 0분') and not calls
    assert fetch.bldgs_all(['11110'], 5) == (3, None) and sorted(calls) == ['10100', '10200', '10300']
    assert fetch.bldgs_all(['11110'], 5) == (0, None)
    def lim(*a): raise fetch.Stop('LIMIT')
    monkeypatch.setattr(fetch, 'bh', lim)
    assert '한도' in fetch.bldgs_all(['11200'], 5)[1]


def test_bh_resume(tmp_path, monkeypatch):
    """큰 동: 쪽을 나눠 받고, 중간에 실패하면 받은 쪽은 남겨 다음에 이어받음"""
    from concurrent.futures import ThreadPoolExecutor
    from pipeline import fetch
    monkeypatch.setattr(fetch, 'RAW', tmp_path); monkeypatch.setattr(fetch, 'UNTIL', float('inf'))
    calls, bad = [], {3}
    def page(g, b, p):
        calls.append(p)
        if p in bad: raise RuntimeError('일시 오류')
        return 450, [(p, i) for i in range(100 if p < 5 else 50)]
    monkeypatch.setattr(fetch, 'bh_page', page)
    def fails(kind):
        try: fetch.bh('11110', '10100')
        except kind: return True
        return False
    with ThreadPoolExecutor(3) as ex:
        monkeypatch.setattr(fetch, 'PAGES', ex)
        assert fails(RuntimeError) and sorted(calls) == [1, 2, 3, 4, 5]
        bad.clear(); calls.clear()
        out = fetch.bh('11110', '10100')
    assert calls == [3] and len(out) == 450 and [x[0] for x in out[::100]] == [1, 2, 3, 4, 5] and not list((tmp_path / 'bldg_parts').iterdir())
    monkeypatch.setattr(fetch, 'PAGES', None); monkeypatch.setattr(fetch, 'UNTIL', 0)
    assert fails(TimeoutError)
    def lim(*a): raise fetch.Stop('LIMIT')
    monkeypatch.setattr(fetch, 'UNTIL', float('inf')); monkeypatch.setattr(fetch, 'bh_page', lim)
    assert fails(fetch.Stop) and fetch.UNTIL == 0


def test_units_floor():
    from pipeline.metrics import units_floor
    assert units_floor(dict(mainPurpsCdNm='공동주택', hhldCnt='8', grndFlrCnt='4')) == 2 and units_floor(dict(mainPurpsCdNm='공동주택', hhldCnt='9', grndFlrCnt='4')) == 3
    assert units_floor(dict(mainPurpsCdNm='단독주택', hhldCnt='5', grndFlrCnt='2')) == 1 and units_floor(dict(mainPurpsCdNm='공동주택')) == 1


def test_discover(tmp_path, monkeypatch):
    """노후 밀집 블록은 찾고, 이미 구역인 곳·신축 동네는 빼고, 골목으로 나뉜 필지는 한 블록으로"""
    from pipeline import discover, features, score
    s, gap = 0.0001, 0.00004
    def block(x0, y0, tag, old):  # 필지 12×12개 (약 9m×11m = 100㎡), 골목 4m
        P, G = [], []
        for i in range(12):
            for j in range(12):
                x, y = x0 + i * (s + gap), y0 + j * (s + gap); pnu = f'1129010100{tag}{i:04d}{j:04d}'
                P.append(dict(p=pnu, j=f'{tag}{i}-{j}대', z='제2종일반주거지역', jm='대', ar=88, nb=1, no=old, hd=1, nn=0, ol=1, va=100, hh=1, cx=x + s / 2, cy=y + s / 2))
                G.append(dict(properties=dict(pnu=pnu), geometry=sq(x, y, s)))
        return P, G
    A, B_, C = block(127.0, 37.6, 1, 1), block(127.01, 37.6, 2, 1), block(127.02, 37.6, 3, 0)
    A[0][0].pop('ar')  # 실제 자료에는 면적이 없는 필지가 있음
    (tmp_path / 'p').mkdir()
    (tmp_path / 'p' / '1129010100.json').write_text(json.dumps(A[0] + B_[0] + C[0]))
    w = lambda n, d: (tmp_path / n).write_text(json.dumps(d))
    w('zonepoly.geojson', dict(features=[dict(geometry=sq(127.009, 37.599, 0.004))]))
    w('dongs.geojson', dict(features=[dict(properties=dict(c='1129010100', n='서울특별시 성북구 성북동'))]))
    w('zones.geojson', dict(features=[]))
    w('released.json', [dict(n='옛구역', x=127.0008, y=37.6008, rd='2017-01-01')])
    monkeypatch.setattr(discover, 'OUT', tmp_path); monkeypatch.setattr(discover, 'RAW', tmp_path); monkeypatch.setattr(discover, 'regions', lambda a: ['11290'])
    monkeypatch.setattr(discover, 'rd', lambda g, n: [dict(properties=dict(emd_cd='11290101'))] if n == 'dongs.json' else lu if n.endswith('_landuse.json') else A[1] + B_[1] + C[1])
    lu = {}
    discover.main()
    fs = json.loads((tmp_path / 'cands.geojson').read_text())['features']
    assert len(fs) == 1
    p = fs[0]['properties']
    assert p['nb'] == 144 and p['r'] == 1 and p['gu'] == '성북구' and '옛구역' in p['rel'] and 1.5 < p['ha'] < 4
    # 뉴타운(촉진지구): 가까운 곳에 진행 중인 사업이 있으면 뺌, 촉진지구가 아니면 그대로
    w('zones.geojson', dict(features=[dict(geometry=dict(coordinates=[127.0035, 37.6008]), properties={})]))
    discover.main(); assert len(json.loads((tmp_path / 'cands.geojson').read_text())['features']) == 1
    lu.update({'_c': {'UZ': '재정비촉진지구'}, **{q['p']: [['UZ', '1']] for q in A[0]}})
    discover.main(); assert not json.loads((tmp_path / 'cands.geojson').read_text())['features']


def test_changes(tmp_path, monkeypatch):
    from pipeline import changes
    monkeypatch.setattr(changes, 'OUT', tmp_path); monkeypatch.setattr(changes, 'RAW', tmp_path)
    def run(zs, rel=()):
        (tmp_path / 'zones.geojson').write_text(json.dumps(dict(features=[dict(geometry=dict(coordinates=[127, 37.5]), properties=z) for z in zs])))
        (tmp_path / 'released.json').write_text(json.dumps([dict(n=n, gu='성북구', x=1, y=2) for n in rel]))
        changes.main(); return json.loads((tmp_path / 'changes.json').read_text())['log']
    Zs = [dict(n=f'구역{i}', gu='성북구', s='추진위', si=1) for i in range(20)]
    assert run(Zs, ['가']) == []
    Zs[0] = dict(Zs[0], s='조합설립', si=2, bx='x')
    log = run(Zs[:19] + [dict(n='새구역', gu='중구', s='구역지정', si=0)], ['가', '나'])
    assert {(c['t'], c['n']) for c in log} == {('단계', '구역0'), ('신규', '새구역'), ('빠짐', '구역19'), ('해제', '나')}
    assert next(c for c in log if c['t'] == '단계') | dict(d='') == dict(d='', t='단계', gu='성북구', c='', n='구역0', x=127, y=37.5, fr='추진위', to='조합설립', up=1, bx=1)
    assert run(Zs[:5], ['가', '나']) == log and run(Zs[:19] + [dict(n='새구역', gu='중구', s='구역지정', si=0)], ['가', '나']) == log  # 자료가 뭉텅이로 빠지면 비교 안 함


def test_check_polys():
    from pipeline.redev import check_polys
    mk = lambda n, **k: dict(geometry=dict(coordinates=[127.0, 37.5]), properties=dict(n=n, **k))
    poly = lambda i, s: dict(geometry=sq(127.0, 37.5, s), properties=dict(zi=i))
    fs = [mk('큰곳', ba=10000), mk('맞는곳', ba=10000), mk('모름', bh=2000)]
    ps = [poly(0, 0.004), poly(1, 0.001), poly(2, 0.0002)]   # 약 15.6ha / 1ha / 0.04ha
    assert len(check_polys(ps, fs, 0, {})) == 1
    assert ps[0]['properties']['approx'] == 1 and 'approx' not in ps[1]['properties'] and ps[2]['properties']['sus'] == 1


def test_pick_comps():
    """바로 옆 소단지보다 규모가 비슷한 큰 단지를, 강 건너는 빼고"""
    from pipeline.value import pick, backtest, north
    mk = lambda n, x, y, hh, p: dict(n=n, x=x, y=y, hh=hh, sgg='11290', ppm=p / 84, last={84: (202611, 1, p)})
    big = [mk(f'큰{i}', 127.02 + .004 * i, 37.60, 900 + 50 * i, 150000) for i in range(4)]
    tiny = [mk(f'작은{i}', 127.0101, 37.60, 40, 80000) for i in range(5)]
    S, t = pick(127.01, 37.60, 1000, big + tiny, 84)
    assert t == 0 and {c['n'] for _, c, _ in S} == {'큰0', '큰1', '큰2', '큰3'}
    assert pick(127.01, 37.60, 1000, tiny, 84)[1] == 9                      # 큰 단지가 없으면 부족 표시
    assert north(126.99, 37.53) and not north(127.03, 37.49) and north(126.83, 37.59) and not north(127.10, 37.51)
    cross = [mk(f'강남{i}', 127.01, 37.515, 900, 300000) for i in range(4)]
    assert not pick(127.01, 37.535, 1000, cross, 84)[0]
    b = backtest(big + tiny + [mk('기준', 127.0101, 37.6001, 1000, 150000)], 0)
    assert b['지금']['mape'] < b['예전']['mape']


def test_special_rules(tmp_path, monkeypatch):
    from pipeline import redev, special
    from pipeline.rules import blocked, caution
    from pipeline.invest import remain_years
    p = dict(c='도심복합', si=5, ok='2020-01-02'); q = dict(c='도심복합', si=0, ds=2, cp=2099)
    assert blocked(p, '11380') and not caution(p) and not blocked(q, '11380') and '무주택' in caution(q) and remain_years(q, {}) > 50
    assert blocked(dict(c='역세권장기전세', t='장기전세주택', si=5), '11440') and not blocked(dict(c='역세권장기전세', t='장기전세주택', si=4), '11440')
    # 경계 → 사업 점 (이름은 가까운 것만)
    monkeypatch.setattr(redev, 'OUT', tmp_path)
    pp = [dict(geometry=sq(127.0136, 37.5525, 0.001), properties=dict(n='x')), dict(geometry=sq(127.10, 37.70, 0.001), properties=dict(n='x')), dict(geometry=sq(126.9255, 37.6185, 0.003), properties=dict(n='x'))]
    fs = [None]
    redev.add_dosim(pp, fs, None)
    Z = {f['properties']['n']: (i, f['properties']) for i, f in enumerate(fs) if f}
    assert Z['약수역'][1]['bh'] == 1616 and pp[0]['properties']['zi'] == Z['약수역'][0] and '확인' in fs[pp[1]['properties']['zi']]['properties']['s']
    # 후보지: 경계 없이도 단계·기준일·공고가 붙음 / 예정지구: 1년 기한
    h = Z['효창공원앞역 북측'][1]
    assert (h['s'], h['ds'], h['si'], h['hd'], h['ba']) == ('후보지', 0, -1, '2026-10-01', 93262) and h['nt'][0][4] == 1 and '2026-10-01' in caution(h)
    assert Z['목동역 인근'][1]['dl'] == '2026-12-26' and redev.year_later('2024-02-29') == '2025-02-28'
    # 붙어 있는 지구는 나눔: 겹치지 않고 합하면 원래 경계
    from shapely.geometry import shape
    G = [shape(f['geometry']) for f in pp if f['properties'].get('zi') in (Z['불광1 근린공원'][0], Z['불광동 329-32'][0], Z['연신내역'][0])]
    assert len(G) >= 2 and all(a.intersection(b).area < 1e-9 for k, a in enumerate(G) for b in G[k + 1:])
    # 계획 승인 뒤 6개월까지만 승계 가능
    from pipeline.rules import transfer_until
    assert transfer_until(dict(ok='2026-08-31')) == '2027-02-28' and transfer_until(dict(ok='2026-08-06')) == '2027-02-06' and blocked(dict(c='도심복합', ok='1'), '11380')
    S = {s[0]: s for s in special.signals(dict(h, bx=None), dict(r=.7), special.spans())}
    assert S['사업 단계'][2] == 0 and '중간값' in S['지구지정까지 걸린 기간'][3]
    S = {s[0]: s[2] for s in special.signals(dict(c='역세권장기전세', s='사전검토', si=-1), dict(ha=1.2, r=.65, st=300, per=.8))}
    assert S == {'사업 단계': 0, '구역 면적': 2, '역 거리': 1, '노후도': 1, '소유자 1명당 분양 물량': 0}


def test_shift_merge(monkeypatch):
    """서울시 통계의 역세권 재개발도 역세권 목록에, 두 출처에 다 있으면 점은 하나"""
    from pipeline import redev, released, special
    from pipeline.rules import caution, rights_year
    mk = lambda n, x, t='도시정비형 재개발': dict(geometry=dict(coordinates=[x, 37.5]), properties=dict(n=n, s='추진위', si=1, t=t, sh=300))
    row = lambda n, cl: dict(CLASSIFY_L_NM=cl, PROPEL_CD_NM='구역지정', BSNS_NAME=n, SITE_CODE_NM='구', BSNS_ADDR=n, RENTAL=100)
    fs = [mk('가역세권', 127.0), mk('나역세권', 127.1), mk('다역세권', 127.2), mk('라역세권 활성화', 127.3), mk('마구역', 127.4)]
    monkeypatch.setattr(released, 'fetch', lambda s: [row('가역세권', '장기전세주택'), row('다역세권', '청년안심주택'), row('새역세권', '장기전세주택')] if s == 'vnBsnsSttAr' else [])
    class L:
        def find(self, gu, a): return ([127.9, 37.5], '정확')
    out = redev.plus_programs(L(), fs)
    assert [f['properties']['n'] for f in out] == ['새역세권']
    assert [f['properties'].get('yk') for f in fs] == [1, 2, None, None, None] and all(f['properties']['sh'] == 300 for f in fs) and fs[0]['properties']['pr'] == 100
    assert [special.kind(f['properties']) for f in fs] == ['역세권장기전세', '역세권장기전세', None, None, None]
    assert '추정' in caution(fs[1]['properties']) and '추정' not in caution(fs[0]['properties']) and rights_year(fs[0]['properties']) == 2024


def test_price():
    from pipeline import price
    r = price.row(dict(dealAmount='40,000', excluUseAr='50', landAr='33.058', buildYear='1995', dealDay='3', umdNm='효창동', jibun='10-1', mhouseNm='가빌라'), 202611)
    assert r[9] == 4000 and r[10] == round(40000 / (50 / 3.3058)) and price.age(r) == 31 and price.row(dict(dealAmount='', excluUseAr='50'), 202611) is None
    now = price.ym_back(0)
    mk = lambda ppl, by, ym=now, d=1: [ym, d, ppl * 10, 50, 33.058, by, '2', '', '', ppl, 1000]
    y = now // 100
    ts = [mk(4000 + 10 * i, y - 30) for i in range(11)] + [mk(9000, y - 2) for _ in range(5)]
    o = price.summarize(ts, [mk(3000, y - 30)] * 5 + [mk(9000, y - 1)] * 5, False, False)
    assert o['l'][0] == 4050 and o['l'][3] == 11 and o['q'] == 2 and o['g'][0] == ['10년 이하', 9000, 5] and o['r'] == [3000, 5]  # 신축은 대표값·구역 밖 비교에서 빠짐
    assert price.summarize(ts, [], True, False)['q'] == 1 and price.summarize(ts[:2], [], False, False)['q'] == 0 and 'l' not in price.summarize(ts[:2], [], False, False)
    h = price.summarize([mk(4000, 1990, 202601)] * 3 + [mk(5000, 1990, 202611)] * 4, [], False, False, '2026-10-01')['h']
    assert h == [4000, 3, 5000, 4]


def test_around():
    from pipeline.redev import around
    from pipeline.features import m_per_deg
    from shapely.geometry import box
    xy = [127.0, 37.55]; kx, ky = m_per_deg(37.55); known = box(126.98, 37.54, 127.02, 37.5498)
    g = around(xy, 90000, [known])
    assert g.intersection(known).area < 1e-12 and .95 < g.area * kx * ky / 90000 < 1.35 and abs(around(xy, 90000, []).area * kx * ky / 90000 - 1) < .05


def test_dosim_places():
    """대표 지번 좌표가 그 구 안의 맞는 동네인지 (효창동을 문배동으로 잘못 짝지은 적이 있음)"""
    import json
    S = {s['n']: s for s in json.loads((common.ROOT / 'data' / 'dosim.json').read_text(encoding='utf-8'))['sites']}
    a, b = S['효창공원앞역 북측'], S['효창공원앞역 인근']
    assert 0 < (a['y'] - b['y']) * 111000 < 500 and abs(a['x'] - b['x']) * 88000 < 300  # 북측은 인근 지구 바로 북쪽


def test_odd_and_typical():
    """특이가는 빼고, 대표 매물은 거래 한 건이 바뀌어도 거의 안 움직임"""
    from pipeline.invest import odd, typical, appraise
    row = lambda pr, la, js=None, at=0, oc=None: [202611, 1, pr, 50.0, la, 5e6, '3', 'A', js, 202610 if js else None, 1, 1995, None, None, pr, at, oc]
    T = [row(9000, 30)] + [row(p, 30, 12000) for p in (90000, 93000, 96000, 90000, 99000)]
    assert odd(T, False) == [0] and odd(T[:3], False) == []
    a = typical(T[1:], False)
    assert a[14] == 93000 and a[7] == '대표' and a[6] == 5 and abs(a[8] - 12000) < 600 and typical(T[1:3], False) is None
    b = typical([row(60000, 20)] + T[1:], False)
    assert abs(b[14] / a[14] - 1) < .03
    assert appraise(dict(k='villa', at=1, pr=80000, hp=None, oc=60000)) == 60000 and appraise(dict(k='villa', at=1, pr=80000, hp=None, oc=None)) is None


def test_gongsi_appraise():
    """권리가액: 빌라는 공시가격 × 보정률(고시값 우선)·실거래 상한, 재건축 아파트는 시세"""
    from pipeline import gongsi
    from pipeline.invest import appraise, calc
    y = __import__('time').localtime().tm_year
    r = lambda ho, fl, yy, v: dict(dongNm='', hoNm=ho, floorNm=fl, prvuseAr='59.9', stdrYear=str(yy), pblntfPc=str(v))
    us = gongsi.units([r('201', '2', y - 5, 100000000), r('201', '2', y, 200000000), r('301', '3층', y, 300000000)])
    assert gongsi.floor('지하1') == -1 and gongsi.floor('-1') == -1 and gongsi.floor('12층') == 12
    assert gongsi.match(us, 60, '3') == (30000, y) and gongsi.match(us, 60, '2') == (20000, y) and gongsi.match(us, 84, '2') is None
    b = dict(k='villa', pr=70000, ex=60, la=30, gj=4000000, by=1995)
    assert appraise(dict(b, hp=30000)) == 54000 and appraise(dict(b, hp=30000, kh=1.1)) == 33000 and appraise(dict(b, hp=50000)) == 70000
    assert 25200 < appraise(b) < 35000 and appraise(dict(k='apt', pr=120000, ex=84)) == 120000
    r = calc(dict(b, hp=30000, kh=2, yr=8, of=dict(r=90, s84=100000)), dict(v84=200000))
    assert r['right'] == 54000 and abs(r['total'] - (70000 - 54000 + 100000 + 1540)) < 1e-6 and abs(r['gain'] - 82460) < 1e-6


def test_fill_polys(monkeypatch):
    from pipeline import redev
    from shapely.geometry import box, mapping, shape
    sq = lambda x, w: box(x, 37.55, x + w, 37.551)
    feats = [dict(geometry=dict(type='Point', coordinates=[c, 37.5505]), properties=dict(n=n, s='', si=-1, gu='가구', **k)) for c, n, k in
             ((127.001, '후보', {}), (127.0115, '둘중1', dict(ba=17000)), (127.0135, '둘중2', dict(ba=17000)), (127.021, '면적다름', dict(ba=90000)))]
    ps = {'제한': [sq(127.0, .002), sq(127.0105, .004), sq(127.02, .002)]}
    polys = [dict(type='Feature', geometry=mapping(sq(127.05, .001)), properties=dict(n='기존'))]
    assert redev.fill_polys(polys, feats, ps, None, {}, 0) == 3
    got = {f['properties']['zi']: f for f in polys if 'zi' in f['properties']}
    assert set(got) == {0, 1, 2} and got[1]['properties']['cut'] == 1 and shape(got[1]['geometry']).intersection(shape(got[2]['geometry'])).area < 1e-12


def test_notices():
    import re as _re
    from pipeline import redev
    F = [dict(properties=dict(n=n, gu=g, a=a, si=0)) for n, g, a in (('효창공원앞역세권', '용산구', ''), ('자양4동A구역주택재개발사업', '광진구', ''), ('다른곳', '용산구', ''))]
    redev.add_notices(F)
    assert F[0]['properties']['of']['s84'] == 169605 and F[0]['properties']['ba'] == 103402.7 and F[1]['properties']['of']['kh'] == 2.5 and 'of' not in F[2]['properties']


def test_grow_block():
    """대표 지번이 있는 블록 필지를 먼저 채우고, 이미 고시된 구역과 도로 건너는 뒤로"""
    from shapely.geometry import box, Point
    from pipeline.block import grow
    from pipeline.features import m_per_deg
    kx, ky = m_per_deg(37.5)
    b = lambda x, y, w=20, h=20: box(127 + x / kx, 37.5 + y / ky, 127 + (x + w) / kx, 37.5 + (y + h) / ky)
    P = [(b(x * 20, y * 20), dict(jm='대', nb=1, no=1)) for x in range(5) for y in range(4)] + [(b(-30 - x * 20, y * 20), dict(jm='대', nb=1, no=1)) for x in range(5) for y in range(4)]
    xy = (127 + 30 / kx, 37.5 + 30 / ky)  # 오른쪽 블록(100×80m)의 왼쪽
    g = grow(xy, 8000, P)
    assert abs(g.area * kx * ky - 8000) < 50 and g.symmetric_difference(b(0, 0, 100, 80)).area * kx * ky < 200
    h = grow(xy, 4000, P, [b(40, 0, 60, 80)])
    assert h.intersection(b(40, 0, 60, 80)).area * kx * ky < 5
    assert grow((127.01, 37.5), 4000, P) is None


def test_gongsi_collect(tmp_path, monkeypatch):
    """PC 수집: 목록에 있는 지번만, 받은 것은 건너뛰고, 비었던 것은 나중에 다시"""
    from pipeline import gongsi, fetch
    y, calls = __import__('time').localtime().tm_year, []
    monkeypatch.setattr(gongsi, 'SEED', tmp_path); monkeypatch.setattr(gongsi, 'rd', lambda s, n: __import__('json').loads(__import__('gzip').decompress((tmp_path / (n + '.gz')).read_bytes())) if (tmp_path / (n + '.gz')).exists() else None)
    monkeypatch.setattr(fetch, 'get', lambda u, **k: ['1' * 19, '2' * 19])
    def ned(k, url, stdrYear): calls.append(k); return [dict(hoNm='1', floorNm='1', prvuseAr='50', stdrYear=str(stdrYear), pblntfPc='150000000')] if k[0] == '1' else []
    monkeypatch.setattr(fetch, 'ned', ned)
    assert gongsi.collect() == 2 and calls.count('2' * 19) == 2
    calls.clear(); assert not gongsi.collect() and not calls
    assert gongsi.rd('', 'gongsi.json')['1' * 19]['u'] == [[50.0, 1, 15000, y]]


def test_index(tmp_path, monkeypatch):
    """시점수정: 같은 건물 거래끼리만 비교하므로 비싼 건물이 나중에 많이 팔려도 지수가 뛰지 않음"""
    import json, random
    from pipeline import index
    monkeypatch.setattr(index, 'RAW', tmp_path)
    rnd = random.Random(0)
    for k in range(12):
        L = [dict(umdNm='가', jibun=str(j), aptNm='A', dealAmount=f'{round((20000 if j < 40 else 80000) * 1.02 ** k * rnd.uniform(.97, 1.03)):,}', excluUseAr='60') for j in range(80) if rnd.random() < (.7 if (j < 40) == (k < 6) else .3)]
        p = tmp_path / 'rh' / '11110' / f'2026{k + 1:02d}.json'; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(L), encoding='utf-8')
    f = index.build('rh')
    assert abs(f('11110', 202601) - 1.02 ** 10.5) < .04 and abs(f('11110', 202612) - 1) < .03 and f('99999', 202601) > 1.1
    assert index.build('rtms')('11110', 202601) == 1.0


def test_cleanup_parse_attach(tmp_path, monkeypatch):
    from pipeline import cleanup
    pg = """<tr><td>1</td><td>용산구</td><td>재개발(주택정비형)</td><td>가1구역 재개발조합</td><td>가동 10-2</td><td>조합설립인가</td><td><a href="javascript:cafeOpenPopup('ga1');">x</a></td></tr>"""
    assert cleanup.rows(pg) == [('ga1', '용산구', '재개발(주택정비형)', '가1구역 재개발조합', '가동 10-2', '조합설립인가')]
    sm = '<tr><th>정비구역 면적(㎡)</th> <td>24,924.7</td><th>조합원 수</th><td>0명</td></tr><tr><th>토지등 소유자 수</th><td><ul><li>323명</li><li>*재건축의 경우 포함</li></ul></td></tr>'
    assert cleanup.summary(sm) == dict(ow=323, ba=24924.7)
    monkeypatch.setattr(cleanup, 'RAW', tmp_path)
    (tmp_path / 'cleanup.json').write_text(__import__('json').dumps(dict(ga1=dict(d=1, gu='용산구', k='재개발(주택정비형)', n='x', a='가동 10-2', s='', ow=323, mb=300, ba=24924.7))), encoding='utf-8')
    class L:
        def split(self, gu, a): return gu, '1117010100', False, 10, 2
    F = [dict(properties=dict(gu='용산구', a='가동 10-2', n='가1')), dict(properties=dict(gu='용산구', a='가동 10-2', n='가동 모아', c='모아타운'))]
    cleanup.attach(F, L())
    assert F[0]['properties']['ow'] == 323 and F[0]['properties']['ba'] == 24924.7 and 'ow' not in F[1]['properties']


def test_listings(tmp_path):
    """네이버 매물 → 구역: 이름·준공이 맞는 단지만, 사라졌거나 오래된 매물 제외. 암호문은 열쇠로만 풀림"""
    import base64, gzip, json, sqlite3, time
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from pipeline import listings as li
    assert li.same('자양우성1차아파트', 1988, '우성1차', 1988) and not li.same('우성1차', 1988, '우성2차', 1988)
    assert not li.same('한양', 1978, '한양', 1999)
    assert li.same('한보미도맨션2', 1985, '한보미도맨션1,2차', 1983) and li.same('쌍용대치아파트1동,2동,3동', 1983, '대치쌍용1차', 1983)
    assert li.same('삼익가든', 1984, '삼익맨션(삼익가든)', 1984) and not li.same('신반포4', 1979, '신반포2차', 1978) and not li.same('반포미도', 1987, '반포미도2차', 1989)
    (tmp_path / 'complexes.json').write_text(json.dumps({'1121510500': {'list': [dict(no='1', name='우성1차', approve='19881201', hh=600), dict(no='2', name='우성2차', approve='1989', hh=400)]}}), encoding='utf-8')
    db = sqlite3.connect(tmp_path / 'deals.sqlite3')
    db.execute('create table unit (uid integer primary key, complex_no, area, floor, bldg, last_price, first_seen, first_price, cuts, last_cut, article_no, gone, last_seen)')
    day = time.strftime('%Y-%m-%d')
    for cx, pr, gone, seen in [('1', 150000, None, day), ('1', 140000, None, day), ('1', 90000, day, day), ('1', 80000, None, '2020-01-01'), ('2', 130000, None, day)]:
        db.execute('insert into unit (complex_no, area, floor, bldg, last_price, first_seen, first_price, cuts, article_no, gone, last_seen) values (?,59.9,?,?,?,?,?,0,?,?,?)', (cx, '3/15', '101동', pr, day, pr, '77', gone, seen))
    db.commit(); db.close()
    out = li.by_zone(*li.read(tmp_path), {'광진구|자양우성': [['1121510500', '자양우성1차', 1988]], '광진구|없음': [['1121510500', '현대', 1988]]})
    assert [r[4] for r in out.pop('광진구|자양우성')] == [140000, 150000] and not out
    key = bytes(range(32)); d = base64.b64decode(li.seal(dict(a='가'), key))
    assert json.loads(gzip.decompress(AESGCM(key).decrypt(d[:12], d[12:], None))) == dict(a='가')


def test_villa_listings(tmp_path):
    """빌라 매물: 경계 안(20m 밖까지 표시하고 포함), 같은 집은 싼 것만, 사라진 매물 제외, 건물 전체 땅은 지분으로 안 씀"""
    import sqlite3, time
    from shapely.geometry import box
    from pipeline import listings as li
    assert li.read_villa(tmp_path) is None
    cols = 'article_no type name dong_code lat lng area land floor bldg built price first_price cuts last_cut warranty first_seen last_seen gone'.split()
    db = sqlite3.connect(tmp_path / 'villa.sqlite3'); db.execute(f'create table villa ({",".join(cols)})')
    day = time.strftime('%Y-%m-%d')
    def add(no, lat, pr, fl='2/4', gone=None, land=380): db.execute(f'insert into villa values ({",".join("?" * 19)})', (no, '다세대', '한양빌라', '1121510500', lat, 127.005, 45.2, land, fl, '', '19950301', pr, pr, 0, None, None, day, day, gone))
    add('1', 37.505, 50000); add('2', 37.505, 48000); add('3', 37.505, 47500, '저/4'); add('4', 37.505, 20000, gone=day)
    add('5', 37.52, 40000); add('6', 37.4999, 47000, land=30); add('7', 37.505, 52000, '4/4')
    db.commit(); db.close()
    out = li.villa_by_zone(li.read_villa(tmp_path), [('광진구|가', box(127.0, 37.5, 127.01, 37.51), False)])
    assert [(r[9], r[4], r[10], r[11], r[12]) for r in out['광진구|가']] == [('6', 47000, 1995, 30, 1), ('3', 47500, 1995, None, 0)]
    assert li.same_floor('4/5', '고/5') and not li.same_floor('3/5', '4/5') and not li.same_floor('저/5', '고/5')


def test_ned_rows():
    from pipeline.fetch import body, rows_of
    f = lambda j: rows_of(body(j))
    assert f({'x': {'field': [1], 'totalCount': '1'}}) == [1] and f({'ldaregVOList': {'ldaregVOList': [{'a': 1}], 'totalCount': '1'}}) == [{'a': 1}]
    assert f({'ldaregVOList': {'ldaregVOList': {'a': 1}, 'totalCount': '1'}}) == [{'a': 1}] and f({'x': {'totalCount': '0', 'resultCode': ''}}) == []


def test_unit():
    """대지권등록부 + 공시가격 → 매물의 실제 대지지분. 층을 모르면 지분이 비슷할 때만"""
    from pipeline.unit import share, units, pick
    assert share('25.31/180.5') == 25.31 and share('180.5분의 25.31') == 25.31 and share('180.5/25') is None and share('') is None
    pr = lambda h, f, a, v: dict(dongNm='동명칭없음', hoNm=h, floorNm=f, prvuseAr=a, pblntfPc=v, stdrYear='2026')
    ld = lambda h, q: dict(buldDongNm='0000', buldHoNm=h, ldaQotaRate=q)
    U = units([pr('101', '1', '45.2', '200000000'), pr('201', '2', '45.2', '210000000'), pr('301', '3', '45.2', '220000000'), pr('302', '3', '30.1', '150000000')],
              [ld('0101', '25.0/150'), ld('0201', '25.5/150'), ld('0301', '33.0/150'), ld('0302', '1/8')])
    assert pick(U, 45.2, '2/3') == (25.5, 21000, 2026) and pick(U, 45.2, '고/3') == (33.0, 22000, 2026)
    assert pick(U, 45.2, '')[0] is None and pick(U, 30.0, '3/3') == (None, 15000, 2026) and pick(U, 80, '1/3') is None


def test_delayed_transfer():
    """재건축 3년 지연 예외: 조합설립 뒤 인가 없음 / 인가 뒤 착공 없음. 재개발·3년 안 된 곳은 아님"""
    from pipeline.rules import delayed
    t = '2026-12-24'
    z = lambda **k: dict(dict(t='공동주택재건축', si=2), **k)
    assert delayed(z(jo='2021-04-12'), t) and not delayed(z(jo='2024-04-12'), t) and not delayed(z(jo='2013-12-19', si=4, sa='2026-07-01'), t)
    assert delayed(z(jo='2015-01-01', si=5, sa='2023-10-12'), t) and not delayed(z(si=6, sa='2020-01-01', cs='2025-01-01'), t) and not delayed(z(t='주택재개발', jo='2015-01-01'), t)


def test_listing_flags():
    """설명 글로 근생(1)·임대사업자 승계(2)·현금청산(4)·위반(8)·무허가(16)를 가려냄. '근생 아님' 같은 말은 뺌"""
    from pipeline.listings import flags
    assert flags('근생 급매') == 1 and flags('입주권 나오는 근생원룸') == 1 and flags('임대사업자 승계 조건') == 2 and flags('현금청산 대상') == 4 and flags('위반건축물') == 8 and flags('무허가 주택') == 16
    assert flags('근생 아님, 위반 없음') == 0 and flags('재개발 투자 추천') == 0 and flags(None) == 0


def test_unit_doubt():
    """주택 공시가격이 2층부터 있는 건물의 1층 매물 = 근생 의심(32), 공시가격이 아예 없는 자리 = 64"""
    from pipeline.unit import doubt, units
    pr = lambda h, f: dict(dongNm='', hoNm=h, floorNm=f, prvuseAr='45', pblntfPc='200000000', stdrYear='2026')
    H = {'a': dict(u=units([pr('201', '2'), pr('301', '3')], [])), 'b': dict(u=[])}
    r = lambda fl, y='20070101': dict(floor=fl, built=y)
    assert doubt(r('1/4'), ['a'], H) == 32 and doubt(r('2/4'), ['a'], H) == 0 and doubt(r('저/4'), ['a'], H) == 0
    assert doubt(r('1/4'), ['b'], H) == 64 and doubt(r('1/4'), ['없음'], H) == 0


def test_value_mix():
    """가까운 신축이 없거나 300세대 미만이면 동네 시세 위주. 동네 시세가 없으면 비교 단지만"""
    from pipeline.value import mix, loc_adj, Local
    assert mix(100, None, 500, 300) == 100 and mix(100, 64, 200, 300) == pytest.approx(64) and mix(100, 64, 500, 300) == pytest.approx(80)
    assert 64 < mix(100, 64, 500, 2000) < 80
    assert loc_adj((5.0, 17.5), (5.0, 15.5), (-.05, .3)) == loc_adj((5.0, 15.85), (5.0, 15.5), (-.05, .3))   # 상업지 땅값으로 시세를 부풀리지 않음
    assert Local([]).at(127, 37.5, 500, 84, (5., 15.)) is None


def test_local_new_price():
    """구축만 있는 동네에서도 연식 차이를 맞춰 새 아파트 값을 냄"""
    import random
    from datetime import date
    from pipeline.value import Local
    random.seed(1); Y, cs = date.today().year, []
    for k in range(700):
        a = random.choice([2, 5, 8, 15, 25, 35]); p = 100000 * (1 - .01 * a) * random.uniform(.97, 1.03)
        cs.append(dict(n=str(k), x=127.05 + random.uniform(-.03, .03), y=37.55 + random.uniform(-.02, .02), by=Y - a, hh=500, sgg=str(k % 5), loc=(6., 15.5), last={84: (202601, 5, p)}))
    v, n = Local(cs).at(127.05, 37.55, 500, 84, (6., 15.5))
    assert abs(v / 95000 - 1) < .03 and n == 25


def test_bad_ba():
    """정보몽땅 면적 오기: 자릿수를 틀린 값은 버리고, 고밀 도심 사업·용적률이 잘못 적힌 역세권은 남김"""
    from pipeline.redev import bad_ba
    z = lambda ba, bh, pf=None, t='주택정비형 재개발': bad_ba(dict(ba=ba, bh=bh, pf=pf, t=t))
    assert z(933.62, 1456, 270) and z(6389, 1423, 300) and z(1231980, 4099, None, '공동주택재건축')
    assert not z(61000, 1456, 270) and not z(14922, 654, 206, '도시정비형 재개발') and not z(1237, 128, 1334, '도시정비형 재개발') and not z(24729, 103, 127, '공동주택재건축') and not z(None, 500)


def test_villa_by_parcel(tmp_path):
    """필지가 구역에 절반 넘게 들어간 매물만. 고시 경계 바로 밖은 버리고, 추정 경계 바로 밖은 3으로 표시"""
    from shapely.geometry import box
    from pipeline.listings import villa_by_zone
    r = lambda no, x: dict(article_no=no, name='빌라', type='빌라', lat=37.505, lng=x, area=40 + int(no), floor='2/4', bldg='', price=30000, first_seen='2026-12-24', first_price=0, cuts=0, last_cut=None, built='1995', land=None, warranty=None)
    V = [r('1', 127.0099), r('2', 127.0101), r('3', 127.01005)]
    H = {'1': box(127.0098, 37.5049, 127.00995, 37.5051), '2': box(127.01002, 37.5049, 127.0102, 37.5051)}
    f = lambda ap: {q[9]: q[12] for q in villa_by_zone(V, [('z', box(127.0, 37.5, 127.01, 37.51), ap)], home=H).get('z', [])}
    assert f(False) == {'1': 0, '3': 1} and f(True) == {'1': 2, '2': 3, '3': 2}


def test_nosize():
    from pipeline.unit import nosize
    H = {'a': dict(u=[[45.47, 4, 1, 2026, 20]]), 'b': dict(u=[])}
    assert nosize(dict(area=32.95), ['a'], H) == 256 and nosize(dict(area=45.5), ['a'], H) == 0 and nosize(dict(area=32), ['b'], H) == 0 and nosize(dict(area=32), ['없음'], H) == 0


def test_permit_spread():
    """허가구역 줄이 더 많은 필지로만 번지고, 도로를 건너며, 다른 구역 필지는 넘지 않음"""
    from shapely import STRtree
    from shapely.geometry import box
    from pipeline.permit import spread
    G = [box(127 + i * 2e-4, 37.5, 127 + i * 2e-4 + 1.8e-4, 37.5002) for i in range(6)]
    a = G[0].area * 88300 * 110540
    r, u = spread(0, G, [3, 3, 3, 3, 2, 3], [False] * 6, STRtree(G), a * 4, 3)
    assert .95 < r < 1.15 and u.contains(G[3].centroid) and not u.contains(G[4].centroid)
    r, u = spread(0, G, [3] * 6, [False] * 6, STRtree(G), a * 2, 3, lambda b: b == 2)
    assert .95 < r < 1.15 and not u.contains(G[2].centroid)
    assert spread(0, G, [3] * 6, [False] * 6, STRtree(G), a * 2, 3)[1] is None


def test_drop_twins():
    from pipeline.redev import drop_twins
    f = lambda n, a='역촌동 13-1', **k: dict(properties=dict(n=n, gu='은평구', c='역세권장기전세', ba=48018, a=a, **k))
    F = [f('통계'), f('구산역세권 긴 이름', '역촌동 13-1번지 일원'), f('구산역세권', bh=100), f('다른 곳', '역촌동 20')]
    drop_twins(F, 1)
    assert [x['properties']['n'] for x in F] == ['통계', '구산역세권', '다른 곳']


def test_moatown_money_and_rights_dates():
    from pipeline import invest, rules
    assert invest.remain_years({'c': '모아타운', 'si': 0}, None) == invest.SMALL_Y[0]
    assert rules.rights_date({'gu': '광진구', 'n': '자양2동 649번지 일대 모아타운'}) == '2024-05-03'
    assert rules.rights_year({'gu': '구로구', 'n': '개봉 7구역'}) == 2023


def test_stage_k():
    """감정가 배율: 사업이 진행될수록 공시가격에 기대가 붙으므로 낮아짐, 고시 배율은 초기에만"""
    from pipeline.invest import stage_k
    k = [stage_k({'si': s}) for s in (-1, 0, 1, 2, 3, 4, 5)]
    assert k == sorted(k, reverse=True) and k[0] == 1.8 and k[-1] == 1.1
    assert stage_k({'si': 0, 'of': {'kh': 2.5, 'py': 2025}}) == 2.0 and stage_k({'si': 0, 'of': {'kh': 2.5, 'py': 2023}}) == 1.8 and stage_k({'si': 4, 'of': {'kh': 2.5}}) == 1.1 and stage_k({'si': 4, 'c': '가로주택'}) == 1.5


def test_said_zone_moves_only_from_rough():
    """추정 경계가 옆 구역을 덮으면 중개사가 적은 구역으로 옮김. 고시 경계면 그대로"""
    from shapely.geometry import box
    from pipeline.listings import villa_by_zone
    v = lambda n, d: dict(article_no=n, price=10000 + n, lat=37.505, lng=127.005 + n * 1e-4, area=40 + n, floor='1/3', name='', type='빌라', bldg='', first_seen='2026-12-24', first_price=0, cuts=0, last_cut=None, built='1990', land=None, warranty=0, desc=d)
    V = [v(1, '마천3구역 급매'), v(2, '마천1구역 급매'), v(3, '마천3구역 옆')]
    f = lambda ap: {z: sorted(r[9] for r in L) for z, L in villa_by_zone(V, [('송파구|마천1', box(127.0, 37.5, 127.01, 37.51), ap), ('송파구|마천3', box(127.0075, 37.5, 127.02, 37.51), 0)]).items()}
    assert f(1) == {'송파구|마천1': ['2', '3'], '송파구|마천3': ['1']}
    assert f(0) == {'송파구|마천1': ['1', '2', '3']}


def test_sunset_deadlines():
    """도시정비법 20조: 조합설립 → 사업시행인가 신청 3년, 추진위 → 조합 2년, 지정 → 조합 3년 (2년 연장). 옛 구역·소규모·인가받은 곳은 없음"""
    from pipeline.risk import sunset
    b = dict(t='주택정비형 재개발')
    assert sunset(dict(b, si=2, zd='2021-01-21', jo='2022-12-19')) == ['사업시행인가 신청', '2025-12-19', '2027-12-19']
    assert sunset(dict(b, si=1, zd='2025-04-10', cm='2024-11-28'))[1] == '2027-04-10'
    assert sunset(dict(b, si=0, zd='2024-02-29'))[1:] == ['2027-02-28', '2029-02-28']
    assert sunset(dict(b, si=2, zd='2008-05-22', jo='2020-07-01')) is None and sunset(dict(b, si=4, zd='2020-01-01', jo='2021-01-01', sa='2025-01-01')) is None
    assert sunset(dict(b, si=2, zd='2021-01-21', jo='2022-12-19', c='가로주택')) is None and sunset(dict(b, si=2, zd='2021-01-21', jo='2022-12-19', pp='공공')) is None


def test_posts_and_zone_of():
    from pipeline.risk import posts, zone_of
    h = '<li><a href="/cleanup/bbs/vscr.do?cpage=1&amp;bbsClCode=100&amp;bbs.bbsSn=13277"><h3>오류동 4번지 일대 재개발 조합설립계획 공고</h3><div><span>번호 : 468</span> <span>등록일 : 2026-12-23</span><span>등록기관 : 구로구</span> 조회수 : 5</div></a></li>'
    d, g, t, u = posts(h)[0]
    assert (d, g) == ('2026-12-23', '구로구') and t.startswith('오류동 4번지') and '&amp;' not in u
    Z = [dict(gu='구로구', n='오류동4번지일대', a='오류동 4'), dict(gu='구로구', n='오류동 44 일대', a='오류동 44'), dict(gu='노원구', n='상계미도아파트', a='상계동 1')]
    assert zone_of(t, g, Z) == [0] and zone_of('상계미도아파트 재건축사업 공고', '노원구', Z) == [2] and zone_of('아무 공고', '서울특별시', Z) == []


def test_sintong_dates():
    from pipeline.cleanup import plan_dates, upgrade
    row = lambda *c: '<tr>' + ''.join(f'<td>{x}</td>' for x in c) + '</tr>'
    D = plan_dates(row(10, '마포구', '공덕8', '84,389', '1,564', '추진위구성', '2024-12-05') + row(11, '종로구', '가', '1,000', '10', '심의', ''))
    assert D == {('마포구', '공덕8'): ('2024-12-05', '추진위구성')}
    p = dict(si=-1, s='대상지선정'); assert upgrade(p, '2024-12-05', '추진위구성') and p['si'] == 1 and p['zd'] == '2024-12-05'
    q = dict(si=4, s='사업시행', zd='2020-01-01'); assert not upgrade(q, '2024-12-05', '구역지정') and q['si'] == 4


def test_post_tone():
    from pipeline.risk import tone
    assert [tone(t) for t in ('신향빌라 재건축사업 정비구역 해제기한 연장 고시', '○○구역 정비구역 해제 고시', '정비사업전문관리업자 행정처분(업무정지) 취소 공고', '조합설립계획 공고')] == [2, 1, 0, 0]


def test_remaining_years_use_time_already_spent():
    """같은 단계라도 머문 햇수에 따라 남은 기간이 다름. 심의를 마친 곳은 조합설립 직후보다 짧음"""
    from datetime import date
    from pipeline.invest import km_left, remain_years
    assert km_left([(k / 10, True) for k in range(1, 41)], 0) == 2.0 and km_left([(1, True)] * 5, 0) is None
    y = date.today().year; d = lambda n: f'{y - n}-{date.today().month:02d}-01'
    rem, adj = dict(zd=12.7, cm=12.7, jo=8.4, sa=5.0, gc=3.2, ij=2.8), dict(jo=[0, -1, -1.7, -2, -.3, -.3, 0, 0, 0], gc=[0, -.7, -1.1, -1.9, -2.6, -3, -3, -3, -3])
    f = lambda si, **k: remain_years(dict(si=si, **k), {}, rem, adj)
    assert 11.8 <= f(2, jo=d(0)) <= 11.9 and 9.8 <= f(2, jo=d(3)) <= 10 and f(2, jo=d(6)) == 11.9
    assert f(3, jo=d(3)) == 10.2 and remain_years(dict(c='도심복합', si=-1, ds=0, cp=y + 4), {}) == 10 and f(5, gc=d(8)) == 4.0 and f(2) == 11.9


def test_rebuild_plan_and_feas():
    from pipeline.rebuild import plan, feas
    row = lambda *c: '<tr>' + ''.join(f'<td>{x}</td>' for x in c) + '</tr>'
    L = plan(row(83, '자문', '노원구', '상계주공2', '105,577', '2,619', '자문중', '-') + row(112, '자문', '은평구', '신사미성', '-', '-', '자문중', '-') + '<tr><td>합계</td></tr>')
    assert L == [('노원구', '상계주공2', 105577.0, 2619, '자문중', '-'), ('은평구', '신사미성', None, None, '자문중', '-')]
    a = feas(37658, 300, 180, 524, 941, 111, 184100, 218300, 240300 / 131.8)[0]      # 명일 고덕현대: 고시 100.9%
    assert 75 < a < 112
    assert feas(37658, 300, 230, 524, 941, 111, 184100, 218300, 1823)[0] < a and feas(37658, 300, 180, 524, 941, 111, 150000, 180000, 1823)[0] < a  # 지금 용적률이 높거나 새 아파트가 싸면 나빠짐


def test_same_site():
    from pipeline.cleanup import same_site
    q = lambda n, t='주택정비형 재개발', ba=None: dict(n=n, t=t, ba=ba)
    v = lambda n, k='재개발(주택정비형)', ba=50000: dict(n=n, k=k, ba=ba)
    assert same_site(q('가재울7'), v('가재울뉴타운7구역주택재개발정비사업조합'), 72)
    assert same_site(q('미아4(재촉)', '공동주택재건축'), v('미아4재정비촉진구역 주택재건축정비사업조합', '재건축'), 326)
    assert not same_site(q('전농8', ba=93697), v('전농13구역 도시정비형 재개발사업 조합', '재개발(도시정비형)', 21381), 188)
    assert not same_site(q('신길우성4차', '공동주택재건축'), v('신길동96-24역세권 장기전세주택사업', '재개발(도시정비형)', 13497), 171)


def test_late_stage():
    from pipeline.cleanup import step_of
    from pipeline.rules import mark
    assert [step_of(s) for s in ('추진위원회승인', '조합설립추진위원회승인', '조합설립인가', '관리처분인가', '정비계획 수립')] == [1, 1, 2, 5, -1]
    p = dict(gu='노원구', n='가', t='공동주택재건축', s='구역지정', si=0, mst=['조합설립인가', 2]); mark(p, '11350')
    assert '정보몽땅' in p['bx']
    p = dict(gu='노원구', n='가', t='주택정비형 재개발', s='구역지정', si=0, mst=['조합설립인가', 2]); mark(p, '11350')
    assert 'bx' not in p and p['mst']


def test_history():
    from pipeline.cleanup import history, approved
    li = lambda n, ev: f'<li class="foldings-li "><a><span> {n} </span></a><ul>' + ''.join(f'<li> <h3 class="tit"> {d} </h3> [{t}] <br/></li>' for d, t in ev) + '</ul></li>'
    h = history(li('조합설립인가', [('2026- 08- 12', '(변경)인가신청'), ('2026- 09- 10', '(변경)인가')]) + li('사업시행인가', []))
    assert h == {'조합설립인가': [('2026-08-12', '(변경)인가신청'), ('2026-09-10', '(변경)인가')]}
    assert approved(h, '2026-12-27') == {2: ('조합설립', 'jo', '2026-09-10')}
    assert approved(history(li('조합설립인가', [('2026- 08- 12', '(변경)인가신청')])), '2026-12-27') == {}


def test_oldapt_remodel():
    from pipeline.oldapt import remodel, HAN
    s, e, v, m = remodel(30050, 174, 498, 84, 170000, cost=669 / 3.3058, f1=243, n1=572)  # 더샵둔촌포레: 분담금 약 2.6억, 전용 93~95㎡, 74세대 증가
    assert 22000 < s < 33000 and 90 < e < 100 and 70 <= m <= 80
    assert remodel(10000, 350, 400, 80, 200000)[3] <= 400 * .15  # 세대 증가는 법 상한 15%
    assert HAN('목동우성2차 아파트') == '목동우성2'


def test_oldapt_merge_drops_rental_lot():
    from pipeline.oldapt import merge
    b = lambda n, h: dict(bldNm=n, useAprDay='20000101', hhldCnt=h, grndFlrCnt=15, mainPurpsCdNm='공동주택', vlRatEstmTotArea=h * 100, totArea=0, vlRat=0)
    P = dict.fromkeys('ABC', 1)
    O = {'_v': 1, 'A': dict(ol=100, ot='개인', jm='대'), 'B': dict(ol=0, pub=1, ot='국공유', jm='대'), 'C': dict(ol=0, dp='A', ot='개인', jm='대')}
    (ks, _, y, n, fa, _), = merge({'A': [b('가나', 100)], 'B': [b('가나', 80)]}, P, O)
    assert ks == ['A', 'C'] and n == 100 and fa == 10000 and y == 2000  # 임대동 땅은 빼고, 대표 지번이 같은 딸린 땅은 넣음


def test_oldapt_split_and_eased():
    from pipeline.oldapt import split, eased, merge
    b = lambda n, h: dict(bldNm=n, useAprDay='19930101', hhldCnt=h, grndFlrCnt=15, mainPurpsCdNm='공동주택', vlRatEstmTotArea=h * 100, totArea=0, vlRat=0)
    S = split([b('사당우성아파트', 300), b('극동아파트', 100)], [dict(n='사당우성2'), dict(n='극동(105)')])
    assert [(x[0], x[1], [t['n'] for t in x[3]]) for x in S] == [('사당우성', .75, ['사당우성2']), ('극동', .25, ['극동(105)'])]
    assert split([b('우성', 300)], [dict(n='우성')]) == []
    assert eased('제3종일반주거지역', 268, 900)[0] == 360 and eased('제3종일반주거지역', 200, 300)[0] == 400 and eased('제3종일반주거지역', 200, 900) is None
    P = dict.fromkeys('AB', 1)  # 이름이 같아도 거래 단지명이 다르면 다른 단지
    assert len(merge({'A': [b('상계주공', 900)], 'B': [b('상계주공', 900)]}, P, {}, {'A': {'상계주공1'}, 'B': {'상계주공2'}})) == 2


def test_unit_and_known_plan():
    from pipeline.rebuild import unit
    from pipeline.oldapt import remodel
    assert unit(20) == 80 and 99 < unit(45) < 115 and unit(300) == 149
    s, e, v, m = remodel(22900, 225, 656, 63, 247800, f1=350.23, n1=751)  # 자양우성1차 계획
    assert m == 95 and 28000 < s < 38000


def test_remodel_share_never_tiny():
    from pipeline.oldapt import remodel
    for f0 in (140, 192, 240, 290, 380):  # 소형·비싼 동네라도 분담금이 1억 밑으로 내려가면 안 됨 (수서 42㎡, 성수동 새 아파트 40억)
        for e, v in ((42, 340000), (58, 390000), (65, 420000), (84, 200000)):
            n = 1000; ba = n * e / .8 / f0 * 100
            assert remodel(ba, f0, n, e, v)[0] > 10000, (f0, e, v)


def test_gosi_parse():
    from pipeline.gosi import rows, name_of, status, detail
    h = """<table><tr><td>8</td><td>서울특별시 마포구 공고 제2025-1744호</td><td><a href="#" onclick="searchDetail('18845')">마포한강삼성아파트 리모델링 주택조합 조합설립인가 공고</a></td><td>주택상생과</td><td>2025-10-20</td></tr></table>"""
    assert rows(h) == [['2025-10-20', '마포한강삼성아파트 리모델링 주택조합 조합설립인가 공고', '주택상생과', '18845']]
    for t, n in (('신도림우성3차 리모델링주택조합 설립(변경)인가 공고', '신도림우성3차'), ('반포동 엠브이아파트 리모델링주택조합설립변경인가 공고', '엠브이'), ('주택건설공사 감리자(건축) 모집 공고(반포엠브이 리모델링사업)', '반포엠브이'),
                 ('[용역입찰공고]신도림미성아파트 재건축 정밀안전진단 용역', '신도림미성')): assert name_of(t) == n
    L = [['2024-01-01', '가 리모델링주택조합 설립인가 공고', '', '1'], ['2026-01-01', '가 리모델링주택조합 해산인가 공고', '', '2']]
    assert status(L)[:2] == ['리모델링 조합 해산·인가 취소', 'x'] and status(L[:1])[1] == 'r' and status([['2020-01-01', '경로당 공사', '', '3']]) is None
    assert detail('5. 조합원 수: 477명 6. 조합설립동의율(동의면적): 77.63%(29,739.43㎡) → 78.17%(29,943.08㎡) 3. 조합설립인가일: 2022.03.23.(변경일 2025.06.27.)') == dict(mb=477, ag=78.17, ok='2022-03-23')


def test_official_match():
    from pipeline.oldapt import key, official, merge_status
    assert key('가락(1차)쌍용아파트') == key('가락쌍용1차아파트') == '가락쌍용1' and key('목동2차우성') == '목동우성2'
    r = lambda t, **k: ['2026-01-01', t, '', '1'] + ([k] if k else [])
    G = {'구로구': {'구로우성': [r('구로우성아파트 재건축 안전진단 용역')]}, '송파구': {'문정현대': [r('문정현대아파트 리모델링 허가', ad=['문정동3'])], '가락상아2차': [r('가락상아2차아파트 리모델링주택조합 변경인가', ad=['오금동166'])]},
         '양천구': {'목동우성': [r('목동우성아파트 리모델링주택조합 설립인가')]}, '마포구': {'마포한강삼성': [r('마포한강삼성아파트 리모델링 조합설립인가')]}}
    assert official(G, '구로구', '신도림동', {'우성1'}) == ([], None)  # 구로동 우성이지 신도림 우성이 아님
    assert official(G, '송파구', '문정동', {'현대'}, {'문정동62-5'})[0] == [] and official(G, '송파구', '문정동', {'현대'}, {'문정동3'})[0] == ['문정현대']
    assert official(G, '송파구', '오금동', {'상아2'}, {'오금동166'})[0] == ['가락상아2차']
    assert official(G, '양천구', '목동', {'우성'})[0] == ['목동우성'] and official(G, '마포구', '토정동', {'한강삼성'})[0] == ['마포한강삼성']
    G['동작구'] = {'이수신동아4단지': [r('이수신동아4단지아파트 리모델링주택조합 설립인가', ad=['사당동105-2'])]}
    assert official(G, '동작구', '사당동', {'신동아4'}, None)[0] == ['이수신동아4단지'] and official(G, '동작구', '사당동', {'극동(105)'}, None)[0] == []
    gs = ['리모델링 조합설립인가', 'r', '2026-06-18', '9', dict(mb=204, ok='2023-04-14')]
    assert merge_status(None, gs, 'u') == ['리모델링 조합설립인가(2026-06-18, 첫 인가 2023-04, 조합원 204명)', 'r', '2026-06', 'u', 1]
    assert merge_status(['해산 결의', 'x', '2026-09', 'v', 0], gs, 'u')[1] == 'x'  # 언론이 더 최근이면 언론
    assert merge_status(['해산 결의', 'x', '2026-01', 'v', 0], gs, 'u')[1] == 'r'


def test_hsrgst():
    from pipeline.hsrgst import row, rebuild, remodel, advance
    x = dict(PLAT_PLC='서울특별시 구로구 신도림동 312-17', BLDG_NM='', GFA=38477, TOL_HH_CNT=0, APRV_YMD='2026-09-30', BGNCST_YMD='', USE_INSP_YMD='')
    assert row(x)[:4] == ['구로구', '신도림동', 312, 17] and row({**x, 'GFA': 120}) is None and row({**x, 'GFA': 49102842}) is None  # 집수리·소수점 빠진 줄
    r = lambda gfa, d, nm='', hh=0, end='': ['구로구', '신도림동', 312, 17, nm, gfa, hh, d, '', end]
    assert remodel([r(38477, '2026-09-30')], 16428, 169, True)[7] == '2026-09-30' and remodel([r(38477, '2026-09-30')], 16428, 169, False) is None
    assert remodel([r(55199, '2019-04-05'), r(55199, '2026-07-03')], 40000, 656, 2) is None and remodel([r(364250, '2021-05-04')], 249000, 2123, 1) is None and remodel([r(41000, '2026-10-19')], 28000, 200, 2)  # 예전부터 같은 연면적 = 지금 건물(지하 포함)의 수리 허가
    assert remodel([r(38477, '2026-09-30', end='2026-11-01')], 16428, 169, True) is None and rebuild([r(1, '2026-01-01', '가락극동아파트 재건축정비사업', 999)])[6] == 999
    D = {1: [['송파구', '가락동', 192, 0, '가락극동아파트 재건축정비사업', 200000, 999, '2026-08-31', '', '']], 2: [['강북구', '미아동', 3, 0, '미아3재정비촉진구역 주택재개발 정비사업', 150000, 1037, '2021-07-16', '', '']]}
    F = [dict(properties=p) for p in (dict(n='가락극동', gu='송파구', t='공동주택재건축', s='건축심의', si=3, jo='2020-06-26', bh=999, a='가락동192'),
                                      dict(n='미아3구역 가로주택정비사업', gu='강북구', c='가로주택', t='가로주택정비사업', s='조합설립인가', si=2, a='미아동 7'))]
    advance(F, D); assert (F[0]['properties']['si'], F[0]['properties']['sa']) == (4, '2026-08-31') and F[1]['properties']['si'] == 2
    from pipeline.rules import mark
    mark(F[0]['properties'], '11710'); assert F[0]['properties'].get('bx') and 'bxe' not in F[0]['properties']  # 인가가 났으니 3년 지연 예외 안내가 사라짐


def test_real_gfa():
    from pipeline.oldapt import remodel
    from pipeline.rebuild import feas, CAP_K
    a = remodel(6000, 397, 240, 80, 364700, k=CAP_K, cost=1137 / 3.3058, gfa=50000)[0]
    assert 50000 < a < 63000 and remodel(6000, 397, 240, 80, 364700, k=CAP_K, cost=1137 / 3.3058, gfa=60000)[0] > a  # 청담건영 약 5.7억. 허가 연면적이 크면 분담금도 큼
    q = (40000, 300, 180, 555, 999, 123, 150000, 200000, 2000)
    assert feas(*q, under=1.8)[0] < feas(*q)[0]


def test_notice_parse():
    from pipeline.notice import parse, places
    a = parse("""4. 토지등소유자별 분담금 추산액 및 산출근거
 ∙ 추정비례율 산정방식 : (총 수입 – 총 지출) / 종전자산 총액 X 100%
 ∙ 추정비례율 : 104.18%
   ⇛ (1,732,180백만 – 1,121,655백만) / 585,975백만 X 100 ≒ 104.18%
∙ 공동주택 소유자 = 2025년 공동주택 공시가격 × 보정률(1.60~2.10)
 - 토지 = 개별공시지가(2025년) × 토지면적 × 보정률(1.80~2.05)
권리자 분양가 추정액(a)
전용 59㎡형
760백만
X 추정비례율
(104.18%)
전용 84㎡형
951백만""")
    assert a['r'] == 104.18 and (a['inc'], a['exp'], a['old']) == (17321.8, 11216.6, 5859.8) and (a['s59'], a['s84']) == (76000, 95100) and a['kh'] == 1.85 and a['kl'] == 1.925
    b = parse("""추정 비례율
기정 추정비례율 : 100.92% →(3,601,732,346천원-1,286,474,522천원)/2,293,943,000천원
변경 추정비례율 : 90.67% →(5,666,770,000천원-2,092,050,000천원)/3,942,170,000천원
권리자 분양가 추정액 (a)(만원)
59㎡형
68,580
84㎡형
86,490""")
    assert b['r'] == 90.68 or b['r'] == 90.67; assert b['old'] == 39421.7 and b['s84'] == 86490  # 변경 고시는 뒤의 값
    c = parse('추정비례율 산정방식 : (총 수입 － 총 사업비) ÷ 종전 총액 × 100 추정비례율 : 88.47% 총 수입 2,143,075,000천원 공사비 비율 50% 100,000,000천원 50,000,000천원 100,000,000천원')
    assert c['r'] == 88.47 and 'old' not in c  # 우연히 맞는 50%에 속지 않음
    assert places('신금호2역세권(금호동2가 421-1번지 일원) 장기전세주택') == ['금호동2가421-1']


def test_notice_attach():
    from datetime import date
    from pipeline.notice import attach
    d = str(date.today().year) + '-01-05'
    f = lambda **k: dict(properties=dict(dict(si=1, gu='양천구', t='공동주택재건축', a=''), **k))
    F = [f(n='목동1단지', of=dict(r=80, d='2020-01-01', nw=1)), f(n='목동10단지'), f(n='목동1구역', t='주택정비형 재개발'), f(n='어떤구역', t='주택정비형 재개발', a='신월동 72')]
    r = lambda t, **k: dict(c='11470NTC1', d=d, no='1', o='양천구', u='u', t=t, **k)
    attach(F, {1: r('목동1단지 아파트 재건축 정비사업 정비계획 결정', r=101.3, s84=162210), 2: r('신월동 72번지 일대 주택정비형 재개발사업', r=98.3, j=['신월동72']), 3: r('목동10단지 재건축', r=245.0)})
    of = [x['properties'].get('of') for x in F]
    assert of[0]['r'] == 101.3 and 'nw' not in of[0] and of[1] is None and of[2] is None and of[3]['r'] == 98.3


def test_share_matches_notices():
    from pipeline.rebuild import share, feas, SALE84
    a = share(178980, 300, 2280, 3852, 568, 197500, 238800)  # 목동13단지: 고시로 계산한 84㎡ 분담금 약 −0.5억 (지금 시세 환산)
    b = share(24120, 300, 720, 962, 130, 107000, 127200)    # 창동상아1차: 약 8억
    assert -40000 < a < 30000 and 60000 < b < 100000
    r, val, _, s = feas(178980, 300, 145, 2280, 3852, 568, 197500, 238800, 4000)
    assert abs(238800 * SALE84 - val * r / 100 - s) < 1  # 환산 비례율로 지도 계산을 하면 같은 분담금
    assert share(178980, 600, 2280, 3852, 568, 197500, 238800) == share(178980, 400, 2280, 3852, 568, 197500, 238800)
