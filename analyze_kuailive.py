"""Exact SQL analyses; all timestamps are Beijing time from the build step."""
from pathlib import Path
from datetime import date
import json
import duckdb
import pandas as pd

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'outputs'
TIERS=['高价值送礼用户','活跃互动用户','纯观看用户']
NOTES='''统计窗口为北京时间 2025-05-05 至 2025-05-25。事件级曝光=click+negative；进房率=click/曝光；互动率=(like+comment)/click；送礼率=gift/click。后两项为每次点击对应的事件强度，允许重复行为，不是用户转化概率，也不要求同一次会话。各事件按自身发生小时归属。
四步去重漏斗另按用户-直播间-日期逐步取交集：有曝光 → 有点击 → 有点击且有点赞/评论 → 前述互动且有送礼。它是同日共现嵌套漏斗，无会话标识，未声称严格时间先后；直接送礼但未点赞/评论者不进入末级。所有礼物事件仍计入事件级送礼率。
垂类用 streamer.live_operation_tag；人均观看时长=click观看秒数之和/去重点击用户数，按观看事件累加，可能有重叠，不能等同真实不重叠在线时长。每次进房均值/中位数另列。
日趋势保留21天。2025-05-05和05-25保守标为边界观察日，不判定首日一定缺失；05-25正向事件止于约23:00，尾日不完整。黄金时段、工作日周末比较与异动检测只用05-06至05-24完整内区间，环比的前后两日均须在内区间。工作日=周一至周五，不处理法定节假日调休。
用户层级以全窗口回溯分类，不是实时预测标签。首次出现=窗口内首次正向事件(click/comment/like/gift)，未点击曝光不算回访；新客=当天首次观察到正向事件的用户，老客=此前已观察到，不代表平台真实注册新客。首次正向行为日之前只有曝光的记录单列为尚未正向首访。分层规则优先gift，其次comment/like，最后click。空层占比为0，观看和留存为n.a.。
N日留存=首次正向事件日+N的当天有任一正向事件；不是N日内累计留存。仅首次日+N≤05-24的用户进入分母，避免尾日不完整和右删失。首次日在05-05可能有左截断，不解释为真实首次使用。全窗口定义的层级存在前视信息，仅用于描述。
归因是可加总的描述性拆分，不是因果证明。各维度独立拆分同一变化，不能跨维度相加。分组贡献=N1组/C1全局−N0组/C0全局；贡献占比=贡献/全局率变化，负占比代表抵消下跌。结构效应=Δw×(r0+r1)/2，组内效应=Δr×(w0+w1)/2。新出现/消失组的零分母组率为0，仅用于精确代数拆解，单独标记。无关注事件表；gift_price只解释为礼物价值分值。'''

LABELS={'scope':'口径范围','segment':'分组','exposures':'曝光事件数','clicks':'进房点击数','interactions':'点赞评论事件数','gifts':'送礼事件数','viewers':'去重观看用户数','watch_seconds':'累计观看秒数','avg_watch_seconds':'每次进房平均观看秒','median_watch_seconds':'每次进房中位观看秒','watch_per_viewer_seconds':'人均累计观看秒','entry_rate':'进房率','interaction_rate':'互动事件率','gift_rate':'送礼事件率','gift_score_sum':'礼物总分值','gift_score_avg':'每次送礼平均分值','tier':'用户层级','users':'用户数','user_share':'用户占比','first_dt':'首次正向行为日期','eligible_users':'可观察用户数','retained_users':'回访用户数','retention_rate':'留存率','day_n':'留存天数','dt':'北京时间日期','hour':'北京时间小时','day_type':'星期类型','live_operation_tag':'主播垂类','customer_type':'观察期新老客','boundary':'边界观察日','metric':'异动指标','previous_dt':'对比前一天','previous_rate':'前日事件率','current_rate':'当日事件率','relative_change':'相对环比','change_pp':'变化百分点','dimension':'拆分维度','group_name':'维度取值','clicks_0':'前日点击数','clicks_1':'当日点击数','numerator_0':'前日行为事件数','numerator_1':'当日行为事件数','rate_0':'前日组率','rate_1':'当日组率','weight_0':'前日点击占比','weight_1':'当日点击占比','contribution_pp':'贡献百分点','mix_pp':'结构效应百分点','within_pp':'组内效应百分点','contribution_share':'下跌净贡献占比','zero_denominator':'存在零点击组','profile_dimension':'画像维度','profile_value':'画像取值','within_tier_share':'层内占比','stage':'漏斗步骤','units':'去重用户直播间日期数','step_rate':'相邻步骤转化率','clicked_gift_units':'有点击且送礼单元数','unclicked_interaction_units':'无同日点击的互动单元数','unclicked_gift_units':'无同日点击的送礼单元数'}

