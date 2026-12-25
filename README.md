# 基于 Gödel Agent 的 Harness 层 RSI 课程项目

[阅读实验报告](docs/RSI_实验报告.md)

仓库包含源码、验证子集、划分清单、主实验 Solver 快照与差异、封存标记和汇总图表。
原始运行日志、SQLite 账本、独立测试集和密钥不随仓库发布。报告中的原始证据路径及
逐题重算命令需要完整的本地归档；单独克隆仓库只能查看汇总和运行不依赖归档的检查。
原文中的 Windows 解释器路径请替换为本机环境的 Python。
以下说明对应安全修复后的入口。文末保留原项目说明和作者引用。

## 研究目标与当前状态

研究固定远程模型 `gpt-6.2-sol` 下，Agent 依据验证反馈自主修改 Solver
能否形成可追溯的递归优化闭环。没有训练基础模型权重。
已完成离线框架修复、Mock 与真实容器隔离验证、两轮真实 smoke、
55 题 Baseline、探索性 RSI-1，以及五次候选生成与完整验证评价。
最后一项通过预算停止的主运行及单独冻结的既有候选补充评价完成。
五个候选依次为 53/55、54/55、54/55、54/55、54/55，全部拒绝，
已接受版本保留原始 V000 的 54/55。当前没有性能提升结论。
上述结果来自旧划分。历史 5+5 满分仅为功能测试。
主实验审计与局限见 [Course V2 审计](docs/COURSE_V2_AUDIT.md)。
提交材料与答辩核对清单见 `docs/SUBMISSION_HANDOFF.md`。
完整课程报告见 [RSI 实验报告](docs/RSI_实验报告.md)。

## 课程研究子集 course_v1

已封存。[结果表](results/experiment_logs/course_v1_analysis_20261218/comparison.md)
及[实验报告](docs/RSI_实验报告.md)给出独立终测和首轮消融。三份唯一源码得到
55/55、55/55、52/55，失分来自执行错误。总计 804 次调用，五次用量未知。
原终测中止后按已记录样本顺序只补未发送部分，第三份源码的四段依次为
6、33、8、8 题。保留全部执行错误和封存标记。

新协议见 `docs/PROTOCOL_COURSE_V1.md`。固定种子 20261218，排除 19 个已知接触组，
逐组审查 26 个原题的 11 种文本，整组排除 16 组。新清单仅适用于课程子集。
`configs/course_v1/review.json` 可复核具体理由。旧协议和旧分数单独保存。
隔离边界是受限的提案输入和实际容器挂载。可信主机上的 `work/private/course_v1`
存放留出数据，数据准备和终测按需访问。Agent 不能浏览仓库，容器没有这些挂载。

使用 godel 的 Python 在项目根目录复核已有记录。已有完整源文件时跳过下载。
缺少源文件时，仅在数据准备阶段运行 `python scripts/prepare_data.py --download-source --private-dir work/legacy`，
再执行下列命令。归档的终测记录中含标签，只供离线核验，严禁回传提案器。

```powershell
python scripts/prepare_course.py
python scripts/run_offline_checks.py --containers
python scripts/analyze_course.py results/experiment_logs/final_97fbddac5c534e5faa6713790a9a1d70 work/recomputed_course_v1
```

每次汇总要用新的输出目录。`comparison.csv` 以角色列出检查点，`test_by_source.csv`
按源码去重，分语言、分原题文件记录分层表现。`full/interruption.json` 记录中断阶段。
`full` 的 V004、V005 使用单独额度，累计值在每次分配后重新起算。
`summary.json` 汇总所有账本，未知用量另列。图中 unknown 不应按零解读。

以下为有合法凭证和费用授权的研究者在全新实验副本上的运行顺序。
先完成下文环境与镜像准备、生成数据、确保代理停止，工作区为原始 V000。
每个验证命令包含独立 Baseline。主组形成同轨迹的相关 0/1/3/5 检查点。
若主组接受了候选，用独立的干净副本开展对照，保留主组原目录和所有证据，
统一冻结前将两组的 `results` 按 run_id 无覆盖地汇集到同一个副本。
已开启终测的历史项目保留封存标记，不可用来继续优化。

```powershell
python scripts/run_course.py full --authorized-paid-run
python scripts/run_course.py withheld --authorized-paid-run
python src/final_test.py freeze --course-v1 FULL_RUN_ID WITHHELD_RUN_ID
python scripts/run_course.py final --freeze FROZEN_MANIFEST --authorized-paid-run
```

