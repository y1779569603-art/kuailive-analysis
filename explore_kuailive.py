"""Full-data profiling. Discover schemas first; attach semantics only to observed fields."""
from pathlib import Path
from datetime import datetime, timezone
import importlib.metadata
import json
import platform
import shutil
import zipfile
import duckdb
import numpy as np

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs'
DOC = 'https://imgkkk574.github.io/KuaiLive/detailed_statistics.html'

def qi(s):
    return '"' + s.replace('"', '""') + '"'

def qs(s):
    return "'" + str(s).replace("'", "''") + "'"

def table(headers, rows):
    def cell(x):
        return str(x).replace('|', '\\|').replace('\n', ' ')
    return '\n'.join(['| ' + ' | '.join(map(cell, headers)) + ' |', '| ' + ' | '.join(['---'] * len(headers)) + ' |'] + ['| ' + ' | '.join(map(cell, r)) + ' |' for r in rows])

def pct(x, n):
    return f'{x / n:.6%}' if n else 'N/A'

def time_value(value, name):
    if value is None:
        return None
    if name == 'p_date':
        return datetime.strptime(str(value), '%Y%m%d').isoformat()
    if isinstance(value, (int, float)):
        # Epoch units are chosen from observed magnitude and are reported explicitly.
        unit = 'ms' if abs(value) >= 100_000_000_000 else 's'
        return datetime.fromtimestamp(value / (1000 if unit == 'ms' else 1), timezone.utc).isoformat() + f' ({unit}, UTC)'
    return str(value)

