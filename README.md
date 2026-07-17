<p align="center">
  <img src="backend/static/favicon.svg" alt="MovieGentleman" width="96">
</p>

<h1 align="center">MovieGentleman 2.1</h1>

<p align="center">
  <strong>把散落、格式不一的本機成人影片，整理成可搜尋、可預覽、可直接播放的私人片庫。</strong>
  <br><br>
  從資料夾匯入、媒體探測與縮圖，到瀏覽器相容性判定、轉檔與背景工作排程，一套在本機完成。
</p>

<p align="center">
  <a href="#專案狀態"><img alt="Version 2.1.0" src="https://img.shields.io/badge/version-2.1.0-ff2e6e"></a>
  <a href="#系統需求"><img alt="Python 3.12+" src="https://img.shields.io/badge/Python-%3E%3D3.12-3776AB?logo=python&logoColor=white"></a>
  <a href="#系統架構"><img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-005571?logo=fastapi"></a>
  <a href="#資料與安全"><img alt="SQLite" src="https://img.shields.io/badge/SQLite-07405E?logo=sqlite&logoColor=white"></a>
  <a href="#媒體處理策略"><img alt="FFmpeg" src="https://img.shields.io/badge/FFmpeg-007808?logo=ffmpeg&logoColor=white"></a>
  <a href="#開發與測試"><img alt="294 tests passed" src="https://img.shields.io/badge/tests-294%20passed-brightgreen"></a>
  <a href="#快速開始"><img alt="Windows" src="https://img.shields.io/badge/platform-Windows-0078D4?logo=windows"></a>
</p>

<p align="center">
  <a href="#快速開始">快速開始</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#媒體處理策略">媒體處理策略</a> ·
  <a href="#系統架構">系統架構</a> ·
  <a href="#常用-api">API</a> ·
  <a href="#開發與測試">開發與測試</a>
</p>

---

## 為什麼需要 MovieGentleman？

影片一多，問題通常不只是「檔案放在哪裡」：

- 同一個資料夾混著 MP4、MKV、AVI，以及 H.264、HEVC、MPEG-4、VC-1 等不同編碼。
- 有些影片能在播放器開啟，卻無法在瀏覽器直接播放；有些只有聲音、沒有畫面。
- 缺少縮圖、聯絡表與時間軸預覽，只能靠檔名猜內容。
- 批次轉檔一旦中斷，工作狀態、優先順序與原始檔安全都很難管理。
- 演員、標籤、評分與備註散落在檔名或人工記憶裡，收藏越大越難找。

MovieGentleman 把這些問題收斂成兩個層次：

1. **私人片庫**：用網頁介面搜尋、篩選、評分、標記、預覽與播放。
2. **可靠的媒體處理管線**：自動探測影片、判斷 Web-ready 狀態，並透過可恢復的背景工作完成縮圖、轉檔、重封裝與預覽素材。

所有主要資料與影片都留在本機；不需要把收藏上傳到第三方服務。

## 適合誰？

MovieGentleman 適合：

- 在 Windows 管理本機成人影片收藏，希望用瀏覽器取代檔案總管逐一翻找的人。
- 已有大量歷史影片，需要一次匯入、補建媒體資訊與瀏覽器相容版本的人。
- 希望批次處理不阻塞日常操作，並能真正取消 FFmpeg、重啟後續跑的人。
- 擁有 NVIDIA GPU、想使用 NVENC / NVDEC 加速，但仍需要 CPU fallback 的人。

它目前**不適合**：

- 公開影音網站、多租戶服務或需要帳號權限控管的環境。
- 直接暴露在公網上的部署。
- 需要手機 App、雲端同步或跨裝置串流轉碼的情境。

> [!WARNING]
> 目前版本沒有登入與授權機制，啟動時會監聽 `0.0.0.0`。請只在自己的電腦或可信任的區域網路使用，不要直接對外開放連接埠。

## 使用情境

### 1. 把既有影片資料夾變成可用片庫

指定資料夾後，系統會掃描支援格式、建立電影紀錄、探測 codec / bitrate / 解析度 / faststart 狀態，接著依需要排入縮圖、聯絡表、精靈圖與轉檔工作。已經符合瀏覽器播放條件的影片不會被無意義地重轉。

