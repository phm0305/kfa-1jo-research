"""Company-only evidence adapter. No network access."""
from build_preview import prepare,read
import engine as e
import re, math, pandas as pd

# KSIC candidates, corroborating business terms, specialist measures, research question.
RULES={
'제조업':(r'^(1\d|2\d|3[0-4])','제조|생산|공장|원재료','매출원가율 재고자산 투자지출','원가율·판관비율과 생산·투자 부담을 구분한다.'),
'유통업':(r'^4[5-7]','유통|소매|도매|점포','매출총이익률 재고자산 리스부채','상품 마진과 재고·점포 부담을 함께 본다.'),
'IT·플랫폼':(r'^(58|6[123])','소프트웨어|플랫폼|구독|온라인|클라우드','반복매출 유료고객 연구개발비','반복매출과 신규 고객 확보 비용을 구분한다.'),
'건설업':(r'^4[12]','건설|수주|시공|공사','수주잔고 계약자산 매출채권','수주가 매출과 현금으로 전환되는 시차를 본다.'),
'은행':(r'^641','은행|여신|예금','순이자마진 고정이하여신비율 보통주자본비율','조달비용과 대손 부담, 자본 여력을 구분한다.'),
'증권':(r'^(661|649)','증권|중개|투자매매','수수료수익 운용손익 순자본비율','중개수익과 시장 민감 손익을 구분한다.'),
'보험':(r'^65','보험|재보험','보험서비스손익 지급여력비율','보험서비스와 투자 성과를 분리한다.')}
def classify(code,description):
    matches=[k for k,(rx,terms,_,_) in RULES.items() if re.search(rx,code) and re.search(terms,description)]
    return matches[0] if len(matches)==1 else '공통'
def profile(meta,description,available):
    ks=meta.get('ksic') or {}
    if not isinstance(ks,dict):ks={}
    code=str(ks.get('code') or '').strip()
    if not code.isdigit():code=''
    description=description or ''
    kind=classify(code,description)
    financial=code.startswith(('64','65','66')) or bool(re.search('은행업|보험업|증권업',description))
    if financial and kind not in ('은행','증권','보험'):kind='공통'
    _,_,ind,guide=RULES.get(kind,('','','','업종 근거가 부족하거나 상충해 공통 비교만 사용한다.'))
    special=ind.split()
    if isinstance(available,dict):available={k for k,v in available.items() if v is not None}
    # No extrapolation from a missing sector metric.
    def pick(names):return [n for n in names if n in available]
    ordinary=['매출액','영업이익','당기순이익','영업이익률']
    core=pick((special+['당기순이익','지배주주순이익','자본총계','자산총계']) if financial else ordinary+special+['영업현금흐름','자산총계'])[:4]
    return dict(kind=kind,code=code,industry=ks.get('name'),financial=financial,guide=guide,cards=core,
        missing=[k for k in special if k not in available],special=pick(special),
        growth=pick((special[:1]+['당기순이익']) if financial else ['매출액','영업이익','당기순이익']),
        margin=pick(special[:2] if financial else ['영업이익률','매출원가율','판관비율']),
        safety=pick(special[-1:]+['자본총계'] if financial else ['부채비율','유동비율','현금및현금성자산','차입금·교환사채','순차입금(리스 제외)','단기 계약상 지급액','리스부채']),
        quality=pick(special[:2] if financial else ['영업현금흐름','당기순이익','현금전환율','재고자산','운전자본 조정','투자지출','잉여현금흐름']))
