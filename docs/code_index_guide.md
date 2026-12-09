## 0. 這個 repo 是什麼

公開的 GitHub Pages 站台，只放產出的報告與資料，沒有應用程式邏輯。所有檔案由私有報告程式與盤後掃描寫入；這裡只有一個排程 workflow（清理 30 天前的報告）。

本 repo 公開，這份索引只描述本 repo 的檔案版面。程式邏輯的索引在私有 repo 的 `docs/CODE_INDEX.md`。

## 1. 檔案版面

| 路徑 | 內容 | 寫入者 |
|---|---|---|
| `reports/*.html` | 單股報告（`代號-日期-時間-亂數.html`）與盤後掃描報告（`日期_代號.html`），保留 30 天 | 報告程式上傳／盤後掃描 |
| `data/daily_picks.json` | 最新一日盤後精選 | 盤後掃描（原子發布） |
| `data/picks/YYYYMMDD.json`、`YYYYMMDD_notification.txt` | 每日精選與推播文字 | 盤後掃描 |
| `data/picks_index.json` | 有精選的日期清單 | 盤後掃描 |
| `data/picks_tracker/YYYY-MM.json`、`index.html` | 成效追蹤資料與頁面 | 盤後掃描 |
| `data/picks_tracker/backtest/`、`evidence/`、`pending_live/`、`corporate_action_calendar.json` | 追蹤用重播結果、價格證據、待確認資料、除權息行事曆 | 盤後掃描 |
| `data/query_history.csv` | 單股查詢紀錄 | 報告程式 |
| `training_feed/{daily_picks,manual,stage1_pool}/YYYYMMDD/` | 普通訓練樣本 | 報告程式／盤後掃描 |
| `.github/workflows/cleanup-reports.yml` | 每天台北 03:00 刪除 30 天前的 `reports/*.html` | — |

## 2. 注意

- 資料檔由程式以原子方式發布，不要手動編輯 `data/`；修改格式要從私有 repo 的寫入端改。
- 新增 repo 或更新索引：`python tools/gen_code_index.py`；步驟見 `docs/CODE_INDEX_NEW_REPO.md`。
