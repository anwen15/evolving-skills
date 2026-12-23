# 交付后的 RSI

先完成、验收并交付本次结果。简单任务、临时偏好、偶发错误、用户实质纠正不足两次时到此结束。只看当前任务已知的纠正，工具重试、模型自查和同一要求的重复转述不计。没有明确计数就跳过。

## 前台提交

对可复用的改动，沿用 route 返回的 id、version，向 `loop after` 的标准输入提交一条 JSON。授权独立评审且已登录 Codex CLI 时用 `loop after --codex`。每项只写一句脱敏的改进建议，最多 29 个字符。使用稳定的说法，前台不读旧清单、不查会话、不等处理结果。

```json
{"delivered":true,"id":"checking-exports","version":"本次路由版本","corrections":2,"result":"failed","brief":"按解析后的记录计数，忽略字段内换行"}
```

- failed 表示流程缺陷。整项已失效用 obsolete，省略整份技能仍能通过验收用 redundant。
- miss / wrong 表示漏选或误选。brief 写能复现问题的短请求，另附其中的 term，例如 `"brief":"核对本周导出对账","term":"导出对账"`。
- 已接入 CLI 事件流的宿主用 `loop on-complete 本轮信号文件`，与 after 二选一。由宿主提供本轮独立文件。收到回答和成功结束事件后才处理。

## 何时启动

同一技能版本的正文建议合为一批，路由按短语另计。首条起 10 小时内，至少两个会话贡献 3 条不同简要才分派。会话来源由宿主提供，缺失时跳过。重复提交不续期。计数与超时由脚本判断，过期目录按时间戳直接删除。返回 skip、observed 或 in_progress 都直接结束。

starting 表示一个独立 Agent 接收目标技能和三条简要。queued 表示由本地进程处理路由。review 表示留给已授权的宿主后台维护，deferred 表示本批暂缓。前台不另起第二个线程。后台合并相似建议，用独立样本复测，证据不足就保留原版。用 `loop job ID` 查询结果。

## 主动维护

用户明确要求维护时才用 `loop improve` 复核手动反馈，或按[精简与退役](maintenance.md)处理。手动反馈与自动待更新清单分开，不用 `loop feedback` 补录或绕过自动门槛。需人工接手已达标的流程缺陷时，按[编写循环](build.md)用原 id 和空 topics，`loop next` 只返回这批简要及必要的路由信息。