ACCOUNTS={
'유동자산':'CurrentAssets','유동부채':'CurrentLiabilities','현금및현금성자산':'CashAndCashEquivalents','재고자산':'Inventories',
'단기차입금':'ShorttermBorrowings','장기차입금':'dart_LongTermBorrowingsGross','유동교환사채':'dart_CurrentPortionOfExchangeableBond','비유동교환사채':'dart_ExchangeableBondsNet',
'유동리스':'CurrentLeaseLiabilities','비유동리스':'NoncurrentLeaseLiabilities','매출채권':'dart_ShortTermTradeReceivable',
'매출원가':'CostOfSales','매출총이익':'GrossProfit','판매관리비':'dart_TotalSellingGeneralAdministrativeExpenses',
'운전자본 조정':'dart_AdjustmentsForAssetsLiabilitiesOfOperatingActivities','유형 취득':'PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities','무형 취득':'PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities',
'영업현금흐름':'CashFlowsFromUsedInOperatingActivities','지배주주순이익':'ProfitLossAttributableToOwnersOfParent','지배주주자본':'EquityAttributableToOwnersOfParent'}
def extract(xml,years):
    tags=re.findall(r'<TE ACODE="([^"]+)" ACONTEXT="([^"]+)" ADECIMAL="([^"]+)"[^>]*>([^<>]+)</TE>',xml)
    main=re.search(r'<TITLE [^>]*>\s*2\.\s*연결\s*재무제표\s*</TITLE>(.*?)<TITLE [^>]*>\s*3\.\s*연결\s*재무제표\s*주석',xml,re.S)
    if main:
        tags=[t for t in tags if '_MaturityAxis_' in t[1]]+re.findall(r'<TE ACODE="([^"]+)" ACONTEXT="([^"]+)" ADECIMAL="([^"]+)"[^>]*>([^<>]+)</TE>',main[1])
    index={}
    for code,ctx,dec,value in tags:
        m=re.match(r'^\w*?FY(\d{4})[de]FY_ifrs-full_ConsolidatedAndSeparateFinancialStatementsAxis_ifrs-full_ConsolidatedMember(.*)$',ctx)
        if not m or int(m[1]) not in years or not re.fullmatch(r'\(?-?[\d,]+\)?',value):continue
        v=int(value.replace(',','').strip('()'))*(-1 if value.startswith('(') else 1)
        if dec=='0' and not m[2]:key=code
        elif dec=='-3' and '_MaturityAxis_' in m[2] and '3개월 이내' in xml and '3개월 초과 1년 이내' in xml:
            label=next((k for k in ['BankBorrowingsUndiscountedCashFlows','GrossLeaseLiabilities','ExchangeableBondsOfNonDerivativeFinancialLiabilities'] if k in code),None)
            if not label:continue
            key=label+'|'+ctx.split('_')[-1];v*=1000
        else:continue
        index.setdefault((int(m[1]),key),set()).add(v)
    return {k:next(iter(v)) for k,v in index.items() if len(v)==1}