### 2. 不再只靠檔名猜內容

首頁可依片名、番號、演員搜尋，搭配標籤交集、評分與排序縮小範圍。卡片縮圖、聯絡表與時間軸精靈圖讓你在播放前就能快速辨識內容。

### 3. 批次整理時仍能處理眼前工作

匯入與批次優化在背景執行；單片操作會取得更高優先權。取消工作時會終止實際 FFmpeg 子程序，不只是把介面狀態改成「已取消」。服務重啟後，未完成工作可從持久化佇列恢復。

## 核心能力

### 片庫管理

- 搜尋片名、番號與演員名稱。
- 依多個標籤做 AND 篩選，並支援評分與多種排序。
- 編輯演員、標籤、評分、備註與封面。
- 追蹤收藏狀態與觀看進度。
- 刪除影片時將影片與伴隨檔案送入資源回收筒。

### 視覺預覽

- 自動擷取代表性縮圖。
- 產生聯絡表，快速瀏覽整部影片的時間分布。
- 產生時間軸精靈圖，供播放器快速預覽。
- 內建延遲載入與縮圖快取，降低大型片庫首頁壓力。

### 播放與相容性

- 支援 HTTP Range 串流與區段快取。
- 以實際媒體資訊判定瀏覽器相容性，不只看副檔名。
- 支援 H.264 MP4 直播放行、MP4 faststart 重封裝，以及不相容格式轉為 H.264 MP4。
- 對高解析度或高 bitrate 影片提供優化建議。

### 背景工作

- SQLite 持久化工作佇列。
- 互動、匯入、批次三層優先權。
- GPU、CPU-heavy、light 三種資源池，避免所有 FFmpeg 工作互相搶資源。
- 同一影片與工作類型去重。
- 真實取消子程序、重啟恢復、批次取消與失敗原因保存。

### 可選 AI 能力

- CLIP 自動標籤。
- InsightFace 網路圖片辨識，並可回退至 CLIP 演員比對。
- AI 大型依賴不會強迫安裝在基礎環境中。

## 媒體處理策略

MovieGentleman 將「瀏覽器能否播放」和「是否適合網頁傳輸」分開判斷，避免把所有影片都丟進轉檔器。

| 輸入狀態 | 系統決策 | 結果 |
| --- | --- | --- |
| MP4 + H.264 8-bit + AAC / MP3 / 無音軌 | 直接放行 | 標記為 Web-ready |
| 編碼可播放，但 MP4 moov atom 不在前方 | faststart 重封裝 | 不重編碼影音內容 |
| HEVC、MPEG-4、VC-1、10-bit 或非 MP4 容器 | H.264 MP4 轉檔 | 建立瀏覽器相容版本 |
| AC-3、DTS 等瀏覽器不穩定音訊 | 轉為相容音訊 | 避免只有畫面或只有聲音 |
| 超過 1080p 或 bitrate 偏高 | 顯示優化建議 | 由使用者決定是否壓縮 |

支援匯入的影片副檔名：

`.mp4`、`.mkv`、`.avi`、`.mov`、`.wmv`、`.flv`

### FFmpeg 執行檔解析順序

系統依下列順序尋找 `ffmpeg` 與 `ffprobe`：

1. `FFMPEG_BIN` / `FFPROBE_BIN` 環境變數。
2. 系統 `PATH`。
3. 專案內 `backend/ffmpeg/bin`。

首次啟動若找不到可用執行檔，bootstrap 會嘗試下載適合平台的 FFmpeg bundle。目前自動下載流程支援 Windows / Linux 的 x64 與 arm64。

## 工作排程器

### 優先權

數字越小，越早被執行：

| 類型 | Priority | 用途 |
| --- | ---: | --- |
| Interactive | 0 | 使用者剛觸發的單片操作 |
| Import | 10 | 匯入流程衍生的工作 |
| Batch | 20 | 全片庫補建或批次優化 |

### 資源池

| 資源池 | 預設容量 | 典型工作 |
| --- | ---: | --- |
| GPU | 依設定，1–8 | NVENC 轉檔與硬體加速工作 |
| CPU_HEAVY | 1 | x264 fallback 等高 CPU 工作 |
| LIGHT | 2 | probe、縮圖、精靈圖、MP4 重封裝 |

