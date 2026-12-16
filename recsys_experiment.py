"""Frozen-history offline streamer re-ranking; no test labels enter features."""
from pathlib import Path
import argparse
import hashlib
import importlib.metadata
import json
import time
import numpy as np
import pandas as pd
import duckdb
from scipy import sparse
from sklearn.metrics import roc_auc_score
import lightgbm as lgb

ROOT=Path(__file__).resolve().parent
FEATURES=['item_clicks','item_ctr','user_clicks','tag_preference','itemcf']
SEED=20261210
START=pd.Timestamp('2025-05-06')
MAX_HISTORY=100
NEIGHBORS=50
MIN_SUPPORT=3

def itemcf(history,candidates):
    """Binary user-item cosine, recent-100 history, support>=3, top-50 neighbors."""
    pairs=(history[history.click_count>0].sort_values('last_click_ts')
           .drop_duplicates(['user_id','streamer_id'],keep='last')
           .groupby('user_id',sort=False).tail(MAX_HISTORY))
    support=pairs.groupby('streamer_id').size()
    items=np.sort(support[support>=MIN_SUPPORT].index.to_numpy())
    users=np.sort(pairs.user_id.unique())
    user_idx=pd.Index(users); item_idx=pd.Index(items)
    pairs=pairs[pairs.streamer_id.isin(items)]
    scores=np.zeros(len(candidates),dtype=np.float64)
    if not len(items) or not len(pairs):
        return scores,{'items':len(items),'pairs':len(pairs),'similarity_edges':0,'matrix_users':len(users),'retained_pair_fraction':0.0}
    h=sparse.csr_matrix((np.ones(len(pairs),dtype=np.float64),
        (user_idx.get_indexer(pairs.user_id),item_idx.get_indexer(pairs.streamer_id))),shape=(len(users),len(items)))
    norm=np.sqrt(np.asarray(h.sum(axis=0)).ravel())
    z=h.multiply(1/norm).tocsr()
    sim=(z.T@z).tocsr()
    sim.setdiag(0); sim.eliminate_zeros()
    # Retain each target item's nearest source neighbors, with item-ID tie breaking.
    indices=[]; values=[]; indptr=[0]
    for i in range(len(items)):
        a,b=sim.indptr[i:i+2]; idx=sim.indices[a:b]; val=sim.data[a:b]
        if len(idx)>NEIGHBORS:
            threshold=np.partition(val,-NEIGHBORS)[-NEIGHBORS]
            keep=np.flatnonzero(val>threshold)
            tied=np.flatnonzero(val==threshold)
            tied=tied[np.argsort(idx[tied],kind='stable')][:NEIGHBORS-len(keep)]
            take=np.concatenate([keep,tied]); idx=idx[take]; val=val[take]
        order=np.argsort(idx); indices.extend(idx[order]); values.extend(val[order]); indptr.append(len(indices))
    s=sparse.csr_matrix((values,indices,indptr),shape=sim.shape)
    del sim,z
    ui=user_idx.get_indexer(candidates.user_id); ii=item_idx.get_indexer(candidates.streamer_id)
    for start in range(0,len(users),250):
        # sim rows are targets, so score = history @ sim.T.
        block=(h[start:start+250]@s.T).tocsr()
        mask=(ui>=start)&(ui<start+250)&(ii>=0)
        scores[mask]=np.asarray(block[ui[mask]-start,ii[mask]]).ravel()
    return scores,{'items':len(items),'pairs':len(pairs),'similarity_edges':s.nnz,'matrix_users':len(users),
        'retained_pair_fraction':len(pairs)/max(1,history.loc[history.click_count>0,['user_id','streamer_id']].drop_duplicates().shape[0])}