`FROZEN_MANIFEST` 为 freeze 返回的 manifest.json 路径。以上假定两次均顺利完成。
本次因两次上游失败，主组保留停止记录并按后续单独冻结的 `continuation.json` 和 `fifth.json`
分段完成。二者只适用于本次特定哈希，不能套用于别的失败或当作常规重试。
复核本次冻结清单可只读调用 `final_test.course_versions`，传入归档 `frozen.json`
中的四个 run_id，顺序为主运行、无反馈、第四轮补充、第五轮补充。分析脚本自动完成此核对。
独立三次重复和多轮筛选消融未做。下文旧划分、旧门禁与运行实例作为历史记录。

## Course V2 主实验完成

验证运行 `20261218T135133Z_40421d7998a4` 完成两轮自主提案。
冻结后的三份源码各完成 55 条独立留出评价，原终测中断后仅补剩余 148 个组合。
验证分数依次为 V000 54/55、V001 54/55、V002 52/55。
终测分数依次为 51/55、54/55、54/55。V000 含一次保留的上游执行错误。
两份候选本次终测高于 Baseline，但均未通过预定验证接受条件，最终保留 V000。
只有五个相关原题组，且有译文标签冲突，不能据此声称稳定能力提升。

[自动生成结果](results/experiment_logs/course_v2_complete_20261218/comparison.md)、
[准确率图](results/experiment_logs/course_v2_complete_20261218/accuracy.svg)和
[审计与局限](docs/COURSE_V2_AUDIT.md)记录数据质量、筛查遗漏及实现偏差。
验证及终测共 332 次请求，已知 127108 Token，另有一次用量未知，费用未知。
所有分段和原始错误保留。两套课程数据均已封存，禁止继续优化或按终测选版。

以下命令离线复核原始输出、评分、源码、反馈、镜像和账本，不产生费用。
输出路径须尚不存在。

```powershell
python scripts/resume_course_v2_final.py summary work/course_v2_final_recomputed.json
python scripts/export_course_v2.py work/course_v2_final_recomputed.json work/course_v2_recomputed
python scripts/run_offline_checks.py --containers
```

`scripts/run_course_v2.py` 和 `scripts/run_course_v2_final.py` 保留冻结入口，
已封存副本会拒绝重跑。`resume_course_v2_final.py prepare` 也会在全部完成后拒绝。
原始终测协议扩展发生在验证结束后、终测开始前，未根据终测重选版本。
完整独立重复、每题可信请求硬上限及母语专家审查仍未完成；这些是后续研究增强项，
不影响当前最小 RSI 闭环和 Course V2 主实验的封存状态。

## 官方来源与改动

原项目为 Arvid-pku/Godel_Agent，保留 MIT 许可证和原作者署名。
保留原始 Solver 的字节和提示行为。
将原先进程内动态执行改为受限工具提案、不可变候选快照和独立 Docker 执行。
扩展原有 solver_versioning，加入严格接受、拒绝、恢复及逐轮日志。
评分、预算、数据和控制器均由外部可信框架掌管。
其他官方任务文件属于未启用代码，不能作为当前安全实验入口。

## 环境与 API 配置

使用现有 Windows、Docker Desktop 和 godel 环境，无需 CUDA 或本地模型。
已核验宿主 Python 3.10.22、OpenAI 1.2.0、httpx 0.27.2。
Docker 基础镜像以 digest 固定，代理依赖见 `requirements.lock`。
`requirements.txt` 保留官方依赖声明。不要在工作环境中盲目重新安装依赖。

现有真实密钥仅放在 `proxy.env` 的 `UPSTREAM_API_KEY`，该文件不进入镜像或版本库。
本地运行 Compose 前从 `proxy.env.example` 创建 `proxy.env`。离线检查不需要真实密钥。
上游固定为 `https://api.zhangsan.shop/v1`，容器内入口为 `http://api-proxy:8000/v1`。
宿主可信控制器通过仅绑定本机的 `http://127.0.0.1:18000/v1` 访问代理。
禁止打印环境文件或展开后的 Compose 配置。

## 安全边界