GPU worker 數可在設定頁即時調整，不必重啟服務。排程器也會避免同一影片同類型工作重複排入。

## 快速開始

### 系統需求

- Windows 10 / 11。
- Python 3.12 或 3.13。
- 第一次啟動需要網路，以便安裝 `uv`、Python 依賴與缺少的 FFmpeg。
- NVIDIA GPU 為選配；沒有 GPU 時會使用 CPU fallback。

### 安裝與啟動

```powershell
git clone https://github.com/Dylin-code/MovieGentleman.git
cd MovieGentleman
.\start.cmd
```

啟動完成後開啟：

- 主介面：<http://127.0.0.1:9000/>
- OpenAPI：<http://127.0.0.1:9000/docs>
- ReDoc：<http://127.0.0.1:9000/redoc>

`start.cmd` 會自動：

1. 尋找 Python 3.13、3.12 或系統 Python。
2. 安裝或定位 `uv`。
3. 建立 `.venv` 並執行 `uv sync`。
4. 檢查 FFmpeg / FFprobe，必要時下載。
5. 啟動 FastAPI 開發伺服器並開啟瀏覽器。

### 自訂連接埠

```powershell
$env:PORT = "9100"
.\start.cmd
```

### 第一次匯入

1. 點選頂部工具列的匯入按鈕。
2. 輸入或選取本機影片資料夾的完整路徑；子資料夾會自動遞迴掃描。
3. 選擇是否自動建立縮圖、執行 CLIP 標籤，以及將不相容影片處理成可播放格式。
4. 送出後可在頁面底部進度列與診斷介面查看工作狀態。

匯入不會把影片複製進另一個媒體庫；資料庫會記錄原始檔案位置。

## 既有片庫升級

舊資料庫缺少 `codec`、`bit_depth`、`web_ready` 等欄位內容時，可執行一次補建：

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:9000/movies/backfill-probe
```

若要忽略既有結果並重新探測：

```powershell
Invoke-RestMethod -Method Post "http://127.0.0.1:9000/movies/backfill-probe?force=true"
```

系統啟動時會套用必要的資料庫 schema migration；補建媒體資訊則由上述背景工作執行。

## 設定

### UI 設定

| 設定 | 範圍 / 預設 | 說明 |
| --- | --- | --- |
| `optimize_max_workers` | 3（範圍 1–8） | GPU 優化工作並行數，可即時套用 |
| `use_ssd_tmp` | true | 是否先將處理中的影片複製到 SSD 暫存區 |
| `ssd_tmp_dir` | `%TEMP%\moviegentleman` | SSD 暫存目錄 |

### 環境變數

| 變數 | 預設 | 說明 |
| --- | --- | --- |
| `PORT` | `9000` | Web 服務連接埠 |
| `FFMPEG_BIN` | 自動偵測 | 指定 FFmpeg 執行檔 |
| `FFPROBE_BIN` | 自動偵測 | 指定 FFprobe 執行檔 |
| `MG_ENABLE_SCHEDULER` | `1` | 設為 `0` 可停用背景排程器，主要供診斷與測試 |

## 系統架構

```mermaid
flowchart LR
    UI["Vanilla JS Web UI"] --> API["FastAPI Routers"]
    API --> SERVICES["Domain Services"]
    SERVICES --> DB[("SQLite / SQLModel")]
    SERVICES --> QUEUE["Persistent Job Queue"]
    QUEUE --> SCHEDULER["Job Scheduler"]
    SCHEDULER --> GPU["GPU Pool"]
    SCHEDULER --> CPU["CPU-heavy Pool"]
    SCHEDULER --> LIGHT["Light Pool"]
    GPU --> MEDIA["Media Layer"]
    CPU --> MEDIA
    LIGHT --> MEDIA
    MEDIA --> FFMPEG["FFmpeg / FFprobe"]
    FFMPEG --> FILES["Local Video Files"]
