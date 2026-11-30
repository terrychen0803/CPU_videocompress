# CPU Video Compression Runtime Prediction

此 Repository 是 **Pre-6G 四大任務 Runtime Prediction** 的第一類 **CPU Compute-intensive Workload**：FFmpeg 軟體解碼與 libx264/libx265 編碼。研究對象是完整工作負載的 runtime/resource prediction，與 WCNC 的 GPU Operator-level Prediction 研究分開。

已實機驗證的 CPU Video Compression V2 Pilot 位於 [v2/](v2/README.md)。原本的 `scripts/`、`workloads/`、`analysis/` 與 V1 指令保持可用；舊說明完整保存於 [V1 README](docs/V1_README.md)。V1 的 synthetic input、18 workloads、looped dry run 不適用於 V2，兩版資料不可混用。

V2 固定兩個獨立來源 V01/V02、720p/1080p/4K、libx264/libx265、fast/slow、CRF 23、30 FPS、60 秒／1800 frames。Native 有 24 組；6 個 anchor 各有 Q2、Q4、Q8、P4，合計 48 組。每組為三次完整 Ground Truth 與一次最長觀測 35 秒的 Dry Run，Encoder Flush 另給 300 秒。Encoder Threads 為 auto，沒有人工指定執行緒數。

## 部署入口

需要 Linux、Python 3（標準函式庫即可）、FFmpeg/ffprobe（含 libx264、libx265）、Nsight Systems、systemd、cgroup v2、sudo、tmux。實驗需由一般使用者執行。新節點接收相同六部影片，核對 SHA256；不要重新生成。

```bash
# 已將 portable bundle 解壓到 Repository，或經 SCP 放好 v2/assets/*.mp4
cd v2
python3 pilot.py verify
python3 pilot.py preflight --out runs/discovery --pmu-api legacy
# 依本機 discovery.txt 核對七個 event 的 ID 與意義，不能照抄其他 CPU。
export PMU_EVENTS='填入本機核對的七個事件'
tmux new -s cpu-v2
# tmux 內執行；第一次只收正式 P01_N，其資料會在續跑時自動跳過。
bash collect.sh --phase native --only P01_N --events "$PMU_EVENTS" --out runs/NODE_native_20261130
bash collect.sh --phase native --events "$PMU_EVENTS" --out runs/NODE_native_20261130
```

完整可操作的 RTX4090／RTX5090 指令、打包與 PMU 驗收見 [跨節點部署](docs/MULTI_NODE_DEPLOYMENT.md)。`PMU_EVENTS` 必須在 tmux shell 內可用；使用同一套 `--events`、`--pmu-api`、輸出目錄續跑。新版本 SHA256 不可覆蓋舊 run_config。

## RTX3090 正式結果

[公開結果與驗收證據](results/RTX3090_pilot/README.md) 來自 `RTX3090_pilot_final`，由唯讀 SQLite 重新計算，沒有修改實驗原始資料。

| 指標 | 結果 |
|---|---:|
| Configurations（N/Q2/Q4/Q8/P4） | 48（24/6/6/6/6） |
| Ground Truth / Dry Run / Total Cells | 144 / 48 / 192 |
| Runtime Labels / 有效 Feature Windows | 48 / 203 |
| 2 / 5 / 10 / 20 / 30 秒有效窗口 | 48 / 47 / 41 / 35 / 32 |
| 最終採用 Forced Kill / Conditional Acceptance | 0 / 0 |

P12_Q2、P12_Q4 使用 300 秒 Flush Grace 成功重收 D01；P18_Q2 重收後補齊 2 秒窗口。三組 Ground Truth 沿用原始資料，沒有把 Recovery 複製的 Ground Truth 重複計數。final 是混合來源的唯讀分析資料集，其原 run_config SHA256 與 Recovery SHA256 分別保存於公開 summary 的雜湊欄位，不能用新版 Collector 續寫 final。

## 分析與限制

[實驗協議](docs/CPU_V2_EXPERIMENT_PROTOCOL.md)、[資料 Schema](docs/CPU_V2_DATA_SCHEMA.md)、[Changelog](CHANGELOG.md) 說明完整資料契約。特徵使用 100 ms PMU 原始 interval，重整到 500 ms，固定 2/5/10/20/30 秒前綴，70% Coverage。停止請求後的 Encoder Flush 不進特徵；短任務自然結束，沒有補零或循環影片。

PMU 是 **System-wide Counters**；Quota cgroup 包含 Collector、Profiler 與 FFmpeg，額外 CPU 競爭尚未完成校正。現階段只有兩個獨立動畫來源與一個實測節點，不足以宣稱跨內容或跨 CPU 泛化。RTX4090、RTX5090、GB10 的 PMU、Nsight schema 與 overhead 必須各自實測；GB10 禁止直接使用 Intel event ID，不支援的 Counter 不可填零。

公開 Git 只保存程式、manifest、文件與去識別化結果；影片、原始 runs、SQLite、Nsight reports、來源與 exports 透過離線封存或 SCP 管理。
