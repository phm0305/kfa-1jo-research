"""Evidence-linked comparisons and conservative fallbacks for incomplete prose."""
import re

def compose(lab,review,excerpts):
    facts=lab['facts'];A,B,Y=lab['years'];plan=lab['plan']; h=lab['hist']
    index={(f['key'],f['year']):i for i,f in facts.items()}
    def ref(k,y=Y):return index.get((k,y))
    def val(k,y=Y):return facts[ref(k,y)]['value']
    def has(keys,years):return all(ref(k,y) for k in keys for y in years)
    def series(k,ys=None):return [ref(k,y) for y in (ys or (B,Y)) if ref(k,y)]
    def label(k,y=Y):return '['+ref(k,y)+']'
    def pair(k):return f'{label(k,B)} → {label(k)}'
    def ranked(field):
        return sorted([r for r in lab['regions'] if r.get(field)!=None and not re.search('합계|조정|제거',r['name'])],key=lambda r:r[field])
    def rkey(r,s):return '지역 '+s.split('/')[0]+'('+r['name']+')'+(' '+s.split('/')[1] if '/' in s else '')
    group={}
    def section(name,keys,text,kind='분석',origin='규칙'):
        tokens=re.findall(r'\[(F\d+|E\d+)\]',text)
        refs=list(dict.fromkeys([k for k in keys+tokens if k]))
        group[name]=dict(template=text,refs=refs,kind=kind,origin=origin)
    moves=ranked('change');leaders=ranked('s0')
    driver=moves[-1] if moves and moves[-1]['change']>0 else None
    drag=moves[0] if moves and moves[0]['change']<0 else None
    ordinary=not plan.get('financial',False)
    curve=ordinary and has(['영업이익','영업이익률','매출액'],[A,B,Y])
    cycle=ordinary and has(['당기순이익','영업현금흐름','현금전환율','잉여현금흐름','투자지출','운전자본 조정'],[B,Y])
    def evidence(*keys):return [i for key in keys for i in series(key)]
    profits=[ref(rkey(r,'부문영업손익/증감액')) for r in moves]
    total=next((r for r in lab['regions'] if r['name']=='지역합계'),None)
    aligned=total and has(['영업이익'],[B,Y]) and all(total.get(col)==val('영업이익',y) for col,y in [('p0',Y),('p1',B)])
    spread=aligned and driver and drag and total.get('change')!=None and driver['change']>total['change']>0
    costs=ordinary and has(['매출원가율','판관비율','영업이익률'],[B,Y])
    offset=costs and val('매출원가율')<val('매출원가율',B) and val('판관비율')>val('판관비율',B)
    if curve and has(['영업이익 증감률','매출 성장률'],[Y]):
        top=f"매출 성장률 {label('매출 성장률')} · 영업이익 증감률 {label('영업이익 증감률')}\n"
        insights=[]
        if val('영업이익 증감률')>val('매출 성장률')>0:insights.append('영업이익이 매출보다 빠르게 늘었다.')
        elif val('매출 성장률')>0 and val('영업이익 증감률')<0:insights.append('외형 성장에도 영업이익은 줄었다.')
        if val('영업이익',B)<val('영업이익')<val('영업이익',A):insights.append(f'다만 영업이익은 {A}년 수준을 회복하지 못했다.')
        if spread:
            weaker=drag.get('margin0') is not None and drag.get('margin1') is not None and drag['margin0']<drag['margin1']
            target='수익성' if weaker else '영업손익'
            if weaker:profits+=series(rkey(drag,'영업이익률'))
            insights.append(f"{driver['name']} 부문이 연결 영업이익 반등을 이끌었다. 추가 회복의 관건은 손익이 가장 크게 악화된 {drag['name']} 부문의 {target} 개선 여부다.")
        elif offset:insights.append('추가적인 수익성 개선은 원가율 하락 폭이 판관비율 상승 폭을 웃도는지에 달려 있다.')
        elif cycle and val('영업현금흐름')<val('영업현금흐름',B):insights.append('영업현금흐름이 줄어 이익의 현금 전환 추이를 살펴야 한다.')
        if insights:section('핵심 요약',series('영업이익',[A,B,Y])+profits+evidence('매출원가율','판관비율','영업현금흐름'),top+' '.join(insights))
    product=max((k for k,v in lab['shares'].items() if v>0 and ref(k+' 순매출 비중')),key=lab['shares'].get,default='')
    if product:
        k=product+' 순매출 비중'; tags=[ref(k)]
        txt=f'{product} 매출은 순매출의 {label(k)}를 차지한다.'
        if val(k)>50 and not re.search('기타|합계|조정',product):txt+=' 매출이 집중돼 판매량이나 실현 가격의 변화가 전체 매출에 미치는 영향이 크다.'
        if leaders and ref(rkey(leaders[-1],'외부매출')):
            r=leaders[-1];s=rkey(r,'외부매출');m=rkey(r,'부문영업손익')
            txt+=f" 외부매출이 가장 큰 지역은 {r['name']}({label(s)})이다."
            if has([s,m],[B,Y]) and val(s)<val(s,B) and val(m)>val(m,B):
                full=rkey(r,'총매출'); margin=rkey(r,'영업이익률'); internal=rkey(r,'내부거래')
                if has([full,margin,internal],[B,Y]) and val(full)>val(full,B) and val(margin)>val(margin,B):
                    txt+=' 외부 매출 감소를 내부거래 증가가 웃돌면서 부문 총매출과 영업이익률이 함께 상승했다. 내부거래는 연결 과정에서 제거되므로 부문 매출의 증가를 최종 고객 수요의 확대로 해석하기 어렵다.'
                    tags+=evidence(full,margin,internal)
                else:txt+=' 이 지역은 외부 매출이 줄었지만 부문 이익이 늘어 외부 매출만으로 이익 변화를 설명하기 어렵다.'
                tags+=series(s)+series(m)
        # Keep model prose only when the product, proportion and geographical anchors agree.
        sentence=None
        ai=review.get('사업구조','')
        if isinstance(ai,str) and label(k) in ai and product in ai and '[E1]' in ai and '현지공장' in excerpts.get('E1','') and '공장' in ai and not re.search(r'\d|습니다|입니다',re.sub(r'\[[EF]\d+\]','',ai)):
            sentence=ai.split('있으며,')[-1].replace(' [E1]','').strip()
            matches=[r['name'] for r in leaders if r['name'] in sentence and r['name'] in excerpts['E1']]
            if len(matches)>1 and '공장' in sentence and '[' not in sentence and sentence.endswith('다.'):
                txt+=' '+sentence
                tags.append('E1')
        note=lab.get('salesNote')
        if note:
            txt+=f" 회사는 {note['segment']} 매출 증가 요인으로 {note['reason']} 등을 제시했다."
            tags.append('E4')
        if lab.get('channels'):
            channel,clients,i=max(lab['channels'],key=lambda row:facts[row[2]]['original'])
            if channel!='기타':
                txt+=f"\n공시 판매 경로 표에서 {channel}({clients}) 비중이 [{i}]로 가장 높다. 이 경로의 판매 조건은 매출이 이익으로 이어지는 정도에 영향을 줄 수 있다."
                tags.extend(row[2] for row in lab['channels'])
                if lab.get('strategy'):
                    txt+=f" 회사가 제시한 {lab['strategy']} 전략의 성과는 매출 확대와 판매비 부담을 함께 봐야 판단할 수 있다."
                    tags.append('E5')
        overview=excerpts.get('E1','')
        if '수출' in overview and '현지공장' in overview and '판매를 주사업' in overview:
            txt='제품 판매가 주된 수익원이며 수출과 해외 현지 생산을 병행한다. '+txt
            tags.append('E1')
        section('사업구조',tags,txt,origin='모델 문장 + 규칙' if 'E1' in tags and ai and '공장' in ai and sentence and sentence in txt else '규칙')
    if curve and has(['매출 성장률'],[B,Y]):
        speed='가속했다' if val('매출 성장률')>val('매출 성장률',B) else '둔화했다' if val('매출 성장률')<val('매출 성장률',B) else '같은 수준을 유지했다'
        txt=f"전년 대비 매출 성장률은 {label('매출 성장률',B)}에서 {label('매출 성장률')}로 {'높아졌다' if speed=='가속했다' else '낮아졌다' if speed=='둔화했다' else '유지됐다'}."
        if val('매출액')>val('매출액',A) and val('영업이익')<val('영업이익',A) and val('영업이익률')<val('영업이익률',A):
            txt+=f" 매출은 {A}년 수준을 넘어섰다. 과거 이익 규모를 회복하려면 매출 확대와 함께 영업이익률 격차를 좁히는 것이 중요하다."
        section('성장성',sum((series(k,[A,B,Y]) for k in plan['growth']+['영업이익률']),[]),txt)
    if costs:
        lines=[];tags=evidence('매출원가율','판관비율','영업이익률')
        if offset:
            lines.append('원가율 하락 효과를 판관비율 상승이 일부 상쇄했다.' if val('영업이익률')>val('영업이익률',B) else '원가율 개선만으로 판관비 부담을 넘어서지 못했다.')
        names=lab.get('expenses',[])
        def ratio(n):return n+' 매출 대비 비율'
        def delta(n):return val(ratio(n))-val(ratio(n),B)
        if names:
            high=max(names,key=delta);low=min(names,key=delta)
            if delta(high)>0>delta(low):
                lines.append(f'매출 대비 부담이 가장 크게 늘어난 판관비 항목은 {high}({pair(ratio(high))})다. 반면 {low} 부담은 가장 크게 줄었다.')
                tags+=series(ratio(low))
        if spread:
            lines.append(f"{driver['name']} 부문 이익 증가액만으로 연결 증가액을 넘어섰다. 다른 지역과 연결 조정을 합치면 오히려 이익이 줄어 회복이 특정 지역에 집중됐다.")
            tags+=profits+series('영업이익')+[ref(rkey(total,'부문영업손익/증감액'))]
        if lines:
            lines.append('가격·물량·환율이 원가율과 지역 손익에 미친 개별 효과는 분리하기 어렵다.')
            section('수익성',tags,' '.join(lines))
    debt='순차입금(리스 제외)';due='단기 계약상 지급액'
    if ordinary and has(['유동비율',debt,due,'현금및현금성자산'],[B,Y]):
        lines=[]
        if val(debt)<0<=val(debt,B):lines.append('리스 제외 기준으로 순차입에서 순현금으로 전환해 보유 현금으로 차입금과 교환사채 장부금액을 충당할 여력이 생겼다.')
        elif val(debt)<val(debt,B):lines.append('현금성자산을 차감한 순차입금이 줄어 순부채 부담이 완화됐다.')
        elif val(debt)>val(debt,B):lines.append('순차입금이 늘어 현금 대비 차입 부담이 커졌다.')
        if val(due)>val(due,B):lines.append('다만 1년 내 계약상 지급액은 늘어 차입금·리스·교환사채 만기가 집중되는 시기의 유동성 부담은 커질 수 있다.')
        if lines:section('재무 건전성',evidence(debt,due,'현금및현금성자산','차입금·교환사채'),' '.join(lines))
    signals=[]
    def track(title,up,risk,watch,ids):
        signals.append((up,risk,watch,ids,title))
    if drag and not plan.get('financial',False):
        region=drag['name']
        track(f'{region} 부문 수익성',f'{region} 부문의 영업손익이 반등하면 다른 조건이 같을 때 전체 이익 회복에 기여한다.',f'{region} 부문의 이익 감소가 이어지면 다른 지역의 개선 효과를 제약한다.',f'{region} 외부 매출·부문 영업손익'+('·부문 영업이익률' if drag.get('margin0')!=None else ''),profits+series(rkey(drag,'외부매출'))+series(rkey(drag,'영업이익률')))
    materials=re.findall(r'(?m)^([^|\n\d]{1,15}?)\s*\|\s*수입\s*\|\s*\d',excerpts.get('E3',''))
    if materials and costs and '선물가격' in excerpts['E3'] and '원재료' in excerpts['E3']:
        track('원재료 조달 비용','원재료 매입단가 하락이 투입원가에 반영되면 원가 부담이 완화될 수 있다.','원재료 매입단가가 오르고 판가 전가가 늦어지면 이익률이 하락할 수 있다.',f"{'·'.join(dict.fromkeys(materials))} 선물가격·실제 매입단가·매출원가율",['E3']+series('매출원가율'))
    if offset:
        track('매출 대비 비용 부담','원가율 하락세가 이어지고 판관비율이 안정되면 영업이익률이 높아질 수 있다.','판관비율 상승 폭이 원가율 하락 폭보다 크면 수익성이 악화될 수 있다.','매출원가율·판관비율 변동 폭',evidence('매출원가율','판관비율'))
    if cycle:
        lines=[]
        if val('현금전환율',B)>val('현금전환율')>100:lines.append('영업현금흐름은 순이익을 웃돌지만 현금전환율은 낮아졌다.')
        if val('운전자본 조정')<val('운전자본 조정',B)<0:lines.append('운전자본 관련 현금 유출 부담도 커졌다.')
        if val('영업현금흐름')<val('영업현금흐름',B) and val('잉여현금흐름')>val('잉여현금흐름',B):
            lines.append('투자 지출이 영업현금흐름보다 더 크게 줄면서 잉여현금흐름은 늘었다.')
            track('영업활동과 투자 여력','운전자본 유출이 줄면 영업현금흐름 회복에 도움이 된다.','영업현금흐름 회복보다 투자가 빠르게 늘면 잉여현금흐름이 줄 수 있다.','운전자본 조정·영업현금흐름·투자 지출',evidence('운전자본 조정','투자지출','영업현금흐름','잉여현금흐름'))
        if has(['재고자산회전율','재고자산'],[B,Y]) and val('재고자산회전율')<val('재고자산회전율',B) and val('재고자산')>val('재고자산',B):
            lines.append('재고 잔액이 늘고 회전율이 낮아졌다. 재고 축적이 수요 둔화 때문인지는 이 수치만으로 판단하기 어렵다.')
        if lines:section('이익의 질',evidence(*plan['quality'],'재고자산회전율'),' '.join(lines))
    if ordinary and lab.get('strategy') and lab.get('channels') and ref('판관비율'):
        track('판매 채널 전략', '채널 확대로 매출이 늘고 매출 대비 판매비 부담이 낮아지면 수익성이 개선될 수 있다.', '추가 판매 비용이 매출총이익 증가분을 넘으면 영업이익이 감소할 수 있다.', '경로별 매출 비중·매출총이익·판관비율', ['E5']+[row[2] for row in lab['channels']]+evidence('매출총이익','판관비율'))
    if signals:
        for j,key in enumerate(['개선 조건','하방 위험','모니터링']):
            section(key,sum((s[3] for s in signals),[]),'\n'.join(s[j] for s in signals),'조건부 전망' if j<2 else '점검 지표')
        group['모니터링']['topics']=[s[4] for s in signals]
        group['모니터링']['links']=[list(dict.fromkeys(i for i in s[3] if i)) for s in signals]
    if not product and leaders and ref(rkey(leaders[-1],'외부매출')):
        lead=leaders[-1]; sk=rkey(lead,'외부매출')
        section('사업구조',[ref(sk)],f"외부매출이 가장 큰 지역은 {lead['name']}({label(sk)})이다. 매출만으로 이익 기여를 판단하기 어렵다.",'사실')
    for name,metrics in [('핵심 요약',plan['cards']),('성장성',plan['growth']),('수익성',plan['margin']),('재무 건전성',plan['safety']),('이익의 질',plan['quality'])]:
        if name in group or not metrics:continue
        selected=[k for k in metrics if has([k],[B,Y])]
        if selected:
            k=selected[0]
            section(name,series(k),f"{k} 전년 비교 · {pair(k)}. 상세 변동 원인은 제공된 근거로 확정하기 어렵다.",'사실')
    if '핵심 요약' not in group:
        key=next((k for k in plan['cards'] if ref(k)),None)
        if key:section('핵심 요약',[ref(key)],f'{key} {label(key)}. 비교 기간의 자료가 부족해 추세 판단을 유보한다.','사실')
    return group
