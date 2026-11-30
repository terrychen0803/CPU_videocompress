# CPU Video V2 跨節點部署

## 目前支援範圍

RTX4090／RTX5090 的 **Native Pilot 優先**。這是 CPU workload，GPU 名稱只作節點代號，不能據此推論 CPU vendor、architecture、PMU 或可用核心。RTX3090 Recovery 已實測；其他節點尚未重新執行。先用同一正式 P01_N 的三次 G＋一次 D 檢查七項 PMU，成功後直接 Native resume，不增加獨立重複 benchmark。

每 worker 需要 Linux systemd、cgroup v2、Python 3、FFmpeg/ffprobe（libx264/libx265）、Nsight Systems CLI、sudo、tmux、充足磁碟。不要用 root 啟動 Collector。先確認 worker 閒置、沒有其他 collector，記錄 perf_event_paranoid 原值。不同核心數或 NUMA 不代表不可執行，但必須保留 topology；P4 會自動挑四個不同實體核心。

## 分析主機打包與傳輸

Repository 根目錄執行；`FROZEN_ASSETS` 指向原始已驗證 manifest 與六部 MP4，不能指向重新生成的影片。以下 host 是 SSH config alias，請在本機設定，勿將真實地址／帳號提交至公開 Git。

```bash
export FROZEN_ASSETS=/path/to/frozen/assets
python3 v2/package_portable.py --assets-source "$FROZEN_ASSETS" \
  --output exports/CPU_VIDEO_V2_PORTABLE.tar.gz
# 新封存含目前發行版程式；舊的 pilot_recovery 封存仍留存，不用舊版程式覆蓋 Git。
scp exports/CPU_VIDEO_V2_PORTABLE.tar.gz exports/CPU_VIDEO_V2_PORTABLE.tar.gz.sha256 \
  rtx4090:~/CPU_VIDEO_TRANSFER/
scp exports/CPU_VIDEO_V2_PORTABLE.tar.gz exports/CPU_VIDEO_V2_PORTABLE.tar.gz.sha256 \
  rtx5090:~/CPU_VIDEO_TRANSFER/
```

傳輸前先在目標建立 `~/CPU_VIDEO_TRANSFER`。package 會核對六部影片和 manifest SHA256，輸出存在時拒絕覆寫。也可只 SCP 六部 MP4 至 Git clone 的 `v2/assets/`，然後 verify，這樣新 Collector 直接以 Git main 為準。

若需要整包歸檔實驗，保留 `runs/<RUN>/` 所有 raw PMU/process/node/Netdata/SQLite、報告與進度，並同時歸檔該版 source、manifest、SHA256。僅透過私有 SCP／研究儲存空間傳遞；不能上傳 public Git。不要刪失敗嘗試或移除 provenance。

## RTX4090：實際執行流程

```bash
# ssh rtx4090 後，在 worker 上執行
cd ~/CPU_VIDEO_TRANSFER
sha256sum -c CPU_VIDEO_V2_PORTABLE.tar.gz.sha256
# 在新的部署目錄解壓，不覆蓋任何既有研究資料。
mkdir -p ~/cpu-video-v2-release-20261130
cd ~/cpu-video-v2-release-20261130
tar -xzf ~/CPU_VIDEO_TRANSFER/CPU_VIDEO_V2_PORTABLE.tar.gz
cd v2
python3 pilot.py verify
export NSYS_BIN="$(command -v nsys)"  # 若不在 PATH，改成該節點實際 executable
python3 pilot.py preflight --out runs/RTX4090_discovery --pmu-api legacy
cat runs/RTX4090_discovery/discovery.txt
# 讀取 event discovery，確認七項語意及 ID；這一步不能省略。
tmux new -s cpu-v2-4090
# 以下在 tmux shell 中執行，將佔位字串換成本機已驗證的 selectors。
export PMU_EVENTS='填入RTX4090節點本機七個event IDs'
export OUT=runs/RTX4090_native_20261130_01
bash collect.sh --phase native --only P01_N --events "$PMU_EVENTS" --out "$OUT"
# 只有 P01_N 成功才會繼續；同 shell 接續這條，不需重跑小實驗。
bash collect.sh --phase native --events "$PMU_EVENTS" --out "$OUT"
python3 extract_v22.py --out "$OUT" --dest derived/RTX4090_native_v22 --windows 2 5 10 20 30
```

