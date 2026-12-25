# 课程研究复核入口

本地封存版包含终测记录及标签，禁止作为下一轮优化输入。旧实验和失败记录一并保留。
先读 [中文报告](RSI_技术报告.md) 第 15 节及 [答辩练习](STUDENT_REVIEW.md)。
新实验最重要的结论是原始 Solver 已获满分，观测到的代码变化未带来更高准确率。

## 离线重算

在解压后的根目录使用 Python 3.10。以下命令仅核对记录和生成图表，
无需 API、Docker 或完整 MGSM 原始数据。输出目录须尚不存在。

```powershell
python -B -X utf8 scripts/analyze_course.py results/experiment_logs/final_97fbddac5c534e5faa6713790a9a1d70 work/recomputed
```

核对 `summary.json`、`comparison.csv`、`test_by_source.csv` 与随附的
`results/experiment_logs/course_v1_analysis_20261218`。原始中止记录中
`ledger_usage` 和 `no_active_or_unknown_requests` 未通过，因为各有一次上游失败。
分析脚本校验这些失败的固定哈希与来源，完整用量仍未知。
重新获取完整源文件、重建划分和独立实验入口见 [README](../README.md)。

## 证据索引

|来源|在 results 下的路径|建议检查内容|
|---|---|---|
|主组|checkpoints/20261218T053351Z_f2ade434633e|V002、V003 提案和 diff，V004 原始失败|
|无反馈|checkpoints/20261218T061510Z_4fc950c357a5|实际反馈字段与两次调用|
|重评|checkpoints/20261218T063624Z_5e4700e05b17|原字节 V004 的执行错误与拒绝|
|第五轮|checkpoints/20261218T064820Z_e5af7e07db51|收到的四轮历史和新源码|
|冻结|experiment_logs/freeze_10914ba80b4745c4aa2c327834430759|八个比较位置与三份源码|
|终测|experiment_logs/final_97fbddac5c534e5faa6713790a9a1d70|两份完整结果及第三份前六题|
|终测后缀|experiment_logs/course_v1_final_*|tail、remaining、from_47 依次补齐 33、8、8 题|

各 run_id 对应 `experiment_logs` 下的独立事件和代理账本。归档的批准文件仅供核对。
任何实验候选文件都不要在主机上导入或执行。
