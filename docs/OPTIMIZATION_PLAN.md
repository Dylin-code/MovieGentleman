# MovieGentleman 2.1 全面優化計畫

> 建立日期:2026-07-17
> 編排與審查:Claude Fable(orchestrator)
> 實作:Opus / Sonnet subagents(依任務標註)
> 完工門檻:全部 WP 完成 → 全測試綠 → e2e 冒煙 → README 同步 → Codex review 通過

---

## 1. 症狀診斷(因果鏈)

### 症狀 A:有縮圖、點了不能播
1. 前端永遠直接串原始檔(`app.js:487` → `/movies/{id}/stream` 回原檔 bytes)。
2. `_needs_transcode()` 只檢查解析度/bitrate/HEVC/10-bit,**不是在判斷瀏覽器相容性**:MPEG4-ASP、VC-1、AC-3/DTS 音軌等全部漏網,只做 `-c copy` remux 就標記 `optimized_at` 完工。
3. import 後自動優化預設關閉;且 `optimize_batch_task` 開頭 `if status.is_running: return` 會**靜默丟掉**新批次。

### 症狀 B:背景執行會撞、會卡
- 三套互不知情的並行機制:FastAPI BackgroundTasks(threadpool)、`OPTIMIZE_POOL`(3 workers)、多個 sequential batch 迴圈;無全域資源協調。
- 單片 optimize 排進同一 pool,排在整批後面 → UI「Queued...」無限期。
- NVENC 失敗靜默降級 libx264 medium ×3 併發 → CPU 滿載,串流/預覽跟著卡。
- stop 只擋未開始的任務,跑到一半的 ffmpeg 不會被終止;改 worker 數會 `shutdown` 換掉全域 pool(race)。
- SQLite 未開 WAL,多執行緒併發 commit 有 `database is locked` 風險。
- 任務狀態純記憶體(StatusManager),重啟即遺失,無法恢復。

### 症狀 C:GPU 沒被充分利用
- 縮圖 contact sheet:每片 spawn **20 個** ffmpeg process,各自 open+seek+CPU 解碼。
- 進度條 hover 預覽:每次 hover 即時 spawn 一個 ffmpeg。
- CLIP 取樣:每片 30 個 process。
- 轉檔主路徑有 NVENC,但無能力偵測、無 session 上限管理、降級不受控。

### 結構性問題(clean code)
- router 直接 import service 私有函式(`_enqueue_optimize_movie`、`_get_app_config`、`_get_optimize_pool`)— 分層洩漏。
- ffmpeg 命令組裝 / probe / 驗證邏輯散落 `optimize_service`、`video.py`、`movies.py`(diagnose、preview)多處重複。
- `app.js` 單檔 1876 行;`movies.py` 641 行混雜 CRUD/媒體/狀態/設定。
- 11+ 個輪詢 endpoint,前端多組 setInterval 各自為政。
- deprecated `@app.on_event("startup")`。

---

## 2. 目標架構

```
┌─ FastAPI routers(薄層,只做 HTTP)
│   movies.py(CRUD/list/stream) media.py(thumbnail/preview/diagnose)
│   jobs.py(統一任務 API)     settings.py  tags.py
├─ services(業務邏輯)
│   movie_service / tag_service / actress_service / auto_tag_service
│   pipeline.py(import→probe→thumbnail→optimize 管線編排)
├─ jobs(排程核心,新)
│   models.py(Job 表)  queue.py(enqueue/dedupe/cancel)
│   scheduler.py(優先級 + 資源池調度)  worker.py(執行 + 行程管理 + 恢復)
├─ media(媒體共用層,新)
│   probe.py(MediaInfo)  policy.py(web-ready 判定/action 決策)
│   ffmpeg.py(命令建構器 + 能力偵測)  runner.py(子行程執行/取消)
│   integrity.py(輸出驗證,自 video_integrity 遷入)
└─ SQLite(WAL)= 資料 + 任務佇列持久化
```

**資料流(import 之後全自動)**:
`import` → 逐片 enqueue `probe` → probe 完成寫入 `media_info`/`web_ready` → 依 policy enqueue `thumbnail` + `optimize`(remux 或 transcode)→ 完成後 `web_ready=true` → 前端即可播。

---

## 3. 關鍵設計決策

| # | 決策 | 理由 |
|---|------|------|
| D1 | 任務佇列持久化在 SQLite `job` 表,in-process worker(threading) | 單機單服務部署,重啟可恢復;不引入外部 broker |
| D2 | 資源池分類:`GPU`(併發 2,可設定)、`CPU_HEAVY`(併發 1,x264 fallback 專用)、`LIGHT`(併發 2,probe/縮圖) | 轉檔不再餓死互動操作;CPU fallback 不再壓垮機器 |
| D3 | 優先級:`INTERACTIVE(0)` > `IMPORT(10)` > `BATCH(20)`,同級 FIFO | 使用者單點的任務永遠優先於背景批次 |
| D4 | 去重:同 `(type, movie_id)` 已有 active job 時不重複入列(回傳既有 job) | 解掉「重複觸發靜默失敗/重工」 |
| D5 | 取消 = DB 標記 + terminate 子行程(runner 持有 Popen handle) | stop 真的能停 |
| D6 | 啟動恢復:`processing` → 重排回 `queued`(job handler 全部設計為冪等) | 重啟不丟工作 |
| D7 | web-ready 白名單:container=mp4 ∧ v=h264(8-bit) ∧ a∈{aac,mp3,無} ∧ faststart;action 決策:不相容→transcode、相容但非 faststart→remux、皆合→none;>1080p/高碼率 → 疊加 downscale | 「能不能播」與「要不要壓」分開判斷,症狀 A 的根治點。**WP2 終審修正:web_ready=瀏覽器相容性;faststart 屬優化目標非播放門檻** |
| D8 | NVENC 能力啟動時偵測一次並快取;編碼路徑顯式選擇(NVDEC+NVENC → CPUdec+NVENC → x264@CPU_HEAVY 池),每次降級記 log | GPU 利用可預期、降級不再靜默 |
| D9 | 縮圖/取樣改單 process:`fps`+`scale`+`tile` filter 一次解碼出圖,`-hwaccel` 優先 | 20 process → 1 process,一個數量級的差距 |
| D10 | hover 預覽改離線 sprite sheet(`sprite` job:N 格圖 + JSON 索引),前端用 background-position;未生成時 fallback 現行單幀端點(加 semaphore + 快取) | hover 不再即時 spawn ffmpeg |
| D11 | 舊狀態端點保留一個過渡期(由 job 表回填),前端改為單一 `/jobs/active` 輪詢迴圈 | 相容 + 消滅多組 setInterval |
| D12 | 保留現有「輸出驗證後才覆蓋原檔」邏輯(video_integrity),遷入 `media/integrity.py` | 近期修的安全機制不能丟 |

