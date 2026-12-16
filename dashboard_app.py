from pathlib import Path
import json
import pandas as pd
import altair as alt
import streamlit as st

ROOT=Path(__file__).resolve().parent
SOURCE=ROOT/'outputs/analysis_data.json'
st.set_page_config(page_title='KuaiLive 直播业务监控',page_icon='📊',layout='wide')

@st.cache_data
def load_data(modified):
    return json.loads(SOURCE.read_text(encoding='utf-8'))

if not SOURCE.exists():
    st.error('请先运行 analyze_kuailive.py 生成分析结果。')
    st.stop()

data=load_data(SOURCE.stat().st_mtime_ns)
t={k:pd.DataFrame(v) for k,v in data['tables'].items() if k!='user_detail'}
g=t['global'].iloc[0]
st.title('KuaiLive 直播业务监控')
st.caption('北京时间 2025-05-05—05-25｜事件级曝光 = 点击 + 未点击曝光｜小时比较采用 05-06—05-24')
for col,label,value in zip(st.columns(5),['总曝光','进房率','互动事件率','送礼事件率','每次进房平均观看'],
    [f'{int(g.exposures):,}',f'{g.entry_rate:.2%}',f'{g.interaction_rate:.2%}',f'{g.gift_rate:.2%}',f'{g.avg_watch_seconds:.2f} 秒']):
    col.metric(label,value)
st.caption('互动事件率 = 点赞评论事件数 / 点击数；送礼事件率 = 送礼事件数 / 点击数。它们是行为强度，非去重用户转化概率。')

left,right=st.columns([1,1.5])
with left:
    st.subheader('同日共现的四步去重漏斗')
    f=t['funnel'].copy()
    f['left']=-f.units/2; f['right']=f.units/2
    bars=alt.Chart(f).mark_bar(color='#336B87',height=30).encode(
        x=alt.X('left:Q',axis=None),x2='right:Q',y=alt.Y('stage:N',sort=None,title=None),
        tooltip=['stage',alt.Tooltip('units:Q',format=',')])
    st.altair_chart(bars.properties(height=195),width='stretch')
    st.caption('去重键：用户×直播间×日期。末级要求有点击、互动且送礼；不要求会话内严格先后，直接送礼者另计。')
with right:
    st.subheader('主播垂类表现')
    cols=['live_operation_tag','exposures','entry_rate','interaction_rate','gift_rate','watch_per_viewer_seconds']
    view=t['vertical'][cols].rename(columns=data['labels'])
    st.dataframe(view,hide_index=True,height=270,width='stretch',column_config={
        '进房率':st.column_config.NumberColumn(format='percent'),
        '互动事件率':st.column_config.NumberColumn(format='percent'),
        '送礼事件率':st.column_config.NumberColumn(format='percent'),
        '人均累计观看秒':st.column_config.NumberColumn(format='%.2f')})

left,right=st.columns(2)
with left:
    st.subheader('每日转化趋势')
    metric=st.radio('趋势指标',['送礼事件率','互动事件率','进房率'],horizontal=True,label_visibility='collapsed')
    key={'送礼事件率':'gift_rate','互动事件率':'interaction_rate','进房率':'entry_rate'}[metric]
    daily=t['daily'].copy(); daily['dt']=pd.to_datetime(daily.dt)
    line=alt.Chart(daily).mark_line(point=True,color='#233B50').encode(
        x=alt.X('dt:T',title=None),y=alt.Y(f'{key}:Q',axis=alt.Axis(format='.1%'),title=metric),
        tooltip=[alt.Tooltip('dt:T',title='北京时间日期'),alt.Tooltip(f'{key}:Q',format='.4%'),alt.Tooltip('exposures:Q',format=',')])
    st.altair_chart(line.properties(height=220),width='stretch')
    st.caption('保留首尾边界日供观察；自动异动检测排除05-05、05-25，且前后两日均须完整。')
with right:
    st.subheader('北京时间小时表现')
    h=t['hourly']
    choice=st.radio('小时指标',['曝光量','送礼事件率'],horizontal=True,label_visibility='collapsed')
    k='exposures' if choice=='曝光量' else 'gift_rate'
    fmt=',' if k=='exposures' else '.2%'
    chart=alt.Chart(h).mark_bar(color='#336B87').encode(x=alt.X('hour:O',title='小时'),
        y=alt.Y(f'{k}:Q',title=choice,axis=alt.Axis(format=fmt)),tooltip=['hour',alt.Tooltip(f'{k}:Q',format=fmt)])
    st.altair_chart(chart.properties(height=220),width='stretch')
    st.caption('仅完整内区间05-06—05-24。送礼按送礼发生小时归属，不能解释为该小时进房用户的会话转化。')

