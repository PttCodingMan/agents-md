---
name: long-task
description: 在使用 Plyline 的 repo 裡，把一件工作拆成多個任務，由主 session 規劃、派工、合併前檢視，sub agent 各自實作到合併。工作能拆成兩個以上任務、要接手或繼續既有計畫檔時使用；只有一個任務時，只看「派工」和「合併前檢視」，不用計畫檔。
---

# 長任務

主 session 掌控全局：定驗收條件（AC）、拆任務、做決定、檢視、放行。功能由 sub agent 寫，每個任務一個，從 `plyline start` 做到合併。

開始前跑 `plyline rules`。這裡沒寫的照它的規則。

## 計畫檔

放在 `~/claude-workspace/plans/<repo 目錄名>/<YYYY-MM-DD>-<主題>.md`，不進專案 repo。它是唯一的進度紀錄：對話會被壓縮、session 會中斷，所以每次派工、收到回報、退回、放行、合併、做決定後，先更新計畫檔再做下一步。

```markdown
# <主題>
repo：<路徑>　整合分支：<分支>　狀態：待確認 | 進行中 | 驗收中 | 完成
使用者確認：<時間與原話；還沒確認就寫「無」>

## AC
- AC1：<可觀察的結果>。驗證：<方式>

不做：<範圍外的事>
假設：<待確認的假設>
機器資源：<CPU、記憶體、磁碟的總量與可用量，同時跑幾個任務，重的工作合計能用多少>

## 任務
| 任務 | 分支 | AC | 前置 | 範圍 | 風險 | 狀態 | sub agent ID |
| --- | --- | --- | --- | --- | --- | --- | --- |

狀態：未開工、進行中、待檢視、退回 N、已放行、已合併、等使用者

## 決定
- <時間> <決定與理由>

## 紀錄
- <時間> <任務> <派工、檢視結論與檢視的 commit、放行的 commit、合併 commit、senior 審查結論>
```

時間用 `date '+%F %T'` 取得，不要估。sub agent ID 是派工時回傳的 ID，對話壓縮後要靠它用 SendMessage 找回原本的 agent。

## 少打斷使用者

長任務要能放著跑。需要使用者的事集中在確認計畫時一次問完：

- 會影響 AC、範圍、依賴、命名、發佈的選擇，規劃時就找出來，跟計畫一起問。
- 列出 sub agent 會反覆用到的指令（建置、測試、`plyline`、`git add`、`git commit`）和 worktree 路徑，請使用者同意加進 session 所在專案的 `.claude/settings.local.json` 的 `permissions.allow` 與 `additionalDirectories`。只加這件工作用得到的。push 只加任務分支（如 `git push -u origin feat/*`）；`plyline approve` 和刪除類指令不加。

確認後，不影響 AC 與範圍、之後還能改的取捨由主 session 決定，寫進計畫檔的「決定」，驗收時一起回報。還是要問時，把手上的問題合併成一次。

這些照樣要問，不能為了少問而省略：刪除或跳過測試、改變 AC 或範圍、對外發佈、無法復原的操作。

## 流程

### 1. 規劃

1. 不熟的程式碼先派 `searcher` 查，彼此獨立的問題平行派。
2. 查這台機器的 CPU、記憶體、磁碟，以及扣掉現有服務後還剩多少，寫進計畫檔。同時跑幾個任務、重的工作能用多少，都從可用量算。
3. 寫計畫檔。拆任務的條件：
   - 每個任務單獨合併後，檢查都能通過；看不到其他還沒合併的部分。
   - 值得有自己的測試，不拆成零碎的小改動。
   - 會改到同一段程式碼的不拆開，或排成前後相依。
   - 多個任務共用的介面、schema、migration 獨立成第一個任務，先合併。
4. 派一個 `senior` 只看計畫檔和 repo，找漏掉的相依、會互相衝突的範圍、無法驗證的 AC。修正計畫。
5. 給使用者看 AC、任務與相依、不做的範圍、假設，連同「少打斷使用者」要問的選擇和 allow 規則，並說明：確認計畫也等於同意計畫內的任務在 sub agent 中斷後，由新的 sub agent 或主 session 接手。

使用者確認前不跑 `plyline start`，也不派實作。確認後把原話記進計畫檔。

### 2. 派工

前置任務都合併了的任務就可以派，不等其他任務。同時進行的數量照計畫檔的機器資源決定，最多 3 個，因為 Plyline 一次只合併一個。

一般任務派 `implementer`；牽涉安全、資料遺失或原因不明的 bug 派 `senior`。在背景執行，交代寫明：

