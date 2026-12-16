"""Recompute metrics from saved predictions using independent rank-sum and SQL."""
from pathlib import Path
import json
import math
import duckdb
import numpy as np
import pandas as pd
from scipy.stats import rankdata

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'outputs'

def main():
    metrics=pd.read_csv(OUT/'recsys_metrics.csv')
    p=pd.read_parquet(OUT/'recsys_test_predictions.parquet')
    top=pd.read_parquet(OUT/'recsys_top5.parquet')
    audit=json.loads((OUT/'recsys_audit.json').read_text(encoding='utf-8'))
    assert not p.duplicated(['user_id','dt','streamer_id']).any()
    assert p['dt'].min()==pd.Timestamp('2025-05-20') and p['dt'].max()==pd.Timestamp('2025-05-24')
    for snap in audit['snapshots']:
        assert snap['history_max']<=snap['cutoff']<snap['labels_min']<=snap['labels_max']
    con=duckdb.connect(str(ROOT/'data/processed/kuailive.duckdb'),read_only=True)
    users=pd.read_csv(OUT/'recsys_sample_users.csv');con.register('sampled',users)
    pop=con.execute('''SELECT streamer_id,count(*) AS n FROM click JOIN sampled USING(user_id)
        WHERE dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-19' GROUP BY streamer_id''').df().set_index('streamer_id').n
    uc=con.execute('''SELECT user_id,count(*) AS n FROM click JOIN sampled USING(user_id)
        WHERE dt BETWEEN DATE '2025-05-06' AND DATE '2025-05-19' GROUP BY user_id''').df().set_index('user_id').n
    assert np.array_equal(p.Popularity.to_numpy(),p.streamer_id.map(pop).fillna(0).to_numpy())
    assert np.array_equal(p.history_clicks.to_numpy(),p.user_id.map(uc).fillna(0).to_numpy())
    cold=p.history_clicks.eq(0)
    assert np.allclose(p.loc[cold,'ItemCF'],p.loc[cold,'Popularity']/pop.max())
    assert len(users)==audit['sample_users'] and users.user_id.nunique()==len(users)
    assert top.groupby('strategy').size().nunique()==1
    assert not top.duplicated(['strategy','user_id','dt','streamer_id']).any()
    expected_slots=int(p.groupby(['user_id','dt']).size().clip(upper=5).sum())
    assert (top.groupby('strategy').size()==expected_slots).all()
    con.close()
    con=duckdb.connect();con.register('pred',p)
    cumulative=pd.DataFrame({'n':range(1,11),'value':[sum(1/math.log2(j+1) for j in range(1,n+1)) for n in range(1,11)]})
    con.register('ideal',cumulative)
    for strategy in ['Popularity','ItemCF','LightGBM']:
        for section,mask,where in [('全部',np.ones(len(p),dtype=bool),'TRUE'),
            ('低历史/冷启动(≤20次)',p.history_clicks.le(20).to_numpy(),'history_clicks<=20'),
            ('高活跃(>20次)',p.history_clicks.gt(20).to_numpy(),'history_clicks>20'),
            ('纯冷启动(0次)',cold.to_numpy(),'history_clicks=0')]:
            if not mask.any():continue
            y=p.loc[mask,'label'].to_numpy();scores=p.loc[mask,strategy].to_numpy()
            positives=int(y.sum());negatives=len(y)-positives
            auc=(rankdata(scores)[y==1].sum()-positives*(positives+1)/2)/(positives*negatives) if positives and negatives else None
            result=metrics[(metrics.strategy==strategy)&(metrics['slice']==section)].iloc[0]
            assert auc is None or math.isclose(auc,result.auc,abs_tol=1e-12)
            ndcg5,ndcg10=con.execute(f'''WITH r AS (SELECT *,row_number() OVER(
                PARTITION BY user_id,dt ORDER BY "{strategy}" DESC,tie,streamer_id) AS rnk FROM pred WHERE {where}),
                q AS (SELECT user_id,dt,sum(label) AS positives,
                sum(CASE WHEN rnk<=5 THEN label/log2(rnk+1) ELSE 0 END) AS dcg5,
                sum(CASE WHEN rnk<=10 THEN label/log2(rnk+1) ELSE 0 END) AS dcg10
                FROM r GROUP BY user_id,dt)
                SELECT avg(dcg5/i5.value),avg(dcg10/i10.value) FROM q
                JOIN ideal i5 ON i5.n=least(q.positives,5) JOIN ideal i10 ON i10.n=least(q.positives,10)
                WHERE q.positives>0''').fetchone()
            assert math.isclose(ndcg5,result.ndcg_5,abs_tol=1e-12),(strategy,section)
            assert math.isclose(ndcg10,result.ndcg_10,abs_tol=1e-12),(strategy,section)
    con.close()
    checks={'candidate_uniqueness':'passed','historical_popularity_and_user_count':'passed',
        'cold_fallback':'passed','temporal_cutoffs':'passed','top5_slot_reconciliation':'passed',
        'all_auc_rank_sum':'passed','all_ndcg_independent_sql':'passed'}
    (OUT/'recsys_verification.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print(json.dumps(checks,indent=2))

if __name__=='__main__':
    main()