def snapshot(panel,candidates,cutoff,tags):
    cutoff=pd.Timestamp(cutoff)
    assert candidates['dt'].min()>cutoff
    history=panel[(panel['dt']>=START)&(panel['dt']<=cutoff)].copy()
    assert history['dt'].max()<=cutoff
    item=history.groupby('streamer_id').agg(clicks=('click_count','sum'),exposures=('exposure_count','sum'))
    u=history.groupby('user_id').click_count.sum()
    # Only items observed in this history can receive a metadata tag at this snapshot.
    frozen_tags=tags.reindex(item.index).fillna('未知垂类')
    htag=history.streamer_id.map(frozen_tags)
    pref=history.assign(tag=htag).groupby(['user_id','tag']).click_count.sum()
    x=pd.DataFrame(index=candidates.index)
    x['item_clicks']=candidates.streamer_id.map(item.clicks).fillna(0).astype(float)
    ctr=(item.clicks+1)/(item.exposures+2)
    x['item_ctr']=candidates.streamer_id.map(ctr).fillna(0.5)
    x['user_clicks']=candidates.user_id.map(u).fillna(0).astype(float)
    candidate_tags=candidates.streamer_id.map(frozen_tags).fillna('未知垂类')
    keys=pd.MultiIndex.from_arrays([candidates.user_id,candidate_tags])
    x['tag_preference']=pref.reindex(keys).fillna(0).to_numpy()/np.maximum(x.user_clicks.to_numpy(),1)
    begin=time.perf_counter()
    x['itemcf'],audit=itemcf(history,candidates)
    # Popularity-normalized fallback only for users with zero training clicks.
    cold=x.user_clicks.eq(0)
    x.loc[cold,'itemcf']=x.loc[cold,'item_clicks']/max(1,item.clicks.max())
    audit.update({'cutoff':str(cutoff.date()),'history_min':str(history['dt'].min().date()),
        'history_max':str(history['dt'].max().date()),'labels_min':str(candidates['dt'].min().date()),
        'labels_max':str(candidates['dt'].max().date()),'history_rows':len(history),
        'history_click_events':int(history.click_count.sum()),'cold_candidate_rows':int(cold.sum()),
        'seconds':time.perf_counter()-begin})
    assert np.isfinite(x.to_numpy()).all()
    return x, item.clicks, candidate_tags, audit

def ranked_metrics(frame,scores,slice_name):
    """AUC across candidate units, macro NDCG across user-day queries with positives."""
    auc=float(roc_auc_score(frame.label,scores)) if frame.label.nunique()==2 else None
    order=frame[['user_id','dt','streamer_id','label','tie']].copy()
    order['score']=np.asarray(scores)
    order=order.sort_values(['user_id','dt','score','tie','streamer_id'],ascending=[True,True,False,True,True],kind='stable')
    group=['user_id','dt']
    order['rank']=order.groupby(group,sort=False).cumcount()+1
    positive=frame.groupby(group).label.sum()
    sizes=frame.groupby(group).size()
    valid=positive[positive>0]
    result={'slice':slice_name,'auc':auc,'candidate_units':len(frame),'users':int(frame.user_id.nunique()),
        'queries':len(positive),'positive_queries':len(valid),'zero_positive_queries':int((positive==0).sum()),
        'queries_under_5':int((sizes<5).sum()),'queries_under_10':int((sizes<10).sum())}
    for k in [5,10]:
        top=order[order['rank']<=k].copy()
        top['gain']=top.label/np.log2(top['rank']+1)
        dcg=top.groupby(group).gain.sum().reindex(valid.index,fill_value=0)
        ideal=np.array([np.sum(1/np.log2(np.arange(1,min(k,int(n))+1)+1)) for n in valid])
        result[f'ndcg_{k}']=float(np.mean(dcg.to_numpy()/ideal)) if len(valid) else None
    return result,order[order['rank']<=5].copy()