left,right=st.columns(2)
with left:
    st.subheader('观众价值分层')
    pie=alt.Chart(t['segments']).mark_arc(innerRadius=55).encode(theta='users:Q',
        color=alt.Color('tier:N',title=None),tooltip=['tier',alt.Tooltip('users:Q',format=','),alt.Tooltip('user_share:Q',format='.2%')])
    st.altair_chart(pie.properties(height=185),width='stretch')
    st.caption('全部23,772人都有送礼，另外两层为0；按真实样本展示，不推断全平台结构。')
with right:
    st.subheader('首次出现后的精确N日留存')
    ret=t['retention'].copy(); ret['day_n']=ret.day_n.map(lambda n:f'D{n}')
    chart=alt.Chart(ret[ret.eligible_users>0]).mark_bar(color='#233B50').encode(
        x=alt.X('day_n:N',title=None,sort=['D1','D3','D7']),y=alt.Y('retention_rate:Q',title='留存率',axis=alt.Axis(format='.0%')),
        tooltip=['tier','day_n','eligible_users','retained_users',alt.Tooltip('retention_rate:Q',format='.4%')])
    st.altair_chart(chart.properties(height=185),width='stretch')
    st.caption('空层留存不适用。回访含点击/评论/点赞/送礼；只纳入能观察到05-24以内目标日期的用户。')

worst=data['worst']
st.info(next(s for s in data['conclusions'] if s.startswith('最大相对环比下跌')))
with st.expander('异动贡献、画像与口径'):
    st.dataframe(t['attribution'].rename(columns=data['labels']),hide_index=True,width='stretch')
    for s in data['conclusions'][5:]: st.write(s)
    st.dataframe(t['profiles'].rename(columns=data['labels']),hide_index=True,width='stretch')
    st.write(data['notes'])
st.download_button('下载 Excel 业务报表',(ROOT/'outputs/kuailive_business_report.xlsx').read_bytes() if (ROOT/'outputs/kuailive_business_report.xlsx').exists() else b'',file_name='kuailive_business_report.xlsx',disabled=not (ROOT/'outputs/kuailive_business_report.xlsx').exists())

REC_SOURCE=ROOT/'outputs/recsys_results.json'
if REC_SOURCE.exists():
    with st.expander('推荐策略对比实验',expanded=False):
        rec=json.loads(REC_SOURCE.read_text(encoding='utf-8'))
        metrics=pd.DataFrame(rec['metrics'])
        global_rec=metrics[metrics['slice']=='全部']
        diversity=pd.DataFrame(rec['diversity'])
        st.caption('同一日志候选集离线重排；北京时间05-20—05-24测试，行为特征全部冻结于05-19。')
        a,b=st.columns(2)
        with a:
            metric=st.selectbox('推荐指标',['auc','ndcg_5','ndcg_10'],format_func=lambda x:{'auc':'ROC-AUC','ndcg_5':'NDCG@5','ndcg_10':'NDCG@10'}[x])
            chart=alt.Chart(global_rec).mark_bar(color='#336B87').encode(x=alt.X('strategy:N',title=None),
                y=alt.Y(f'{metric}:Q',scale=alt.Scale(domain=[0,1]),title=metric),tooltip=['strategy',alt.Tooltip(f'{metric}:Q',format='.6f')])
            st.altair_chart(chart.properties(height=220),width='stretch')
        with b:
            chart=alt.Chart(diversity).mark_bar(color='#233B50').encode(x=alt.X('strategy:N',title=None),
                y=alt.Y('unique_streamers:Q',title='Top-5独立主播数'),tooltip=['strategy','unique_streamers','unique_tags',alt.Tooltip('known_longtail_share:Q',format='.2%')])
            st.altair_chart(chart.properties(height=220),width='stretch')
        st.dataframe(metrics[['slice','strategy','auc','ndcg_5','ndcg_10','ndcg_5_relative_lift']].rename(columns={
            'slice':'用户切片','strategy':'策略','auc':'AUC','ndcg_5':'NDCG@5','ndcg_10':'NDCG@10','ndcg_5_relative_lift':'相对热门NDCG@5提升'}),hide_index=True,width='stretch')
        for text in rec['conclusions']:st.write(text)
        st.caption('ItemCF采用最近100个主播、最低3人支持、50邻居。垂类标签假定稳定，缺少历史版本；日志重排结果不代表线上增量。')