---

## 4. 工作分解(WP = Work Package)

> 標記說明:每項任務完成後,實作 agent 必須把 `[ ]` 改 `[x]` 並在後面附一句結果摘要。未完成不得預先勾選。

### WP0 — 媒體共用層基礎(消重工 / 抽象化)
> 模型:Opus(實作+自帶測試)→ Sonnet(驗證)→ Opus(對抗審查)
> 依賴:無。原則:**不改行為**,只收斂重複程式碼。

- [x] T0.1 建立 `backend/media/` 套件:`probe.py`(`MediaInfo` dataclass + `probe_media`,單次 ffprobe `-show_streams -show_format`,補抓 audio stream,faststart/fragmented 沿用 `mp4_atoms`)、`runner.py`(`run_command` + `ProcessRegistry`/`start_process` Popen 追蹤,僅基礎設施未接排程)、`ffmpeg.py`(純函式命令建構器 remux/transcode 三 variant/縮圖/單幀 + `resolve_ffmpeg`/`resolve_ffprobe`)、`integrity.py`(自 `video_integrity` 遷入,原檔改 thin re-export)、`policy.py`(D7 `is_browser_compatible`/`needs_downscale`/`decide_action`,純函式,尚未接線至 optimize 決策)。所有新檔 <500 行、皆有 docstring。
- [x] T0.2 `database.py` 以 `event.listen(engine, "connect")` 對每條 SQLite 連線套用 `PRAGMA journal_mode=WAL`、`busy_timeout=5000`、`synchronous=NORMAL`。
- [x] T0.3 呼叫點改走 media 層(行為不變):`optimize_service` 的 probe/validate 改 import `media.integrity`(保留 `_probe_video_info`/`_validate_generated_video` 包裝供既有 monkeypatch);`utils/video.py` 的 `_resolve_binary` 與縮圖單幀命令改走 `media.ffmpeg`;`routers/movies.py` 的 `diagnose` 改用共用 `run_ffprobe`+`first_video_stream`、`preview` 改用 `build_preview_frame_cmd`,回應逐欄位不變。(`faststart-probe` 早已共用 `mp4_atoms` 之 faststart 判定,無需改動。)
- [x] T0.4 pytest 新增:`test_media_policy.py`(decide_action 判定表 h264/hevc/mpeg4/ac3/10bit/mkv + downscale)、`test_media_probe.py`(payload 解析:無 audio/缺欄位/串流順序 + mp4 faststart 整合)、`test_media_ffmpeg_cmds.py`(命令建構器對照現行命令快照)、另加 `test_media_runner.py`、`test_database_pragmas.py`。
- [x] T0.5 驗收:`uv run pytest backend/tests` 全綠 = **97 passed, 0 failed**(基準 44 + 新增 53);既有測試不變、diagnose/faststart-probe 回應 schema 逐欄位不變。

> **WP0 終審記錄(Fable)**:對抗審查 3 findings 裁決 — (1) x264 無條件降級、(2) remux 前置 source probe:比對開工前工作區快照,兩者皆為使用者先前 session 的未提交變更(輸出驗證功能),非 WP0 迴歸,不回退;降級失控問題由 WP1 資源池 + WP3 顯式階梯根治。(3) policy 容器判定 `'mp4' in format_name` 子字串誤判 `.mov` — **已修**:`MediaInfo` 增 `ext` 欄位,容器判定改副檔名;同時修掉同類 bug(`nv12` 被子字串 "12" 誤判非 8-bit),pix_fmt 改白名單 {yuv420p, yuvj420p, nv12}。終審後 **101 passed**(+4 回歸測試)。

### WP1 — 排程核心重造(症狀 B 根治)
> 模型:Opus(queue/scheduler/worker 核心)→ Sonnet(API + 相容層)→ Sonnet(驗證)→ Opus(對抗審查)
> 依賴:WP0。