def main():
    OUT.mkdir(exist_ok=True)
    con = duckdb.connect()
    con.execute("SET memory_limit='1GB'")
    con.execute('SET threads=4')
    con.execute(f'SET temp_directory={qs(ROOT / "data/processed/duckdb_tmp")}')
    files = sorted(p for p in (ROOT / 'data/raw').rglob('*') if p.is_file())
    assert files, 'No extracted files'
    manifest = json.loads((OUT / 'download_manifest.json').read_text(encoding='utf-8'))
    report = ['# KuaiLive 本地数据探查报告', f'生成时间：{datetime.now().astimezone().isoformat()}',
              '## 环境与校验', f'Python {platform.python_version()}；解释器独立于全局环境。',
              f'ZIP MD5：`{manifest["md5"]}`；ZIP CRC：{manifest["crc"]}；压缩包字节数：{manifest["zip_bytes"]:,}。',
              table(['依赖', '版本'], [(x, importlib.metadata.version(x)) for x in ['duckdb','pandas','numpy','openpyxl','requests','tqdm','matplotlib','streamlit']]),
              '## 文件清单', table(['相对 raw 路径', '字节数'], [(p.relative_to(ROOT / 'data/raw'), p.stat().st_size) for p in files]),
              '## 统计口径', 'CSV 先读取实际表头和类型，再全量扫描；不跳过坏行。行数、缺失率和去重计数均为精确值。空字段按 NULL 统计，字符串 NA/unknown 不擅自视为缺失。类型由 DuckDB 全文件推断。时间戳按实测量级换算为 UTC；原始值保留，数据源未明确时区，不能据此断言本地墙上时间。',
              f'行为语义根据[官方字段说明]({DOC})与实际表头核对。行为文件每行是一个事件，非空率不等于发生概率；行为占比分母为 click/comment/like/gift 四表行数之和。negative 单独统计。用户关注数是资料快照，不能当作关注事件。']
    results = {}
    sources = []
    for i, p in enumerate(files):
        print(f'Profiling {p.name} ({p.stat().st_size:,} bytes)', flush=True)
        report.append(f'## {p.relative_to(ROOT / "data/raw")}')
        if p.name in {'.DS_Store', '._.DS_Store'}:
            report.append('macOS Finder 元数据，非数据表：无列名、数据行、行为或时间字段；已保留原文件并列入清单，不参与统计。')
        elif p.suffix.lower() == '.csv':
            source = f'read_csv({qs(p)}, header=true, sample_size=-1, strict_mode=true)'
            con.execute(f'CREATE OR REPLACE TEMP TABLE current_data AS SELECT * FROM {source}')
            schema = [(r[0], r[1]) for r in con.execute('DESCRIBE current_data').fetchall()]
            print(f'Observed columns: {schema}', flush=True)
            n = con.execute('SELECT count(*) FROM current_data').fetchone()[0]
            cols = [c for c, _ in schema]
            missing = con.execute('SELECT ' + ','.join(f'count(*)-count({qi(c)})' for c in cols) + ' FROM current_data').fetchone()
            preview = con.execute('SELECT * FROM current_data LIMIT 3').fetchall()
            info = {'rows': n, 'bytes': p.stat().st_size, 'schema': schema, 'missing': dict(zip(cols, missing)), 'unique': {}, 'times': {}, 'numeric': {}}
            report += [f'总行数：**{n:,}**；列数：{len(cols)}。', table(['列名', '类型', '缺失数', '缺失比例', '非空率'], [(c, t, m, pct(m,n), pct(n-m,n)) for (c,t),m in zip(schema,missing)]), '前三行：', table(cols, preview)]
            ids = [c for c in cols if c in {'user_id','streamer_id','live_id'}]
            if ids:
                vals = con.execute('SELECT '+','.join(f'count(DISTINCT {qi(c)})' for c in ids)+' FROM current_data').fetchone()
                info['unique'] = dict(zip(ids, vals))
                report += ['独立实体数（本文件）：', table(['ID 字段','去重数（排除 NULL）'], info['unique'].items())]
            timecols = [c for c in cols if 'timestamp' in c.lower() or c == 'p_date']
            for c in timecols:
                lo,hi = con.execute(f'SELECT min({qi(c)}),max({qi(c)}) FROM current_data').fetchone()
                info['times'][c] = [str(lo),str(hi)]
                report.append(f'- `{c}`：原始范围 `{lo}` → `{hi}`；转换后 `{time_value(lo,c)}` → `{time_value(hi,c)}`。')
            numeric = [c for c,t in schema if c not in ids+timecols and any(s in t for s in ['INT','FLOAT','DOUBLE','DECIMAL'])]
            for c in numeric:
                q = qi(c)
                values = con.execute(f'SELECT min({q}),max({q}),avg({q}),count(*) FILTER (WHERE {q}=0),count(*) FILTER (WHERE {q}>0) FROM current_data').fetchone()
                info['numeric'][c] = values
            if numeric:
                report += ['数值字段分布（占比分母为本表总行数）：', table(['字段','最小值','最大值','均值','零值占比','正值占比'], [(c,*v[:3],pct(v[3],n),pct(v[4],n)) for c,v in info['numeric'].items()])]
            categorical = [c for c,t in schema if t in {'VARCHAR','BOOLEAN'}]
            for c in categorical:
                top = con.execute(f'SELECT {qi(c)},count(*) AS n FROM current_data GROUP BY 1 ORDER BY n DESC LIMIT 10').fetchall()
                report += [f'`{c}` 高频值（最多十项）：', table(['值','行数','占比'], [(v,k,pct(k,n)) for v,k in top])]
            results[p.name] = info
            sources.append((source, cols))
            print(f'{p.name}: {n:,} rows; unique={info["unique"]}', flush=True)
        elif p.suffix.lower() in {'.npy','.npz'}:
            arrays = []
            if p.suffix.lower() == '.npz':
                with zipfile.ZipFile(p) as z:
                    for j, member in enumerate(z.namelist()):
                        if not member.endswith('.npy'):
                            report.append(f'非数组成员：{member}')
                            continue
                        tmp = ROOT / f'data/processed/embedding_member_{j}.npy'
                        with z.open(member) as src, tmp.open('wb') as dst:
                            shutil.copyfileobj(src,dst,8*1024*1024)
                        arrays.append((member,tmp,True))
            else:
                arrays.append((p.name,p,False))
            for name,path,temporary in arrays:
                a = np.load(path,mmap_mode='r',allow_pickle=False)
                bad = 0
                low, high = float('inf'), float('-inf')
                for start in range(0,len(a),10000):
                    block = a[start:start+10000]
                    finite = np.isfinite(block)
                    bad += int((~finite).sum())
                    if finite.any():
                        low=min(low,float(block[finite].min())); high=max(high,float(block[finite].max()))
                report += [f'数组 `{name}`：shape={a.shape}；dtype={a.dtype}；首维行数={len(a):,}；标量数={a.size:,}；非有限值={bad:,}（{pct(bad,a.size)}）；有限值范围={low} → {high}。', '前 3 行、前 8 个数值（其余维度省略）：', '```',str(a[:3,...][...,:8]),'```', '数组没有 CSV 列名；维度为嵌入坐标，无时间及行为字段。']
                results[p.name + ':' + name] = {'shape':list(a.shape),'dtype':str(a.dtype),'nonfinite':bad,'min':low,'max':high}
                del block
                a._mmap.close()
                del a
                if temporary:
                    path.unlink()
        else:
            raise ValueError(f'Unsupported file type, inspect explicitly: {p}')
        (OUT / 'data_profile.partial.md').write_text('\n\n'.join(report),encoding='utf-8')
    report.append('## 行为与总体实体汇总')
    semantics = {'click.csv':'点击进房/观看','comment.csv':'评论','like.csv':'点赞','gift.csv':'送礼','negative.csv':'未点击曝光'}
    positive = sum(results[k]['rows'] for k in semantics if k != 'negative.csv' and k in results)
    rows=[]
    for file, meaning in semantics.items():
        if file in results:
            r=results[file]
            rows.append((file,meaning,r['rows'],pct(r['rows'],positive) if file!='negative.csv' else '不计入正向行为分母', ', '.join(c for c,t in r['schema'])))
    report.append(table(['文件','行为含义','事件/曝光行数','正向事件占比','实际字段'],rows))
    report.append('实际文件若无关注事件表，则不能计算关注行为发生率；`follow_num` / `follow_user_num` 等资料计数只能描述累计关注区间。礼物价格单位与货币换算未由本次数据证实，不将其直接解释成人民币收入。')
    totals={}
    for c in ['user_id','streamer_id','live_id']:
        queries=[f'SELECT {qi(c)} AS id FROM {src}' for src,cols in sources if c in cols]
        if queries:
            totals[c]=con.execute('SELECT count(DISTINCT id) FROM ('+' UNION ALL '.join(queries)+') WHERE id IS NOT NULL').fetchone()[0]
    report += ['跨全部 CSV 的精确去重实体数（包括未点击曝光和资料表）：',table(['ID 字段','独立实体数'],totals.items())]
    results['_global_unique']=totals
    results['_positive_events']=positive
    (OUT / 'data_profile.json').write_text(json.dumps(results,indent=2,ensure_ascii=False,default=str),encoding='utf-8')
    (OUT / 'data_profile.md').write_text('\n\n'.join(report)+'\n',encoding='utf-8')
    (OUT / 'data_profile.partial.md').unlink(missing_ok=True)
    con.close()
    print(json.dumps({'global_unique':totals,'positive_events':positive,'report':str(OUT/'data_profile.md')},ensure_ascii=False),flush=True)

if __name__ == '__main__':
    main()