def assemble(report,bundle,xml):
    d,raw,fin,seg,b=prepare(report,bundle,*([xml] if xml else []))
    lab=d['company']['lab']; years=lab['years'];Y=years[-1];meta=d['meta']
    h=lab['hist']; facts={}; units={}; ids={}; accounts=extract(read(xml),years) if xml else {}
    excerpt=b.partition('## 사업 설명 발췌')[2].split('[E4]')[0].split('## 출처')[0]
    desc=excerpt.split('[E2]')[0]+' '+str(meta.get('industry',''))
    financial=profile(meta,desc,h)['financial']
    def add(k,y,v,unit,source,formula='',show=True):
        if v is None or not math.isfinite(v):return
        if not source:raise ValueError(k)
        n='F'+str(len(facts)+1)
        value=v/1e8 if unit=='억원' else v
        rounded=round(value,1 if unit=='억원' else 2)
        facts[n]=dict(key=k,year=y,value=rounded,unit=unit,original=v,source=source,formula=formula)
        ids[k,y]=n
        if show:
            units[k]=unit;h.setdefault(k,{})[y]=rounded
        return n
    sources={(r['항목'].replace('(연간)',''),int(r['연도'])):r['source_id']+' '+r['rid'] for r in fin}
    if financial:
        for k in ['부채비율','영업이익률','매출 성장률','수출 비중','영업현금흐름']:h.pop(k,None)
    for y in years:
        for k,tag in ACCOUNTS.items():
            if financial and k not in ['지배주주순이익','지배주주자본']:continue
            code=tag if tag.startswith('dart_') else 'ifrs-full_'+tag
            val=accounts.get((y,code))
            if val is None:continue
            assert raw.get((k,y),val)==val
            raw[k,y]=val;sources[k,y]='XML '+lab['doc']+' '+code
        for (k,t),v in list(raw.items()):
            if t==y and (not financial or k in h):
                add(k,y,v,'억원',sources[k,t])
        def calc(k,inputs,fn,formula,u='억원'):
            if all((i,y) in ids for i in inputs):
                args=[raw[i,y] for i in inputs]
                v=fn(*args)
                if v is not None:
                    raw[k,y]=v
                    add(k,y,v,u,[ids[i,y] for i in inputs],formula)
        if not financial:
            for k,a,z in [('유동비율','유동자산','유동부채'),('현금전환율','영업현금흐름','당기순이익'),('매출원가율','매출원가','매출액'),('매출총이익률','매출총이익','매출액'),('판관비율','판매관리비','매출액'),('영업이익률','영업이익','매출액'),('부채비율','부채총계','자본총계')]:
                old=h.get(k,{}).get(y)
                calc(k,[a,z],lambda x,b:100*x/b if b>0 else None,a+' ÷ '+z+' × 100','%')
                if old!=None:assert old==h[k][y]
            calc('투자지출',['유형 취득','무형 취득'],lambda a,b:abs(a)+abs(b),'유형·무형자산 취득 현금지출 절댓값 합계')
            calc('잉여현금흐름',['영업현금흐름','투자지출'],lambda a,b:a-b,'영업현금흐름 − 투자지출')
            calc('리스부채',['유동리스','비유동리스'],lambda a,b:a+b,'유동 + 비유동')
            calc('차입금·교환사채',['단기차입금','장기차입금','유동교환사채','비유동교환사채'],lambda *a:sum(a),'단기·장기 차입금 + 교환사채 장부금액')
            calc('순차입금(리스 제외)',['차입금·교환사채','현금및현금성자산'],lambda a,b:a-b,'식별한 차입금·교환사채 − 현금및현금성자산')
            due=[a+'|'+t for a in ['BankBorrowingsUndiscountedCashFlows','GrossLeaseLiabilities','ExchangeableBondsOfNonDerivativeFinancialLiabilities'] for t in ['NotLaterThanThreeMonthsMember','LaterThanThreeMonthsAndNotLaterThanOneYearMember']]
            if all((y,k) in accounts for k in due):
                add('단기 계약상 지급액',y,sum(accounts[y,k] for k in due),'억원','XML '+lab['doc']+' 만기분석 '+str([accounts[y,k] for k in due]),'1년 이내 차입금·리스·교환사채 할인 전 합계, 매입채무 제외')
            if all((i,y) in raw for i in ['매출액','매출원가','판매관리비','영업이익']):
                assert raw['매출액',y]-raw['매출원가',y]-raw['판매관리비',y]==raw['영업이익',y]
        for k in list(h):
            v=h[k].get(y)
            if v==None or (k,y) in ids:continue
            if k in ('시가총액','PBR','PER'):continue
            # Unlabelled supplemental rows cannot be assumed to be percentages.
            unit={'EPS':'원','BPS':'원','매출 성장률':'%','수출 비중':'%','영업이익률':'%','부채비율':'%'}.get(k)
            if unit:add(k,y,v,unit,'저장 지표표 및 공통 산식 '+k+' '+str(y))
        for k in ('매출액','영업이익','당기순이익','영업현금흐름','투자지출','잉여현금흐름'):
            if (k,y-1) in ids and (k,y) in ids and raw[k,y-1]>0 and raw[k,y]>=0:
                n=add(k+' 증감률',y,(raw[k,y]/raw[k,y-1]-1)*100,'%',[ids[k,y],ids[k,y-1]],'전년 대비 증감률',False)
                if y==Y:lab['growth'][k]=facts[n]['value']
    by={(r['항목'],int(r['연도'])):r for r in seg if r.get('연도') and r.get('값') and r.get('값(억원)') and r['기준']=='연결' and r['상태']!='확인 필요'}
    def amount(r):
        return int(r['값'])*{'원':1,'천원':1000,'백만원':1000000,'억원':100000000}[r['단위']]
    def segment(r):
        v=amount(r)
        return add(r['항목'],int(r['연도']),v,'억원',r['source_id']+' '+r['rid'],show=False)
    total=next((r for (key,y),r in by.items() if '총계, 합계)' in key and y==Y and 'II. 사업의 내용' in r['rid']),None)
    comps=[]
    for name,value,sid in lab['items']:
        r=next(r for (k,y),r in by.items() if y==Y and k in [f'품목 매출({name}, 합계)',f'품목 매출({name}, 소계)'] and r['source_id']==sid)
        comps.append((name,segment(r),amount(r)))
    shares={}
    if total and amount(total)>0 and abs(sum(v for _,_,v in comps)-amount(total))<=1000000:
        den=segment(total)
        for name,id_,v in comps:
            ix=add(name+' 순매출 비중',Y,100*v/amount(total),'%',[id_,den],'품목 금액 ÷ 매출총계(차감 후) × 100',False)
            shares[name]=facts[ix]['value']
    lab['shares']=shares
    if shares:lab['denominator']=den
    for r in lab['regions']:
        for prefix,col,delta in [('외부매출','s','growth'),('부문영업손익','p','change')]:
            label='지역 '+prefix+'('+r['name']+')'
            rr=[by.get((label,t)) for t in (Y-1,Y)]
            ii=[segment(x) for x in rr if x]
            if len(ii)<2:continue
            a,z=map(amount,rr)
            if col=='s' and (a<=0 or z<0):continue
            ix=add(label+(' 증감률' if col=='s' else ' 증감액'),Y,(z/a-1)*100 if col=='s' else z-a,'%' if col=='s' else '억원',ii,'전년 대비 증감률' if col=='s' else '당기 − 전기',False)
            r[delta]=facts[ix]['value']
    if xml and not financial:
        doc=read(xml)
        # Accept only matching consolidated schedules, cross-footed to both income statements.
        schedules={}
        for table in re.findall(r'<TABLE\b[^>]*>.*?</TABLE>',doc,re.S):
            if 'ConsolidatedMember' not in table or '공시금액' not in table or '판매비와관리비' not in table:continue
            rows={}
            for tr in re.findall(r'<TR\b[^>]*>(.*?)</TR>',table,re.S):
                cells=re.findall(r'<TE\b([^>]*)>([^<>]*)</TE>',tr)
                if len(cells)!=2:continue
                (_,name),(attr,num)=cells
                year=re.search(r'FY(\d{4})dFY_ifrs-full_ConsolidatedAndSeparateFinancialStatementsAxis_ifrs-full_ConsolidatedMember_',attr)
                if not year or 'ADECIMAL="-3"' not in attr or not re.fullmatch(r'\(?-?[\d,]+\)?',num):continue
                y=int(year[1])
                rows.setdefault(y,[]).append((name,int(num.strip('()').replace(',',''))*(-1000 if num.startswith('(') else 1000)))
            for y,pairs in rows.items():
                if y not in (Y-1,Y) or ('판매관리비',y) not in ids:continue
                entries=dict(pairs)
                if len(entries)!=len(pairs):continue
                total=entries.pop('합계',None)
                if total and sum(entries.values())==total and abs(total-facts[ids['판매관리비',y]]['original'])<=500:
                    schedules[y]=entries
        if len(schedules)==2 and schedules[Y].keys()==schedules[Y-1].keys() and all(raw.get(('매출액',y),0)>0 for y in schedules):
            lab['expenses']=list(schedules[Y])
            for y,entries in schedules.items():
                for name,v in entries.items():
                    i=add('판관비 중 '+name,y,v,'억원','연결 주석 · 판매비와관리비에 대한 공시 (천원 환산)',show=False)
                    add(name+' 매출 대비 비율',y,100*v/raw['매출액',y],'%',[i,ids['매출액',y]],'판관비 세부 금액 ÷ 매출액 × 100',False)
        # Quote only a named business and an explicit sales explanation, never a margin cause.
        m=re.search(r"([가-힣]{2,12}사업부문)은 ([^<>.\n\d]{4,110}?)로 전기대비 [\d.]+% 증가한",doc)
        if m and '판매 증가' in m[2] and any(k in m[2] for k in ('출시','판매 확대')):
            lab['salesNote']=dict(segment=m[1],reason=m[2],quote=m[0],source='사업보고서 · 부문별 영업실적 설명')
    plan=profile(meta,desc,{k for k,v in h.items() if v.get(Y)!=None and k in units})
    if not financial:
        plan['missing']+= [k for k in ['유동비율','영업현금흐름','투자지출','단기 계약상 지급액','이자보상배율'] if (k,Y) not in ids]
    plan['missing']=list(dict.fromkeys(plan['missing']))
    # Annual ratios use consecutive closing balances. Never substitute a single year-end.
    metrics=[('ROE','지배주주순이익','지배주주자본'),('ROA','당기순이익','자산총계')]
    if plan['kind'] in ('제조업','유통업'):metrics.append(('재고자산회전율','매출원가','재고자산'))
    for y in years:
        for key,num,base in metrics:
            terms=[(num,y),(base,y-1),(base,y)]
            if (key,y) in ids or not all(t in raw and t in ids for t in terms):continue
            v,a,b=[raw[t] for t in terms]
            if min(a,b)<=0 or (key=='재고자산회전율' and v<0):continue
            rate=key!='재고자산회전율'
            add(key,y,v/((a+b)/2)*(100 if rate else 1),'%' if rate else '회',[ids[t] for t in terms],
                num+' ÷ 기초·기말 평균 '+base+(' × 100' if rate else ''))
        for k in ('영업이익 증감률','당기순이익 증감률'):
            if (k,y) in ids:
                h.setdefault(k,{})[y]=facts[ids[k,y]]['value'];units[k]='%'
    if financial:
        plan['growth']=[k for k in plan['growth'] if k in units]
        plan['margin']+= [k for k in ('ROE','ROA') if (k,Y) in ids]
        if not plan['special']:plan['safety']=[]
    if xml and not financial:
        # Match each column to both unrounded segment figures before accepting its denominator.
        for table in re.findall(r'<TABLE\b[^>]*>.*?</TABLE>',doc,re.S):
            if not all(s in table for s in ['부문영업손익','외부고객으로부터의 수익','내부거래','부문계']):continue
            rows=[[re.sub('<[^>]*>','',c).strip() for c in re.findall('<T[EDH][^>]*>(.*?)</T[EDH]>',tr,re.S)] for tr in re.findall('<TR[^>]*>(.*?)</TR>',table,re.S)]
            cols=next((row for row in rows if row and row[0]=='구분' and '부문계' in row),[])
            def cell(key,j):
                cells=[row[j] for row in rows if len(row)>j and row[0]==key]
                if len(cells)!=1:return None
                s=cells[0].replace(',','')
                if s=='-':return 0
                if re.fullmatch(r'\(?-?\d+\)?',s):return int(s.strip('()'))*(-1000 if s.startswith('(') else 1000)
            for j,col in enumerate(cols):
                if j==0 or j>=cols.index('부문계'):continue
                name=re.sub(r'\(\*.*?\)$','',col).strip()
                region=next((r for r in lab['regions'] if r['name']==name),None)
                if not region:continue
                ext,inside,revenue,profit=[cell(k,j) for k in ('외부고객으로부터의 수익','내부거래','합계','부문영업손익')]
                if None in (ext,inside,revenue,profit) or revenue<=0 or ext+inside!=revenue:continue
                match=[]
                for y in (Y-1,Y):
                    a=ids.get((f'지역 외부매출({name})',y));b=ids.get((f'지역 부문영업손익({name})',y))
                    if a and b and facts[a]['original']==ext and facts[b]['original']==profit:match.append((y,a,b))
                if len(match)!=1:continue
                y,a,b=match[0]
                if 'margin'+str(Y-y) in region:continue
                i=add(f'지역 내부거래({name})',y,inside,'억원','연결 주석 · 영업부문 내부거래 (천원 환산)',show=False)
                z=add(f'지역 총매출({name})',y,revenue,'억원',[a,i],'외부매출 + 내부거래',False)
                m=add(f'지역 영업이익률({name})',y,100*profit/revenue,'%',[b,z],'부문영업손익 ÷ 내부거래 포함 부문 매출 × 100',False)
                region['margin'+str(Y-y)]=facts[m]['value']
        channel=re.search(r'판매경로 및 주요 매출처.{0,1500}?(<TABLE\b(?:(?!</TABLE>).)*?매출비중.*?</TABLE>)',doc,re.S)
        if channel and '매출비중' in channel[1] and '주요 거래처 유형' in channel[1]:
            mix=[]
            for tr in re.findall('<TR[^>]*>(.*?)</TR>',channel[1],re.S):
                cells=[re.sub('<[^>]*>','',c).strip() for c in re.findall('<T[EDH][^>]*>(.*?)</T[EDH]>',tr,re.S)]
                if len(cells)>=3 and re.fullmatch(r'\d+(?:\.\d+)?',cells[2]):mix.append(cells[:3])
            if mix and abs(sum(float(row[2]) for row in mix)-100)<=.05*len(mix)+1e-8:
                lab['channels']=[]
                for name,clients,value in mix:
                    i=add('판매 경로 비중('+name+')',Y,float(value),'%','사업보고서 · 판매경로 및 주요 매출처 · 해당 표 기준, 연결 범위 미명시',show=False)
                    lab['channels'].append([name,clients,i])
        if lab.get('channels'):
            strategy=re.search(r'판매전략.{0,450}?([가-힣 ]{2,25}채널 [가-힣 ]{2,30}(?:효율화|확대|강화))',doc[channel.end():channel.end()+9000],re.S)
            if strategy:lab['strategy']=strategy[1].strip()
    # Retain exact deltas for display and a separate audit of double rounding.
    lab['changes']={}
    for k,u in units.items():
        if not all((k,t) in ids for t in (Y-1,Y)):continue
        a,b=[facts[ids[k,t]]['original'] for t in (Y-1,Y)]
        if u=='억원' and (a<=0 or b<0):continue
        lab['changes'][k]=round((b-a)*100/a if u=='억원' else b-a,2)
    rates=['매출원가율','판관비율','영업이익률']
    if not financial and all((k,y) in ids for k in rates for y in (Y-1,Y)):
        delta=[facts[ids[k,Y]]['original']-facts[ids[k,Y-1]]['original'] for k in rates]
        if math.isclose(-delta[0]-delta[1],delta[2],abs_tol=1e-8):lab['bridge']=[-delta[0],-delta[1],delta[2]]
    lab.update(plan=plan,units=units,facts=facts)
    return d,excerpt