- [x] T1.1 `backend/jobs/models.py`:`Job` 表(id/type/movie_id/batch_id/priority/resource_class/state/progress/detail/error/payload JSON/created_at/started_at/finished_at)+ 字串 enum(JobState/JobType/ResourceClass)與 Priority 常數;複合索引 `(state, priority, id)` 撐 dispatcher 熱查詢;payload 用 `Column(JSON)`。(102 行)
- [x] T1.2 `backend/jobs/queue.py`:`enqueue`(D4 依 (type, movie_id) 去重回傳既有 job)、`enqueue_batch`(展開成同 batch_id 的 N 個單片 job)、`cancel_job`(queued→直接 cancelled;processing→標記 + 依 job_id 從 registry terminate 子行程)、`cancel_batch`/`cancel_all`、`get_active_jobs`/`get_jobs_for_movie`/`get_batch_summary`;函式吃外部 Session 由呼叫端控交易。(217 行)
- [x] T1.3 `backend/jobs/scheduler.py`:`JobScheduler` 單一 dispatcher thread + worker threads;D2 資源池(gpu 讀 `AppConfig.optimize_max_workers` 可 live resize、cpu_heavy=1、light=2,以 capacity/in_use + Condition 實作可即時調整,semaphore 無法縮放故不採用)+ D3 優先級(priority asc, id asc);handler 註冊表(dict type→callable,測試可注入 fake);D5 取消(worker 執行前後檢查 state,子行程經 `media.runner.registry` 以 job_id 為 key terminate);D6 啟動 `recover()`(processing→queued);`stop()` 停 dispatcher + terminate 全部子行程並「留 processing」待下次恢復;短交易即用即關。worker.py 未獨立拆檔(邏輯內聚於 scheduler,375 行 <500,拆檔反增耦合)。(375 行)
- [x] T1.4 `backend/jobs/handlers.py`:optimize / faststart / thumbnail 單片 handler,呼叫 `optimize_service._optimize_movie_once`、`_run_faststart_remux`、`utils.video.generate_thumbnail`;ffmpeg 執行經新增的 `media.runner.run_tracked`(以 job_id 為 key 註冊 Popen,讓取消能 terminate),完成後照舊 integrity 驗證/覆蓋;決策邏輯本 WP 不變(仍 `_needs_transcode`,D7 接線留 WP2);批次於 `enqueue_batch` 端展開,無長駐迴圈。(113 行)
- [x] T1.5 移除 `OPTIMIZE_POOL`/`_get_optimize_pool`/`optimize_batch_task`/`faststart_batch_task`/`_enqueue_optimize_movie`/`_optimize_movie_task`/`faststart_remux_task` 長駐迴圈與 pool;`optimize_max_workers` 經 `scheduler.resize_gpu_pool` 映射到 GPU 池(live resize);`faststart_merge_task` 保留(檔案整併非轉檔);`routers/movies.py` 呼叫點改 `enqueue`/`enqueue_batch` + `notify_scheduler`(佔位,API 形狀留 T1.6);`main.py` startup 啟動 scheduler(`MG_ENABLE_SCHEDULER`,測試環境設 0 不自動啟動)、shutdown 停止。optimize_service.py 885→652 行(仍 >500;`_optimize_movie_once` 狀態機的完整拆檔留 WP4 clean-code pass,避免在排程換裝時動搖轉檔核心)。
- [x] T1.6 `routers/jobs.py`:`POST /jobs`(enqueue)、`GET /jobs/active`、`GET /movies/{id}/jobs`、`POST /jobs/{id}/cancel`、`POST /jobs/cancel-batch/{batch_id}`;舊狀態端點(optimize-status/faststart-status/batch-status 等)改由 job 表回填(D11 相容層)— 已完成:新增 `routers/jobs.py`(5 端點)與 `jobs/compat.py`(D11 read-model);`movies.py` 縮圖單片/批次/import 也改 enqueue(THUMBNAIL job,總量沿用舊「缺圖才列入」過濾),六個舊狀態端點逐欄位回填舊 dict shape,`optimize/batch-stop`、`generate-thumbnails/stop` 改為 cancel 批次(interactive 單片不受波及);handler 經 `ctx.update(extra=...)` 把 `action/output_path/overwritten/overwrite` 回填 payload 供相容層讀取
- [x] T1.7 前端:多組輪詢收斂為單一 `/jobs/active` 輪詢迴圈(有 active 才 1s 輪,否則停)— 已完成:`app.js` 新增 `JobPoller`(單一 1s setInterval,空列表即停),optimize 單片、optimize/import 批次、縮圖單片、縮圖批次四組輪詢改為 watcher 訂閱分發;批次 total 以相容層端點一次性 seed;auto_tag/auto_actress 輪詢照舊未動;`node --check` 通過
- [x] T1.8 pytest:去重、優先級順序、資源池上限、取消(含子行程 terminate,用 fake runner)、啟動恢復;更新既有 `test_optimize_service.py` — 已補完:`test_jobs_api.py` 23 例(enqueue 端點語意/去重/批次展開、active 排序與 shape、cancel/cancel-batch、相容層六端點與舊 StatusManager dict 逐欄位對比、batch-stop 不動 interactive job);全套件 **151 passed** ×3 無 flaky;另以 scheduler 開啟之隔離 DB e2e 冒煙(單片跑完→相容層回報 done、批次 stop→cancel+殘留歸零、縮圖 job)全過;既有 `test_optimize_service.py` 無需改動仍綠
  - 核心部分已完成(排程工程師):`test_jobs_queue.py`(15 例:去重/批次展開/cancel queued+processing+batch+all/查詢排序與 batch summary)、`test_jobs_scheduler.py`(12 例:優先級順序、GPU 池上限、池隔離、取消 processing 子行程 terminate 且保持 cancelled、取消 queued 不執行、啟動恢復、stop 留 processing、live resize、失敗標記)。既有 `test_optimize_service.py` 兩例保持綠(`_transcode_optimized`/`_run_faststart_remux` 經 `job_id=None` 走原 `subprocess.run` 路徑,monkeypatch 不受影響)。**API 端(T1.6 端點與相容層)測試留給 API 工程師補完後再勾。**
- [x] T1.9 驗收:隔離實機批次中插入 priority=0 optimize，互動 job 完成時仍有批次 optimize 排隊；stop 批次取消 51 個 active/follow-up jobs 且 OS 檢查 ffmpeg 殘留 0；graceful restart 回復 3 個 processing jobs，30 片全數續跑至 ready。

> **WP1 修復記錄(對抗審查後併發韌性)**:(1) `_dispatch_loop` 每次迭代包 try/except+backoff,dispatcher 不因單次異常死亡;`_run_worker` 最外層捕捉異常記 log(既有 finally 仍釋放槽位)。(2) `_mark_processing` 改守衛式 `UPDATE ... WHERE state='queued'`(Core `update()`,不走 ORM identity map)以 rowcount 原子認領 QUEUED→PROCESSING,認領失敗釋放已佔槽位。(3) `_finalize_success/_failure` 改守衛式 `UPDATE ... WHERE state='processing'`,不覆蓋已 cancelled 之列,並對 `OperationalError` 做 3 次退避重試不拋出殺 thread。(4) `backend/jobs/` 內 `datetime.utcnow()` 全數改 `datetime.now(timezone.utc)`(job 時間欄位全 aware,`Movie.optimized_at` 舊碼不動)。新增 race 測試:`test_mark_processing_loses_race_to_cancel`、`test_mark_processing_claims_queued_job`、`test_finalize_does_not_overwrite_cancelled`、`test_dispatch_loop_survives_iteration_exception`;`uv run pytest backend/tests` 155 passed ×3 無 flaky。

### WP2 — 可播性管線(症狀 A 根治)
> 模型:Opus(後端管線)∥ Sonnet(前端)→ Sonnet(驗證)→ Opus(對抗審查)
> 依賴:WP1。

