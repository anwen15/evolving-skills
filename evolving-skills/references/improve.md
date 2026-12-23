# 交付后的 RSI

## 前台只做一次判断

子技能执行、验收和结论交付全部完成后再处理。优先使用宿主的交付后回调。没有回调时，先在用户可见的消息中交付完整结论，再提交信号。若宿主只能在最终回复交付且回复后不能执行工具，将复核留到下次维护。脚本依赖调用方如实确认交付。

普通成功、临时要求、重复重试、环境偶发故障到此结束。其余情况，向 `loop after` 传入一个脱敏 JSON，沿用 route 返回的 id 与 version，不在前台扫描、跑回归或等待后台。

```json
{"delivered":true,"id":"checking-exports","version":"本次路由版本","result":"miss","term":"导出对账","probe":"做一次导出对账"}
```

- miss / wrong 表示漏选或误选。term 是候选短语，probe 是仍能复现错配的脱敏请求，最多 40 字符。
- failed 表示流程有缺陷。用 issue 概括问题，用 reason 写具体观察。
- obsolete / redundant 表示流程已失效或省略提示仍能稳定通过验收。用 reason 写验证依据。若只发现局部冗余，留给精简复核，不给整项投退役票。

脚本按宿主会话标识摘要去重，优先读 CODEX_THREAD_ID 或 CLAUDE_CODE_SESSION_ID，缺失时可用 session 提供真实标识。来源不明的观察不计票。每次反馈只代表一次实际使用。

## 返回后立即结束前台工作

- queued 表示已发起独立本地进程做路由回归。observed 表示证据尚不足。stale 表示已换版。
- review 表示需要语义判断。若宿主允许且用户已授权独立后台任务，异步启动一个全新维护线程，只交接技能库位置、id、ticket 和下段目标。不要复制原对话或等待结果。宿主不支持时留待维护。
- deferred 表示存在编写计划或无法启动进程。反馈留在本地。下次维护用 `loop job ID` 查状态，按需用 `loop improve` 复核。前台不轮询。

## 后台维护目标

确认 `loop job ID` 仍为 review 且 ticket 一致。每轮只处理该技能，不递归提交反馈或启动新线程。若是 failed，按[编写循环](build.md)用原 id 和空 topics 修订，复测失败场景和原成功场景。其余按[精简与退役](maintenance.md)复核。证据不足保留原状。

用户主动要求全库优化时，未完成计划结束后执行一次 `loop improve`。优先处理重复错配，blocked 保留原规则，review 复核流程，audit 复核一个精简候选。需要补录已完成任务的历史观察时才用 `loop feedback`。
