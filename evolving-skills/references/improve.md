# 交付后的 RSI

## 前台只做一次判断

执行、验收并交付结论后再处理。按宿主能力选一个入口，避免重复派发。

- Codex 桌面端可先在用户可见的消息中交付完整结论。用户已授权后台 Agent 且可运行 Codex CLI 时，向 `loop after --codex` 提交下述 JSON。脚本依赖调用方如实确认交付。
- 宿主已经将单次 `codex exec --json` 事件流接入 `loop on-complete 本轮信号文件` 时，按宿主约定提供本轮独立的脱敏 JSON。适配器先输出答复，见到 `turn.completed` 才提交，用实际线程标识去重。此时跳过 after。
- 其他宿主用 `loop after`。若宿主只支持最终回复且没有结束回调，留到下次维护。

普通成功、临时要求、重复重试、环境偶发故障到此结束。其余情况沿用 route 返回的 id 与 version，不在前台扫描、跑回归或等待后台。

```json
{"delivered":true,"id":"checking-exports","version":"本次路由版本","result":"miss","term":"导出对账","probe":"做一次导出对账"}
```

- miss / wrong 表示漏选或误选。term 是候选短语，probe 是仍能复现错配的脱敏请求，最多 40 字符。
- failed 表示流程有缺陷。用 issue 概括问题，用 reason 写具体观察。
- obsolete / redundant 表示流程已失效或省略提示仍能稳定通过验收。用 reason 写验证依据。若只发现局部冗余，留给精简复核，不给整项投退役票。

脚本按宿主会话标识摘要去重，优先读 CODEX_THREAD_ID 或 CLAUDE_CODE_SESSION_ID，缺失时可用 session 提供真实标识。来源不明的观察不计票。每次反馈只代表一次实际使用。

## 返回后立即结束前台工作

- starting / running / in_progress 表示独立评审正在启动或进行中。不要重复开线程。只读 Agent 拿到一份技能与脱敏观察，返回建议。脚本复核票据、版本与回归后才发布。applied 附后台线程标识、验证依据和回滚号，unchanged 保留旧版，failed 可在后续维护中复核。
- queued 表示已发起独立本地进程做路由回归。observed 表示证据尚不足。stale 表示已换版。
- review 表示需要语义判断。若宿主允许且用户已授权独立后台任务，异步启动一个全新维护线程，只交接技能库位置、id、ticket 和下段目标。不要复制原对话或等待结果。宿主不支持时留待维护。
- deferred 表示存在编写计划或无法启动进程。反馈留在本地。下次维护用 `loop job ID` 查状态，按需用 `loop improve` 复核。前台不轮询。

## 后台维护目标

确认 `loop job ID` 仍为 review 且 ticket 一致。每轮只处理该技能，不递归提交反馈或启动新线程。若是 failed，按[编写循环](build.md)用原 id 和空 topics 修订，复测失败场景和原成功场景。其余按[精简与退役](maintenance.md)复核。证据不足保留原状。

用户主动要求全库优化时，未完成计划结束后执行一次 `loop improve`。优先处理重复错配，blocked 保留原规则，review 复核流程，audit 复核一个精简候选。需要补录已完成任务的历史观察时才用 `loop feedback`。
