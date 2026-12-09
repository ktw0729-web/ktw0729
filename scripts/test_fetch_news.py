import fetch_news as f
a = f.toks("[속보] 삼성전자, 미국 데이터센터 냉각업체 모덱서스 19조원에 인수")
b = f.toks("[속보]삼성전자, 美 냉각업체 모덱서스 19조원 인수")
assert f.same_story(a, b)
assert not f.same_story(a, f.toks("3분기 경제 1.1%성장…설비투자 늘고 민간소비 줄어"))
assert [x["h"] for x in f.pick([{"h": "삼성전자 모덱서스 인수"}, {"h": "삼성전자, 모덱서스 인수 발표"}, {"h": "철도노사 교섭 중단"}], [])] == ["삼성전자 모덱서스 인수", "철도노사 교섭 중단"]
print("ok")
