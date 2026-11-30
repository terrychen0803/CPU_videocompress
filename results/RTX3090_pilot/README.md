# RTX3090 CPU V2 Pilot 公開驗收結果

正式來源為 `RTX3090_pilot_final`；2026-11-30 從實際 final SQLite 唯讀重算，非照抄目標數字。原始實驗程式、三組 runs、manifest 與六部 MP4 實際位於分析主機的 `cpu_video_v2_pilot` 資料目錄（交接指定的 CPU_VIDEO_ANALYSIS_3090 路徑未找到）。沒有重新執行長時間 FFmpeg／Nsight，也沒有改寫原始資料。

| 驗收項目 | 實測 |
|---|---:|
| Workload configurations | 48 |
| Native / Q2 / Q4 / Q8 / P4 | 24 / 6 / 6 / 6 / 6 |
| Ground Truth runs | 144 |
| 正式採用 Dry Runs | 48 |
| Total Cells | 192 |
| Runtime labels | 48 |
| 有效 Feature Windows | 203 |
| 2 / 5 / 10 / 20 / 30 秒 | 48 / 47 / 41 / 35 / 32 |
| 採用 Forced Kill / Conditional Acceptance | 0 / 0 |

三次完整未 profiling Ground Truth 的 median 作 runtime label。48 個 label 的 min/median/max=3.425094/53.610155/3776.966255 秒。P12_Q2、P12_Q4、P18_Q2 的 D01 來自 Recovery，所有 G 皆沿用原始來源；未重複計算 Recovery 複製 G。final 的 run_config 為原 Collector，Recovery config 保存在整合記錄，final 只供分析。

| 檔案 | 內容 |
|---|---|
| summary.json | 驗收計數、觀測／rebin 參數、來源程式／Launcher／三份 config／manifest 的 SHA256、Recovery IDs、runtime aggregates |
| labels.csv | 48 個 workload 的 Ground Truth median 與配置欄位 |
| window_coverage.csv | 240 個候選 workload/window，203 個 usable；不可用原因與 PMU/process coverage |

audit_results.py 核對所有主要來源檔、manifest 與六部 MP4 SHA256，確認原始／Recovery Collector 與 config 一致，再逐 Cell 比對 final 所選來源的 summary、acceptance、cell、progress 與 D 的 SQLite／report／process／node／Netdata 雜湊。核對 CPUSET／quota／frame／status，重新呼叫 extract_v22.extract_cell 計算五個窗口，並與原 derived labels/windows 對照。

```bash
# Repository 根目錄；私有實驗 bundle 路徑由操作者提供
python3 v2/audit_results.py --source /path/to/original_bundle \
  --dest results/RTX3090_pilot
```

公開檔使用 allowlist，未包含原 collection_summary.json、run_config.json、environment.json、主機、帳號、內部 IP、內部絕對路徑或原始 telemetry。SHA256 可在私有 bundle 中比對，不洩漏 config 內容。模型 features 與 raw runs 留在私有研究資料，labels 與 features 必須分開處理；分析方法見 [資料 Schema](../../docs/CPU_V2_DATA_SCHEMA.md)。

限制：單節點、兩個獨立動畫來源；PMU 為 system-wide，Quota 包含 profiler/collector 開銷，尚無跨 CPU 校正與正式模型驗證。較長窗口樣本變少是自然任務結束，禁止補零／loop 來補齊。