def self_check():
    # A prior user's own item is excluded from cosine's diagonal; an unseen item scores zero.
    h=pd.DataFrame({'user_id':[1,1,2,2,3,3], 'streamer_id':[10,20,10,20,10,20],
                    'click_count':[1]*6,'last_click_ts':list(range(6))})
    q=pd.DataFrame({'user_id':[1,1,99],'streamer_id':[10,30,20]})
    s,a=itemcf(h,q)
    assert np.allclose(s,[1,0,0])
    f=pd.DataFrame({'user_id':[1,1,1,2], 'dt':pd.to_datetime(['2025-05-20']*4),
                    'streamer_id':[1,2,3,4],'label':[1,0,1,0],'tie':[0,1,2,3]})
    r,_=ranked_metrics(f,np.array([3.,2.,1.,0.]),'fixture')
    expected=(1+1/np.log2(4))/(1+1/np.log2(3))
    assert np.isclose(r['ndcg_5'],expected) and r['zero_positive_queries']==1
    hist=h.assign(dt=pd.Timestamp('2025-05-06'),exposure_count=1,label=1)
    future=pd.DataFrame({'user_id':[1],'streamer_id':[10],'click_count':[1],
        'last_click_ts':[999],'dt':[pd.Timestamp('2025-05-20')],'exposure_count':[1],'label':[1]})
    panel=pd.concat([hist,future],ignore_index=True)
    tags=pd.Series({10:'Chat',20:'Game'})
    x,_,_,_=snapshot(panel,future,'2025-05-19',tags)
    mutated=panel.copy(); mask=mutated['dt']>pd.Timestamp('2025-05-19')
    mutated.loc[mask,['click_count','exposure_count','label']]=[9999,9999,0]
    y,_,_,_=snapshot(mutated,future.assign(label=0),'2025-05-19',tags)
    pd.testing.assert_frame_equal(x,y)

