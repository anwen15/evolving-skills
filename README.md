# evolving-skills

**让一个智能体从自己的工作记录中提炼可复用流程，并在下一次任务中只取需要的那一份。**

简单说，常用的做法可以留给下次，临时的要求只管这一次。你说“照上次的来”，智能体就能查找对应的流程。

## 单 Agent 渐进式加载

**技能库可以不断扩展，每次检索带进上下文的内容仍有上限。**

同一个 Agent 负责规划、执行和验收。它能沿用前面已经确认的目标和判断，省去在多个 Agent 之间反复转述任务的成本。

| 什么时候 | Agent 看到什么 |
| --- | --- |
| 发现技能时 | 一个主入口，个人技能的描述留在本地索引里 |
| 查找流程时 | 最多 3 条候选摘要，每条最多 100 字符 |
| 执行当前步骤时 | 选中的 1 份技能正文，最多 1600 字符 |
| 批量编写时 | 先列清单，每轮处理 1 项，中断后从本地进度继续 |

比如检查一份导出表格时，Agent 只需调出核对行数、字段顺序和特殊值的流程。库里其他技能再多，也不会跟着挤进这次对话。

## RSI 自主进化

**让反复出现的问题推动改进，让一次性例外留在当前任务。**

日常检索和加载都是只读操作。Agent 发现可复现的问题时，先把反馈留在本地，积累到足够证据再尝试改进。每次只验证一个调整，随时可以回滚。

| 遇到的情况 | 技能库如何处理 |
| --- | --- |
| 今天临时要求把表头涂红 | 按本次要求处理，通用验收流程保持原样 |
| 同一会话里反复解释一个需求 | 对同一问题只计一次，换个说法也不会多算 |
| 不同会话都用“导出对账”，却漏选了表格核对技能 | 两个不同请求复现后，尝试调整索引中的触发词。新旧用例全通过才采用，正文长度不变 |
| 不同会话中都把单元格内的换行算成了新记录 | 进入流程复核。Agent 用失败样本和原本正确的样本复测，优先替换有问题的步骤 |

这里的 RSI 改进的是**技能选择和操作流程**。脚本负责证据计数与路由回归，Agent 负责判断哪些做法值得复用、验证任务结果。整个过程在主技能被调用期间进行。

## 使用

需要能执行本地脚本的智能体和 Python 3.10 以上版本。将仓库内的 [evolving-skills](evolving-skills/) 目录完整复制到宿主的技能目录，例如 Codex 的 `$CODEX_HOME/skills/`（默认 `~/.codex/skills/`）或 Claude Code 的 `~/.claude/skills/`。让客户端重新发现技能后，在对话中提出任务。

| 目标 | 给智能体的请求示例 |
| --- | --- |
| 首次整理 | 用 `$evolving-skills` 从我的工作记录中找出经常重复的流程，先列清单，再逐个写成技能并验证。 |
| 限定来源 | 这次只整理我指定的项目会话目录。 |
| 接着写 | 继续上次的技能清单，从没写完的那一项开始。 |
| 复用经验 | 用 `$evolving-skills` 按上次的做法检查这份导出表格。 |
| 改进匹配 | 上次我说“导出对账”时没找到核对表格的技能，帮我查一下原因并验证改进效果。 |

首次安装时技能库为空。直接点名 `$evolving-skills` 即可开始整理。学习和改进都在对话中进行，日常使用只查询已发布的技能。

## 从工作记录生成技能

1. **找出重复的做法**。脚本从 Codex 和 Claude Code 的本地记录中统计任务主题、常用工具和操作顺序。智能体结合工作目标和验收条件，判断哪些经验值得复用。
2. **先列清单，再逐项编写**。每个候选至少有一个主题出现在两份记录文件中。智能体再核对不同任务是否真的共用同一做法，合并相似流程，优先更新已有技能。
3. **验证后统一发布**。每项技能都配有应该选中它的请求和容易混淆的反例。新旧用例全部通过后，脚本一次更新整份摘要索引。编写期间仍可使用原来的版本。

默认扫描最近 200 个 JSONL 文件，每页展示最多 12 个主题。超过 2 MiB 的单行会跳过并计数。检索依赖短语匹配，换个说法可能影响结果。反馈中验证有效的新说法会加入回归用例。

## 存储与隐私

默认保存在 `~/.evolving-skills/`。需要隔离项目时，将环境变量 `EVOLVING_SKILLS_HOME` 指向仓库外的独立目录。文件均为本地明文，按个人资料保护。

| 文件 | 内容 |
| --- | --- |
| `signals.json` | 计数、共现主题、截短的动作序列 |
| `plan.json`、`last-plan.json` | 当前清单及最近一次完成或取消的记录 |
| `index.jsonl` | 路由摘要文档，每行一条，包含 id、摘要、触发词、排除词和版本 |
| `cards/<id>/<版本>/` | 独立的 SKILL.md 和路由检查集 |
| `feedback.json` | 至多 500 条本地反馈，按会话标识的摘要去重。已采用的路由样例加入回归检查 |
| `history/` | 发布前的索引快照，可用返回的版本号回滚 |

默认扫描只保存统计结果。需要进一步区分任务时，可在授权范围内用 `sample` 查看最多 3 条请求片段。片段可能含有个人信息，也可能被客户端记录。建议将个人库放在 Git 仓库之外。回滚会恢复整份索引。

## 开发验证

从仓库根目录执行。测试只使用临时目录和合成记录。

```sh
python -m unittest discover -s tests -v
python evolving-skills/scripts/loop.py --help
```

详细操作见[主入口](evolving-skills/SKILL.md)、[生成循环](evolving-skills/references/build.md)和[反馈与回归](evolving-skills/references/improve.md)。路由检查只能验证选择结果。任务是否完成仍须检查真实产物。

## 设计依据

主要参考 Anthropic 于 2026 年 10 月 22 日发布的 [When to fold subagents into your main agent loop](https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop) 和配套 [single-agent-loop-kit](https://github.com/anthropics/single-agent-loop-kit)。规划与执行共享上下文，领域步骤写入技能，机械校验放入工具。评估既看路由，也看任务结果。

分层入口参考 [Agent Skills 编写指南](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)。断点和单项推进参考 [长任务执行框架](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)。反馈回归参考 [Improving skill-creator](https://claude.com/resources/articles/improving-skill-creator-test-measure-and-refine-agent-skills)。本项目的本地 JSONL 索引、数量上限与改进阈值是实现选择。
