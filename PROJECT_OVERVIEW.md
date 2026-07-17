# MovieGentleman 2.1 專案總覽

## 規格
- 目的：本機影片庫管理工具，FastAPI 後端 + 單頁 UI（由 `backend/static` 提供）。
- 執行：`uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload`（見 `stratCMD.txt`）。
- 儲存：SQLite（`databaseb.db`，見 `backend/database.py`）。
- 支援影片格式：`.mp4`, `.mkv`, `.avi`, `.mov`, `.wmv`, `.flv`（見 `backend/routers/movies.py`）。
- API：以 `/movies` 為主（含設定 `settings`），另有 `/system/pick-folder`（Tkinter 本機資料夾選擇器）。
- 可選功能依賴：
  - CLIP 自動標籤：`backend/clip_poc/requirements.txt`
  - 人臉嵌入：`backend/requirements-face.txt`

## 功能
- 影片匯入
  - 遞迴掃描資料夾，依檔案路徑去重，從檔名擷取 `designation`（例如 `ABCD-123`）。
  - 匯入後可選：縮圖生成、自動標籤、影片最佳化。
- 瀏覽與搜尋
  - 依檔名、番號、女優搜尋。
  - 排序：最新、最舊、評分（高/低）、女優。
  - 標籤篩選（AND 條件）。
- 中繼資料編輯
  - 評分滑桿（0-10）保存。
  - 女優名稱編輯，並即時更新嵌入向量。
  - 標籤管理（建立/刪除）與單片標籤編輯。
- 播放與預覽
  - 支援 HTTP Range 串流播放。
  - 自訂進度條與滑過預覽畫面。
  - 格狀預覽縮圖可切換顯示/隱藏。
- 縮圖生成
  - 批次/單片縮圖生成（ffmpeg）。
  - 5x4 contact sheet，輸出於影片檔同目錄。
- 自動標籤（CLIP）
  - 抽幀後以記憶庫 KNN（來源：手動標籤且有評分的影片）或零樣本 CLIP 進行標註。
  - 可選對 0 分影片重試一次。
- 自動女優
  - 第 1 階段：依番號進行 web 擷取（javbus）。
  - 第 2 階段：人臉嵌入相似度（InsightFace）。
  - 第 3 階段：CLIP 嵌入相似度回退。
  - 支援批次與單片。
- 影片最佳化（共用流程）
  - 以單片優化為核心，匯入/批次皆迴圈呼叫同一流程。
  - SSD 暫存預設 `C:\tmp\moviegentleman`，可設定是否啟用與自訂路徑。
  - Faststart 統一走暫存流程並寫回原檔，完成後記錄 `optimized_at`。
  - 共用線程池並行（預設 3 併發，超出排隊）。
  - 長時間任務支援停止與多行進度狀態顯示。


## 結構
- `backend/`
  - `main.py`：FastAPI 設定、CORS、靜態檔掛載。
  - `database.py`, `models.py`：SQLite + SQLModel schema。
  - `routers/`
    - `movies.py`：核心 API（匯入、標籤、縮圖、自動標籤/女優、影片最佳化、串流）。
    - `system.py`：本機資料夾選擇器。
  - `utils/`
    - `video.py`：ffmpeg/ffprobe 工具、縮圖、抽幀。
    - `face_embedding.py`：InsightFace 工具。
    - `javbus_scraper.py`：女優擷取（可選）。
  - `clip_poc/`：CLIP 推論工具（torch + transformers）。
  - `static/`：`index.html`, `style.css`, `js/` ES modules UI（入口 `js/main.js`,按功能分層:api/state/dom/utils、movie-list/player/preview/playability、jobs/single-actions/automation/import-ui、tags/actress/diagnose/settings/prefs）。
  - `scripts/`：資料種子與 DB 驗證腳本。
- `legacyCode/`：舊版系統留存（目前未被 runtime 使用）。
- `frontend/`：目前未使用的前端 stub（只有 `node_modules`）。
- `playwright-mcp/`：Playwright MCP 工具（非主程式）。
- `database*.db`：本機 SQLite 檔案。

## 迭代經歷（從 Repo 痕跡推斷）
- `legacyCode/` 含有舊版應用資料夾（名稱含非 ASCII 字元），推測為前代實作保留。
- `backend/clip_poc/` 顯示 CLIP 原型先行，後續整合進主路由。
- `frontend/` 存在但主 UI 以 `backend/static` 提供，推測由獨立前端轉為後端掛載 SPA。
- 多個資料庫檔（`database.db`, `databaseb.db`, `databaseb2.db`）暗示過去有 schema 或資料迭代。

## 實作用到的重點技術
- FastAPI + SQLModel + SQLite。
- BackgroundTasks + ThreadPoolExecutor 長時間任務（縮圖、自動標籤、女優、影片最佳化）。
- ffmpeg/ffprobe 影片處理。
- Pillow 圖像合成（contact sheet）。
- CLIP（torch + transformers）影像嵌入與標籤。
- InsightFace + onnxruntime 人臉嵌入。
- requests + BeautifulSoup（可選 web 擷取）。
- Vanilla JS + Lucide icons 前端。

## 測試檢查項
- [ ] 啟動服務：`uvicorn backend.main:app ...` 後可開 `http://localhost:8000/`。
- [ ] 搜尋可用（檔名/番號/女優）。
- [ ] 排序正確（最新/最舊/評分高低/女優）。
- [ ] 標籤篩選（AND）正常。
- [ ] 匯入可遞迴掃描且回報新增/跳過數量。
- [ ] 縮圖生成：產生 `.jpg` 並在列表顯示。
- [ ] 切換預覽：預覽縮圖可隱藏/恢復。
- [ ] 詳細頁播放與拖曳進度（Range 串流）。
- [ ] 進度條滑過預覽與時間提示正常。
- [ ] 評分保存並影響排序（rating）。
- [ ] 女優編輯可保存並回填。
- [ ] 標籤 CRUD：建立/刪除/單片新增移除。
- [ ] 自動標籤（批次）可完成（需安裝 CLIP 依賴）。
- [ ] 自動標籤（單片）可完成。
- [ ] 自動女優（批次）可完成（web/face 任一依賴）。
- [ ] 自動女優（單片）可完成並顯示狀態。
- [ ] 影片最佳化（批次/單片）可完成並更新 `optimized_at`。
- [ ] 批次優化可正常並行與停止。
- [ ] SSD 暫存開關與路徑可在設定頁更新。
- [ ] 錯誤處理：匯入路徑無效時回 400 與訊息。