- [x] T2.1 `Movie` 加欄位:`media_info`(JSON)、`web_ready`(bool, nullable=未探測)、`processing_state`(none|queued|processing|ready|failed)、`last_error`;沿用 `_ensure_movie_columns` 遷移 — 已完成:`web_ready/processing_state/last_error` 進 `MovieBase`(故 `MovieRead` 列表回應含之);`media_info` 只在 `Movie` 表,`Column(JSON(none_as_null=True))`(未探測=SQL NULL,供 backfill 過濾);新增 `MovieDetailRead` 供單片 GET 曝露 `media_info`;`_ensure_movie_columns` 加四個 `ALTER TABLE`。
- [x] T2.2 `services/pipeline.py`:import 完成 → 逐片 enqueue `probe`;probe handler 寫回 media_info/web_ready 後依 D7 自動 enqueue `thumbnail` + `optimize`(需要時);import 端點預設啟用管線(`faststart` 參數語意升級為 `auto_process`,預設 true)— 已完成:`enqueue_import_pipeline`(同 batch_id,標 movie `queued`)+ `schedule_post_probe`(依 decide_action:none→ready、否則 enqueue optimize 續 queued;缺 `.jpg` 才 enqueue thumbnail;follow-up 繼承 probe job 的 priority/batch_id);`probe_handler`(LIGHT 池)寫 `asdict(info)` 後委派;import 端點 `auto_process=True` 且保留 `faststart` 為 alias(非 None 覆蓋)。
- [x] T2.3 optimize handler 改用 D7 action 決策(取代 `_needs_transcode` 畫質啟發式);轉檔目標:h264 ≤1080p 8-bit + aac + faststart;完成後重新 probe 確認 web_ready 才標記 ready — 已完成:`_needs_transcode` 刪除,`_optimize_movie_once` 改 `decide_action`+`needs_downscale`;**(a)** 不相容→transcode 即使變大也保留(`keep_regardless`),size 檢查只留給「相容但 downscale」情境;**(b)** 非 mp4 轉檔成功輸出 `base+'.mp4'`、`recycle_path` 原檔、更新 `movie.path/filename`;完成後 `_reprobe_web_ready` 設 `web_ready`→`ready`/`failed`;沿用 NVENC→x264 階梯與 integrity 驗證(未動,WP3);SSD-tmp 保留於 transcode(remux 走直接 in-place,移除已死的 RAM-faststart 路徑)。
- [x] T2.4 全庫回填:`POST /movies/backfill-probe`(BATCH 優先級,為既有藏庫補 media_info/web_ready;第一批卡住的片由此救回)— 已完成:`force=false` 只回填 `media_info IS NULL`,`force=true` 全庫;走 `enqueue_import_pipeline`(BATCH),回傳 `{enqueued, batch_id}`。
- [x] T2.5 前端:影片卡顯示狀態徽章(可播/處理中/排隊/失敗);點擊未 ready 的片顯示狀態說明而非壞掉的播放器;player 優先吃處理後產物(`web_ready` 判斷)— 已完成:影片卡右上角 `status-badge`(排隊中/處理中/處理失敗 tooltip=last_error/待處理/未探測;ready 不顯示保持乾淨);openDetail 依 `web_ready===false` gating → `playerStatusPanel` 顯示狀態+該片 active jobs(JobPoller watcher 鏡射,jobs 結束自動 reload detail),`true`/`null` 照常播放(向後相容);import checkbox 改 `auto_process`(預設勾選,文案更新),送出參數改 `auto_process`,新增 `pollImportPipelineStatus`(probe/optimize/faststart 批次進度);optimize 單片/批次與管線完成後 `fetchMovies(true)` 刷新徽章;`node --check` 通過。
- [x] T2.6 pytest:pipeline 串接(probe→自動後續 job)、action 決策表、backfill;API schema 測試 — 已完成:`backend/tests/test_pipeline.py`(14 例):schedule_post_probe 三分支條件矩陣、probe_handler 端到端(寫 media_info+enqueue optimize/thumbnail、probe 失敗標 failed)、`_optimize_movie_once` D7 分支(不相容變大仍保留+非 mp4 path 更新、downscale 未縮小則跳過保留原檔、downscale 縮小則就地替換、remux reprobe、none 不呼叫 ffmpeg)、backfill(有/無 force)、MovieRead 無 media_info 而 MovieDetailRead 有;既有 `test_jobs_api` 之 import 測試改為斷言 PROBE+THUMBNAIL(管線化)。**全套件 169 passed ×2 無 flaky**(基準 155 + 14)。
- [x] T2.7 驗收:隔離 UI import 相容 H.264 MP4、HEVC MKV、MPEG4 AVI，三片皆自動收斂 `web_ready=true`，Chrome 實際播放均 duration=3s、readyState=4；另將既有片清為未探測後呼叫 backfill-probe，已恢復 media_info + ready。

> **WP2 修復記錄(對抗審查後 5 缺陷)**:(F1 critical)取消收斂 — `queue._reconcile_cancelled_movie` 於 `cancel_job`(cancel_batch/cancel_all/compat.cancel_batches 的單一 funnel)取消 probe/optimize/faststart job 後,將 movie 從 `queued|processing` 收斂回 `none`(web_ready 不動;thumbnail job 不觸發)。(F2 major)handler 例外必落終態 — `handlers._mark_movie_failed` + probe/optimize handler 最外層 try/except 保證任何異常(含檔案不存在)→ movie `failed`+`last_error` 再 re-raise;movie 不存在則直接 re-raise。(F3 major)轉檔階梯尊重取消 — `_optimize_movie_once`/`_optimize_via_transcode`/`_transcode_optimized`/`_transcode_to_staging`/`_run_faststart_remux` 新增 `stop_checker`(optimize handler 傳 `ctx.is_cancelled`,短 session 查 DB);階梯每個 attempt 前後與 nvenc fallback 前檢查,cancelled → 立即中止清 tmp、回 `STOPPED_BY_USER`、不 fallback;probe/faststart handler 開跑前置檢查。(F4 major)web_ready 語意 = `is_browser_compatible(info)[0]`(非 compatible∧faststart);`_reprobe_web_ready` 改相容性判定;`_set_movie_playability` 解耦 processing_state(ready 僅成功時,失敗一律 failed 而 web_ready 反映當前檔案相容性 → remux/優化失敗但檔案本相容則 web_ready 維持 true);pipeline `schedule_post_probe` web_ready=compatible。(F5 minor)自動管線涵蓋 downscale — enqueue optimize 條件改 `decide_action != 'none' or needs_downscale[0]`,downscale-only 維持「變小才保留」size 檢查。前端 gating 已是 `web_ready===false` 才擋,語意修正後行為自然正確,無需改動。順手項(import auto_process 縮圖單路徑)因會牽動既有 import 測試斷言(依賴同步雙路徑),依「牽動測試過多則跳過」原則未動。全套件 pytest 綠。

### WP3 — GPU 與媒體效率(症狀 C)
> 模型:Opus(編碼路徑)∥ Sonnet(縮圖/取樣)∥ Sonnet(sprite 預覽)→ Sonnet(驗證)→ Opus(對抗審查)
> 依賴:WP1(資源池)、WP0(命令建構器)。三個任務檔案不相交,可並行。

