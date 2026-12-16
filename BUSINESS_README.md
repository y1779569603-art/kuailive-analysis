# 直播内容业务分析

所有日期与小时均为 UTC+8 北京时间。分析窗口为2025-05-05至2025-05-25。

运行方法见 [README](README.md)。下文中的交付文件均为本地运行产物。仓库只附汇总报告和校验结果。

## 数据库

- 原始表：click、comment、gift、like、negative、room、streamer、user。保留所有CSV行，不因事件重复而擅自删除。`like` 和 `user` 在SQL中建议用双引号引用。
- 事件表新增 ts_bj、dt、hour。ts_bj为已转换到北京时间的无时区本地时间，不再次做时区转换。
- dim_room：按live_id聚合，取最早start_timestamp、最晚end_timestamp；主类目为出现次数最多的类目，平票按类目名排序。每个live_id严格一行，主播冲突会导致建库失败。
- fact_event：统一事件视图；fact_exposure只含click、negative；fact_engagement只含click、comment、like、gift。
- analysis_event：时间窗口内含主播垂类、用户层级及观察期新老客的视图。
- user_segment、user_active_day：分层、首次行为日及去重活跃日期。
- rpt_*：各业务分析汇总，可直接SQL查询。data_quality保存直播间类目冲突及时间异常。

观看时长按原始毫秒用定点数换算为秒后加总。原始离散字段中的负值保留，业务指标不把它们解释为有效标签；清洗不编造缺失类别。

## 口径

事件级进房率=click/(click+negative)，互动事件率=(like+comment)/click，送礼事件率=gift/click。后两项是行为强度，不是用户转化概率。独立的四步漏斗按用户×直播间×日期逐级取交集，是同日共现，不声称严格会话时序。漏斗不能包括所有直接送礼或跨日行为，因此单列覆盖检查。

窗口外有28,703条北京时间05-04的negative曝光，不计入窗口KPI。日趋势保留首尾日期并标记边界。黄金小时与异动比较保守使用05-06至05-24；05-25观察止于约23:00。工作日只按星期划分，不使用调休日历。

全部23,772人均有gift，按指定规则全部属于高价值送礼用户，其他两层为空；不虚构空层画像或留存。分层为全窗口回溯标签，有前视信息，不用于预测。首次出现按窗口内首次正向事件定义；之前只有曝光的记录标记为“尚未正向首访”。观察期新老客不等于真实平台注册新老客。

精确N日留存只看首次日+N当天；分母要求目标日不晚于05-24。空层与无可观察样本时留存不适用。年龄、设备价格是原数据区间标签，不做均值或数值中点推断。

异动贡献按每个维度独立加总，可严格对回大盘变化；不同维度不可重复相加。贡献拆分用于定位，内容排期、推荐策略等业务原因仍需额外日志或实验验证。无关注事件表；gift_price只作为礼物价值分值，不换算人民币。

## 交付

- outputs\analysis_summary.md：全部汇总数字、边界与结论。
- outputs\kuailive_business_report.xlsx：四个指定主题Sheet及23,772行用户明细Sheet；原始事件留在数据库，未强塞进Excel。
- outputs\*.csv、analysis_data.json：可复用的汇总表与看板输入。
- outputs\build_checks.json、verification_checks.json：建库与报表对账结果。

脚本使用 CREATE OR REPLACE 更新本项目已有分析表；不修改原始CSV。请关闭正在写入数据库的分析脚本后再查询；看板读取汇总JSON，避免数据库锁冲突。
