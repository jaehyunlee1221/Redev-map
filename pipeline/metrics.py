"""필지 단위 집계: 건축물(노후·신축·호수) / 소유(추정 소유자 수·국공유)"""
import datetime
from collections import defaultdict, Counter
from .common import CFG

R = CFG['rules']
YEAR = R['base_year'] or datetime.date.today().year


def year(d):  # '19880512' → 1988, 결측 → None
    d = str(d or '').strip()[:4]
    return int(d) if d.isdigit() and int(d) > 1800 else None


def is_old(b):  # True/False, 사용승인일 미상이면 None
    y = year(b.get('useAprDay'))
    if y is None: return None
    rc = any(k in (b.get('strctCdNm') or '') for k in R['rc_keywords'])
    return YEAR - y >= R['old_years']['rc' if rc else 'other']


def pnu_of(b):  # 건축물대장 → PNU (대지구분 1=산 → '2')
    return b['sigunguCd'] + b['bjdongCd'] + ('2' if str(b.get('platGbCd')) == '1' else '1') \
        + str(b.get('bun') or 0).zfill(4) + str(b.get('ji') or 0).zfill(4)


def num(v):
    try: return float(v or 0)
    except ValueError: return 0.0


def units_floor(b):
    """호수밀도용 동수: 공동주택은 세대가 가장 많은 층의 세대수를 동수로 셈 (서울시 도시정비 조례 2조 5호) → 세대수 ÷ 지상층수로 근사, 나머지는 1동"""
    h, f = max(num(b.get('hhldCnt')), num(b.get('hoCnt'))), num(b.get('grndFlrCnt'))
    return max(1, -int(-h // f)) if '공동주택' in (b.get('mainPurpsCdNm') or '') and h and f else 1


def agg_bldgs(bs):  # 주건축물만
    m = [b for b in bs if str(b.get('mainAtchGbCd', '0')) == '0']
    old = [is_old(b) for b in m]
    ys = [y for y in map(year, (b.get('useAprDay') for b in m)) if y]
    return dict(nb=len(m), hd=sum(map(units_floor, m)), no=sum(o is True for o in old), nu=sum(o is None for o in old),
                nn=sum(YEAR - y < R['new_years'] for y in ys),
                ta=round(sum(num(b.get('totArea')) for b in m)),
                va=round(sum(num(b.get('vlRatEstmTotArea')) or num(b.get('totArea')) for b in m)),  # 용적률 산정 연면적
                oa=round(sum(num(b.get('totArea')) for b, o in zip(m, old) if o)),
                ho=sum(int(num(b.get('hoCnt'))) for b in m if '집합' in (b.get('regstrGbCdNm') or '')),
                hh=sum(int(num(b.get('hhldCnt')) + num(b.get('fmlyCnt'))) for b in m),
                y0=min(ys, default=None), y1=max(ys, default=None),
                pa=round(max((num(b.get('platArea')) for b in m), default=0)),  # 대장상 대지면적 (아파트 단지는 여러 필지 합)
                vr=round(max((v for v in (num(b.get('vlRat')) for b in m) if 0 < v < 2000), default=0)),  # 대장에 적힌 용적률
                pu=(max(m, key=lambda b: num(b.get('totArea'))).get('mainPurpsCdNm') or '').strip() if m else '')  # 주용도 (연면적 가장 큰 건물)


UNIT = ('agbldgSn', 'buldDongNm', 'buldFloorNm', 'buldHoNm', 'buldRoomNm')
LAND = ('0000',) * 5


def unit(r):  # 구분소유 단위 (동·층·호). 일반 토지는 LAND
    return tuple(r.get(k) or '0000' for k in UNIT)


def owner_class(v):
    """소유구분(posesnSeCodeNm) → 개인 / 법인 / 국공유 / 종중 / 종교단체 / 기타"""
    v = v or ''
    return ('국공유' if '유지' in v or '국유' in v else '법인' if '법인' in v else '종중' if '종중' in v else '종교단체' if '종교' in v
            else '개인' if '개인' in v or '외국' in v else '기타')


def agg_owners(rows):
    """ol = 구분소유 단위(공유는 대표 1인), oh = 공유자 각각 → 추정 소유자 수 범위.
    같은 사람이 여러 필지·호를 가진 경우는 구분 불가(실제보다 많게 잡힘)."""
    if not rows: return None
    pub = lambda r: '유지' in (r.get('posesnSeCodeNm') or '')  # 국유지·시도유지·구유지 등
    sn, co = defaultdict(set), defaultdict(int)
    for r in rows:
        if pub(r): continue
        u = unit(r)
        sn[u].add(r.get('cnrsPsnSn'))
        if u == LAND: co[u] = max(co[u], int(num(r.get('cnrsPsnCo'))))  # 공유인수는 토지 공유에만 의미 (집합건물 호별 행엔 대지 전체 공유자 수가 붙음)
    r0 = rows[0]
    return dict(ol=len(sn), oh=sum(max(len(sn[u]), co[u], 1) for u in sn), pub=int(not sn),
                ar=round(num(r0.get('lndpclAr')), 1),  # 주의: 공유·집합 필지는 지분 면적 → build에서 도형 면적으로 덮어씀
                jm=r0.get('lndcgrCodeNm') or '',
                gj=int(num(r0.get('pblntfPclnd'))), cg=max(str(r.get('ownshipChgDe') or '') for r in rows)[:7],
                ot=Counter(owner_class(r.get('posesnSeCodeNm')) for r in rows).most_common(1)[0][0])  # 주된 소유자 유형 (행 수 기준)
