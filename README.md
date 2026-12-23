# evolving-skills

让一个智能体从自己的工作记录中提炼可复用流程，并在下一次任务中只取需要的那一份。安装包只有一个主技能，首次使用时本地库为空。无需向量数据库、API 密钥或后台服务。

## 使用

需要能执行本地脚本的智能体和 Python 3.10 以上版本。将仓库内的 [evolving-skills](evolving-skills/) 目录完整复制到宿主的技能目录，例如 Codex 的 `$CODEX_HOME/skills/`（默认 `~/.codex/skills/`）或 Claude Code 的 `~/.claude/skills/`。让客户端重新发现技能后，在对话中提出任务。

| 目标 | 给智能体的请求示例 |
| --- | --- |
| 学习 | 用 $evolving-skills 分析本地工作记录，先列出值得沉淀的流程，再逐项生成、验证并整合。 |
| 限定来源 | 只从我指定的会话目录学习。先给出清单，证据不足的跳过。 |
| 恢复 | 用 $evolving-skills 继续上次没写完的清单。 |
| 使用 | 按我的以往流程完成这次任务，先查 $evolving-skills。 |
| 优化 | 用 $evolving-skills 检查最近的漏选和错误反馈，验证后保留有效改动。 |

主技能的触发由宿主决定。显式点名最可靠。普通任务只查询已发布的摘要。学习和维护由对话触发，脚本不会驻留、监控其他会话或自行联网。语义归纳和正文撰写由调用该技能的同一个智能体完成，仅运行扫描命令只产生统计。

## 单智能体如何工作

1. **观察**。逐行读取 Codex 与 Claude Code 的 JSONL，关联用户任务与工具动作，跳过工具输出、推理事件和可识别的子任务。每页最多 12 个主题。默认取最近 200 个文件，单行超过 2 MiB 会跳过并计数。用自定义术语或有限采样补充未覆盖的领域。
2. **先列清单**。按工作目的、共用上下文和验收条件合并信号，查重后将目标和证据标签落盘。主题词只是线索，不能直接变成技能。
3. **逐项编写**。每轮取一个目标，生成内部技能和正反例，保存后再取下一项。重启或压缩后依赖磁盘进度恢复。未发布的草稿不可路由。
4. **统一发布**。新旧路由用例全部通过才原子替换摘要索引。主技能保持固定长度。每个内部技能都保存在宿主自动发现目录之外，避免所有描述随系统提示一起加载。
5. **按需加载**。本地脚本从索引建立临时倒排表，按触发短语、排除短语、长度与出现频率排序，向模型返回最多 3 条摘要。主智能体选择 1 份正文，最多 1600 字符。无匹配时允许直接做任务。词面检索可能漏掉同义改写，脚本读取索引的成本仍随条目数增长。
6. **改进**。同一版本收到两个不同的可重现错配样例后，尝试一次触发词或排除词调整。已有检查必须全部保留，新增样例也要通过。流程内容的修改由主智能体复测失败场景和已通过场景。这里的 RSI 指技能库在使用中持续改进，范围仅限本地路由和流程，不涉及模型训练或自行修改权限。

## 存储与隐私

默认保存在 `~/.evolving-skills/`。需要隔离项目时，将环境变量 `EVOLVING_SKILLS_HOME` 指向仓库外的独立目录。文件均为本地明文，按个人资料保护。

| 文件 | 内容 |
| --- | --- |
| `signals.json` | 计数、共现主题、截短的动作序列 |
| `plan.json`、`last-plan.json` | 当前清单及最近一次完成或取消的记录 |
| `index.jsonl` | 路由摘要文档，每行一条，包含 id、摘要、触发词、排除词和版本 |
| `cards/<id>/<版本>/` | 独立的 SKILL.md 和路由检查集 |
| `feedback.json` | 至多 500 条本地反馈，已采用的相关探针转入检查集 |
| `history/` | 发布前的索引快照，可用返回的版本号回滚 |

默认扫描不保存原始消息、命令和工具输出。可选的 sample 会把少量用户片段返回给当前智能体，宿主可能记录这些内容。过滤不能保证完全脱敏。不要在未授权的来源上使用，也不要提交个人库。脚本只生成文本，不执行历史命令。历史版本会占用磁盘空间，回滚按整份索引生效。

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
