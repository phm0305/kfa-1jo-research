"""Offline company enrichment. Arguments: new run folder, source report.html, matching bundle.txt, optional cached DART XML."""
import sys, re, json, csv, io, pathlib, pandas as pd
P=pathlib.Path

member=P(__file__).resolve().parent
root=member.parents[1]

sys.path[:0]=[str(root/'engine'),str(root/'research-center')]
import web_report as web,market

read=lambda p:p.read_text(encoding='utf-8-sig')

def optional_rows(bundle,heading,first):
    marker='## '+heading
    if marker not in bundle:return []
    lines=bundle.split(marker,1)[1].split('\n## ')[0].strip().splitlines()
    start=next((j for j,line in enumerate(lines) if line.startswith(first+',')),None)
    if start is None:return []
    return list(csv.DictReader(io.StringIO('\n'.join(lines[start:]).split('\n\n')[0])))

def prepare(report,bundle,*files):
    d=json.loads(web.DATA_BLOCK.search(read(report))[2])
    b=read(bundle)
    ticker=d['meta']['ticker']
    Y=int(d['company']['periods'][-1])
    assert f"({ticker}) {Y} 사업보고서 기준" in b and d['meta']['name'] in b.splitlines()[0]
    fin=optional_rows(b,'재무 표','rid')
    seg=optional_rows(b,'사업부문별 매출','rid')
    years=list(range(Y-2,Y+1))
    if not fin:raise ValueError('연간 재무 표가 없어 실적을 확인할 수 없습니다.')
    fin=[r for r in fin if r['기준']=='연결']
    if not fin:raise ValueError('개인 실행기는 연결 재무제표만 지원합니다. 별도 자료는 연결로 대체할 수 없습니다.')
    def number(x):return float(x) if x not in ('',None) else None
    hist={}; raw={}
    for r in fin:
        if not r.get('값') or r['상태']=='확인 필요' or r['항목'].startswith('기본주당'):continue
        k=r['항목'].replace('(연간)','')
        if not r.get('연도') or int(r['연도']) not in years:continue
        scale={'원':1,'천원':1000,'백만원':1000000,'억원':100000000}.get(r['단위'])
        if scale is None:continue
        y=int(r['연도']);amount=int(r['값'])*scale
        if (k,y) in raw and raw[k,y]!=amount:raise ValueError('같은 기간의 연결 계정 충돌 · '+k)
        hist.setdefault(k,{})[y]=round(amount/1e8,1)
        raw[k,y]=amount
    for r in d['company']['rows']:
        k=r['item'].split(' (M')[0].replace('(연간)','')
        for y,val in zip([Y-1,Y],[r['prev'],r['curr']]):
            if val is None:continue
            if y in hist.get(k,{}):assert hist[k][y]==val
            hist.setdefault(k,{})[y]=val
    regions={};items=[];audit=[]
    for r in seg:
        if not r.get('연도') or not r.get('값') or not r.get('값(억원)') or r['기준']!='연결' or r['상태']=='확인 필요':continue
        y=int(r['연도']);v=number(r['값(억원)'])
        a=re.fullmatch(r'지역 (외부매출|부문영업손익)\((.+)\)',r['항목'])
        if a and y in (Y-1,Y):
            k=a[2]; key=('s' if a[1]=='외부매출' else 'p')+str(Y-y)
            reg=regions.setdefault(k,{'name':k,'src':r['source_id']})
            assert key not in reg
            reg[key]=v
        a=re.fullmatch(r'품목 매출\((.+), (합계|소계)\)',r['항목'])
        if a and y==Y and 'II. 사업의 내용' in r['rid'] and '총계' not in a[1] and (a[2]=='합계' or '에누리' in a[1]):
            items.append([a[1],v,r['source_id']])
    if files:
        xml=read(files[0]);assert 'rcpNo='+files[0].stem in b
        tags=re.findall(r'<TE ACODE="([^"]+)" ACONTEXT="([^"]+)"[^>]*>([^<>]+)</TE>',xml)
        def get(code,y,when='d',extra=False):
            vals={int(v.replace(',','')) for a,ctx,v in tags if (a==code or (extra and code in a)) and re.match(r'\w+?'+str(y)+when+'FY_',ctx) and '_ConsolidatedMember' in ctx and (extra or ctx.endswith('_ConsolidatedMember')) and re.fullmatch(r'[-0-9,]+',v)}
            if len(vals)==1:
                n=vals.pop();audit.append([y,code,n]);return n
        for y in years:
            for k,code,when in [('지배주주순이익','ProfitLossAttributableToOwnersOfParent','d'),('지배주주자본','EquityAttributableToOwnersOfParent','e'),('영업현금흐름','CashFlowsFromUsedInOperatingActivities','d')]:
                n=get('ifrs-full_'+code,y,when)
                if n is None:continue
                assert raw.get((k,y),n)==n
                raw[k,y]=n;hist.setdefault(k,{})[y]=round(n/1e8,1)
        y=Y-1
        issued=get('ifrs-full_NumberOfSharesIssued',y,'e',True)
        treasury=get('NumberOfTreasuryStockOfStatusOfTreasuryStock',y,'e',True)
        eligible=get('StocksEligibleForDividendsCommonStock',y,'d',True)
        if issued and treasury!=None and issued-treasury==eligible and eligible>0 and all((k,y) in raw for k in ['지배주주순이익','지배주주자본']):
            def frame(pairs):
                return pd.DataFrame([dict(항목=k,값=v,기준일=f'{y}-12-31',상태='형식 통과',rid=files[0].stem+'|'+k+'|'+str(y),source_id='X'+files[0].stem) for k,v in pairs])
            rec=frame([('지배주주순이익(연간)',raw['지배주주순이익',y]),('지배주주자본',raw['지배주주자본',y])])
            sh=frame([(market.SHARES_ITEMS[0],issued),(market.SHARES_ITEMS[2],eligible)])
            metrics=market.valuation_metrics(rec,pd.DataFrame(),sh,'',y,1)
            for _,r in metrics.iloc[:2].iterrows():hist.setdefault(r['지표'],{})[y]=round(r['값'],2)
            audit.append([y,'연말 유통보통주',eligible])
    import engine
    frame23=pd.DataFrame(fin)
    frame23['종목코드']=ticker
    frame23['기준일']=frame23['연도']+'-12-31'
    frame23['값']=pd.to_numeric(frame23['값'])
    frame23['출처']=frame23['source_id']
    frame23['비고']=''
    for _,r in engine.compute_metrics(frame23,engine.METRIC_SPECS,ticker,str(Y-2)+'-12-31').iterrows():
        if pd.notna(r['값']):hist.setdefault(r['지표'],{})[Y-2]=round(r['값'],2)
    for r in optional_rows(b,'지표 표','metric_id'):
        if r['지표']=='수출 비중' and r['값']:hist.setdefault('수출 비중',{})[int(r['기준일'][:4])]=float(r['값'])
    growth={k:100*(raw[k,Y]/raw[k,Y-1]-1) for k,y in raw if y==Y and raw.get((k,Y-1),0)>0 and raw[k,Y]>=0}
    lab=dict(growth=growth,hist=hist,years=years,items=items,regions=list(regions.values()),audit=audit,doc=files[0].stem if files else '',scope='연결')
    d['company']['lab']=lab
    for r in d['company']['rows']:
        k=r['item'].split(' (M')[0].replace('(연간)','')
        if k in hist:
            r['prev']=hist[k].get(Y-1); r['curr']=hist[k].get(Y)
    return d,raw,fin,seg,b

if __name__=='__main__':
    out=P(sys.argv[1]).resolve()
    assert out.parent==(member/'runs').resolve() and not out.exists()
    d,*_=prepare(*map(P,sys.argv[2:]))
    lab=d['company']['lab']
    if (member/'section.html').exists():
        out.mkdir()
        path=out/'report.html'
        assert not path.exists()
        web.write_html(d,path,{'company':out.parent.parent/'section.html'})
        (out/'evidence.json').write_text(json.dumps(lab,ensure_ascii=False,indent=2),encoding='utf8')
