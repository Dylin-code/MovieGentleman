# MovieGentleman 2.1

MovieGentleman 2.1 是一套偏紳士取向的本機影片管理工具，核心目標不是只把影片列出來，而是把「收藏、整理、篩選、預覽、播放、補資料、優化播放體驗」整合成一條順手的工作流。

整體採用 FastAPI 後端加靜態前端介面，適合在自己的 Windows 環境中管理大量影片素材，並針對常見的收藏痛點做了自動化處理。

## 這個工具的亮點

### 1. 匯入後不只是建檔，還會接續整理流程

MovieGentleman 不把「匯入」當成單純新增資料列。實際使用時，匯入影片之後可以接續進行：

- 單次 probe 寫入媒體資訊與瀏覽器可播狀態
- 自動產生縮圖與離線 hover sprite
- 依相容性政策選擇略過、faststart remux 或轉成 H.264 MP4
- 標籤整理
- 女優資料補全

這讓影片從剛加入庫存，到變成可快速瀏覽、可篩選、可舒服播放的狀態，中間少很多手工步驟。

### 2. 針對本機收藏情境設計的快速預覽體驗

這個專案很重視「看片前先快速判斷是不是你要的片」。

目前提供：

- 自動產生 contact sheet 式縮圖
- 單片快速預覽圖
- 播放器進度條預覽圖
- 串流播放時的 Range Request 支援

對大量收藏來說，這些能力比單純顯示檔名有用得多，因為你可以更快靠畫面內容而不是只靠片名判斷。

### 3. 影片播放優化不是附加功能，是核心流程之一

專案內建針對播放體驗的優化工具，重點不是轉檔炫技，而是讓影片在瀏覽器或本機管理流程中更順。

支援重點包括：

- 自動檢查 container、影像／音訊 codec、bit depth 與 faststart
- `web_ready` 狀態與排隊／處理／失敗徽章
- MP4 faststart 狀態診斷
- faststart 重建
- NVDEC/NVENC 能力偵測與明確的 x264 fallback
- 可取消、可恢復、互動工作優先的批次處理

對收藏者來說，這些功能的價值在於：

- 降低拖曳播放或網頁串流時的等待感
- 減少某些片源初始播放不順的情況
- 讓片庫在長期整理後更一致

### 4. 不只是看片，還要能整理

MovieGentleman 的資料模型是以「可整理、可篩選、可回頭找」為前提設計的。

目前可用的整理能力包括：

- Tag CRUD
- tag 篩選
- 關鍵字搜尋
- 評分系統
- 女優名稱欄位
- 批次處理狀態追蹤

如果片庫量大，這些功能會直接影響你找片速度，而不是只是看起來資料很多而已。

### 5. 自動補資料能力朝紳士片庫場景做延伸

專案內已包含下列方向的自動化能力與入口：

- 自動打 tag
- 透過線上資源補女優資訊
- 透過臉部辨識做女優輔助比對
- 預留 CLIP / embedding 類型的延伸能力

這類能力的價值在於：當片名、檔案來源、檔案命名不一致時，仍然有機會把資料逐步補齊，而不是完全靠手動輸入。

## 目前支援的主要功能

- 影片匯入與清單管理
- Tag 新增、刪除、套用、篩選
- 評分欄位管理
- 女優欄位手動與自動補全
- 縮圖與快速預覽圖產生
- 播放器預覽支援
- HTTP Range 串流播放
- 單片與批次最佳化
- MP4 faststart 診斷與修復
- 持久化工作佇列、進度顯示、去重、取消與重啟恢復
- GPU / CPU-heavy / light 三類資源池與互動工作優先級

## 技術架構

- 後端：FastAPI
- 資料層：SQLModel / SQLite
- 前端：原生 ES modules + 模組化 CSS
- Python 套件管理：uv
- 本機虛擬環境：.venv
- 媒體工具：ffmpeg / ffprobe

### 執行架構

```text
FastAPI routers
  ├─ movies / media / settings / tags
  └─ jobs API
        ↓
SQLite Job queue（priority + FIFO + dedupe）
        ↓
Scheduler
  ├─ GPU pool         NVDEC / NVENC
  ├─ CPU_HEAVY pool   x264 fallback（單工）
  └─ LIGHT pool       probe / thumbnail / sprite
        ↓
media layer（probe / policy / ffmpeg / runner / integrity）
```

匯入後的預設資料流：

```text
import → probe → 寫入 media_info / web_ready
              ├─ thumbnail + sprite
              └─ none / remux / transcode → 重新 probe → ready
```

SQLite 連線會啟用 WAL、`busy_timeout=5000` 與 `synchronous=NORMAL`，讓 API 與背景 worker 可以安全地使用短交易並行存取。

### 工作佇列與 API

工作存放於 SQLite `job` 表，服務重啟時會把未完成的 `processing` 工作重新排入。相同 `(type, movie_id)` 的 active job 只保留一份；取消 processing job 時也會終止其 ffmpeg 子行程。

主要端點：

- `POST /jobs`：建立單片或批次工作
- `GET /jobs/active`：取得統一的 active jobs 清單
- `GET /movies/{id}/jobs`：查詢單片工作歷史
- `POST /jobs/{id}/cancel`：取消單一工作
- `POST /jobs/cancel-batch/{batch_id}`：取消整批工作
- `POST /movies/backfill-probe`：替既有片庫回填媒體資訊與可播狀態

舊版 optimize、faststart 與 thumbnail 狀態端點仍由 job 表提供相容回應。前端只使用一個 active-job poller，不再為每類工作各開一組輪詢。

設定頁可調整：