若希望一次貼上後僅在第一階段成功時續跑，將兩條 collect 以 `&&` 連接。`P01_N/D01/pmu_inventory.json` 必須 pass_check=true、missing_allocated=[]，並確認 SQLite 七項 names、每 allocated CPU 的 interval 與 process telemetry。第一階段失敗時 Collector 非零退出，保留資料；解決環境問題後使用相同 config resume。若 events/API／程式碼必須更動，另開全新 `--out`。

## RTX5090：相同資產，獨立 discovery

先如 RTX4090 核對 portable 的 SHA256、解壓到新目錄。以下在新部署的 `v2` 內：

```bash
python3 pilot.py verify
export NSYS_BIN="$(command -v nsys)"
python3 pilot.py preflight --out runs/RTX5090_discovery --pmu-api legacy
cat runs/RTX5090_discovery/discovery.txt
tmux new -s cpu-v2-5090
export PMU_EVENTS='填入RTX5090節點本機七個event IDs'
export OUT=runs/RTX5090_native_20261130_01
bash collect.sh --phase native --only P01_N --events "$PMU_EVENTS" --out "$OUT" && \
  bash collect.sh --phase native --events "$PMU_EVENTS" --out "$OUT"
python3 extract_v22.py --out "$OUT" --dest derived/RTX5090_native_v22 --windows 2 5 10 20 30
```

不要直接使用 RTX3090 的 `0,1,2,3,4,5,6`。只有本節點 discovery 與實際 SQLite 明確支持相同 ID／語意時才可用該組。若新 Nsight 改用 metrics API，preflight/collect 均加 `--pmu-api metrics`，selectors 以本機 CLI discovery 為準；現有程式不保證所有版本 API 相容。

## 監控與 Scaling

```bash
# 第二個 pane，--out 對準該節點實際 run directory。
python3 monitor.py --out runs/RTX4090_native_20261130_01
# Native 驗收通過後，原 tmux shell 延伸同一 run 的 24 Scaling configurations：
bash collect.sh --phase scaling --events "$PMU_EVENTS" --out "$OUT"
```

每種 mode 的驗收會核對 CPUSET／quota，Native unlimited；P4 不硬編 CPU core ID。quota cgroup 包含 profiler/collector，額外負載需要分析。tmux `Ctrl-b d` detach 後 SSH 可以斷線；重新 attach 看進度。`monitor.py` 自動定位當前 FFmpeg 的 `-progress`，不綁定 P01，Flush/Export 不用 frame ETA 冒充剩餘時間。

## GB10／ARM 與待驗證項目

GB10 不得套用 Intel PMU event IDs。先 `uname -m`、CPU Topology、`nsys --version`、`nsys status --environment`、本機 metrics discovery；使用該架構支援的 Nsight 套件。現 Collector 在非 x86 拒絕 legacy API；metrics API 仍需逐項核對 Reference Cycles、cycles、instructions、cache refs/misses、branches/misses 的實際語意及同時採樣能力。

缺任何必要 counter／名稱映射就停止，不填零、不宣稱完整七項相容。需要保留 discovery 與最小正式 D01 的 SQLite 後，另做受審查的 schema/mapping 變更，使用新 output。尚未驗證：ARM PMU mapping、reference cycles 在異質架構的意義、Nsight raw table 版本、PMU multiplexing/coverage、不同 CPU 的 encoding auto threads 與 overhead、混合核心 P4、systemd 繼承限制、Netdata chart 差異。

## Git-based 部署替代方案

```bash
git clone https://github.com/terrychen0803/CPU_videocompress.git
cd CPU_videocompress
git switch main
git pull --ff-only
# 將 frozen 六部 MP4 用 SCP 放到 v2/assets/，manifest 使用 Git 的原檔。
cd v2
python3 pilot.py verify
```

Git main 的來源與 portable 必須是同一發行版本；不要混合舊 portable 程式與新 run config。`legacy/fix_cpu_pilot_flush.py` 不屬新節點步驟。