- repo 路徑、整合分支、分支名、標題與 scope，要用 `plyline start` 開工；`git config plyline.base` 不是這個整合分支時加 `--base <整合分支>`
- 目標、對應的 AC、範圍、不能碰的部分
- 已做的決定、共用介面的約定
- 要跑的驗證：只列跟改動相關的測試；`plyline.check` 涵蓋的全套測試由 `plyline wait` 跑，沒涵蓋的才寫進來
- 會開容器或跑整套測試的工作，寫明記憶體上限；同時在跑的上限加起來不能超過計畫檔記的可用量。放不下就用同一把 `flock` 排隊，開跑前再查一次當下的可用量
- 指令寫法：一次一個簡單指令，照 allow 規則的寫法用同樣的路徑；不加 `export PATH=...` 這類前綴，不用 `&&` 串成一長串；改檔用 Edit／Write。這樣才對得上 allow 規則，不會跳出權限詢問
- 主 session 合併前會檢視：push 後停下回報，收到放行才跑主 session 給的 `plyline wait --head <commit>`

等背景 agent 的完成通知，不輪詢。

### 3. 合併前檢視

每個任務合併前，主 session 都要看過。先在任務的 worktree 確認 `git status` 乾淨，記下 HEAD 的 commit，再看它對遠端整合分支的 diff；本地可能沒有整合分支，或已經落後：

```sh
git fetch origin <整合分支>
git diff FETCH_HEAD...HEAD
```

`plyline.remote` 不是 `origin` 時換成它的值；是 `.` 時不用 fetch，直接跟本地的整合分支比。

接著判斷風險。全部符合才算低風險：

- 增刪合計不超過 300 行，而且只做一件事
- 沒動到資料庫 schema、migration 或已存資料的格式
- 沒動到登入、權限、密鑰、對外輸入的驗證
- 沒動到 CI、部署設定、依賴套件或 Plyline 的檢查指令
- 沒刪除、跳過或放寬測試
- 沒改已發佈套件的公開介面

風險由主 session 看 diff 判定，不採用實作者自己的說法；不確定就不算低風險。

- **低風險**：主 session 看完整 diff，對照 AC。
- **其他**：派一個新的 `senior` 審查，只給 AC、範圍、worktree 路徑，不給實作者的結論。主 session 看審查結果和關鍵段落。

結論用 SendMessage 傳給原本的 sub agent，它記得脈絡：

- **退回**：寫明哪一條 AC 或哪個問題沒過。同一任務退回 2 次還不過，停止重試，派新的 `senior`（`model: fable`、`effort: high`）查原因並修好，或重拆任務。
- **放行**：只放行檢視過的那個 commit。有計畫檔時，先把狀態改成已放行並記下 commit。訊息給整行指令 `plyline wait --head <commit>`，要求在背景執行、時限設 2 小時，因為排隊加檢查可能超過前景的 10 分鐘上限；分支上是別的 commit 時，`wait` 會停下，不會合併。

放行後只要有新的 commit，包括修檢查失敗和解衝突，放行就失效：sub agent 測試、push 後停下，回報改了什麼和新的 commit，主 session 看過新增的改動，再用新的 commit 重新放行。`wait` 因檢查失敗結束時，不用同一個 commit 重跑，先查出原因；失敗跟這個任務無關時，另開任務修好、合併後再放行。其他沒有新 commit 的情況，它可以照 `wait` 印出的指示，用同一行指令重跑。

### 4. 需要使用者的時候

- `plyline wait` 以 10 結束（刪了測試、加了跳過標記或空測試）：先看能不能不刪；必須刪才把清單給使用者看。使用者同意後，由主 session 跑 `plyline approve <分支> --digest <digest>`，再要 sub agent 重跑同一行 `plyline wait --head <commit>`。不能自己代為同意。
- 計畫沒涵蓋的取捨，而且會影響 AC 或範圍：列出選項問使用者。
- 等使用者時，不相依的任務繼續進行。

### 5. 驗收

任務都合併後，派一個新的 `senior`，在整合分支最新的 commit 逐條實測 AC；用獨立的 worktree，測完移除。沒過的開成新任務，走同樣的流程。

最後跑 `plyline deliver`，回報：AC 對照表與證據、合併了哪些任務、哪些改動要先看、沒驗證的部分。推到預設分支由使用者決定。

## 接手既有計畫

1. 讀計畫檔，跑 `plyline list`，看各任務 worktree 的 `git status` 和 `git log`。計畫檔和實際狀態不同時，以實際狀態為準並更新計畫檔。
2. 狀態是待確認就回到規劃，先取得使用者確認。
3. 進行中但 sub agent 已不在的任務：計畫檔有使用者確認的紀錄，就派新的 sub agent 在原本的 worktree 接手，交代中引用那段確認；沒有就先問使用者。不要重新 `plyline start`。
4. 已經 push、只差檢視與合併的任務：主 session 檢視後，可以直接在它的 worktree 跑 `plyline wait --head <檢視過的 commit>`；檢查失敗或有衝突才派 sub agent 接手。
5. 已放行但還沒合併的任務：用計畫檔記下的 commit 跑 `plyline wait --head <commit>`；它因為 commit 不同而停下時，重新檢視。
