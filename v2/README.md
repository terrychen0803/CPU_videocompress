# CPU Video Compression V2 Pilot

本版以 RTX3090 實機驗證的 `pilot_recovery.py`／`collect_recovery.sh` 為基礎，正式入口為 `pilot.py`／`collect.sh`。保留原始 Auto Threading、software decode+encode、null muxer、CPUSET／CPUQuota／CPUAccounting、Nsight system-wide PMU 與 per-cell 目錄。新增節點檢查、監控與獨立擷取輸出，來源雜湊因此與歷史 Collector 不同。

## 環境與資產

由一般使用者執行，需要 Python 3、FFmpeg/ffprobe、libx264、libx265、Nsight Systems CLI、systemd/cgroup v2、可用 sudo 與 tmux；無 pip 依賴。`NSYS_BIN` 可指定 CLI 可執行檔，否則使用 PATH 中的 `nsys`。

將 portable 的六部 MP4 放入本目錄 `assets/`；manifest 必須是 Git 中的同一份。新節點不執行 fetch/prepare：

```bash
cd v2
python3 pilot.py verify
python3 pilot.py plan > runs_plan.json
python3 pilot.py preflight --out runs/discovery --pmu-api legacy
```

preflight 保存 CPU Topology、架構、FFmpeg encoders、Nsight version/status、event discovery 與 CLI help，不會執行編碼。它驗證 encoder、cgroup v2、systemd、Nsight version，但 **不代表七項 PMU 已驗收**。請閱讀 `runs/discovery/discovery.txt`，檢查七項 event 名稱／ID；`nsys status` 在尚未暫時放寬 perf 權限時可能顯示權限不足。真正驗收由第一組正式 D01 的 SQLite 完成。不同 API／版本需要另外確認相容性。

## 最小實機測試後直接續跑

```bash
export NSYS_BIN="$(command -v nsys)"   # 或手動指定已安裝版本
tmux new -s cpu-v2
# 以下在 tmux 中設定本機已核對的 ID。只有已驗證的 RTX3090 是 0,1,2,3,4,5,6。
export PMU_EVENTS='本機七個ID，以逗號分隔'
export OUT=runs/NODE_native_20261130
bash collect.sh --phase native --only P01_N --events "$PMU_EVENTS" --out "$OUT"
# 上一步成功代表三次 G 與一次 D 正式驗收；直接續跑，不重收已通過 Cells。
bash collect.sh --phase native --events "$PMU_EVENTS" --out "$OUT"
# Native 通過品質檢查後，再擴展同一 output 的 Resource Scaling。
bash collect.sh --phase scaling --events "$PMU_EVENTS" --out "$OUT"
```

使用 metrics API 時，preflight 與 collect 皆加 `--pmu-api metrics`，`--events` 改為本機支援的 metric 選擇器。不要假設 x86 legacy ID 可移植到 ARM。非 x86 平台禁止 legacy API；目前七項名稱缺少任一項即拒收，尚無 ARM counter mapping 實機驗證。

每個 D01 的 `pmu_inventory.json` 必須 `pass_check=true`、`missing_allocated=[]`：Reference Cycles、CPU Cycles、Instructions Retired、Cache Misses、Cache References、Branch Misses、Branch Instructions 在每個 allocated CPU 都需有有效 interval，且同一次 profile 能同時採樣。單有 ID discovery 不足以證明 counter 正確。完成 P01_N 後可再跑 extractor 檢查其 2 秒窗口；短工作不會產生 5–30 秒的假資料。

tmux 用 `Ctrl-b d` 離開，`tmux attach -t cpu-v2` 回來。請保持 worker 閒置，每個節點只執行一個 Collector。Launcher 用 sudo 啟動 transient systemd service，但 FFmpeg、Python worker 與 Nsight 仍以原使用者執行。它暫時將 `perf_event_paranoid` 設為 0、結束恢復原值，設定 `DEBUGINFOD_URLS=""`；SIGKILL、重開機無法執行 cleanup，需依開跑前記錄確認 sysctl。保留 launcher.log 與 FFmpeg Progress File。

## 續跑、失敗與監控

相同指令重跑會跳過 `acceptance.json` 已通過的 Cells。失敗 cell 整個移至 `.failed_<timestamp>`，不覆寫原始資料。`run_config.json` 凍結 Collector SHA256、共用程式／Launcher SHA256、影片 manifest SHA256、CPUSET、events/API、35 秒觀測、300 秒 Grace、三次 G、Nsight version、seed、Netdata endpoint；任何差異需 **全新的 output directory**。phase／only 可以改，以利先試一組後續跑。啟動後同使用者有跨目錄排他鎖；不同帳號仍需協調避免同時收集。

