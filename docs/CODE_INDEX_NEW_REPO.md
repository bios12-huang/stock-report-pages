# 新增 repo 時建立程式碼索引（通用步驟）

適用：本專案任何 repo（目前 stock-report、visual-box-autotuner、stock-report-pages）。三個 repo 的 `tools/gen_code_index.py` 是同一份檔案（只用標準函式庫、不 import 專案程式），各 repo 差異只在 `tools/code_index_config.json` 與 `docs/code_index_guide.md`。

## 步驟

1. 複製產生器：把 `stock-report/tools/gen_code_index.py` 原樣複製到新 repo 的 `tools/gen_code_index.py`。
2. 產生起始檔：在新 repo 根目錄跑 `python tools/gen_code_index.py --init`，會寫出
   - `tools/code_index_config.json`（設定）
   - `docs/code_index_guide.md`（人工導覽範本：功能→檔案、測試跑法、跨 repo 資料流）
3. 改設定 `tools/code_index_config.json`：
   - `repo`：repo 名稱。
   - `data_dirs`：純資料目錄（只計數不逐檔列，例如快照、樣本）。
   - `test_globs`：測試檔位置（用來找 SHA-256 釘選與計 test 數）。
   - `lock_manifests`：來源鎖 JSON。
   - `branch_areas`：尚未合併、但要讓人找得到的分支 `{"branch","label","pr"}`。
   - 若有 `.sql` 等檔要逐檔列，加進 `code_globs`（SQL 只列行數與檔名）。
4. 寫人工導覽 `docs/code_index_guide.md`：至少填「功能 → 入口/模組/測試」表、禁區與釘選、本機測試指令、與其他 repo 的資料流。
5. 產生：`python tools/gen_code_index.py` → `docs/CODE_INDEX.md`、`docs/CODE_SYMBOLS.md`；`python tools/gen_code_index.py --check` 應印 `index up to date`。
6. 回到 stock-report 的 `docs/code_index_guide.md`：在第 0 節「其他 repo 的索引」與第 5 節資料流加上新 repo。
7. 更新專案記憶 `repo_state.md` 的索引清單。

## 公開 repo 注意

公開 repo（例如 stock-report-pages）的索引會公開。導覽只寫該 repo 自己的檔案版面，不寫私有 repo 的函式名、演算法或禁區細節；`include_private_symbols` 可設 false。

## 維護

- 程式改動後重產並一起提交；索引頂端寫明產生時的 commit。
- `--check` 不比對 E 段（分支清單取決於本機 fetch 了哪些分支）。
- 產生器只讀檔，不會改任何程式或釘選。