Agent 仅通过一个受限 Function Calling 工具提交完整 Solver 和理由。
控制器不导入候选，也不执行候选函数定义。
每题创建独立容器，实际检查非 root、只读根目录、只读单文件挂载、资源和内部网络。
Worker 不挂载题库、答案、测试集、results、密钥或 Docker Socket。
它仅获得一道问题，通过代理调用模型，预测由容器外的可信程序评分。
容器允许 `/tmp` 临时写入，限制 16 MiB、256 MiB 内存、1 CPU、32 进程，
默认单题 90 秒。所有候选字节在执行前后核对。
AST 仅检查接口格式。Docker 仍共享内核，这些工程测试不能证明不存在容器漏洞。

## 不付费的复现步骤

在项目根目录执行以下命令。

```powershell
docker compose --profile build build api-proxy solver
docker compose up -d --no-build api-proxy
& 'D:\Anaconda3\envs\godel\python.exe' scripts/run_offline_checks.py --containers
& 'D:\Anaconda3\envs\godel\python.exe' src/main.py status
```

默认没有 `configs/budget.approved.json`，代理拒绝模型请求。
健康检查、预算查询及拒绝测试不会转发上游。
`test_proxy.py` 兼容旧的离线测试命令。
Mock 源码只存在于测试夹具，不属于正式自主改进版本。

## 数据划分与 Baseline

`configs/data_manifest.json` 固定种子、分组 ID、语言、源文件和划分文件 SHA256。
11 种语言的本地完整数据已逐行匹配固定官方 MGSM 提交。
验证和测试分别为五道原始数学题的 55 个翻译样本，按原始行 ID 分组。
旧划分未重写。已知历史 5+5 抽样与当前测试分组无交集。
正式 `course_v1` 与 `course_v2` 均另行冻结了数据清单和测试协议，
优化期间留出测试结果不进入 Agent 或版本选择。仍无法排除更早历史对话中的
未记录访问以及公开 MGSM 进入基础模型预训练的可能性。
审查依据和限制见 `docs/DATA_INDEPENDENCE_REVIEW.md` 与
`docs/COURSE_V2_AUDIT.md`。
`split_mgsm.py` 不再导入即覆盖数据。
审查命令为 `python scripts/audit_data.py`。`--freeze` 仅允许创建新清单，不覆盖既有清单。
已有清单的 hash 必须与冻结实验配置匹配。

全新机器可从清单中的固定官方提交下载并重建同一划分。
该入口核对全部文件 hash，拒绝覆盖任何内容不同的既有文件。
私有测试目录默认位于项目外，不会进入 Worker 镜像。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' scripts/prepare_data.py --download-source
```

首次真实 smoke 只使用验证集前两道英文题，不接触测试集。
完整 55 题 Baseline 的入口如下。历史预算已消耗，
再次执行需要在现有长期授权下分配新的有限协议预算和账本，
不得复用旧 approval_id。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' src/main.py run --config configs/baseline.json --baseline-only
```

## 运行 RSI

2026-12-18 已完成探索性全验证集 RSI-1，run 为
`20261218T034904Z_bc8a2bd27fbe`。本次 V000 与 V001 均为 54/55，
候选被拒绝，总计 111 次 API 请求、42,199 个实际 Tokens。
该次 Proxy 已停止，批准文件和账本已归档。
运行分析见 `docs/RSI1_RUN_REVIEW.md`。
唯一日语标签判错存在题面与共享标签冲突，详见
`docs/DATA_QUALITY_MGSM_249_JA.md`。原始得分、数据和选择规则未改动。
后续五轮轨迹的数据质量处理已在 `docs/PROTOCOL_RSI5_LONGITUDINAL.md`
预先固定，保持原题、原标签、原评分并明确披露冲突。

用户于 2026-12-18 授权继续并批准本项目后续付费调用，无需重复索取常规付费确认。
每次运行仍必须先冻结有限协议，再生成唯一且绑定协议 SHA256 的预算分配文件。
旧文档中的逐次确认文字属于此前授权状态。长期付费授权不扩大安全权限。
示例配置不是批准凭证。每个 approval_id 使用独立持久化账本，重启不能清空预算。
以下命令在没有批准时会安全停止。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' src/main.py run --config configs/smoke.json
```

已运行的探索性 RSI-1 配置为 `configs/rsi1_validation.json`。
该配置不是新预算凭证。复现实验也必须分配独立有限预算和账本。

五轮探索性纵向轨迹使用 `configs/rsi5_validation.json`，启动于
run `20261218T042944Z_c49cda81e1df`。第 0/1/3/5 轮是同一轨迹的相关检查点，
不能当作独立组或三次重复。本轮 Agent 输出上限为 4096，RSI-1 为 2048，
Solver 输出上限均为 2048，因此不能将两次运行当作配置完全相同的独立重复。
主运行因双次模型调用耗尽原预算，第五候选在单独补充运行
`20261218T051033Z_4267d70f4a0b` 中按原字节完成评价。
两者共 390 次请求、141,478 个实际 Tokens，费用未知。
完整复核见 `docs/RSI5_RUN_REVIEW.md`，不可把这两次运行称作原预算内连续完成。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' src/main.py run --config configs/rsi5_validation.json
```

