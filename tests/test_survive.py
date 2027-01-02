from pipeline.survive import chain, exposure, yr


def test_chain():
    c = chain({4: (.3, .0), 2: (.1, .1), 1: (.1, .3)})
    assert c == {4: .98, 2: .49, 1: .12}


def test_exposure():
    P = [dict(cm='2010-01-01', jo='2014-01-01'), dict(jo='2013-01-01')]  # 추진위 2년(2012~13) 뒤 조합, 조합은 머무는 중
    py, ev = exposure(P, yr('2012-01-01'), yr('2016-01-01'), yr('2020-01-01'))
    assert abs(py[1] - 2) < .01 and abs(py[2] - 5) < .01 and ev == {1: 1}