def md(df):
    def cell(v):
        if pd.isna(v): return 'n.a.'
        if isinstance(v,float): return repr(v)
        return str(v).replace('|','\\|').replace('\n',' ')
    return '\n'.join(['| '+' | '.join(LABELS.get(c,c) for c in df.columns)+' |','| '+' | '.join(['---']*len(df.columns))+' |']+['| '+' | '.join(cell(v) for v in row)+' |' for row in df.itertuples(index=False,name=None)])

def main():
    con=duckdb.connect(str(ROOT/'data/processed/kuailive.duckdb'))
    con.execute("SET memory_limit='1GB'; SET threads=4; SET preserve_insertion_order=false")
    con.execute("SET temp_directory='"+str(ROOT/'data/processed/duckdb_tmp').replace("'","''")+"'")
    frames={}
    def save(name,sql):
        con.execute(f'CREATE OR REPLACE TABLE rpt_{name} AS '+sql)
        sort={'funnel':'stage','vertical':'exposures DESC,live_operation_tag','hourly':'hour','weekpart':'day_type',
              'hour_weekpart':'day_type,hour','daily':'dt','segments':'users DESC,tier','retention':'tier,day_n',
              'cohort_retention':'first_dt,day_n','profiles':'profile_dimension,tier,users DESC,profile_value',
              'anomalies':'relative_change,dt,metric','attribution':'dimension,contribution_pp,group_name',
              'new_old_daily':'dt,customer_type','user_detail':'user_id'}
        order=' ORDER BY '+sort[name] if name in sort else ''
        df=con.execute(f'SELECT * FROM rpt_{name}'+order).df()
        df.to_csv(OUT/f'{name}.csv',index=False,encoding='utf-8-sig')
        frames[name]=df
        print(name, len(df),flush=True)
        return df
    con.execute('''CREATE OR REPLACE TABLE user_segment AS
        WITH b AS (SELECT user_id,min(dt) AS first_dt,
        count(*) FILTER(WHERE event_type='gift') AS gifts,
        count(*) FILTER(WHERE event_type IN ('comment','like')) AS interactions,
        count(*) FILTER(WHERE event_type='click') AS clicks,
        sum(coalesce(watch_seconds,0)) AS watch_seconds
        FROM fact_engagement WHERE dt BETWEEN DATE '2025-05-05' AND DATE '2025-05-25' GROUP BY user_id)
        SELECT u.user_id,u.age,u.device_price,b.first_dt,coalesce(b.watch_seconds,0) AS watch_seconds,
        coalesce(b.clicks,0) AS clicks,coalesce(b.gifts,0) AS gifts,coalesce(b.interactions,0) AS interactions,
        CASE WHEN b.gifts>0 THEN '高价值送礼用户' WHEN b.interactions>0 THEN '活跃互动用户'
        WHEN b.clicks>0 THEN '纯观看用户' ELSE '未分类' END AS tier
        FROM "user" u LEFT JOIN b USING(user_id)''')
    assert con.execute('SELECT count(*) FROM user_segment').fetchone()[0]==23772
    assert con.execute("SELECT count(*) FROM user_segment WHERE tier='未分类'").fetchone()[0]==0
    con.execute('''CREATE OR REPLACE VIEW analysis_event AS
        SELECT e.*,coalesce(s.live_operation_tag,'未映射') AS live_operation_tag,u.tier,
        CASE WHEN e.dt<u.first_dt THEN '尚未正向首访' WHEN e.dt=u.first_dt THEN '观察期新客' ELSE '观察期老客' END AS customer_type,
        CASE WHEN isodow(e.dt) IN (6,7) THEN '周末' ELSE '工作日' END AS day_type
        FROM fact_event e LEFT JOIN streamer s USING(streamer_id) LEFT JOIN user_segment u USING(user_id)
        WHERE e.dt BETWEEN DATE '2025-05-05' AND DATE '2025-05-25' ''')
    # Aggregate rates from component counts, never average daily or group rates.
    def metrics(group='',where='TRUE'):
        prefix=group+',' if group else ''
        return f'''WITH a AS (SELECT {prefix}
          count(*) FILTER(WHERE event_type IN ('click','negative')) AS exposures,
          count(*) FILTER(WHERE event_type='click') AS clicks,
          count(*) FILTER(WHERE event_type IN ('comment','like')) AS interactions,
          count(*) FILTER(WHERE event_type='gift') AS gifts,
          count(DISTINCT user_id) FILTER(WHERE event_type='click') AS viewers,
          sum(watch_seconds) AS watch_seconds,avg(watch_seconds) AS avg_watch_seconds,
          median(watch_seconds) AS median_watch_seconds,sum(gift_score) AS gift_score_sum,
          avg(gift_score) AS gift_score_avg
          FROM analysis_event WHERE {where} {('GROUP BY '+group) if group else ''})
          SELECT *,clicks*1.0/nullif(exposures,0) AS entry_rate,
          interactions*1.0/nullif(clicks,0) AS interaction_rate,gifts*1.0/nullif(clicks,0) AS gift_rate,
          watch_seconds/nullif(viewers,0) AS watch_per_viewer_seconds FROM a'''
    g=save('global',metrics())
    tags=save('vertical',metrics('live_operation_tag')+' ORDER BY exposures DESC')
    save('hourly',metrics('hour',"dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-24'")+' ORDER BY hour')
    save('weekpart',metrics('day_type',"dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-24'")+' ORDER BY day_type')
    save('hour_weekpart',metrics('day_type,hour',"dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-24'")+' ORDER BY day_type,hour')
    save('daily',f"SELECT *,dt IN (DATE '2025-05-05',DATE '2025-05-25') AS boundary FROM ({metrics('dt')}) ORDER BY dt")
    assert len(frames['daily'])==21
    con.execute('''CREATE OR REPLACE TABLE funnel_unit AS SELECT user_id,live_id,dt,
        bool_or(event_type IN ('click','negative')) AS exposed,
        bool_or(event_type='click') AS clicked,bool_or(event_type IN ('like','comment')) AS interacted,
        bool_or(event_type='gift') AS gifted FROM analysis_event GROUP BY user_id,live_id,dt''')
    save('funnel', '''WITH c AS (SELECT count(*) FILTER(WHERE exposed) AS e,
        count(*) FILTER(WHERE clicked) AS c,count(*) FILTER(WHERE clicked AND interacted) AS i,
        count(*) FILTER(WHERE clicked AND interacted AND gifted) AS g FROM funnel_unit)
        SELECT '1_曝光' AS stage,e AS units,NULL::DOUBLE AS step_rate FROM c UNION ALL
        SELECT '2_点击',c,c*1.0/nullif(e,0) FROM c UNION ALL
        SELECT '3_点击且互动',i,i*1.0/nullif(c,0) FROM c UNION ALL
        SELECT '4_点击互动且送礼',g,g*1.0/nullif(i,0) FROM c''')
    save('funnel_coverage','''SELECT count(*) FILTER(WHERE clicked AND gifted) AS clicked_gift_units,
        count(*) FILTER(WHERE interacted AND NOT clicked) AS unclicked_interaction_units,
        count(*) FILTER(WHERE gifted AND NOT clicked) AS unclicked_gift_units FROM funnel_unit''')
    tiers_sql="(VALUES ('高价值送礼用户'),('活跃互动用户'),('纯观看用户')) t(tier)"
    save('segments',f'''SELECT t.tier,count(u.user_id) AS users,count(u.user_id)*1.0/(SELECT count(*) FROM user_segment) AS user_share,
        sum(u.watch_seconds)/nullif(count(u.user_id),0) AS watch_per_viewer_seconds
        FROM {tiers_sql} LEFT JOIN user_segment u ON t.tier=u.tier GROUP BY t.tier ORDER BY users DESC,t.tier''')
    con.execute('''CREATE OR REPLACE TABLE user_active_day AS SELECT DISTINCT user_id,dt FROM fact_engagement
        WHERE dt BETWEEN DATE '2025-05-05' AND DATE '2025-05-25' ''')
    save('retention',f'''WITH base AS (SELECT t.tier,n.day_n,
        count(u.user_id) FILTER(WHERE u.first_dt+n.day_n<=DATE '2025-05-24') AS eligible_users,
        count(a.user_id) FILTER(WHERE u.first_dt+n.day_n<=DATE '2025-05-24') AS retained_users
        FROM {tiers_sql} CROSS JOIN (VALUES(1),(3),(7)) n(day_n)
        LEFT JOIN user_segment u ON t.tier=u.tier
        LEFT JOIN user_active_day a ON u.user_id=a.user_id AND a.dt=u.first_dt+n.day_n
        GROUP BY t.tier,n.day_n)
        SELECT *,retained_users*1.0/nullif(eligible_users,0) AS retention_rate FROM base ORDER BY tier,day_n''')
    save('cohort_retention', '''WITH base AS (SELECT u.first_dt,n.day_n,count(*) AS users,
        count(*) FILTER(WHERE u.first_dt+n.day_n<=DATE '2025-05-24') AS eligible_users,
        count(a.user_id) FILTER(WHERE u.first_dt+n.day_n<=DATE '2025-05-24') AS retained_users
        FROM user_segment u CROSS JOIN (VALUES(1),(3),(7)) n(day_n)
        LEFT JOIN user_active_day a ON u.user_id=a.user_id AND a.dt=u.first_dt+n.day_n
        GROUP BY u.first_dt,n.day_n)
        SELECT *,retained_users*1.0/nullif(eligible_users,0) AS retention_rate FROM base ORDER BY first_dt,day_n''')
    save('profiles', '''WITH p AS (
        SELECT tier,'age' AS profile_dimension,age AS profile_value FROM user_segment UNION ALL
        SELECT tier,'device_price',device_price FROM user_segment)
        SELECT tier,profile_dimension,profile_value,count(*) AS users,
        count(*)*1.0/sum(count(*)) OVER(PARTITION BY tier,profile_dimension) AS within_tier_share
        FROM p GROUP BY tier,profile_dimension,profile_value ORDER BY profile_dimension,tier,users DESC''')
    anomalies=save('anomalies','''WITH d AS (SELECT dt,interaction_rate,gift_rate FROM rpt_daily WHERE NOT boundary),
        l AS (SELECT *,lag(dt) OVER(ORDER BY dt) AS previous_dt,
        lag(interaction_rate) OVER(ORDER BY dt) AS pi,lag(gift_rate) OVER(ORDER BY dt) AS pg FROM d),
        a AS (SELECT dt,previous_dt,'interaction_rate' AS metric,pi AS previous_rate,interaction_rate AS current_rate FROM l UNION ALL
        SELECT dt,previous_dt,'gift_rate',pg,gift_rate FROM l)
        SELECT *,current_rate/nullif(previous_rate,0)-1 AS relative_change,
        (current_rate-previous_rate)*100 AS change_pp FROM a WHERE previous_dt IS NOT NULL
        ORDER BY relative_change ASC,dt,metric''')
    worst=anomalies.iloc[0]
    d0=str(worst['previous_dt'].date()); d1=str(worst['dt'].date()); metric=worst['metric']
    assert worst.relative_change<0
    numerator="event_type IN ('like','comment')" if metric=='interaction_rate' else "event_type='gift'"
    attribution=[]
    for dim in ['live_operation_tag','tier','customer_type']:
        sql=f'''WITH a AS (SELECT {dim} AS group_name,
          count(*) FILTER(WHERE dt=DATE '{d0}' AND event_type='click') AS clicks_0,
          count(*) FILTER(WHERE dt=DATE '{d1}' AND event_type='click') AS clicks_1,
          count(*) FILTER(WHERE dt=DATE '{d0}' AND {numerator}) AS numerator_0,
          count(*) FILTER(WHERE dt=DATE '{d1}' AND {numerator}) AS numerator_1
          FROM analysis_event WHERE dt IN (DATE '{d0}',DATE '{d1}') GROUP BY {dim}),
          b AS (SELECT *,clicks_0*1.0/sum(clicks_0) OVER() AS weight_0,
          clicks_1*1.0/sum(clicks_1) OVER() AS weight_1,
          coalesce(numerator_0*1.0/nullif(clicks_0,0),0) AS rate_0,
          coalesce(numerator_1*1.0/nullif(clicks_1,0),0) AS rate_1,
          sum(clicks_0) OVER() AS total_0,sum(clicks_1) OVER() AS total_1 FROM a)
          SELECT '{dim}' AS dimension,group_name,clicks_0,clicks_1,numerator_0,numerator_1,
          rate_0,rate_1,weight_0,weight_1,
          100*(numerator_1*1.0/total_1-numerator_0*1.0/total_0) AS contribution_pp,
          100*(weight_1-weight_0)*(rate_0+rate_1)/2 AS mix_pp,
          100*(rate_1-rate_0)*(weight_0+weight_1)/2 AS within_pp,
          (numerator_1*1.0/total_1-numerator_0*1.0/total_0)/({float(worst.current_rate-worst.previous_rate)}) AS contribution_share,
          clicks_0=0 OR clicks_1=0 AS zero_denominator FROM b ORDER BY contribution_pp'''
        df=con.execute(sql).df()
        # Zero-click groups with behavior need residual handling; reject rather than lose events.
        assert not ((df.clicks_0.eq(0)&df.numerator_0.gt(0))|(df.clicks_1.eq(0)&df.numerator_1.gt(0))).any()
        assert abs(df.contribution_pp.sum()-worst.change_pp)<1e-9
        assert abs((df.mix_pp+df.within_pp-df.contribution_pp)).max()<1e-9
        attribution.append(df)
    attr=pd.concat(attribution,ignore_index=True)
    con.register('attr_frame',attr)
    save('attribution','SELECT * FROM attr_frame')
    save('new_old_daily', metrics('dt,customer_type')+' ORDER BY dt,customer_type')
    # Full user-level summaries are small enough for a pivot-friendly detail sheet.
    save('user_detail','SELECT * FROM user_segment ORDER BY user_id')
    assert abs(frames['daily'].exposures.sum()-g.exposures.iloc[0])==0
    assert tags.clicks.sum()==g.clicks.iloc[0]
    assert frames['segments'].users.sum()==23772
    assert (frames['funnel'].units.diff().dropna()<=0).all()
    excluded=con.execute("SELECT event_type,dt,count(*) FROM fact_event WHERE dt NOT BETWEEN DATE '2025-05-05' AND DATE '2025-05-25' GROUP BY event_type,dt ORDER BY dt").fetchall()
    coverage=con.execute('SELECT event_type,min(ts_bj),max(ts_bj),count(*) FROM fact_event GROUP BY event_type ORDER BY event_type').df()
    frames['time_coverage']=coverage
    coverage.to_csv(OUT/'time_coverage.csv',index=False,encoding='utf-8-sig')
    con.execute('CHECKPOINT')
    con.close()
    hourly=frames['hourly']
    top_traffic=hourly.sort_values('exposures',ascending=False).head(3)
    golden=hourly[hourly.clicks>=hourly.clicks.sum()*0.01].sort_values('gift_rate',ascending=False).head(3)
    drivers=attr[attr.dimension=='live_operation_tag'].sort_values('contribution_pp').head(3)
    newold=attr[attr.dimension=='customer_type'].sort_values('contribution_pp')
    conclusions=[
      f'事件级总曝光 {int(g.exposures.iloc[0]):,}，点击 {int(g.clicks.iloc[0]):,}，进房率 {g.entry_rate.iloc[0]:.6%}；互动事件率 {g.interaction_rate.iloc[0]:.6%}；送礼事件率 {g.gift_rate.iloc[0]:.6%}。',
      f'23,772名用户中，高价值送礼用户 {int(frames["segments"].query("tier == @TIERS[0]").users.sum()):,} 人。空层不具备画像和留存对比的样本条件，本数据不能代表平台一般用户价值结构。',
      '完整内区间曝光最高的北京时间小时：'+', '.join(f'{int(r.hour):02d}点（{int(r.exposures):,}次）' for r in top_traffic.itertuples())+'。',
      '在点击量至少占完整内区间总点击1%的小时中，送礼事件率最高：'+', '.join(f'{int(r.hour):02d}点（{r.gift_rate:.4%}）' for r in golden.itertuples())+'。可优先在这些小时测试互动引导与礼物玩法，按垂类随机分流验证，不能由相关性直接认定增量。',
      f'最大相对环比下跌：{d0} → {d1}，{LABELS[metric]}从 {worst.previous_rate:.6%} 到 {worst.current_rate:.6%}，相对变化 {worst.relative_change:.6%}，下降 {-worst.change_pp:.6f} 个百分点。',
      '垂类下跌贡献最大的三组：'+'；'.join(f'{r.group_name} {r.contribution_pp:.6f}个百分点（净下跌占比{r.contribution_share:.2%}，结构效应{r.mix_pp:.6f}、组内效应{r.within_pp:.6f}个百分点）' for r in drivers.itertuples())+'。先复盘这些垂类在对比两日的内容排期、主播供给与流量入口。',
      '观察期新老客拆分：'+'；'.join(f'{r.group_name} {r.contribution_pp:.6f}个百分点' for r in newold.itertuples())+'。首次观察日受窗口左截断影响，不能据此断言拉新质量变化。',
      '用户层级维度全部同层，只能复现大盘变化，不能提供层级结构归因。业务原因仍需排期、推荐策略或实验日志验证，当前结论属于指标贡献定位。']
    content=['# KuaiLive 直播内容业务分析', '## 指标定义与边界',NOTES,
        '窗口外事件（不计入本报告KPI）：'+('；'.join(f'{kind}，北京时间{dt}，{n:,}条' for kind,dt,n in excluded) or '无'), '## 核心发现']+conclusions
    for key,title in [('global','事件级全局指标'),('funnel','四步去重嵌套漏斗'),('funnel_coverage','漏斗覆盖检查'),('vertical','主播垂类表现'),('hourly','完整内区间分小时表现'),('weekpart','完整内区间工作日与周末'),('hour_weekpart','完整内区间星期类型与小时'),('segments','观众价值分层'),('retention','分层精确N日留存'),('cohort_retention','首次出现日留存'),('profiles','用户画像'),('daily','21天大盘趋势'),('anomalies','全部可比较日期与两项指标的环比排序'),('attribution','最严重下跌的精确贡献拆分'),('new_old_daily','逐日观察期新老客表现'),('time_coverage','原始事件北京时间覆盖')]:
        content += ['## '+title,md(frames[key])]
    content += ['## 用户级明细','23,772行用户明细完整保存在 user_detail.csv 和 Excel 的用户明细 Sheet；未将所有用户逐行重复粘贴进本文。',
        '## 校验','CSV导入行数与原探查一致；dim_room与click关联行数无膨胀且无未匹配房间；分组计数与全局对账；漏斗逐级不增；每个归因维度贡献和等于大盘变化；结构效应与组内效应之和等于分组贡献。详情见 build_checks.json。']
    (OUT/'analysis_summary.md').write_text('\n\n'.join(content)+'\n',encoding='utf-8')
    data={'notes':NOTES,'labels':LABELS,'conclusions':conclusions,'worst':json.loads(pd.DataFrame([worst]).to_json(orient='records',date_format='iso'))[0],
          'tables':{k:json.loads(v.to_json(orient='records',date_format='iso',double_precision=15)) for k,v in frames.items()}}
    (OUT/'analysis_data.json').write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    print('\n'.join(conclusions),flush=True)

if __name__=='__main__':
    main()
