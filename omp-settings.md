# omp 設定備份

`~/.omp/agent/config.yml` 裡自己改過的設定，沒列出的都是預設值。這份檔案不含任何憑證。

## 模型角色

| 角色 | 模型 | 用途 |
| --- | --- | --- |
| 主 agent | 啟動時選的模型（目前是 Opus 5.5） | 規劃、判斷、收尾 |
| `task` | `anthropic/claude-sonnet-5-5:medium` | subagent，也是 prewalk 交接的對象 |
| `smol`、`tiny`、`commit` | `anthropic/claude-sonnet-5-5:low` | 輕量工作、commit message |
| `slow`、`plan` | `anthropic/claude-fable-5-2:high` | 需要深入推理或規劃時 |
| `vision` | `anthropic/claude-sonnet-5-5` | 看圖 |
| `advisor` | `antigravity-cli/gemini-4-neon:high` | 審查，用 Gemini 訂閱額度；失敗時改用 `anthropic/claude-opus-5-5:high` |
| `judge` | 沒指定，走內建順序，實際接到 `openrouter/typesafe/jev-1.14` | auto-prewalk 和 auto 思考等級的判斷 |

## 省錢與品質

- `defaultThinkingLevel: auto`：依問題難度決定思考預算，上限 `xhigh`。
- `prewalk.auto: on`、`prewalk.autoTarget: "@task"`：judge 判斷適合時，Opus 規劃完、第一次改檔就交給 Sonnet medium 實作。
- advisor 開啟，`reviewMode: agent-end` 在回報後審查一次，`syncBacklog: strict` 等審查完才繼續。
- `task.maxConcurrency: 10`、`session.warnCost: 5`（單一 session 花到 5 美元時提醒）。

2026-12 用 just-wiki 三個舊 commit 實測：新設定比全程 Opus high 省約 22% 費用、快約 20%，程式正確性一樣，但 Sonnet 接手後較常漏掉更新文件和最後的全套測試。

## 介面與其他

- 狀態列自訂：左邊 vim、model（顯示思考等級）、mode、path、git、pr；右邊 session_name、context_pct、usage、cost。
- `composer.shape: claude`、`theme.dark: dark-forest`、`symbolPreset: unicode`。
- `update.auto: true`、`telemetry.otlpExportEnabled: false`、`security.enabled: true`、`generate_image.enabled: false`。

## 還原

把下面內容存成 `~/.omp/agent/config.yml`，再登入各 provider（Anthropic、Antigravity、OpenRouter）。

```yaml
modelRoles:
  slow: anthropic/claude-fable-5-2:high
  plan: anthropic/claude-fable-5-2:high
  smol: anthropic/claude-sonnet-5-5:low
  commit: anthropic/claude-sonnet-5-5:low
  tiny: anthropic/claude-sonnet-5-5:low
  task: anthropic/claude-sonnet-5-5:medium
  vision: anthropic/claude-sonnet-5-5
  advisor: antigravity-cli/gemini-4-neon:high
symbolPreset: unicode
composer:
  shape: claude
theme:
  dark: dark-forest
setupVersion: 3
advisor:
  enabled: true
  reviewMode: agent-end
  syncBacklog: strict
retry:
  fallbackChains:
    advisor:
      - anthropic/claude-opus-5-5:high
update:
  auto: true
session:
  warnCost: 5
task:
  maxConcurrency: 10
telemetry:
  otlpExportEnabled: false
statusLine:
  preset: custom
  compactThinkingLevel: false
  leftSegments: [vim, model, mode, path, git, pr]
  rightSegments: [session_name, context_pct, usage, cost]
  segmentOptions:
    model:
      showThinkingLevel: true
generate_image:
  enabled: false
security:
  enabled: true
prewalk:
  auto: on
  autoTarget: "@task"
defaultThinkingLevel: auto
```
