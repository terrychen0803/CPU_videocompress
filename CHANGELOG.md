# Changelog

## 2026-11-30 — CPU Video Compression V2 Pilot

- 保留 V1，新增獨立 v2，以 RTX3090 已驗證的 Recovery Collector/Launcher 整合為 pilot.py/collect.sh，引用同步更新。
- 維持 35 秒 observation，將原始 Collector 的 30 秒 Flush Grace 採用 Recovery 已驗證的 300 秒；Ground Truth 不加人工 runtime 上限，decode/encoder threads 保持 auto，null output 語意不變。
- 新增 read-only preflight、顯式 PMU selectors、非 x86 legacy ID 防護、來源／共用程式／Launcher／Nsight version config 驗證、同使用者排他鎖及狀態監控。
- extract_v22 預設新增 2 秒（共 2/5/10/20/30），保留 interval-aware 500 ms rebin 與 70% coverage，增加 --dest 以將衍生輸出和 raw runs 分開；離線驗收可指定精確歷史 Collector 來源。
- 修正 Sintel 至 Wikimedia 4K WebM URL，fetch/prepare 使用 SINTEL.webm；凍結六部影片與 manifest 原 SHA256，新增明確 allowlist portable 打包，不提交 MP4。
- RTX3090 原始實驗曾將 5 秒 Flush Grace 遷移為 30 秒；P12_Q2/Q4 因 post-stop forced kill 曾有 conditional acceptance。此次 final 以 300 秒 Grace 的 Recovery D01 取代兩者；P18_Q2 Recovery D01 補齊 2 秒窗口。原始 Ground Truth 保留、Recovery 複製 G 不重複計數。
- final 唯讀重算通過：48 configs、144 G、48 D、192 Cells、48 labels、203 windows；2/5/10/20/30 秒=48/47/41/35/32，採用 forced kill=0、conditional=0。公開結果僅允許去識別化 aggregates／labels／coverage。
- 歷史 fix_cpu_pilot_flush.py 保留於 v2/legacy，僅供追溯，不再是新節點步驟。新版 SHA256 需全新 output，禁止改寫歷史 run_config。
- RTX4090/5090 Native 部署指令及 ARM/GB10 相容性限制見 docs/MULTI_NODE_DEPLOYMENT.md。此發行未重跑長時間 FFmpeg/Nsight，也尚未在這些新節點實測。