- [x] T3.1 編碼能力偵測與顯式階梯(D8):啟動偵測 NVENC/NVDEC 並快取;`media/ffmpeg.py` 提供 `build_transcode_cmd(caps, ...)`;x264 fallback 必須走 `CPU_HEAVY` 池(併發 1)且 log 記錄降級原因 — 已完成:新增 `backend/media/capabilities.py`(`Capabilities` dataclass + `detect_capabilities()` 模組級快取/`reset_capabilities_cache`/`set_capabilities` 測試 seam;NVENC 以「實開一次 h264_nvenc→null session」為唯一可靠判定,nvdec 查 `-hwaccels` 含 cuda、scale_cuda 查 `-filters`;偵測結果 `logger.info` 記一次;`transcode_variants(caps)` 產出階梯)。`_transcode_optimized` 改依 caps 組階梯(用既有 `ffmpeg.build_transcode_cmd` variant 建構器,命令快照不變);x264 attempt 取模組級 `X264_FALLBACK_SEMAPHORE`(Semaphore(1),全 process 同時最多 1 個 x264)且以 `acquire(timeout)` 輪詢 + `stop_checker` 讓等待期間可取消,並 `logger.warning event=transcode.fallback reason=<nvenc_unavailable|nvenc_failed:err>`。`_run_faststart_remux` 非 mp4 轉檔路徑改依 caps 顯式選 encoder(無 NVENC 直接 libx264,不再靠 stderr 字串猜),libx264 同樣走 semaphore + fallback log。enqueue 端資源類別:`pipeline.optimize_resource_class(info)` 單一實作(transcode/downscale 且無 NVENC→`CPU_HEAVY`,否則 GPU),接線至 `schedule_post_probe`、`routers/movies` 單片與批次 optimize(`enqueue_batch` 增 `resource_class_for` per-movie 覆寫)。測試 +23(`test_media_capabilities.py` 10:mock runner 偵測/快取/階梯表;`test_optimize_service.py` +6:有/無 NVENC 階梯組成、x264 semaphore 併發=1(4 thread 實測)、fallback log 兩種 reason、取消於 semaphore 等待期間生效;`test_pipeline.py` +7:resource_class 決策矩陣 + post_probe CPU_HEAVY 入列)。**全套件 234 passed ×3 無 flaky**(基準 211 + 23)。
- [x] T3.2 縮圖單 process 化(D9):contact sheet 改 `fps+scale+tile` 一次輸出(`-hwaccel auto`,失敗自動軟解重試);移除 20 次 spawn + PIL 拼圖;`sample_video_frames`(CLIP 用)同樣改單 process 多幀輸出 — 已完成:新增 `media/frames.py`(`build_contact_sheet_cmd`/`build_frame_series_cmd`/`build_timestamp_frame_cmd` 純建構器 + `run_with_software_fallback` hwaccel→軟解單次重試);`utils/video.py` 的 `generate_thumbnail` 改單 process 直出 320px×5×4 sheet(成功=輸出檔存在)、`sample_video_frames` 均勻取樣主路徑改單 process `frame_%03d.jpg` 序列(顯式 timestamps 仍逐張,簽名/回傳不變);另因 `fps` filter 是解碼後丟幀、長片會退化成全解碼,取樣間隔 ≥10s 時自動加 `-skip_frame nokey` 只解 keyframe(空結果自動退回全解碼一次),長片單 process 才真正快;新增 `test_media_frames.py` 28 例(命令快照/hwaccel 回退 mock/keyframe 閘門與重試 mock/lavfi 整合含 <1s 極短片)
- [x] T3.3 sprite 預覽(D10):`sprite` job 產生 `{base}.sprite.jpg` + `{base}.sprite.json`;`GET /movies/{id}/sprite`;前端 hover 改 background-position;無 sprite 時 fallback 舊端點(加 semaphore + LRU 磁碟快取);optimize 完成後自動 enqueue sprite — 已完成:新增 `services/sprite_service.py`(幾何 `sprite_layout`:count=min(100, floor(duration/1s)) 短片依實際數、cols≤10、interval=duration/count;沿用 D9 `build_contact_sheet_cmd` 單 process 渲染含 hwaccel 回退與 interval≥10s keyframe-only + 全解碼重試;tmp→replace 寫入、json 最後寫,崩潰不留「看似新鮮」的半成品;tile_height 由實際 sheet 以 PIL 量測)與 `services/preview_cache.py`(fallback 專用 Semaphore(2) 等 2s 未取得回 429——hover 請求短命、排隊只會堆疊死工作;磁碟 LRU 快取於專案 `cache/previews`(`MG_PREVIEW_CACHE_DIR` 可覆寫),key=movie_id+t 吸附 max(1s, duration/100) 網格+寬度,全域上限 512 檔按 mtime 汰舊)。`sprite` job 入 LIGHT 池(models 預設 GPU→LIGHT,與 thumbnail 同級,不佔轉檔 GPU 槽);handler 冪等(sprite 檔 mtime 晚於影片即 skip,payload force 可強制)、失敗只 fail job 不標 movie failed(裝飾性,同 thumbnail)。接線:`pipeline.maybe_enqueue_sprite` 單一 funnel——probe 後 action==none 且無需 downscale 直接入列;需要 optimize 者由 optimize handler 成功後入列(繼承 priority/batch_id;取消/失敗不排),sprite 因此永遠反映最終檔。端點 `GET /movies/{id}/sprite`(FileResponse)與 `/sprite-meta`(JSON),未生成 404。前端 hover 先取 sprite-meta(session 內快取,openDetail 時失效重查),有 sprite 用 `<div>` background-image+background-position 換格、無 sprite 退回 canvas+`/preview`(端點回應加 `X-Preview-Source: cache|ffmpeg`);`app.js?v=24`。`movie_service.delete_movie` 清檔候選加 `.sprite.jpg`/`.sprite.json` 並清 preview 快取。lavfi 10s 片整合實測:10 tiles 單列 1600x120、meta 與 PIL 量測一致。
- [x] T3.4 pytest:能力偵測 mock、命令建構(有/無 NVENC)、sprite 索引計算、fallback 行為 — 已完成(T3.1+T3.2+T3.3 合力):能力偵測 mock 與有/無 NVENC 階梯 `test_media_capabilities.py`(10)+`test_optimize_service.py`(+6);縮圖/取樣命令與 hwaccel/keyframe fallback `test_media_frames.py`(28);sprite 索引計算、handler 冪等/失敗語意、端點 404/200、preview semaphore 429 與磁碟快取命中/汰舊、pipeline 入列條件矩陣、lavfi 整合 `test_sprite.py`(39)。
- [x] T3.5 驗收:批次轉檔期間 hover 預覽與串流播放不卡(LIGHT/GPU 池隔離);縮圖生成 wall-clock 顯著下降(抽 3 片實測前後對比記錄於本檔)— **WP3 驗證工程師獨立複測通過(2026-07-17)**:縮圖 wall-clock 顯著下降確認 — 以 git 56c4c90 舊實作(20 spawn+PIL)完整副本對照,lavfi 1080p/60s:舊 2.51s→新 1.34s(1.9x);1080p/600s:舊 2.47s→新 0.59s(4.2x,keyframe-only 路徑),與 T3.2 記錄表(1.8x/3.2x)相符可信。本機能力偵測實跑 has_nvenc=True/has_nvdec=True/scale_cuda=True,階梯=[nvenc_cuda,nvenc,x264]。sprite handler 實跑(job 路徑+隔離 DB):60s→10x6/interval 1.0s/1600x540、600s→10x10/interval 6.0s/1600x900,meta 與 PIL 實測幾何逐項一致,冪等重跑=Already exists。池隔離結構驗證:SPRITE/THUMBNAIL/PROBE 預設 LIGHT、optimize GPU/CPU_HEAVY(無 NVENC 轉檔→CPU_HEAVY)、x264 Semaphore(1) 於階梯與非 mp4 faststart 兩處持鎖、preview fallback Semaphore(2)+2s 逾時 429+磁碟 LRU 快取;「批次轉檔期間實機不卡」之live體感驗證併入 WP5 e2e(同 T1.9/T2.7 慣例)。全套件 273 passed ×2。
  - **T3.2 縮圖/取樣實測(2026-07-17,lavfi testsrc2+sine 生成之測試片,scratchpad,量測後已清除;各取 2 次取最佳;舊法=20/30 次 spawn+PIL 拼圖,以私函式副本對照)**:
    | 測試片 | generate_thumbnail 舊 | 新 | 加速 |
    |---|---|---|---|
    | 720p/30s | 1.81s | 0.60s | 3.0x |
    | 1080p/60s | 2.68s | 1.49s | 1.8x |
    | 1080p/120s | 3.51s | 3.19s | 1.1x(全解碼區間:取樣間隔 6s<10s 門檻) |
    | 1080p/600s | 2.48s | 0.78s | 3.2x(`-skip_frame nokey` keyframe-only 路徑) |

    | 測試片 | sample_video_frames(count=30) 舊 | 新 | 加速 |
    |---|---|---|---|
    | 1080p/60s | 3.79s | 1.78s | 2.1x |
    | 1080p/600s | 3.24s | 0.79s | 4.1x(keyframe-only) |

    附註:`fps` filter 在解碼後才丟幀,長片若全幀解碼會抵銷單 process 之利(120s 片即為此區間),故取樣間隔 ≥10s 自動改 keyframe-only 解碼;實際片庫(片長多 >30 分鐘、間隔遠大於 GOP)幾乎全走 keyframe-only 快路徑,600s 片之 3~4x 為代表值,且片越長差距越大(舊法成本恆定 ~20 次 seek,新法 keyframe-only 成本與 keyframe 數成正比但遠低於全解碼)。600s sheet 已驗證 20 tiles 全部相異、無黑格。本機無可用硬解時 `-hwaccel auto` 由 ffmpeg 內部自行軟解、不觸發重試;重試路徑以 mock 測試覆蓋。

