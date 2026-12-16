# KuaiLive 直播业务分析与主播推荐

用 DuckDB 和 Python 分析 21 天的直播曝光、进房、互动与送礼记录，再用相同的历史曝光候选集，对比热门排序、ItemCF 和 LightGBM。业务分析回答送礼事件率为何下跌，排序实验衡量模型预测进房点击的能力。两部分的目标指标不同。

[业务分析报告](analysis_summary.md) · [推荐实验报告](recsys_summary.md) · [分组指标 CSV](recsys_metrics.csv) · [数据表与指标口径](BUSINESS_README.md)

## 送礼事件率的下跌集中在哪些垂类？

2025 年 5 月 5 日至 25 日（北京时间），样本记录了 17,586,647 次曝光和 4,909,515 次进房点击，进房率为 **27.92%**。送礼事件率按送礼次数除以进房点击次数计算，同一用户可以多次送礼。

5 月 22 日至 23 日，送礼事件率从 **2.474% 降至 1.477%**，下降 0.997 个百分点。按主播垂类拆分，Chat 贡献了净降幅的 39.78%。其中，Chat 内部送礼事件率变化贡献了 −0.365 个百分点，流量占比变化贡献了 −0.031 个百分点。建议先核对这两天 Chat 的主播排期和流量入口，再通过实验验证原因。

样本中 23,772 名用户在观察期内都送过礼，因此不能据此估算全平台付费用户占比。

## 哪种排序能把用户点过的主播放得更靠前？

从历史曝光用户中固定抽取 5,000 人，用 5 月 19 日及以前的历史构造测试特征。5 月 20 日至 24 日的测试集覆盖 4,884 人和 539,523 个用户、日期与主播组合。按用户和日期分别排序，计算 NDCG 时排除没有点击的组。

| 策略 | AUC | NDCG@5 | NDCG@10 |
| --- | ---: | ---: | ---: |
| 热门排序 | 0.5038 | 0.4477 | 0.5123 |
| ItemCF | 0.5084 | 0.4590 | 0.5213 |
| LightGBM | 0.7771 | **0.4664** | 0.5280 |

LightGBM 的 NDCG@5 相对热门排序提高 **4.17%**。实验只评估已曝光候选的离线重排，线上点击和送礼是否增长仍需 A/B 测试。

## 本地复现

数据来自 [KuaiLive 公开数据集](https://zenodo.org/records/16565801)，字段见[数据说明](https://imgkkk574.github.io/KuaiLive/detailed_statistics.html)。以下命令在 Windows PowerShell 和 Python 3.12 环境中运行。先进入仓库根目录。

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements-lock.txt
& $py check_profile.py
& $py download_kuailive.py
& $py explore_kuailive.py
& $py build_kuailive_db.py
& $py analyze_kuailive.py
& $py recsys_experiment.py --users 5000 --seed 20261210
& $py verify_recsys.py
& $py -m streamlit run dashboard_app.py --server.address 127.0.0.1
```

下载脚本支持断点续传，检查 MD5 和 ZIP 完整性后解压至 `data/raw/`。再次运行会重新解压。数据库保存在 `data/processed/`。数据探查使用 UTC，业务分析和推荐实验统一使用北京时间。看板读取 `outputs/` 中生成的汇总文件。

仓库根目录保留本次分析的报告、[建库检查](build_checks.json)、[业务对账](verification_checks.json)和[推荐校验](recsys_verification.json)。原始日志、用户明细、模型、逐条预测和工作簿均留在本地。

### 可选的 Excel 导出

`export_business_report.mjs` 需要 Windows 上的 Codex 内置 Node 环境、`@oai/artifact-tool` 和配套表格格式化工具。配置好这些依赖后，用该环境的 Node 运行 `node export_business_report.mjs`，再执行 `& $py verify_business.py` 核对工作簿和数据库。上面的分析、看板和推荐实验可独立运行。
