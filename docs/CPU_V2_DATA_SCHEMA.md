# CPU Video Compression V2 Data Schema

## 原始資料目錄

```text
runs/<RUN>/
  run_config.json                 # 凍結協議／source/asset hashes，僅內部保存
  environment.json                # CPU/軟體／機器資料，僅內部保存
  preflight/discovery.{json,txt}   # 新版節點 discovery，僅內部保存
  collector_state.json            # 新版監控狀態，不是研究 feature
  collection_summary.json         # 每 Cell 驗收結果，僅內部保存
  <WORKLOAD_ID>/
    G01/ G02/ G03/                 # 三次未 profiling Ground Truth
    D01/                          # 一次正式短觀測
    D01.failed_<timestamp>/       # 保留失敗嘗試，不能當成正式樣本
  protocol_amendments/             # 歷史遷移／conditional 決策（若有）
```

G、D 都保留 `cell.json`、`summary.json`、`acceptance.json`、`launcher.json`、`launcher.log`、`ffmpeg.log`、`audit_progress.txt`。D 另保留 `profile.nsys-rep`、`profile.sqlite`、`pmu_inventory.json`、`process_metrics.csv`、`node_metrics.jsonl`、`netdata.json`（停用 Netdata 時可無）。新版 Cell 額外有 `worker_state.json`，舊版原始資料不補寫。

`run_config.json` 記錄主機、Collector SHA256、manifest SHA256、CPUSET、event selectors/API、observation seconds、repeats、seed、Nsight 路徑、Netdata endpoint；新版增加 Launcher／共用程式雜湊、300 秒 grace、Nsight version。resume 需完整相等，phase/only 不屬 config。final 保留原始 config 並由 `integration_manifest.json` 記錄三組 Recovery D01 與 Recovery config；**不可用 final config 推斷所有 D 都來自原 Collector，也不可續寫 final**。

## Cell JSON 與時鐘

`cell.json`：workload manifest row、expected_cpus、mode（G/D）、repeat。`summary.json`：原始 FFmpeg returncode/status、pid、command、start/end Unix ns、start/end monotonic ns、wall_s、frames audit、CPU child rusage、RSS、clock ticks、stop_request_elapsed_ns、forced_kill、before/after cgroup、core_limit_check。`acceptance.json` 的 returncode 是外層 Launcher 結果，與 summary 的 FFmpeg returncode 是不同層次，不能互相覆寫。

`stop_request_elapsed_ns` 有值時，feature cutoff 就是 stop request；否則 cutoff=end_monotonic-start_monotonic。D 的 wall_s 可能遠大於 35 秒，因為包含 Flush；不是 label。`worker_state.json` 的 stage/PID/stop 與 `collector_state.json` 僅供即時監控，不作模型輸入。

SQLite 使用：

| Table | 欄位／用途 |
|---|---|
| TARGET_INFO_SESSION_START_TIME | utcEpochNs、systemClockNs |
| TARGET_INFO_PERF_METRIC | id → 七項語意名稱 |
| TARGET_INFO_COMPONENT | componentId → Core instance/logical CPU |
| PERF_EVENT_SOC_OR_CPU_RAW_EVENT | start、end、componentId、eventId、count |
| DIAGNOSTIC_EVENT | severity、text，保留診斷 |

時間對齊：UTC offset=`worker.start_unix_ns - session.utcEpochNs`；monotonic offset=`worker.start_monotonic_ns - session.systemClockNs`。兩者差超過 20 ms 即拒絕。PMU interval 相對時間為 `[start-offset,end-offset)`。保留原 SQLite 中的 scheduling／Nsight 其他 tables，未把其缺失轉為零。

## PMU 特徵語意

| Nsight 語意名 | 輸出 key |
|---|---|
| Reference Cycles | ref_cycles |
| CPU Cycles | cycles |
| Instructions Retired | instructions |
| Cache Misses | cache_misses |
| Cache References | cache_refs |
| Branch Misses | branch_misses |
| Branch Instructions | branches |

事件 ID 由每節點 discovery 決定，不能當作跨架構語意。missing metric／CPU map 或 ambiguous mapping 拒絕擷取。Counts 解讀為每個 exported interval 的計數，100 ms 為原始 sampling 設定，不能假設不同核心資料具有完全相同 start/end。