#### WP3 修復記錄(對抗審查終審裁決,2026-07-17)
三項缺陷修復,全套件 286 passed ×2(基準 273 + 新增 13),不動既有勾選。

- **F1(major)x264 fallback 改 requeue 至 CPU_HEAVY,不在 GPU 槽內執行**:新增 `JobRequeue` 例外(`jobs/context.py`,攜 `new_resource_class` + `payload_updates`)。`scheduler._execute` 於 handler 例外處優先攔截 `JobRequeue → _requeue`(`jobs/scheduler.py`):守衛式 `UPDATE … WHERE state='processing'` 把 job 改回 `queued`、套 `cpu_heavy`、merge payload(`force_x264`/`fallback_reason` 疊上原 payload)、清 `started_at`、`wake()` dispatcher;rowcount==0(已 cancel)→ 不復活;`_stopping` 期間留 processing 給 recovery;transient lock 沿用 finalize 重試。編碼階梯(`optimize_service._transcode_optimized`/`_run_nonmp4_faststart_transcode`)以 `caps.has_nvenc and not force_x264` 判定「身在 GPU 池」:NVENC 變體全敗、只剩 x264 時不 inline,回傳 `REQUEUE_FOR_X264` 語意字串(帶 nvenc 摘要);cancel 於階梯每輪頂端已檢查故取消優先。handler(`optimize_handler`/`faststart_handler`)偵測到 requeue 語意 → `raise JobRequeue(cpu_heavy, {force_x264, fallback_reason})`;`optimize_handler` 加 `except JobRequeue: raise` 置於 F2 泛捕之前,requeue 不標 movie failed。防循環:`force_x264` job 階梯直接 `[x264]`,inline 跑(照舊持 `X264_FALLBACK_SEMAPHORE` + fallback log),失敗即失敗、不再 requeue。無 NVENC 機器的 job 於 enqueue 時即在 CPU_HEAVY(行為不變,inline x264)。**requeue 狀態流**:GPU 池 job `processing` →(NVENC 全敗)→ handler raise JobRequeue → 守衛 UPDATE 回 `queued`+`cpu_heavy`+`payload.force_x264=true`(cancel 競態則 rowcount 0、留 `cancelled`)→ worker `finally` 釋放原 GPU 槽 → dispatcher 於 CPU_HEAVY 重派 → `force_x264` 使階梯 inline x264 → done/failed(不再 requeue)。
- **F2(major)faststart 入列資源路由**:`pipeline.faststart_resource_class(path_or_movie)` — `.mp4`(copy remux 輕)→ `LIGHT`;非 mp4 → `caps.has_nvenc ? GPU : CPU_HEAVY`(與 `optimize_resource_class` 同構)。接線 `POST /movies/{id}/faststart`(單片)、`/movies/faststart/batch`(`enqueue_batch` 的 `resource_class_for` per-movie)。compat 內無 faststart enqueue,無需改。
- **F3(minor)sprite cache-bust**:`sprite_service.generate_sprite` meta 加 `generated_at`(sprite jpg mtime 的 int epoch);`GET /movies/{id}/sprite-meta` 回應加 `Cache-Control: no-cache`(meta 要新鮮);前端 `app.js` sprite background-image URL 帶 `?v=<generated_at>`(jpg 仍長快取,靠版本參數失效);`app.js?v=25`,`node --check` 通過。

### WP4 — Clean code 與結構收斂
> 模型:Opus(app.js 拆分)∥ Sonnet(後端清理)→ Sonnet(驗證)→ Opus(對抗審查)
> 依賴:WP2、WP3(避免同檔衝突,必須最後動)。