```bash
# 第二個 SSH 或 tmux pane；自動跟隨目前 Cell，沒有固定監控某一影片。
python3 monitor.py --out runs/NODE_native_20261130
python3 monitor.py --out runs/NODE_native_20261130 --once
```

JSON 顯示 workload/cell、FFmpeg PID、frame、encoding FPS、CPU%（100%=一個 logical CPU）、elapsed、估計剩餘時間，以及完成／剩餘 Cells。總數固定全 Pilot 192；Native 完成時為 96，剩下是 Scaling。CPU% 需要第二次取樣；Encoding ETA 由 frame/FPS 推估，D 另受 35 秒上限限制，Flush/Export ETA 為 null。狀態分為 `ffmpeg_encoding`、`encoder_flush`、`nsight_export`、`cell_setup_or_acceptance`、`selection_complete`、`failed`、`stopped`、`complete`。停止 Collector 後若 transient service 的 FFmpeg 仍活著，監控會繼續顯示實際 Encoding/Flush；不要在舊 FFmpeg 尚未結束時另開 Collector。未保存狀態的舊歷史 run 僅可查看完成數。

## 離線擷取與驗收

```bash
python3 extract_v22.py --out runs/NODE_native_20261130 \
  --dest derived/NODE_v22 --windows 2 5 10 20 30
python3 pilot.py summary --out runs/NODE_native_20261130
```

extract_v22 以唯讀方式讀 SQLite，labels 與 features 分成兩個 CSV。建議指定 `--dest`，避免改寫輸入 run 的衍生檔。若有擷取錯誤會非零退出並留下 audit；自然短任務的 unavailable window 不算錯誤。完整語意見 [資料 Schema](../docs/CPU_V2_DATA_SCHEMA.md)。

`accept_cpu_dryrun.py` 是離線例外驗收，預設只檢查，不修改：

```bash
python3 accept_cpu_dryrun.py --out runs/OLD_RUN --only P12_Q2 \
  --collector-source /path/to/exact/archived/pilot.py
# 僅在檢查符合且決定保留有效前綴時，另加 --apply。
```

必須確認 SIGKILL 在 stop 之後、完整 SQLite、正確資源、七項 PMU 與 process coverage 全通過；`--apply` 僅保存 amendment 與更新 acceptance gate，不修改 summary 或 FFmpeg return code。正式 RTX3090 final 沒有採用此類例外。`legacy/fix_cpu_pilot_flush.py` 僅為歷史 5→30 秒遷移記錄，不能對 V2 執行，新節點不需要它。

## 來源與封存

Frozen manifest 保存 BBB／Sintel 原始 SHA256、CC BY 3.0 授權、所有候選 motion scores、V01/V02 選段與六部標準影片 SHA256。來源：[BBB](https://peach.blender.org/)、[Sintel](https://durian.blender.org/)、[Sintel 4K WebM](https://commons.wikimedia.org/wiki/File:Sintel_movie_4K.webm)。Motion proxy 為 160×90、5 fps 灰階相鄰 frame 平均絕對差，非標準化 ITU TI；V01=BBB 120s，6.98457；V02=Sintel 300s，27.06139。來源原片的 fps metadata 不等於標準影片的 30 FPS。

`fetch` 與 `prepare` 僅用於未來另建協議的資產研究；本版已有凍結 manifest，prepare 會拒絕原地重新生成。Sintel fetch 與 prepare 都使用 `SINTEL.webm`，下載為 `https://upload.wikimedia.org/wikipedia/commons/f/f1/Sintel_movie_4K.webm`。這次沒有重新下載、生成或執行長時間 FFmpeg/Nsight。

Repository 根目錄執行：

```bash
python3 v2/package_portable.py --assets-source /path/to/frozen/assets \
  --output exports/CPU_VIDEO_V2_PORTABLE.tar.gz
# 本地 final 驗收，僅公開 allowlist 結果，輸入保持唯讀：
python3 v2/audit_results.py --source /path/to/original_bundle \
  --dest results/RTX3090_pilot
python3 -m unittest discover -s v2/tests -v
```

打包只收目前 V2 程式、測試、文件、manifest 與六部 MP4，不收 sources、runs、SQLite、Nsight reports、機器 metadata；既有封存不會被覆寫。跨節點完整指令見 [MULTI_NODE_DEPLOYMENT](../docs/MULTI_NODE_DEPLOYMENT.md)。