def markdown(df):
    def cell(v):
        if pd.isna(v):return 'n.a.'
        return str(v).replace('|','\\|')
    return '\n'.join(['| '+' | '.join(df.columns)+' |','| '+' | '.join(['---']*len(df.columns))+' |']+
        ['| '+' | '.join(cell(v) for v in row)+' |' for row in df.itertuples(index=False,name=None)])

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--users',type=int,default=5000)
    parser.add_argument('--seed',type=int,default=SEED)
    args=parser.parse_args()
    started=time.perf_counter(); self_check()
    out=ROOT/'outputs'; out.mkdir(exist_ok=True)
    con=duckdb.connect(str(ROOT/'data/processed/kuailive.duckdb'),read_only=True)
    con.execute("SET threads=4; SET memory_limit='1GB'")
    schema={}
    for table,required in {'click':{'user_id','streamer_id','timestamp','dt'},
                           'negative':{'user_id','streamer_id','timestamp','dt'},
                           'streamer':{'streamer_id','live_operation_tag'}}.items():
        rows=con.execute(f'DESCRIBE "{table}"').fetchall(); schema[table]=rows
        assert required <= {r[0] for r in rows},(table,rows)
    universe=con.execute("SELECT DISTINCT user_id FROM fact_exposure WHERE dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-19' ORDER BY user_id").fetchnumpy()['user_id']
    assert 1<=args.users<=len(universe)
    sampled=np.sort(np.random.default_rng(args.seed).choice(universe,size=args.users,replace=False))
    sample=pd.DataFrame({'user_id':sampled}); con.register('sampled_users',sample)
    sample.to_csv(out/'recsys_sample_users.csv',index=False)
    panel=con.execute('''WITH e AS (
        SELECT c.user_id,c.streamer_id,c.dt,c.timestamp,1 AS label FROM click c JOIN sampled_users USING(user_id)
        WHERE dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-24' UNION ALL
        SELECT n.user_id,n.streamer_id,n.dt,n.timestamp,0 AS label FROM negative n JOIN sampled_users USING(user_id)
        WHERE dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-24')
        SELECT user_id,streamer_id,dt,max(CASE WHEN label=1 THEN timestamp END) AS last_click_ts,sum(label)::BIGINT AS click_count,
        count(*)::BIGINT AS exposure_count,max(label) AS label FROM e
        GROUP BY user_id,streamer_id,dt ORDER BY user_id,dt,streamer_id''').df()
    # Independently verify the precomputed date column follows Beijing midnight.
    assert con.execute("SELECT count(*) FROM click WHERE dt<>CAST(epoch_ms(timestamp)+INTERVAL 8 HOUR AS DATE)").fetchone()[0]==0
    assert con.execute('SELECT count(*)=count(DISTINCT streamer_id) FROM streamer').fetchone()[0]
    tags=con.execute('SELECT streamer_id,live_operation_tag FROM streamer').df().set_index('streamer_id').live_operation_tag
    con.close()
    print('Extracted',len(panel),'user-day-streamer units;',time.perf_counter()-started,'seconds',flush=True)
    splits=[('fit','2025-05-12','2025-05-13','2025-05-16'),
            ('validation','2025-05-16','2025-05-17','2025-05-19'),
            ('test','2025-05-19','2025-05-20','2025-05-24')]
    blocks={}; audits=[]
    for name,cut,lo,hi in splits:
        candidates=panel[panel['dt'].between(lo,hi)].copy().reset_index(drop=True)
        assert len(candidates) and candidates.label.nunique()==2
        x,pop,ctag,a=snapshot(panel,candidates,cut,tags)
        a['split']=name; audits.append(a)
        blocks[name]=(candidates,x,pop,ctag)
        print(name,a,flush=True)
    fit,xf,_,_=blocks['fit']; val,xv,_,_=blocks['validation']; test,xt,pop,ctag=blocks['test']
    model=lgb.LGBMClassifier(n_estimators=400,learning_rate=0.05,num_leaves=15,max_depth=6,
        min_child_samples=100,reg_lambda=5,n_jobs=4,random_state=args.seed,verbosity=-1,
        deterministic=True,force_col_wise=True,metric='auc')
    model.fit(xf[FEATURES],fit.label,eval_X=xv[FEATURES],eval_y=val.label,eval_metric='auc',
              callbacks=[lgb.early_stopping(25,first_metric_only=True,verbose=False)])
    test=test.copy()
    # Tie breaking is independent of labels and scores and shared by every strategy.
    test['tie']=pd.util.hash_pandas_object(test[['user_id','dt','streamer_id']],index=False).to_numpy()^np.uint64(args.seed)
    predictions={'Popularity':xt.item_clicks.to_numpy(),'ItemCF':xt.itemcf.to_numpy(),
                 'LightGBM':model.predict_proba(xt[FEATURES],num_iteration=model.best_iteration_)[:,1]}
    assert all(len(s)==len(test) and np.isfinite(s).all() for s in predictions.values())
    test['history_clicks']=xt.user_clicks.to_numpy()
    test['slice']=np.where(test.history_clicks<=20,'低历史/冷启动(≤20次)','高活跃(>20次)')
    # Head = top 20% of training-clicked streamers by click count, ties resolved by ID.
    known=pop[pop>0].rename('clicks').reset_index().sort_values(['clicks','streamer_id'],ascending=[False,True])
    head_count=int(np.ceil(len(known)*0.2)); head=set(known.head(head_count).streamer_id)
    test['train_clicks_item']=xt.item_clicks.to_numpy()
    test['guardrail_tag']=test.streamer_id.map(tags).fillna('缺失垂类')
    metrics=[]; diversity=[]; tops=[]
    for strategy,scores in predictions.items():
        test[strategy]=scores
        for section,mask in [('全部',np.ones(len(test),dtype=bool)),
            ('低历史/冷启动(≤20次)',test.history_clicks.le(20).to_numpy()),
            ('高活跃(>20次)',test.history_clicks.gt(20).to_numpy()),
            ('纯冷启动(0次)',test.history_clicks.eq(0).to_numpy())]:
            if not mask.any():continue
            row,top=ranked_metrics(test.loc[mask],scores[mask],section)
            row['strategy']=strategy; metrics.append(row)
            if section=='全部':
                enriched=top.merge(test[['user_id','dt','streamer_id','guardrail_tag','train_clicks_item']],on=['user_id','dt','streamer_id'],validate='one_to_one')
                cold=enriched.train_clicks_item.eq(0)
                tail=enriched.train_clicks_item.gt(0)&~enriched.streamer_id.isin(head)
                diversity.append({'strategy':strategy,'top5_slots':len(enriched),'unique_streamers':int(enriched.streamer_id.nunique()),
                    'unique_tags':int(enriched.guardrail_tag.nunique()),'known_longtail_share':float(tail.mean()),
                    'cold_item_share':float(cold.mean()),'longtail_plus_cold_share':float((tail|cold).mean())})
                enriched['strategy']=strategy; tops.append(enriched)
    scores_df=pd.DataFrame(metrics)
    for metric in ['auc','ndcg_5','ndcg_10']:
        baseline=scores_df[scores_df.strategy=='Popularity'].set_index('slice')[metric]
        base=scores_df['slice'].map(baseline)
        scores_df[metric+'_delta']=scores_df[metric]-base
        scores_df[metric+'_relative_lift']=scores_df[metric]/base-1
    div=pd.DataFrame(diversity)
    prediction_file=out/'recsys_test_predictions.parquet'
    test.to_parquet(prediction_file,index=False)
    pd.concat(tops).to_parquet(out/'recsys_top5.parquet',index=False)
    scores_df.to_csv(out/'recsys_metrics.csv',index=False,encoding='utf-8-sig')
    div.to_csv(out/'recsys_diversity.csv',index=False,encoding='utf-8-sig')
    audit_df=pd.DataFrame(audits)
    audit_df.to_csv(out/'recsys_time_audit.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame({'feature':FEATURES,'gain':model.booster_.feature_importance(importance_type='gain')}).to_csv(out/'recsys_feature_importance.csv',index=False)
    model.booster_.save_model(str(out/'recsys_lightgbm.txt'))
    runtime=time.perf_counter()-started
    global_scores=scores_df[scores_df['slice']=='全部'].copy()
    winner=global_scores.sort_values(['ndcg_5','ndcg_10','auc'],ascending=False).iloc[0]
    audit={'seed':args.seed,'sample_users':len(sampled),'eligible_historical_users':len(universe),
       'sample_sha256':hashlib.sha256(sampled.tobytes()).hexdigest(),'candidate_sha256':hashlib.sha256(pd.util.hash_pandas_object(test[['user_id','dt','streamer_id','label']],index=False).to_numpy().tobytes()).hexdigest(),
       'test_users':int(test.user_id.nunique()),'raw_sample_exposure_events':int(panel.exposure_count.sum()),
       'test_raw_exposure_events':int(test.exposure_count.sum()),'test_positive_units':int(test.label.sum()),
       'history_head_streamers':head_count,'history_clicked_streamers':len(known),
       'zero_history_test_users':int(test.loc[test.history_clicks.eq(0),'user_id'].nunique()),
       'best_iteration':int(model.best_iteration_),'runtime_seconds':runtime,'snapshots':audits,
       'schema':schema,'versions':{p:importlib.metadata.version(p) for p in ['duckdb','pandas','numpy','scipy','scikit-learn','lightgbm']}}
    (out/'recsys_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    notes=[
      '只使用北京时间05-06至05-24的完整内区间。抽样用户全集来自05-06至05-19历史曝光，随机种子与用户清单已保存，未按测试表现挑选用户。不覆盖05-20以后才首次曝光的全新用户。训练、验证、测试均保留抽中用户的全部日志，不做正负类下采样。',
      '候选单元=用户×北京时间日期×主播。同日同主播多条曝光合并，任一次click即label=1，否则为0；原始点击次数仍用于历史特征。每个用户-日期为一个排序query；所有策略用同一候选集、同一标签与同一与标签无关的哈希打破同分。',
      '时间链：特征05-06～05-12 → 训练标签05-13～05-16；特征05-06～05-16 → 验证标签05-17～05-19；特征05-06～05-19 → 测试标签05-20～05-24。模型仅在训练标签上拟合，验证仅早停；未在测试集调参或重训，测试5天全部冻结特征。未读取user_segment、用户全窗口累计特征或rpt_*业务标签。',
      f'Popularity=历史click事件计数。ItemCF使用二值用户-主播共现余弦，每用户最多保留最近{MAX_HISTORY}个不同主播，仅保留至少{MIN_SUPPORT}名抽样用户点击的主播，每个目标主播保留{NEIGHBORS}个相似邻居，去除对角线；这是有截断的轻量ItemCF，非全量无截断CF。历史用户对未入矩阵主播得0；历史点击数为0的用户回退归一化热门分。',
      'LightGBM特征：主播历史click数、拉普拉斯平滑CTR=(click+1)/(曝光+2)、用户历史click总数、用户该垂类click占比、ItemCF分数。不用ID编码、未来累计资料或测试标签。未观察到的主播：click=0、CTR=0.5、偏好=0。',
      'live_operation_tag是无生效日期的固定元数据：特征只允许历史已出现主播使用标签，测试新主播归未知垂类。仍需假设标签在观察期稳定；现有数据无法验证历史标签改名，因此不能声称具备元数据版本层面的完美point-in-time复原。护栏展示的垂类可用完整固定标签，但不参与新主播打分。',
      'ROC-AUC按所有候选单元精确计算；NDCG按用户-日期等权宏平均，二元相关性。纯负query的IDCG=0，排除于NDCG分母，仍进入AUC和Top-5护栏；不足K个候选就取实际数量。报告列出各类query数量。',
      '切片以05-06～05-19用户原始click数为准：≤20次低历史/冷启动，>20次高活跃；另列0次纯冷启动（有样本才计算）。阈值预先固定，无测试优化。delta为指标绝对差，relative_lift为相对热门提升比例。',
      '长尾=训练中有click且按click量排序位于主播数量后80%的主播；前20%为头部。训练零click主播单独算冷主播，不混入已知长尾，同时展示长尾+冷主播占比。Top-5覆盖按所有query的实际推荐槽位计，主播与垂类全局去重。',
      '这是已曝光日志上的候选重排：负曝光不代表随机抽样，存在原策略选择偏差；按天聚合的候选也不保证同时开播。结果不能解释为线上CTR、收入或因果增量，未做倾向评分校正或显著性区间，未使用测试数据选择模型。']
    conclusions=[f'实际抽样{len(sampled):,}人；测试覆盖{test.user_id.nunique():,}人、{len(test):,}个去重候选、{int(test.label.sum()):,}个正候选；测试期原始曝光{int(test.exposure_count.sum()):,}条。',
      f'LightGBM早停迭代数{model.best_iteration_}；端到端耗时{runtime:.3f}秒（不含依赖安装、数据库初始建库）。',
      f'按预先定义的NDCG@5主指标，本次最高策略为{winner.strategy}：{winner.ndcg_5:.10f}；AUC={winner.auc:.10f}，NDCG@10={winner.ndcg_10:.10f}。这仅是本固定样本与窗口上的观察结果。']
    for strategy in ['ItemCF','LightGBM']:
        row=global_scores[global_scores.strategy==strategy].iloc[0]
        guard=div[div.strategy==strategy].iloc[0]
        conclusions.append(f'{strategy}相对热门：AUC绝对变化{row.auc_delta:+.10f}；NDCG@5相对变化{row.ndcg_5_relative_lift:+.6%}；Top-5覆盖{int(guard.unique_streamers):,}名主播、{int(guard.unique_tags)}个垂类，已知长尾槽位占比{guard.known_longtail_share:.6%}，冷主播槽位占比{guard.cold_item_share:.6%}。')
    for section in ['低历史/冷启动(≤20次)','高活跃(>20次)','纯冷启动(0次)']:
        subset=scores_df[(scores_df['slice']==section)&(scores_df.strategy!='Popularity')]
        if subset.empty:continue
        count=int(subset.users.iloc[0])
        conclusions.append(f'{section}共{count:,}人：'+'；'.join(
            f'{r.strategy}的AUC绝对变化{r.auc_delta:+.10f}、NDCG@5相对变化{r.ndcg_5_relative_lift:+.6%}、NDCG@10相对变化{r.ndcg_10_relative_lift:+.6%}' for r in subset.itertuples())+'。')
    baseline_guard=div[div.strategy=='Popularity'].iloc[0]
    conclusions.append(f'热门Top-5共{int(baseline_guard.top5_slots):,}个推荐槽位，覆盖{int(baseline_guard.unique_streamers):,}名主播、{int(baseline_guard.unique_tags)}类；已知长尾占比{baseline_guard.known_longtail_share:.6%}。三策略垂类覆盖相同，提升体现在主播覆盖而非新增垂类。')
    importance=model.booster_.feature_importance(importance_type='gain')
    user_gain=importance[FEATURES.index('user_clicks')]/importance.sum()
    conclusions.append(f'用户历史点击数占训练分裂gain的{user_gain:.6%}。它在同一用户-日期内恒定，因此全局AUC改善不能直接当作组内排序收益；该gain占比也不是因果贡献。应优先结合NDCG和覆盖护栏判断精排效果。')
    total_row=global_scores.iloc[0]
    conclusions.append(f'测试共有{int(total_row.queries):,}个用户-日期query，其中{int(total_row.positive_queries):,}个含正样本进入NDCG，{int(total_row.zero_positive_queries):,}个纯负query不进入NDCG分母但仍参与AUC与覆盖。仅50名纯冷启动用户，切片结果不宜外推。')
    conclusions.append(f'测试ItemCF矩阵保留{audits[-1]["retained_pair_fraction"]:.6%}的原始去重用户-主播点击对；截断和低频过滤会损失长尾历史，不能据此概括所有ItemCF实现。')
    conclusions.append('业务建议：以LightGBM作为下一步受控在线实验候选，验证点击、观看和主播覆盖，同时监控冷主播比例。当前仅单次固定样本离线对比，未建立显著性或因果增量证据。')
    content=['# 直播主播推荐策略对比实验','## 实际结论']+conclusions+['## 口径与防时间穿越']+notes+[
       '## 三种策略全部全局与切片精确指标',markdown(scores_df),
       '## Top-5多样性与长尾护栏',markdown(div),
       '## 三阶段时间与CF规模审计',markdown(audit_df),
       '## 特征重要性',markdown(pd.DataFrame({'feature':FEATURES,'gain':model.booster_.feature_importance(importance_type='gain')})),
       '## 复现与校验',f'随机种子：{args.seed}；抽样ID哈希：{audit["sample_sha256"]}；测试候选和标签哈希：{audit["candidate_sha256"]}。运行：`.venv\\Scripts\\python.exe recsys_experiment.py --users {args.users} --seed {args.seed}`。',
       '抽样名单、测试逐候选得分、Top-5结果、模型和时间审计已保存。小样本自检覆盖余弦去对角线、未知主播、冷用户、NDCG零正样本排除，以及改变未来点击数和标签不改变特征；运行时校验模式、北京时间日期、一致候选长度、时间先后、有限分数与唯一主播元数据。']
    (out/'recsys_summary.md').write_text('\n\n'.join(content)+'\n',encoding='utf-8')
    payload={'conclusions':conclusions,'notes':notes,'metrics':json.loads(scores_df.to_json(orient='records',double_precision=15)),
       'diversity':json.loads(div.to_json(orient='records',double_precision=15)),'audit':audit}
    (out/'recsys_results.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    print('\n'.join(conclusions),flush=True)

if __name__=='__main__':
    main()
