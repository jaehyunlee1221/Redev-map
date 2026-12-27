"""매수 제한 판정 (config.yaml regulation) → 구역 속성 bx(매수 제한 사유) / pm(실거주 의무로 전세 끼고 매수가 어려운 사유)
  - 조합원 지위 양도 제한 (투기과열지구): 재건축은 조합설립인가, 재개발은 관리처분인가, 가로주택·소규모재건축·소규모재개발은 조합설립인가 이후
    → 그 뒤에 산 사람은 원칙적으로 현금청산 (도시정비법 39조 2항, 소규모주택정비법 24조). 매도인 10년 보유·5년 거주 등 예외는 물건마다 확인
  - 토지거래허가구역: 아파트(국토부 지정), 신통기획·공공재개발(서울시 지정) — 필지별 토지이용계획으로 확인 (permit.py)
  규제가 바뀌면 config.yaml만 고치면 됨"""
import calendar
from datetime import date
from .common import CFG

REG = CFG['regulation']
SMALL_UNION = ('가로주택', '소규모재건축', '소규모재개발')          # 조합설립인가부터 제한
SMALL = SMALL_UNION + ('자율주택',)


def is_shift(p):
    """역세권 장기전세 계열인지: 서울플랜+ 분류(c) 또는 서울시 통계의 역세권 도시정비형 재개발(yk: 1=서울플랜+에서 확인, 2=이름으로 추정)"""
    return p.get('c') == '역세권장기전세' or bool(p.get('yk'))


def is_apt(p):
    """아파트 재건축인지 (단독주택재건축·소규모는 빌라 매물로 봄)"""
    t = p.get('t') or ''
    return '재건축' in t and p.get('c') not in SMALL and '단독' not in t


def transfer_until(p):
    """도심복합: 현물보상 지위를 넘겨받을 수 있는 마지막 날 (복합사업계획 승인 + 6개월). 승인 전이면 None, 승인일을 모르면 이미 지난 것으로"""
    ok = str(p.get('ok') or '')
    if not ok: return None
    if len(ok) < 10: return '0000-00-00'
    y, m = divmod(int(ok[:4]) * 12 + int(ok[5:7]) - 1 + 6, 12)
    return f'{y}-{m + 1:02d}-{min(int(ok[8:]), calendar.monthrange(y, m + 1)[1]):02d}'


def blocked(p, sgg):
    """조합원 지위를 넘겨받을 수 없는 단계면 사유, 아니면 None. si: 2=조합설립 … 5=관리처분"""
    if not any(str(sgg).startswith(str(x)) for x in REG['overheated']): return None
    si, c, t = p.get('si', -1), p.get('c'), p.get('t') or ''
    if c in SMALL_UNION: return f'{c} 조합설립인가 이후' if si >= 2 else None
    if c == '도심복합':
        until = transfer_until(p)
        return '복합사업계획 승인 뒤 6개월이 지나 새 집 받을 지위를 넘겨받기 어려움' if until and until < str(date.today()) else None
    if c in SMALL or c in ('모아타운', '역세권활성화', '역세권안심주택'): return None
    cs = p.get('mst') or [None, -1]
    late = f'정보몽땅에 {cs[0]} 단계로 나옴 ' + ('(인가일은 아직 안 올라옴, 구청 확인)' if len(cs) > 2 else '(인가 전일 수도 있어 구청 확인)')
    if '재건축' in t: return '재건축 조합설립인가 이후' if si >= 2 else late if 2 <= cs[1] < 8 else None
    return '재개발 관리처분인가 이후' if si >= 5 else late if 5 <= cs[1] < 8 else None


def delayed(p, today=None):
    """재건축이 3년 넘게 늦어져 조합원 지위 양도 제한이 한시적으로 풀렸을 수 있는 구역이면 설명 (도시정비법 39조 2항 7호, 시행령 37조 3항)
    ① 조합설립 3년이 지나도록 사업시행인가 신청이 없음 ② 사업시행인가 3년이 지나도록 착공 못 함. 둘 다 3년 이상 가진 매도인만. 신청일 자료는 없어 인가 여부로만 봄"""
    if '재건축' not in (p.get('t') or '') or p.get('c') in SMALL: return None
    t = str(today or date.today()); old, si = f'{int(t[:4]) - 3}{t[4:]}', p.get('si', -1)
    jo, sa = str(p.get('jo') or ''), str(p.get('sa') or '')
    if si in (2, 3) and len(jo) == 10 and jo < old and not sa: return f'조합설립({jo[:7]}) 뒤 3년이 지났고 사업시행인가 기록이 없음. 인가를 신청하기 전이면 3년 이상 가진 매도인의 집은 승계 가능'
    if 4 <= si <= 6 and len(sa) == 10 and sa < old and not p.get('cs'): return f'사업시행인가({sa[:7]}) 뒤 3년이 지났고 착공 기록이 없음. 착공 전이면 3년 이상 가진 매도인의 집은 승계 가능'
    return None