Solver 从当前 accepted 快照开始。每轮保留候选、理由、实际输入反馈和工具响应。
只有验证准确率严格上升且无执行错误才切换工作区。相同分数也拒绝。
拒绝版本保持原文件，下一轮仍收到其真实评价反馈。
异常会记录停止位置。中断恢复使用以下入口，且不会重新执行候选。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' src/main.py recover RUN_ID
```

旧实验没有正式独立 RSI-1/3/5 组。新课程子集采用上文的纵向比较。

## 独立最终测试

优化控制器不导入最终测试入口，也不向 Agent 提供测试工具。
旧划分只能冻结历史检查点，禁止执行终测。新研究使用上面的 `--course-v1` 入口。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' src/final_test.py freeze RUN_ID
```

FINAL_PROTOCOL 必须绑定冻结版本清单 SHA256，并分配独立有限预算。
长期付费授权不能绕过数据独立性审查。
测试结果不进入优化反馈，不允许据此挑选版本或继续调 Solver。
同一轨迹的第 1/3/5 轮检查点存在相关性，不能包装成独立实验组。

## 阅读日志与生成结果

每次运行在现有 `results/checkpoints/RUN_ID`、`results/best/RUN_ID`、
`results/experiment_logs/RUN_ID` 中保存独立记录。
V000 是 Baseline。V001 起包括所有被拒绝或失败的尝试。
`solver.py`、`parent.py`、`change.diff`、`proposal.json`、`evaluation.json`、
`result.json` 互相对应。`proposal.json` 保存模型实际收到的消息和原始工具响应。
`events.jsonl` 逐事件追加，`state.json` 是可恢复状态，`protocol.json` 是本次规则。
每题执行后立即记录结果，以便定位中断。代理 usage 和预算扣账保存在独立 SQLite
账本，未知 usage 不伪装为真实 Token，无法获取的 API Cost 为 null。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' scripts/analyze_results.py --output results/summary_NEW.csv
```

默认只汇总 formal 运行。`--include-smoke` 可单独汇总真实 smoke。
离线测试始终排除。没有真实结果时输出空表头，不生成假曲线。
Course V1 与 Course V2 的正式结果表和 SVG 图表均已从真实日志生成。
仍未运行的独立重复或新增消融只能作为未来工作，不能生成模拟实验数字。

新增离线证据核验和图表入口如下。输出必须使用不存在的新路径。
核验需要该 run 已归档的批准文件与 `proxy_budget.sqlite`。
图表使用 Python 标准库输出 SVG，不要求安装绘图依赖。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' scripts/verify_run.py RUN_ID --protocol CONFIG_PATH --output NEW_VERIFICATION_JSON
& 'D:\Anaconda3\envs\godel\python.exe' scripts/plot_trajectory.py RUN_ID --output-dir NEW_ANALYSIS_DIR
```

## 局限与学生复核

固定数据只能保证划分复现。远程随机模型的回答、版本及服务行为仍可能变化。
55 个翻译样本只含五个数学题组，统计分析须考虑组内相关性。
公开数据可能已出现在基础模型预训练中，当前无法审计提供方训练集。
验证题可被 Agent 看见，存在记忆和过拟合风险，必须检查生成代码是否硬编码答案。
当前严格准确率选择不接受同分但更节省 Token 的候选。
隔离降低代码风险，同时限制了原版可修改整个 Agent 的范围。
完整验证集的多轮真实反馈和冻结后的独立留出评价已有真实证据。
Course V2 中两个候选在一次独立终测上均为 54/55，高于 V000 的 51/55，
但它们未通过预定验证接受规则，且测试集只有五个相关原题组并存在翻译质量问题。
因此不能据此声称稳定的跨语言能力提升。
同配置独立重复、多轮历史最佳选择消融和更强数据质量复核仍未完成，列为后续研究，
不应通过追加调用当前已封存的 Course V2 测试集来完成。
中文报告见 `docs/RSI_实验报告.md`，答辩复核见 `docs/STUDENT_REVIEW.md`。

