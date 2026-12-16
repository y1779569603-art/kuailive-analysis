"""Integration checks against raw event tables and the saved Excel workbook."""
from pathlib import Path
from datetime import datetime
import json
import math
import duckdb
import openpyxl

ROOT=Path(__file__).resolve().parent

def main():
    con=duckdb.connect(str(ROOT/'data/processed/kuailive.duckdb'),read_only=True)
    global_row=con.execute('SELECT exposures,clicks,interactions,gifts,watch_seconds FROM rpt_global').fetchone()
    expected=[]
    for table in ['click','negative','comment','like','gift']:
        expected.append(con.execute(f'''SELECT count(*) FROM "{table}" WHERE
            timestamp>=epoch_ms(TIMESTAMP '2025-05-05 00:00:00'-INTERVAL 8 HOUR)
            AND timestamp<epoch_ms(TIMESTAMP '2025-05-26 00:00:00'-INTERVAL 8 HOUR)''').fetchone()[0])
    c,n,comment,like,gift=expected
    assert list(global_row[:4])==[c+n,c,comment+like,gift]
    ms=con.execute('SELECT sum(watch_live_time) FROM click').fetchone()[0]
    assert int(global_row[4]*1000)==ms
    assert con.execute("SELECT epoch_ms(1746374400022)+INTERVAL 8 HOUR").fetchone()[0]==datetime(2025,5,5,0,0,0,22000)
    assert con.execute('SELECT count(*) FROM click LEFT JOIN dim_room USING(live_id)').fetchone()[0]==c
    assert con.execute('SELECT count(DISTINCT user_id) FROM gift').fetchone()[0]==23772
    # Check censoring and exact-day return independently for each available cohort.
    for n in [1,3,7]:
        den,num=con.execute(f'''SELECT count(*),count(*) FILTER(WHERE EXISTS(
            SELECT 1 FROM user_active_day a WHERE a.user_id=u.user_id AND a.dt=u.first_dt+{n}))
            FROM user_segment u WHERE first_dt+{n}<=DATE '2025-05-24' ''').fetchone()
        assert con.execute(f'SELECT sum(eligible_users),sum(retained_users) FROM rpt_retention WHERE day_n={n}').fetchone()==(den,num)
    delta=con.execute('SELECT change_pp FROM rpt_anomalies ORDER BY relative_change,dt,metric LIMIT 1').fetchone()[0]
    for dim,total,mix in con.execute('SELECT dimension,sum(contribution_pp),sum(mix_pp+within_pp) FROM rpt_attribution GROUP BY dimension').fetchall():
        assert abs(total-delta)<1e-9 and abs(mix-delta)<1e-9,dim
    con.close()
    path=ROOT/'outputs/kuailive_business_report.xlsx'
    wb=openpyxl.load_workbook(path,data_only=True)
    assert len(wb.worksheets)==5
    for check in json.loads((ROOT/'outputs/excel_checks.json').read_text(encoding='utf-8')):
        value=wb[check['sheet']][check['cell']].value
        assert math.isclose(value,check['expected'],rel_tol=1e-12),(check,value)
    details=wb['05_用户明细']
    assert details['B11'].data_type=='s'
    totals=[sum(details.cell(row,j).value or 0 for row in range(11,11+23772)) for j in [6,7,8,9]]
    assert math.isclose(totals[0],ms/1000,abs_tol=1e-5)
    assert totals[1:]==[c,gift,comment+like],totals
    for sh in wb:
        for row in sh:
            assert not any(cell.data_type=='e' for cell in row),sh.title
    assert wb['01_全局与垂类漏斗']['L12'].number_format=='0.00%'
    assert wb['03_用户分层与留存']['F20'].value=='n.a.'
    wb.close()
    checks={'raw_event_totals':'passed','beijing_midnight':'passed','exact_watch_ms':'passed','room_join':'passed','censored_retention':'passed','attribution_reconciliation':'passed','excel_values_and_cached_formulas':'passed','excel_detail_totals':'passed','excel_error_scan':'passed'}
    (ROOT/'outputs/verification_checks.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print(json.dumps(checks,indent=2))

if __name__=='__main__':
    main()