extract_v22.py 對每個 CPU/event stream 使用相對 worker start 的 500 ms grid。interval 跨 bin 時按 overlap 比例分配 count，假設 interval 內 rate 均勻；任何跨越 window 起點／終點的 interval 整個捨棄，不讀未來或 flush。重複／重疊 interval 報錯。

每 bin 取所有所需 stream 最低 coverage，需 ≥70% × 500 ms 才可用；各 stream rate=count/實際 observed time，再跨 CPU 相加。window coverage=有效 bins 的最低 stream observed duration 總和/window duration，allocated 和 system 都須 ≥70%。缺漏不補零；沒有完整時間長度的 window 直接 unavailable，不把 Flush 填入空缺。

輸出 rates、IPC=instructions/cycles、relative_frequency=cycles/ref_cycles、cache/branch MPKI、cache/branch miss rate，依 allocated（cgroup affinity）／system（SQLite Core map）分開。這些仍是 system-wide counter 在特定核心集合的聚合，不是 FFmpeg 私有 counters。

統計含 mean/std/p10/p50/p90/max/CV/n、差分 std、lag1 ACF。有效 bin 有 gap，或比例未定義時，不輸出該序列的差分／lag1。沒有 FFT。除數為零輸出缺失，不冒充真實零。

## Process、Node 與 Netdata

process_metrics.csv 約每 100 ms：Unix/elapsed ns、utime/stime ticks、minor/major faults、threads、RSS/VmHWM、main-thread voluntary/involuntary context switches。以 elapsed 差與 clock_ticks_per_sec 計算 effective cores／minor fault rate，另有 RSS／threads 統計。固定 window 只用 0≤elapsed≤window 的 process samples；一般 extractor 至少兩筆，conditional tool 額外要求每窗 ≥70% nominal 10 Hz 樣本。main-thread ctxsw 不是全程序樹的總和。

node_metrics.jsonl 約每秒保留 cgroup cpu.stat/pressure/memory、node CPU/memory pressure、/proc/stat、可取得的頻率。Netdata 在 D 結束後 best-effort 拉取覆蓋該次執行的 charts，錯誤留在 errors。Node／Netdata／scheduling 原始檔完整保留，目前 extractor 尚未為它們建立完整工程特徵。

## 衍生輸出與資料洩漏界線

`extract_v22.py --out RAW --dest DERIVED` 產生：

| 檔案 | key / 語意 |
|---|---|
| labels.csv | 每 workload 一列；三次成功 G 的 runtime_s、encoding_fps、cpu_time_s、peak_rss_bytes median，另有配置欄位 |
| features_fixed_windows.csv | (id,window_s) 唯一；只含固定前綴 PMU／process 特徵 |
| feature_audit.json | 每 workload/window 的 usable、reason、coverage、bin indices、alignment；用於品質審核 |

新預設 windows=2,5,10,20,30 秒；歷史 extractor 預設未含 2 秒，分析必須明確確認窗口集合。audit 內 cutoff 可能揭露完整短任務結束，禁止將 audit、Ground Truth、D wall_s、progress/frame/FPS、future duration 混入模型輸入。features 可用 id 連接 labels，但 ID 本身不作數值預測特徵。

公開 `results/RTX3090_pilot/` 僅有 summary.json、labels.csv、window_coverage.csv、README。window_coverage.csv 有全部 48×5=240 候選窗口，含 usable=false 的短任務；其中 203 列可用。summary 僅 allowlist 計數／雜湊／聚合 runtime，不包含原始 run_config、主機、帳號或內部路徑。

## Runtime Prediction 下一步

使用 final 唯一 48 labels，按 (id,window_s) 合併 203 features；每個窗口分別報告樣本數與誤差。先做配置／簡單 throughput 類 baseline，再比較 aggregate、temporal 與日後有證據的 periodic features。正規化、特徵選擇只在 training split fit。

同 workload 的不同窗口、同 base 的 N/Q/P、三次 G 與 Recovery duplicates 不可隨機分到 train/test 兩端。單節點先 group by base workload 做保守探索；來源泛化需要按 V01/V02 留出但目前只有兩個來源，估計不穩定。跨節點資料到齊後做 leave-one-node-out，明確標註 PMU 語意與 missingness；沒有相同事件就採共同已驗證子集或另立資料版本，不能填零。
