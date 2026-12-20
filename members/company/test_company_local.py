"""Offline tests: py -B members/company/test_company_local.py [run directory]"""
import sys, json, re
from pathlib import Path
from company_data import profile, assemble
from company_analysis import compose
from build_preview import read,web,optional_rows

def test_profiles():
    cases=[('108','제조 및 생산','제조업'),('47','소매 점포','유통업'),('63','플랫폼 서비스','IT·플랫폼'),
           ('41','건설공사','건설업'),('641','예금 은행','은행'),('661','증권 중개','증권'),('65','보험업','보험'),('41','소프트웨어','공통')]
    for code,desc,want in cases:
        p=profile({'ksic':{'code':code}},desc,{'매출액','영업이익','영업이익률','당기순이익','영업현금흐름','유동비율','자산총계'})
        assert p['kind']==want
        if p['financial']:
            assert '유동비율' not in p['safety'] and '영업현금흐름' not in p['quality'] and '영업이익률' not in p['cards']
    bank=profile({'ksic':{'code':'641'}},'은행 예금',{'순이자마진','당기순이익'})
    assert '순이자마진' in bank['cards'] and '고정이하여신비율' in bank['missing']

def test_boundaries():
    # Isolated inputs only. No company runs, network or generated report files.
    assert optional_rows('## 재무 표','사업부문별 매출','rid')==[]
    assert optional_rows('## 사업부문별 매출\n미공시','사업부문별 매출','rid')==[]
    assert optional_rows('## 지표 표\nmetric_id,값\na,0','지표 표','metric_id')[0]['값']=='0'
    common=profile({'ksic':None},None,{'매출액':0,'영업이익':None})
    assert common['cards']==['매출액'] and common['kind']=='공통'
    conflict=profile({'ksic':{'code':'108'}},'은행업 및 생산',{'영업이익률','재고자산'})
    assert conflict['kind']=='공통' and not conflict['special']
    bank=profile({'ksic':{'code':'641'}},'은행 예금',{'순이자마진':0,'고정이하여신비율':None})
    assert bank['cards']==['순이자마진'] and '고정이하여신비율' in bank['missing']
    lab=dict(facts={'F1':dict(key='순이자마진',year=3,value=0)},plan=bank,
             years=[1,2,3],hist={},shares={},regions=[])
    sections=compose(lab,{}, {})
    assert set(sections)=={'핵심 요약'} and sections['핵심 요약']['refs']==['F1']
    lab['facts'].clear()
    assert not compose(lab,{}, {})
    lab.update(plan=common,regions=[dict(name='구분',s0=0)],shares={'기타':0})
    assert not compose(lab,{}, {})

def check_run(out):
    get=lambda name:json.loads(read(out/name))
    files=[Path(f) for f in get('inputs.json') if not f.endswith('.md')]
    d,excerpt=assemble(*files)
    lab=get('evidence.json')
    assert json.loads(json.dumps(d['company']['lab']))==lab
    html=json.loads(web.DATA_BLOCK.search(read(out/'report.html'))[2])
    parts=get('analysis.json')
    assert html['company']['lab']['sections']==parts
    assert html['company']['lab']['facts']==lab['facts']
    review=get('review.json')['원고'] if (out/'review.json').exists() else (get('draft.json') if (out/'draft.json').exists() else {})
    text=dict(re.findall(r'(?ms)^\[(E[123])\] (.*?)(?=^\[E|\Z)',excerpt))
    generated=compose(lab,review,text)
    assert set(generated)==set(parts)
    for k,a in generated.items():
        assert a['template']==parts[k]['template']
        assert parts[k]['text'] in read(out/'report.md')
    assert len(list(out.glob('attempt-*.txt')))<=4
    for k in ['summary','industry','valuation','conclusion']:
        assert d[k]==html[k]
    return len(parts)

if __name__=='__main__':
    test_profiles()
    test_boundaries()
    print('Profile selection OK')
    if len(sys.argv)>1:print('Verified sections:',check_run(Path(sys.argv[1])))
