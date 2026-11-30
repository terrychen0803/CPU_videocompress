# CPU Video Compression V2 實驗協議

## 研究目的與版本

Pre-6G 四大任務 Runtime Prediction 的第一類 CPU Compute-intensive Workload，預測未 profiling 的完整 software decode+encode runtime。與 WCNC GPU Operator-level Prediction 分開。V1 保留原入口；V2 依 RTX3090 Recovery 實機 Collector 整合，新版變更需使用新 output，歷史 source SHA256 不可改寫。

## Workload Matrix

以 `v2/assets/manifest.json` 的 `workloads` 為唯一固定 ID／順序與參數契約，Collector `configs()` 必須逐項完全一致。24 組 Native：V01、V02 × 720p、1080p、4K × libx264、libx265 × fast、slow。ID 為 P01_N 至 P24_N。解析度：1280×720、1920×1080、3840×2160。

Scaling anchors 為 **P01、P07、P12、P16、P18、P21**，各有 Q2/Q4/Q8/P4 四種設定，共 24 組（每類 6）。不增減 ID、不重新編排 matrix。實際執行順序以固定 seed 20261129 shuffle；phase/only 不改 manifest。

| Mode | CPUSET | CPU quota | Encoder threads |
|---|---|---|---|
| N | 啟動者全部可用 logical CPUs | unlimited（cpu.max=max） | auto |
| Q2 | 同 Native | 200%（2 CPU equivalents） | auto |
| Q4 | 同 Native | 400% | auto |
| Q8 | 同 Native | 800% | auto |
| P4 | 四個不同實體核心，各一 logical CPU | unlimited | auto |

CPU Topology 由 affinity 與 sysfs 取得，實體核心以 socket/core pair 辨識；缺失時拒絕猜測。不能硬編 CPU ID，P4 不能選 SMT siblings；混合核心 CPU 的選核會依可用 topology 順序，尚未統一核心類型。resource_check 核對 effective CPUSET／affinity／cpu.max，遇到上層 cgroup 配額限制會拒收。

固定 CRF 23、yuv420p、30 FPS、60 秒、1800 frames、無音訊。FFmpeg 不指定 decode/encoder threads，使用本機軟體解碼與 libx264/libx265，null muxer 不儲存輸出影片。資料仍有輸入讀取成本，並非純 encoder kernel benchmark。

## 資產與 Motion Complexity

兩個獨立動畫原片為 Big Buck Bunny 與 Sintel，Blender Foundation、CC BY 3.0。依凍結 manifest 的候選 60/120/180/240/300 秒區間，從不同來源選 motion proxy 差距最大組合。V01=BBB 120–180 秒，V02=Sintel 300–360 秒。Proxy 為 160×90、5 fps luma 的 frame-to-frame mean absolute difference，不是 ITU TI；不據此宣稱涵蓋所有 motion 類型。manifest 保留原檔 SHA256、probe、attribution、所有候選分析與選段。

標準化為 30 FPS、scale+pad、yuv420p、x264 CRF18 的六部固定輸入；這是預先處理，不列入 workload runtime。各 worker 必須傳輸相同六個 MP4 bytes 與 manifest，不能重新生成。Sintel 原片使用 Wikimedia WebM 來源，fetch/prepare 檔名均為 SINTEL.webm；失效 MKV URL 已修正。

## 每組 Cell 與時間

每組 G01/G02/G03 完整執行、不啟動 Nsight、沒有人工 runtime 上限，以 1800 frames 和正常退出驗收，三次 runtime median 為 label。D01 啟動 Nsight，觀測最長 35 秒；短任務可以自然結束，不 loop、不補零。35 秒以 worker monotonic elapsed 判斷，100 ms poll 會有小量觸發偏移。

Stop request 使用 SIGINT，之後至多等 300 秒供 encoder flush。Flush 不算可觀測 feature 前綴；總 D wall_s 包含 flush 且受 profiling 影響，不作 Ground Truth。Grace 到期才 SIGKILL；Forced Kill 預設失敗。完成 frame progress 僅 audit/labels，禁止作模型 hardware-only input。

systemd transient cgroup 包含 worker、Nsight 與 FFmpeg。Native 不設配額；Quota Mode 的 Collector/Profiler 同樣消耗 quota，因此不能將 D 時間當作等價未 profiling runtime。保留 CPUAccounting、AllowedCPUs、CPUQuota；`DEBUGINFOD_URLS=""`。暫時變更 perf_event_paranoid 並於 Launcher 結束恢復，建議使用 tmux，保持節點閒置且避免多 Collector。

## PMU 與跨 CPU 契約

七項語意是 Reference Cycles、CPU Cycles、Instructions Retired、Cache Misses、Cache References、Branch Misses、Branch Instructions。Nsight **System-wide**、100 ms sampling interval。每個 allocated CPU 必須七項均有非負且非空的 interval counts。事件 ID 不等於可移植語意；每節點需 discovery、檢查 CPU vendor/architecture 與版本，並由同一次正式 D01 驗收同時收集能力。

不得把不支援 Counter 填零。新 Collector 要求顯式 `--events`；非 x86 拒絕 legacy ID。metrics API 與 ARM/GB10 尚未驗證，若輸出名稱與現有 schema 不符會失敗，需建立具證據的語意映射／新版資料契約後才可納入。

## 擷取、例外與 Recovery

使用 extract_v22.py，UTC epoch 與 monotonic session alignment 差距需在 20 ms 以內；interval-aware 500 ms rebin，各 bin／window 70% PMU 門檻；固定 2/5/10/20/30 秒前綴，排除 crossing-prefix-edge intervals 與 stop 後資料，保留缺失而非填零。詳細公式與 process 門檻見 [Schema](CPU_V2_DATA_SCHEMA.md)。

Collector 已通過 Cells 自動跳過，失敗目錄加 `.failed_<timestamp>` 保存，config 與來源 hash 不同一律新建 output。離線 conditional 工具須確認 Stop→SIGKILL 時序、CPUSET/quota、完整 SQLite、三次 G、七項 PMU 與五個窗口的 process coverage（至少 nominal 10 Hz 的 70%）。只可另存 amendment 與更改 acceptance gate，不可改 raw summary／return code。

RTX3090 原始 Flush 曾從 5 秒改為 30 秒；P12_Q2/Q4 的 post-stop kill 一度離線 conditional accept。300 秒 Recovery 成功取代其 D01；P18_Q2 亦重收補齊 2 秒。正式 final 使用這三組 Recovery D01、其餘原始 D01、全部原始 G01–G03。Recovery 所複製的 G 不作新增樣本。final 是 analysis-only 混合來源，不是可續跑 output，原 config 仍是原 Collector SHA；Recovery 雜湊由 integration manifest 保留。

## RTX3090 結果與限制

192 Cells=144 G+48 D；48 labels、203 windows（2/5/10/20/30 秒=48/47/41/35/32）；採用 forced kill=0、conditional=0。48 個 runtime median 的 min/median/max 為 3.425094/53.610155/3776.966255 秒。由 audit_results.py 從唯讀 final SQLite 重算且與原 derived CSV 對照，公開於 results/RTX3090_pilot。

目前只有一個實測 CPU 節點、兩個動畫內容來源；尚未驗證 quota overhead、loaded node、跨 CPU PMU 校正、混合核心差異、ARM metrics mapping、頻率與能耗；Netdata 是 best-effort。PMU 雖可區分 allocated/system 範圍，依舊不是 process-attributed counters。尚未訓練正式模型，FFT／periodic features 需先評估 sampling jitter 與物理意義。