```

主要分層：

- `backend/routers/`：HTTP 路由、輸入驗證與回應邊界。
- `backend/services/`：片庫、匯入、縮圖、AI、設定等業務邏輯。
- `backend/jobs/`：工作模型、處理器、排程器、資源池與 runtime。
- `backend/media/`：probe、playability、轉檔策略與 FFmpeg 封裝。
- `backend/database.py`、`backend/models.py`：SQLModel models、SQLite 連線與 schema migration。
- `backend/static/`：不依賴前端框架的 ES modules、CSS 與頁面。

### 匯入管線

```mermaid
flowchart TD
    SCAN["掃描支援格式"] --> RECORD["建立 / 更新電影紀錄"]
    RECORD --> PROBE["FFprobe 媒體探測"]
    PROBE --> POLICY{"Web-ready？"}
    POLICY -- "是" --> PREVIEW["縮圖 / 聯絡表 / 精靈圖"]
    POLICY -- "否" --> TRANSCODE["排入重封裝或轉檔"]
    TRANSCODE --> VERIFY["FFprobe 完整性驗證"]
    VERIFY --> SWAP["替換輸出；原檔送資源回收筒"]
    SWAP --> PREVIEW
```

## 常用 API

FastAPI 互動文件可在 `/docs` 查看。以下是常用端點：

| Method | Path | 用途 |
| --- | --- | --- |
| GET | `/movies` | 搜尋、篩選與分頁取得影片 |
| GET | `/movies/{id}` | 取得單片詳細資料 |
| POST | `/movies/import` | 匯入本機資料夾 |
| GET | `/movies/{id}/stream` | Range 串流影片 |
| POST | `/movies/backfill-probe` | 補建既有片庫媒體資訊 |
| GET / PATCH | `/movies/settings` | 讀取或更新系統設定 |
| POST | `/jobs` | 建立背景工作 |
| GET | `/jobs/active` | 取得活動中工作 |
| GET | `/movies/{id}/jobs` | 取得單片工作歷史 |
| POST | `/jobs/{id}/cancel` | 取消單一工作 |
| POST | `/jobs/cancel-batch/{batch_id}` | 取消整批工作 |

## 資料與安全

- 主資料庫為專案根目錄的 `databaseb.db`。
- SQLite 啟用 WAL 與 busy timeout，以改善多工作讀寫時的穩定性。
- 縮圖、聯絡表與精靈圖等衍生檔案會放在影片旁的管理目錄。
- 轉檔先寫入 staged output，完成後再用 FFprobe 驗證影音流與 duration。
- 通過驗證後才替換目標；原始影片會送入資源回收筒，不直接永久刪除。
- 建議在大量匯入或批次優化前，仍先備份 `databaseb.db` 與重要影片。

## 可選 AI 模組

AI 功能不是基本片庫、縮圖或轉檔流程的必要條件。

| 功能 | 依賴 |
| --- | --- |
| CLIP 自動標籤 / 演員 fallback | `backend/clip_poc/requirements.txt` |
| CUDA 12.8 nightly GPU 組合 | `backend/clip_poc/requirements-gpu-cu128-nightly.txt` |
| InsightFace 人臉辨識 | `backend/requirements-face.txt` |

這些套件體積較大，也可能受 CUDA、顯示卡驅動與 Python wheel 相容性影響。安裝前請先確認硬體環境；再次執行 `uv sync` 後，也應確認額外套件仍存在。

## 效能驗證

以下數字來自專案優化期間的本機、best-of-two 測試，只用來呈現相對改善，不代表所有硬體的固定結果：

| 工作負載 | 優化前 | 優化後 | 加速 |
| --- | ---: | ---: | ---: |
| 720p / 30s 聯絡表 | 1.81s | 0.60s | 3.0× |
| 1080p / 600s 聯絡表 | 2.48s | 0.78s | 3.2× |
| 1080p / 60s CLIP 抽幀 | 3.79s | 1.78s | 2.1× |
| 1080p / 600s CLIP 抽幀 | 3.24s | 0.79s | 4.1× |

完整測試方式與原始記錄請見 [`docs/OPTIMIZATION_PLAN.md`](docs/OPTIMIZATION_PLAN.md)。

## 開發與測試

### 手動啟動開發環境

```powershell
uv sync
uv run uvicorn backend.main:app --host 0.0.0.0 --port 9000 --reload
```

### Python 測試與 lint

```powershell
uv run pytest -q
uv run ruff check backend tests
```

目前基準：`294 passed`。

### JavaScript 語法檢查

```powershell
$files = Get-ChildItem backend/static/js -Recurse -Filter *.js
$files | ForEach-Object { node --check $_.FullName }
```

### 架構守門

```powershell
uv run pytest tests/test_architecture_guards.py -q
```

這組測試用來防止已拆分的模組重新膨脹，並限制路由直接依賴底層媒體處理細節。

## 專案結構

```text
MovieGentleman/
├── backend/
│   ├── jobs/           # 持久化工作佇列與排程
│   ├── media/          # Probe、playability、FFmpeg 策略
│   ├── routers/        # FastAPI endpoints
│   ├── scripts/
│   │   └── bootstrap.py # 環境與啟動流程
│   ├── services/       # 業務服務
│   ├── static/         # Vanilla JS / CSS / HTML
│   ├── database.py     # SQLite 連線與 migrations
│   ├── models.py       # SQLModel 資料模型
│   └── main.py         # FastAPI app 組裝
├── docs/
│   └── OPTIMIZATION_PLAN.md
├── tests/
├── pyproject.toml
├── start.cmd
└── README.md
```

## 專案狀態

MovieGentleman 2.1 已完成核心片庫、媒體探測、Web-ready 判定、持久化工作佇列、資源池、真實取消、重啟恢復與主要 UI 模組化。

已驗證：

- H.264 MP4 可直接播放。
- HEVC MKV 與 MPEG-4 AVI 可自動建立瀏覽器相容版本。
- Chrome 播放測試達 `readyState = 4`。
- 驗證硬體可偵測 NVENC / NVDEC。
- 工作優先權、取消、重啟恢復與 backfill 流程。

目前限制：

- 自動標籤、自動演員與 faststart merge 仍使用既有的記憶體 StatusManager，尚未全部遷移至持久化 JobScheduler。
- AI 功能需要額外安裝大型模型依賴。
- 專案尚未提供正式安裝程式、Docker image 或公開服務所需的登入授權層。
- 目前以 Windows 本機使用為主要驗證環境。

## FAQ

<details>
<summary><strong>沒有 NVIDIA GPU 可以使用嗎？</strong></summary>

可以。沒有可用的 NVENC 時會回退到 CPU 編碼；只是大型影片轉檔速度會明顯較慢。
</details>

<details>
<summary><strong>系統會修改或刪除原始影片嗎？</strong></summary>

匯入本身只建立資料庫紀錄與衍生預覽。需要轉檔或重封裝時，系統先產生 staged output 並驗證，成功後才替換；原始影片送入資源回收筒，不直接永久刪除。
</details>

<details>
<summary><strong>既有資料庫可以直接升級嗎？</strong></summary>

可以。啟動時會套用 schema migration；再呼叫 `/movies/backfill-probe` 補齊既有影片的媒體資訊即可。操作前仍建議備份 `databaseb.db`。
</details>

<details>
<summary><strong>為什麼播放器能播，系統仍建議優化？</strong></summary>

「能播放」和「適合網頁傳輸」不是同一件事。高解析度、高 bitrate 或缺少 faststart 的影片可能可以播放，但載入、seek 或網路傳輸效率較差。
</details>

<details>
<summary><strong>可以把服務直接公開到網際網路嗎？</strong></summary>

不建議。現在沒有登入、權限控管與公開部署防護；請只在本機或可信任區網使用。
</details>

## 技術棧與致謝

MovieGentleman 建立在以下開源工具之上：

- [FastAPI](https://fastapi.tiangolo.com/) 與 [Uvicorn](https://www.uvicorn.org/)
- [SQLModel](https://sqlmodel.tiangolo.com/)、[SQLAlchemy](https://www.sqlalchemy.org/) 與 [SQLite](https://sqlite.org/)
- [FFmpeg](https://ffmpeg.org/) / FFprobe
- [Pillow](https://python-pillow.org/)
- [uv](https://docs.astral.sh/uv/)
- [Lucide](https://lucide.dev/)
- 選配的 [CLIP](https://github.com/openai/CLIP)、[InsightFace](https://github.com/deepinsight/insightface) 與 [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/)

---

<div align="center">

**Local-first. Browser-ready. Built for collections that have outgrown folders.**

</div>