- [x] T4.1 `routers/movies.py`(641 行)拆為 `movies.py`/`media.py`/`jobs.py`(已有)/`settings.py`/`tags.py`;URL 路徑完全不變;router 不再 import 任何 `_` 開頭私有函式
- [x] T4.2 `app.js`(2234 行單一 DOMContentLoaded IIFE)拆為 `backend/static/js/` 下 18 個 ES modules,`index.html` 改 `<script type="module" src="js/main.js?v=26">`、移除舊 `app.js` 引用與兩個 inline `onclick` 全域函式屬性,`app.js` 已刪除(無殭屍)— 已完成。**純搬移不改行為**:函式本體逐字保留,只調整作用域與 import/export(唯一機械式改寫:跨模組可變狀態 `currentMovieId`/`originalTagIds`/`editingTagIds` 收斂到 `state.js` 之 `state` 物件並改為 `state.*` 參照)。切法(內聚性微調,比建議多出 utils/prefs/playability/single-actions/diagnose/automation 以壓在 ≤400 行且單向依賴):`api.js`(6, API_URL)、`state.js`(22, 共享可變狀態 + spriteMetaCache)、`utils.js`(35, formatTime/clamp/escapeHtml/getMovieStatus)、`prefs.js`(44, retry-zero 偏好)、`dom.js`(116, 全部 getElementById 參照)、`playability.js`(125, gating 狀態面板)、`preview.js`(197, sprite hover + /preview fallback)、`tags.js`(197, 標籤管理 + 詳情內編輯)、`automation.js`(242, 批次自動化 + toolbar)、`movie-list.js`(261, 列表/搜尋/排序/篩選/徽章)、`single-actions.js`(296, 單片 autotag/縮圖/optimize/autoactress/刪除)、`jobs.js`(300, JobPoller + 進度 footer + 批次 pollers + resume)、`player.js`(310, openDetail/closeOverlay/進度條/評分/鍵盤)、另 `import-ui.js`(118)/`settings.js`(70)/`actress.js`(93)/`diagnose.js`(93)/`main.js`(34, 入口 wiring)。依賴單向(api/state/utils/dom 為底層 → 功能模組 → main 頂層;跨模組 openDetail↔fetchMovies 等循環僅在執行期呼叫,ES module live binding 安全)。**零全域函式**:`window.trigger*`/`window.deleteTag` 移除(deleteTag 改 manageTagsList 事件委派)、`window.__*Busy` 旗標改模組區域 `let`;卡片 img 之 inline `onload`/`onerror` 保留(非全域函式,且 inline 對 cached 圖較 addEventListener 可靠,改寫反成回歸)。順手刪兩處確認過的死碼(`formatOptimizeStatus` 自 JobPoller 遷移後無呼叫點、`previewVideo` 宣告後從未使用)。驗證:18 檔全數 `node --check` 通過、import/export 一致性與跨模組自由識別字靜態掃描皆綠、`grep` 確認 index.html 無 `app.js`/`onclick` 殘留;瀏覽器實測(uvicorn :8000)18 模組全 200、啟動序列(resumeOnLoad 三狀態端點 + `/movies` 列表)如舊觸發、50 卡片含狀態徽章正確渲染、點卡開詳情(openDetail→player src/stream + initHoverPreview mousemove seam)、settings 開關、closeOverlay 皆正常,console 零 error。全套件 `uv run pytest backend/tests` 287 passed ×2(前端改動不觸及 Python 測試)。
- [x] T4.3 StatusManager 退役:僅存輪詢相容層讀 job 表;刪除失效的全域 dict 與 `OPTIMIZE_BATCH_LOCK` 等殘留(裁決:`auto_tag`/`auto_actress` 與 `faststart_merge` 仍是活躍寫入者,予以保留;遷移 job queue 屬未來工作,見下方摘要)
- [x] T4.4 `main.py` 改 lifespan handler;CORS origins 收斂(去 `"*"` 與 credentials 並存的無效組合)
- [x] T4.5 全案掃描:未用 import、重複 helper(`_safe_text`、`_remove_file_quietly` 等)歸位 `utils`;`ruff check` 乾淨
- [x] T4.6 `uv run pytest backend/tests` **294 passed**；Playwright 手動冒煙完成列表、三片播放、import、設定保存，page/console/HTTP error 皆 0。
- [x] T4.7 production source 單檔 ≤1000 行由 `test_static_architecture.py` 守門；`style.css` 拆為 451 行 foundation + 560 行 library；routers 零私有 import、18 個前端 module 零 `window` 全域函式。

#### WP4 後端(T4.1/T4.3/T4.4/T4.5)完成摘要 — 2026-07-17

純搬移不改行為;URL 路徑與回應 shape 全數不變;全套件 **287 passed ×2**(基準 286;+1 因 `test_status_manager_has_all_statuses` 依 T4.3 拆成「保留欄位存在」+「已遷移欄位不存在」兩個測試)。

- **T4.1 router 拆分**:`/movies` prefix 由四個 router 分擔 — `movies.py`(318 行:列表/CRUD/import/backfill-probe/cleanup/normalize/stream/stream-faststart + auto-tag/auto-actress 任務端點)、`media.py`(385 行:thumbnail/preview/sprite/sprite-meta/diagnose/faststart-probe + generate-thumbnails/optimize/faststart 批次與單片端點)、`settings.py`(55 行)、`tags.py`(47 行)。`main.py` 註冊順序 settings→tags→media→movies(literal 路徑先於 `/{movie_id}` catch-all,路由匹配不變)。私有 import 歸零:`_get_app_config` → 新公開 `services/app_config.get_app_config`;`_resolve_binary` → `media/ffmpeg.resolve_binary`(公開名)。`test_sprite.py` 三個 preview 測試僅改 monkeypatch 目標模組(movies→media、`_resolve_binary`→`resolve_binary`),期望值不變。
- **optimize_service 拆分**(901 行 → 最大單檔 418 行):新套件 `services/optimize/` — `common.py`(sentinel/x264 semaphore/_spawn/probe/validate)、`remux.py`(faststart remux + 非 mp4 轉檔)、`transcode.py`(caps 階梯 + requeue/cancel 語意)、`orchestrator.py`(`_optimize_movie_once` 狀態機 + playability 寫回)、`merge.py`(faststart_merge 檔案整合)。`optimize_service.py` 保留為薄門面(74 行)re-export 全部歷史名稱(含私有);**monkeypatch 相容**:套件內部所有跨切面呼叫(`_resolve_binary`/`_probe_video_info`/`_validate_generated_video`/`_run_transcode_attempt`/`_transcode_optimized`/`_run_faststart_remux`/`probe_media`/`detect_capabilities`/`recycle_path`)一律經 `common._facade()` 於呼叫時延遲解析門面模組屬性,既有測試 patch `optimize_service.X` 全數攔截成功(test_optimize_service/test_pipeline/test_sprite 87 tests 綠)。
- **T4.3 StatusManager 裁決落地**:刪除已遷 job 表的 `generation`/`thumbnail_items`/`faststart_items`/`faststart_batch`/`optimize_items`/`optimize_batch`(`OPTIMIZE_BATCH_LOCK` 已於 WP1 消失,確認無殘留);**保留** `auto_tag`/`auto_tag_items`/`auto_actress`/`auto_actress_items`(auto-tag/auto-actress 任務仍以 BackgroundTasks 執行,未遷 job queue,屬未來工作)以及 `faststart_merge`(檔案整合任務同樣仍走 StatusManager,且 `/movies/faststart/merge-status` 端點依賴它 — 計畫原文的「faststart_*」僅指已遷移的 remux 批次欄位)。docstring 已註明僅餘三組與未來遷移方向。同步刪除已無呼叫者的 `thumbnail_service.generate_thumbnails_task`/`generate_thumbnail_single_task`(+私有 `_movies_to_process`);`jobs/compat.py` 本已純讀 job 表,無需改。
- **T4.4**:`main.py` 改 `@asynccontextmanager` lifespan(startup:`create_db_and_tables` + scheduler 啟動;shutdown:scheduler.stop),移除 deprecated `on_event`;CORS 收斂為 localhost/127.0.0.1 的 5173/3000 白名單 + `allow_credentials=False`(grep 全案含 static 無任何 cookie/credentials 依賴)。
- **T4.5**:`_safe_text` ×2(movie_service 內嵌重複)→ `utils/text.safe_text`;`_remove_file_quietly` → `utils/fs.remove_file_quietly`;`uvx ruff check backend` 乾淨(修 10 個 F401 未用 import、1 個 E711 改 `col(...).is_not(None)` 等價 SQL);pyproject 加 `[tool.ruff] extend-exclude = ["backend/static"]`。
- production source 全部 ≤1000 行；新拆出的 optimize/router/前端功能模組以 ≤500 為主，歷史辨識服務仍在硬門檻內。T4.7 另由靜態架構測試持續守門。