五轮轨迹的分析入口如下。主运行的第五轮失败与补充评价分别保留，
合并分析不会覆盖原记录，也不会把复用的 Baseline 重复计作新实验。

```powershell
& 'D:\Anaconda3\envs\godel\python.exe' scripts/analyze_linked_trajectory.py 20261218T051033Z_4267d70f4a0b --output-dir NEW_LINKED_ANALYSIS_DIR
```

真实数值、图表、合并证据核验及 0/1/3/5 已接受源码冻结清单见
`results/experiment_logs/20261218T042944Z_c49cda81e1df/linked_analysis_20261218/`。
该清单仍标记 `formal_eligible=false`，不会开放测试集。
八篇参考文献的官方元数据见 `docs/references_20261218/`，
方法边界对照见 `docs/reference_catalog_20261218.md`。

---

## Original Project Documentation

以下为原作者文档存档，当前配置与安全运行以本文上半部为准。

<div align="center">
<img src='./figures/logo.png'  width=300px>
</div>


# Gödel Agent: A Self-Referential Agent Framework for Recursive Self-Improvement
<div align="center">
<p align="center">
<a href="https://arxiv.org/abs/2410.04444">[Paper]</a>
<a href="#method-overview">[Overview]</a>
<a href="#installation">[Installation]</a>
<a href="#project-structure">[Structure]</a>
<a href="#citation">[Citation]</a>
</p>
---

</div>

## Method Overview
![Comparison of three agent paradigms.](./figures/compare.png)

![Gödel Agent implemented by Monkey Patching.](./figures/method.png)


## Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/Arvid-pku/Godel_Agent.git
   cd Godel_Agent
   ```

2. Install dependencies via `pip`:
   ```bash
   pip install -r requirements.txt
   ```

3. Navigate to the source directory and run the main script:
   ```bash
   python src/main.py
   # You can adjust the task in the agent_module.py file.
   ```

## Project Structure

- `datasets/`: This folder contains the datasets used in the experiments.
  
- `results/`: Stores the self-optimized code generated by the model during each task, as well as the output generated by the model during tests.

- `src/`: This folder contains the code implementation.
  
  - `main.py`: The entry point for running the agent.
  - `agent_module.py`: Core implementation of the Gödel Agent, including the self-awareness, self-modification, and action execution logic.
  - `task_*.py`: Evaluation scripts for each task/environment. (adapted from [ADAS](https://github.com/ShengranHu/ADAS))
  - `logic.py`: Stores the generated agent code.
  - `wrap.py`: Used for debugging.
  - `goal_prompt.md`: Contains the goal prompt for the agent.

## Configuration

Make sure to configure your OpenAI API key in the `key.env` file before running the code.

## Development Tips

1. When you want to add a new action, you need to:   
   a. Add an entry to the `agent.action_functions` list, including the name, parameters, return value, and functional description of the action you are adding, to facilitate LLM invocation.    
   b. Implement the action function.    
   c. (Optional) Emphasize it in the `goal_prompt` to encourage the agent to call this action under certain conditions.   

2. When you want to use the Godel Agent in a new environment, you need to:  
   a. Define some reward functions, where the input is the agent's policy and the output is feedback to the agent, such as scores, suggestions, or scenario descriptions.  
   b. Implement the `action_evaluate_on_task` function for that environment.  
   c. Implement the initial policy, which can be simple. The current implementation is the `solver` function (you can reflect the environment in which the policy is applied within the `solver` or describe the environment in the `goal_prompt`).  

3. If you want the Godel Agent to perform multiple tasks in a complex environment, you need to implement different initial solvers and different action_evaluate_on_task functions. Note that action_evaluate_on_task is also an action and needs to be added as described in the first point.  

## Citation

If you find our repository useful in your research, please kindly consider cite:
```bibtex
@misc{yin2024godelagentselfreferentialagent,
      title={G\"odel Agent: A Self-Referential Agent Framework for Recursive Self-Improvement}, 
      author={Xunjian Yin and Xinyi Wang and Liangming Pan and Xiaojun Wan and William Yang Wang},
      year={2024},
      eprint={2410.04444},
      archivePrefix={arXiv},
      primaryClass={cs.AI},
      url={https://arxiv.org/abs/2410.04444}, 
}
```