- `optimize_max_workers`：GPU 工作池並行數（1–8，可即時調整）
- `use_ssd_tmp`：轉檔時是否使用 SSD 暫存目錄
- `ssd_tmp_dir`：SSD 暫存路徑

## 安裝與啟動

### 系統需求

- Windows 10 或 Windows 11
- Python 3.12 以上
- 第一次啟動若本機沒有 ffmpeg，需可連網下載

### 一鍵啟動

在專案根目錄直接執行：

```bat
start.cmd
```

`start.cmd` 目前會自動完成以下工作：

1. 尋找可用的 Python 3.12+
2. 檢查並補齊 `uv`
3. 建立或更新 `.venv`
4. 根據 `pyproject.toml` / `uv.lock` 同步依賴
5. 檢查 `ffmpeg` / `ffprobe`
6. 若本機缺少 ffmpeg，下載對應系統版本到 `backend/ffmpeg/`
7. 啟動 FastAPI 服務
8. 服務就緒後自動開啟瀏覽器

預設網址：

```text
http://127.0.0.1:9000/
```

### 手動啟動

如果你想自己控制流程，也可以手動執行：

```bash
uv sync
uv run uvicorn backend.main:app --host 0.0.0.0 --port 9000 --reload
```

## ffmpeg 行為說明

執行時會依序尋找：

1. `FFMPEG_BIN` / `FFPROBE_BIN`
2. 系統 `PATH`
3. `backend/ffmpeg/bin/`

若都找不到，啟動流程會自動下載支援平台的 ffmpeg bundle。

轉檔與 faststart 最佳化在覆蓋原檔前會再以 `ffprobe` 驗證輸出檔。輸出檔必須保有影片 stream、有效尺寸，且來源有 duration 時輸出 duration 不能明顯短於來源；若驗證失敗，最佳化會中止並保留原檔。

目前自動下載支援：

- Windows x64
- Windows arm64
- Linux x64
- Linux arm64

若你的平台不在支援清單內，可以自行安裝 ffmpeg，並設定：

```powershell
$env:FFMPEG_BIN = "C:\path\to\ffmpeg.exe"
$env:FFPROBE_BIN = "C:\path\to\ffprobe.exe"
```

## 依賴管理

本專案已改為使用 `uv` 搭配 `pyproject.toml`。

- 執行依賴：`[project.dependencies]`
- 開發與測試依賴：`[dependency-groups.dev]`

常用指令：

```bash
uv sync
uv run pytest backend/tests
uv run uvicorn backend.main:app --host 0.0.0.0 --port 9000 --reload
```

## 測試

執行後端測試：

```bash
uv run pytest backend/tests
```

目前優化完成基準為 **294 passed**。架構守門測試另外檢查 production source 單檔不超過 1000 行、router 不匯入私有符號、前端 module 不發布 `window` 全域函式，以及本地靜態資產版本。

## 專案結構

```text
.
|- backend/
|  |- main.py
|  |- database.py
|  |- models.py
|  |- schemas.py
|  |- routers/               # HTTP 層（/movies 由四個 router 分擔，URL 不變）
|  |  |- movies.py           #   列表 / CRUD / import / stream / auto-tag / auto-actress
|  |  |- media.py            #   thumbnail / preview / sprite / diagnose / optimize / faststart
|  |  |- settings.py         #   /movies/settings
|  |  |- tags.py             #   /movies/tags 與每部影片的 tag
|  |  |- jobs.py             #   /jobs 任務佇列 API
|  |  \- system.py
|  |- jobs/                  # 持久化任務佇列（queue / scheduler / handlers / compat）
|  |- media/                 # ffmpeg 指令、probe、能力偵測、政策、完整性驗證
|  |- services/
|  |  |- optimize/           # 轉檔核心套件（common / remux / transcode / orchestrator / merge）
|  |  |- optimize_service.py # 上述套件的薄門面（穩定 import 點）
|  |  |- app_config.py
|  |  |- actress_service.py
|  |  |- auto_tag_service.py
|  |  |- movie_service.py
|  |  |- pipeline.py
|  |  |- preview_cache.py
|  |  |- sprite_service.py
|  |  |- status_manager.py   # 僅餘 auto_tag / auto_actress / faststart_merge
|  |  |- streaming_service.py
|  |  |- tag_service.py
|  |  \- thumbnail_service.py
|  |- scripts/
|  |  |- bootstrap.py
|  |  |- seed_data.py
|  |  \- verify_db.py
|  |- static/
|  |  |- css/                # foundation / library 兩層樣式
|  |  |- js/                 # 18 個 ES modules，main.js 為入口
|  |  |- favicon.svg
|  |  |- index.html
|  |  \- style.css           # 樣式入口
|  |- tests/
|  \- utils/
|     |- ffmpeg_runtime.py
|     |- file_utils.py
|     |- fs.py
|     |- javbus_scraper.py
|     |- mp4_atoms.py
|     |- paths.py
|     |- text.py
|     \- video.py
|- pyproject.toml
|- uv.lock
\- start.cmd
```

## 開發備註

- `.venv/`、`node_modules/`、`*.db`、`backend/ffmpeg/` 不應進版控
- `backend/ffmpeg/` 是執行期產物，可自動重建
- 若要強制重新下載 ffmpeg，可刪除 `backend/ffmpeg/` 後重新執行 `start.cmd`

## 已知事項

- auto-tag、auto-actress 與 faststart merge 仍使用程序內 `StatusManager`；媒體 probe、thumbnail、sprite、optimize 與 faststart remux 已遷入持久化 job queue。
- CLIP、InsightFace 與更完整的自動補資料流程屬於進階能力，全面啟用時仍需要額外依賴或模型資源。
