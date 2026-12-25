# 提交与答辩交接清单

## 当前结论

项目已经完成课程要求的最小 Harness-level RSI 闭环：

1. Agent 读取当前 Solver 源码。
2. Agent 根据真实验证反馈生成候选 Solver。
3. 候选被持久化并在受限 Docker Worker 中执行。
4. 外部评价器逐题评分。
5. 控制器按冻结规则自动接受或拒绝。
6. 下一轮继承当前已接受版本和上一轮实际反馈。
7. 所有候选、失败、哈希、diff、账本和运行状态均可追溯。

最终接受版本是 `V000`。这表示闭环运行成立，不表示性能提升成立。

## 主实验数字

| 版本 | 验证集 | 独立留出集 | 决策 |
| --- | ---: | ---: | --- |
| V000 | 54/55 | 51/55 | Baseline，保留 |
| V001 | 54/55 | 54/55 | 验证集同分，拒绝 |
| V002 | 52/55 | 54/55 | 验证集退化，拒绝 |

终测没有回传 Agent，也没有用于重新选择版本。验证与终测合计 332 次请求，
已知 127,108 Token，另有一次 usage 未知，费用未知。

## 必看文件

- [完整课程实验报告](RSI_实验报告.md)：主实验、补充实验、失败分析及复现步骤。
- `docs/STUDENT_REVIEW.md`：答辩理解和失败案例。
- `docs/COURSE_V2_AUDIT.md`：数据质量和实现偏差审计。
- `docs/ACCEPTANCE_STATUS.md`：验收状态。
- `results/experiment_logs/course_v2_complete_20261218/comparison.md`：自动结果表。
- `results/experiment_logs/course_v2_final_chain/summary.json`：逐题终测原始汇总。
- `results/experiment_logs/course_v2_validation_reaudit_20261218/`：验证集独立重算。

## 答辩时必须说明

- 这是 Harness 层 Solver 改进，不是基础模型权重训练。
- “候选终测 54/55”不能推翻“验证集未提升”的预定选择规则。
- 德语第 5 题存在译文与共享标签冲突，不能直接称为模型推理错误。
- 泰卢固语第 28 题存在 miles/minutes 单位问题，原始标签和分数未事后修改。
- 测试集没有进入优化反馈，但无法证明公开 MGSM 从未进入基础模型预训练。
- Docker、AST 和关键词限制不能提供绝对安全证明。
- 每题可信请求硬上限和独立 V2 工作区没有在本次实验中实现，已作为限制披露。

## 离线复核

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' scripts/resume_course_v2_final.py summary work/course_v2_final_recomputed.json
& 'D:\Anaconda3\envs\godel\python.exe' scripts/export_course_v2.py work/course_v2_final_recomputed.json work/course_v2_recomputed
& 'D:\Anaconda3\envs\godel\python.exe' scripts/run_offline_checks.py --containers
```

这些命令不产生真实 API 请求。输出目录必须不存在。

## 不要做的事

- 不要继续使用 Course V2 留出题目优化 Solver。
- 不要用终测分数重新选择 V001 或 V002。
- 不要删除执行错误、未知 usage 或被拒绝候选。
- 不要把五轮相关检查点写成独立重复实验。
- 不要把一次终测优势写成稳定能力提升。