def permit(p, sgg):
    """토지거래허가 → 실거주 의무로 전세를 끼고 사기 어려우면 사유. 필지 자료(pz, permit.py)를 먼저 보고, 없으면 사업 종류로 추정"""
    if is_apt(p) and any(str(sgg).startswith(str(x)) for x in REG['apt_permit']): return f"아파트 토지거래허가구역 (~{REG['apt_permit_until']})"
    if p.get('c') in SMALL + ('모아타운',) or p.get('si', -1) >= 6: return None  # 모아타운은 도로 필지만 대상. 착공 뒤는 이미 묶임이 풀렸거나 살 물건이 없음
    pub, st, z = p.get('pp') == '공공' and '재개발' in (p.get('t') or ''), REG['sintong_permit'] and (p.get('c') == '신통기획' or p.get('st')), p.get('pz')
    if z:
        a, b, n = z
        if a >= (.2 if pub or st else .5) and (pub or st or a - b >= .3 or ('주택정비형' in (p.get('t') or '') and p.get('gu') != '종로구')):
            return f"{'공공재개발 ' if pub else '신통기획 ' if st else ''}토지거래허가구역" + ('' if a >= .8 else f' (필지의 {a:.0%}가 해당, 지번 확인)')
        if not (st and p.get('si', -1) < 0): return None  # 후보지는 자료를 받은 뒤 새로 묶였을 수 있어 아래로
    if pub: return '공공재개발은 대부분 토지거래허가구역'
    return '신통기획 대상지는 대부분 토지거래허가구역' if st else None

def rights_date(p):
    """공고로 확인한 권리산정기준일 (config rights_dates) → 'YYYY-MM-DD' 또는 None"""
    return next((d for d, L in (REG.get('rights_dates') or {}).items() if [p.get('gu'), p.get('n')] in L), None)


def rights_year(p):
    """권리산정기준일 근사 연도: 이 해부터 준공된 신축 빌라는 분양권이 없을 수 있음 (실제 기준일은 구역마다 고시 → 확인 필요).
    구역지정일이 있으면 그 해, 후보지·소규모는 config 기본값. 아파트 재건축은 해당 없음"""
    if is_apt(p): return None
    d = rights_date(p)
    if d: return int(d[:4]) + (d[5:7] == '12')  # 준공 연도로만 거르므로, 12월이면 다음 해 준공부터
    base = REG['rights_shift_year' if is_shift(p) else 'rights_default_year']
    return min(int(p['zd'][:4]), base) if p.get('zd') and p.get('c') not in SMALL else base


def caution(p):
    """사업별 매수 조건. 도심복합: 후보지 선정일(2021.6.29 이전 발표지는 2021.6.29) 뒤에 사면 원칙은 현금청산,
    무주택자가 현물보상 지위승계 특약을 맺고 사업자(LH·SH) 확인을 받으면 예외 (공공주택특별법, 2025.8.1 이후 소유권 이전분)"""
    if p.get('c') == '도심복합':
        until = transfer_until(p)
        if until and until < str(date.today()): return None
        hd = f"우선공급 기준일 {p['hd']} 뒤에 사면 원칙은 현금청산. " if p.get('hd') else ''
        return (hd + '무주택자만 예외: 현물보상 지위승계 특약을 계약에 넣고 LH·SH 확인을 받아야 새 집을 받음. 매도인이 기준일 전부터 가진 사람인지도 확인'
                + (f'. 복합사업계획 승인 뒤 6개월({until})까지만 가능' if until else ''))
    if p.get('c') == '모아타운':
        return '모아타운은 안에서 여러 조합(가로주택 등)으로 나뉘어 따로 진행됨. 조합설립인가가 난 조합의 집은 지금 사면 원칙적으로 조합원이 못 되고 현금청산. 돈 계산은 200세대 안팎 단지가 된다고 보고 어림한 값이라, 이 집이 어느 조합에 드는지와 그 조합의 분담금 추정을 꼭 확인'
    if p.get('yk'):
        return '역세권 재개발(정비계획 방식): 정비계획 공람 공고 뒤 지은 빌라는 현금청산. ' + ('장기전세 방식인지는 이름으로 추정한 것이라 확인 필요' if p['yk'] == 2 else '')
    if p.get('c') == '역세권장기전세':
        return '재개발(정비계획) 방식인지 먼저 확인: 지구단위계획·주택법 방식이면 조합원 구조가 다름. 정비계획 공람 공고 뒤 지은 빌라는 현금청산'
    if p.get('st') and p.get('pz') and not permit(p, REG['overheated'][0]) and p.get('si', -1) < 6:
        return '신통기획 구역이지만 필지 자료에는 토지거래허가구역 표시가 없어 전세를 끼고 살 수 있다고 계산함. 계약 전에 토지이음에서 지번으로 확인'
    return None


def sunset(p):
    from .risk import sunset as f
    return f(p)


def mark(p, sgg):
    """구역 속성에 bx·pm·ry를 새로 적음 (bxe = 매수 제한이지만 3년 지연 예외로 풀렸을 수 있음)"""
    for g, n, s, si, k, d in REG.get('stage_fix') or []:
        if p.get('gu') == g and p.get('n') == n and p.get('si', -1) < si: p.update({'s': s, 'si': si, k: d})
    if p.get('mst') and p['mst'][1] <= p.get('si', -1): p.pop('mst')
    bx = blocked(p, sgg)
    for k, v in dict(bx=bx, bxe=delayed(p) if bx else None, pm=permit(p, sgg), ry=rights_year(p), ryd=rights_date(p), cv=caution(p), sd=sunset(p)).items():
        if v: p[k] = v
        else: p.pop(k, None)
