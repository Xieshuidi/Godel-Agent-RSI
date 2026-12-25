# 已核验参考文献增补

核验日期为 2026-12-18。通过系统 curl 读取下列官方论文页面，
核对标题、作者及摘要。除 ACL 正式论文外，下列年份均明确采用
arXiv 首次提交年份，不推断最终发表会场。这里只概述摘要中的方法定位，
没有复核或引用原论文的数值实验结果。旧核验记录原样保留。
自动元数据、完整作者列表、摘要与页面哈希见
`references_20261218/reference_metadata.json`。

1. Xunjian Yin 等，2025。Gödel Agent 的 ACL 正式版本。
   标题为 *Gödel Agent: A Self-Referential Agent Framework for Recursively Self-Improvement*。
   ACL 2025 长文集，27890–27913。
   [官方页面](https://aclanthology.org/2025.acl-long.1354/)。
   DOI 为 `10.18653/v1/2025.acl-long.1354`。
2. Jenny Zhang 等，2025。*Darwin Godel Machine: Open-Ended Evolution of Self-Improving Agents*。
   首次提交为 2025-05-29，元数据中的在线日期为 2026-03-12。
   [arXiv:2505.22954](https://arxiv.org/abs/2505.22954)。
3. Eric Zelikman 等，2023。*Self-Taught Optimizer (STOP): Recursively Self-Improving Code Generation*。
   首次提交为 2023-10-03，元数据中的在线日期为 2024-08-16。
   [arXiv:2310.02304](https://arxiv.org/abs/2310.02304)。
4. Chrisantha Fernando 等，2023。*Promptbreeder: Self-Referential Self-Improvement Via Prompt Evolution*。
   首次提交为 2023-09-28。
   [arXiv:2309.16797](https://arxiv.org/abs/2309.16797)。
5. Noah Shinn 等，2023。*Reflexion: Language Agents with Verbal Reinforcement Learning*。
   首次提交为 2023-03-20，元数据中的在线日期为 2023-10-10。
   [arXiv:2303.11366](https://arxiv.org/abs/2303.11366)。
6. Mert Yuksekgonul 等，2024。*TextGrad: Automatic "Differentiation" via Text*。
   首次提交为 2024-06-11。
   [arXiv:2406.07496](https://arxiv.org/abs/2406.07496)。
7. Shengran Hu 等，2024。*Automated Design of Agentic Systems*。
   首次提交为 2024-08-15，元数据中的在线日期为 2025-03-02。
   [arXiv:2408.08435](https://arxiv.org/abs/2408.08435)。
8. Freda Shi 等，2022。*Language Models are Multilingual Chain-of-Thought Reasoners*。
   首次提交为 2022-10-06。
   [arXiv:2210.03057](https://arxiv.org/abs/2210.03057)。

## 与本项目的关系

| 文献 | 摘要中描述的方法 | 本项目需要区分的边界 |
|---|---|---|
| [1] | 基于源码自指与修改的 Agent 框架 | 本项目只开放 Solver 函数修改 |
| [2] | 修改编码 Agent，并维护生成版本档案进行开放式探索 | 本项目保留候选证据，但只沿当前最佳版本继续，没有实现分支搜索 |
| [3] | 让调用语言模型的改进程序进一步改进自身 | 本项目提案器与评价器固定，不等于改进器自身持续被改写 |
| [4] | 演化任务提示及产生变异的提示 | 本项目可以改 Solver 提示，但没有演化种群或变异提示机制 |
| [5] | 将任务反馈转为语言反思并保存在记忆中 | 本项目保存真实反馈与历史，但还必须核验代码实际执行 |
| [6] | 将语言反馈沿计算图传给可优化组件 | 本项目直接提案完整 Solver，没有实现 TextGrad 的计算图与反向传播接口 |
| [7] | 元 Agent 编写新 Agent，并利用不断积累的设计档案 | 本项目受限于单个函数和固定工具接口 |
| [8] | 介绍多语言数学推理基准 MGSM | 本项目只抽取固定五个验证题组，不能代表完整基准 |

以上关系是基于已核验摘要与本项目真实实现所做的方法对照，
不声称逐项复现原论文，也不把不同论文的分数用于本项目对照。
