"""Import validated CSVs, preserve event rows, deduplicate the room dimension."""
from pathlib import Path
import csv
import json
import duckdb

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'data/processed/kuailive.duckdb'
EVENTS = ['click', 'comment', 'gift', 'like', 'negative']

def main():
    profile = json.loads((ROOT/'outputs/data_profile.json').read_text(encoding='utf-8'))
    raw = ROOT/'data/raw/KuaiLive'
    for name in EVENTS + ['room','streamer','user']:
        with (raw/f'{name}.csv').open(encoding='utf-8-sig',newline='') as f:
            actual = next(csv.reader(f))
        assert actual == [c for c,t in profile[f'{name}.csv']['schema']], (name,actual)
    con = duckdb.connect(str(DB))
    con.execute("SET memory_limit='1GB'; SET threads=4; SET preserve_insertion_order=false")
    con.execute("SET temp_directory='"+str(ROOT/'data/processed/duckdb_tmp').replace("'","''")+"'")
    checks = {}
    con.execute('BEGIN')
    try:
        for name in EVENTS + ['room','streamer','user']:
            path = str(raw/f'{name}.csv').replace("'","''")
            extra = ", epoch_ms(timestamp) + INTERVAL 8 HOUR AS ts_bj, CAST(epoch_ms(timestamp) + INTERVAL 8 HOUR AS DATE) AS dt, hour(epoch_ms(timestamp) + INTERVAL 8 HOUR)::INTEGER AS hour" if name in EVENTS else ''
            con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * {extra} FROM read_csv(\'{path}\',header=true,sample_size=-1,strict_mode=true)')
            n = con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            assert n == profile[f'{name}.csv']['rows'], (name,n)
            checks[f'{name}_rows'] = n
            print(f'Imported {name}: {n:,}',flush=True)
        for name,key in [('streamer','streamer_id'),('user','user_id')]:
            assert con.execute(f'SELECT count(*)=count(DISTINCT {key}) FROM "{name}"').fetchone()[0]
        con.execute('''CREATE OR REPLACE TABLE dim_room AS
            SELECT live_id, mode(streamer_id ORDER BY streamer_id) AS streamer_id,
            min(start_timestamp) AS start_timestamp, max(end_timestamp) AS end_timestamp,
            epoch_ms(min(start_timestamp))+INTERVAL 8 HOUR AS start_time_bj,
            epoch_ms(max(end_timestamp))+INTERVAL 8 HOUR AS end_time_bj,
            mode(live_content_category ORDER BY live_content_category) AS live_content_category,
            count(*) AS source_rows, count(DISTINCT p_date) AS source_dates,
            count(DISTINCT streamer_id) AS streamer_variants,
            count(DISTINCT live_content_category) AS category_variants
            FROM room GROUP BY live_id''')
        checks['dim_room_rows'] = con.execute('SELECT count(*) FROM dim_room').fetchone()[0]
        checks['repeated_room_ids'] = con.execute('SELECT count(*) FROM dim_room WHERE source_rows>1').fetchone()[0]
        checks['room_category_conflicts'] = con.execute('SELECT count(*) FROM dim_room WHERE category_variants>1').fetchone()[0]
        checks['room_streamer_conflicts'] = con.execute('SELECT count(*) FROM dim_room WHERE streamer_variants>1').fetchone()[0]
        checks['room_invalid_duration'] = con.execute('SELECT count(*) FROM dim_room WHERE end_timestamp<start_timestamp').fetchone()[0]
        assert checks['dim_room_rows'] == profile['room.csv']['unique']['live_id']
        assert checks['room_streamer_conflicts'] == 0
        checks['click_join_rows'],checks['click_unmatched_rooms'],checks['click_streamer_mismatch'] = con.execute('''SELECT count(*),count(*) FILTER(WHERE r.live_id IS NULL),
            count(*) FILTER(WHERE c.streamer_id<>r.streamer_id)
            FROM click c LEFT JOIN dim_room r USING(live_id)''').fetchone()
        assert checks['click_join_rows'] == checks['click_rows']
        assert checks['click_unmatched_rooms'] == checks['click_streamer_mismatch'] == 0
        parts=[]
        for name in EVENTS:
            watch='CAST(watch_live_time * 0.001 AS DECIMAL(20,3))' if name=='click' else 'NULL::DECIMAL(20,3)'
            value='gift_price' if name=='gift' else 'NULL::BIGINT'
            parts.append(f"SELECT user_id,live_id,streamer_id,timestamp,ts_bj,dt,hour,'{name}' AS event_type,{watch} AS watch_seconds,{value} AS gift_score FROM \"{name}\"")
        con.execute('CREATE OR REPLACE VIEW fact_event AS '+' UNION ALL '.join(parts))
        con.execute("CREATE OR REPLACE VIEW fact_exposure AS SELECT * FROM fact_event WHERE event_type IN ('click','negative')")
        con.execute("CREATE OR REPLACE VIEW fact_engagement AS SELECT * FROM fact_event WHERE event_type<>'negative'")
        con.execute('''CREATE OR REPLACE TABLE data_quality AS SELECT * FROM dim_room WHERE category_variants>1 OR streamer_variants>1 OR end_timestamp<start_timestamp''')
        con.execute('COMMIT')
        con.execute('CHECKPOINT')
    except Exception:
        con.execute('ROLLBACK')
        raise
    con.close()
    (ROOT/'outputs/build_checks.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print(json.dumps(checks,indent=2),flush=True)

if __name__=='__main__':
    main()
