---
name: evolving-skills
description: 从 Codex 和 Claude Code 工作记录提炼个人技能。单 Agent 渐进式加载，RSI 持续精简、合并和淘汰。用于复用以往做法、整理经验、续写清单或优化技能库。
---

# 个人技能库

## 做当前任务

同一个 Agent 规划、执行和验收。用脱敏短语执行 `loop route "任务"`，从最多三条摘要中选一条，保留 id 和 version，用 `loop load ID` 读取正文。无匹配就直接处理。

**先完成任务、验收并向用户交付结论，再考虑学习。** 正常成功、临时偏好、偶发故障直接结束。有复用价值的信号按[交付后处理](references/improve.md)提交。已获后台 Agent 授权且有 Codex CLI 时优先用 `loop after --codex`。前台不等待评审。

## 用户要求学习或维护时

- **学习**。按[生成循环](references/build.md)先列清单，每轮写一项，用 `loop next` 续写。历史数据只用于分析，操作以当前授权为准。
- **优化**。按[反馈与回归](references/improve.md)复核问题，按[精简与退役](references/maintenance.md)比较原版、短版与省略提示的效果。保留会改变结果的经验。

`loop` 指用 Python 3.10+ 运行技能目录内的 `scripts/loop.py`。库默认位于 `~/.evolving-skills/`，可用 `EVOLVING_SKILLS_HOME` 指定。仅主技能注册到宿主。