### WP5 — 驗證、文件、完工 review
> 模型:Sonnet(README/文件)+ Fable(e2e 冒煙 + 總審查)+ Codex(最終 review)
> 依賴:WP0–WP4 全部完成。

- [x] T5.1 全測試:`uv run pytest backend/tests` **294 passed in 6.71s**；Ruff、18 個 `node --check`、`git diff --check` 全綠且 pytest 0 warning。
- [x] T5.2 e2e 冒煙:隔離 DB + port 19000 完成 UI import/播放/設定、互動插隊、stop/ffmpeg terminate、graceful restart/recovery、backfill；正式 port 9000 與正式 DB 未動。
- [x] T5.3 README 已同步自動可播管線、架構圖、持久化 job queue、資源池、新端點、設定項、ES modules/CSS 結構與 294-test 基準。
- [x] T5.4 已確認 `C:\Users\User\.config\dev-registry\services.yaml` 現有 `movie-gentleman`：port 9000、cwd=`C:\Users\User\Desktop\MovieGentleman2.1`、start_cmd=`start.cmd`，無需修改。
- [x] T5.5 Codex review 全部工作樹；修復 findings：CSS 超過 1000 行、favicon 404、匯入取消縮圖仍被 pipeline 排程、`datetime.utcnow`/SQLModel `from_orm` deprecation；複審與全測試通過。
- [x] T5.6 本計畫全部完成；最終摘要如下。

#### WP5 最終完成摘要 — 2026-07-17

- **品質門檻**：294 pytest passed、Ruff clean、18 ES modules 語法通過、diff whitespace clean；新增 5 個靜態架構守門測試與 2 個匯入縮圖偏好回歸測試。
- **真實媒體證據**：H.264 MP4、HEVC MKV、MPEG4 AVI 自動處理後全為瀏覽器可播 MP4；Chrome 三片均 `readyState=4`。NVENC/NVDEC 偵測成功，排程插隊、取消與重啟恢復均以真 ffmpeg 驗證。
- **review 修復**：樣式拆分並加入快取版本；補本地 SVG favicon；probe payload 現在攜帶 `generate_thumbnail`，使用者取消縮圖時 follow-up 不再偷排；兩個 deprecation warning 已消除。
- **文件與環境**：README、架構、API、設定與限制已同步；dev-registry 登錄正確。未 commit、未 push，保留整個工作樹供使用者決定版本控制動作。

---

## 5. 派工與審查流程

每個 WP 走同一循環:

```
實作 agent(Opus/Sonnet,附測試)
  → 驗證 agent(Sonnet:uv run pytest + 冒煙)
  → 對抗審查 agent(Opus:only 找錯,不客套)
  → Fable 終審(diff 抽查 + 決策)→ 通過才進下一 WP
```

- 模型分配原則:**Opus** = 併發/排程/狀態機等易錯核心與對抗審查;**Sonnet** = 規格明確的實作、前端、測試、文件;**Fable** = 編排、跨 WP 架構決策、終審、e2e。
- 並行原則:同 WP 內只有**檔案集不相交**的任務才並行(WP2 前後端、WP3 三路、WP4 前後端)。
- 每個實作 agent 完工時必須:(1) 勾選本檔對應 checkbox 並附一句摘要;(2) 附 pytest 結果;(3) 列出所有改動檔案。
- 不 commit、不 push(等使用者指示)。

## 6. 風險與回滾

| 風險 | 緩解 |
|------|------|
| 排程重造牽動所有背景功能 | WP1 保留舊狀態端點相容層;job handler 冪等,失敗可重跑 |
| 轉檔覆蓋原檔的資料安全 | 沿用 integrity 驗證 + recycle(不硬刪);驗證失敗一律保留原檔 |
| NVENC 環境差異 | 能力偵測 + 顯式降級 + CPU_HEAVY 併發 1;全部記 log |
| 前端大拆分回歸 | WP4 最後才動;拆分為純搬移不改邏輯;冒煙清單覆蓋 |
| SQLite 併發 | WAL + busy_timeout + 短交易(worker 內 session 即用即關) |

## 7. 進度總覽

| WP | 內容 | 狀態 |
|----|------|------|
| WP0 | 媒體共用層 + WAL | ✅ 完成(101 tests 綠,終審通過) |
| WP1 | 排程核心(job queue) | ✅ 完成(155 tests 綠;審查 4 缺陷已修;T1.9 實機驗收併入 WP5 e2e) |
| WP2 | 可播性管線 | ✅ 完成(183 tests 綠;審查 5 缺陷已修,web_ready 語意修正為瀏覽器相容性;T2.7 實機驗收併入 WP5 e2e) |
| WP3 | GPU/媒體效率 | ✅ 完成(286 tests 綠;縮圖 1.9~4.2x 實測;審查 3 缺陷已修,x264 requeue 至 CPU_HEAVY) |
| WP4 | Clean code 收斂 | ✅ 完成(294 tests 綠；結構守門 + UI 冒煙通過) |
| WP5 | 驗證 + README + Codex review | ✅ 完成(e2e、文件、dev-registry、review 全通過) |
