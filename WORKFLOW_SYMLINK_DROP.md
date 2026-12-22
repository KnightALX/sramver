# sramver 线上交付工作流指南（macro_a 扁平目录规范）

适用场景：
- 正式基线目录（扁平按视图）：`/data/sram_release/P1A/DemoP1A/macro_a/<view>/<filename>`
- 每日交付日期目录（如 `20261115/`、`20261201/`）：实体目录（当日新增/更新视图）+ 指向 `macro_a/<view>/` 的软链接（未变更视图）+ `cksum/`（自动忽略）。

## 1. 初始化仓库与首次基线录入

先以 `examples/symlink_drop_sramver.yaml` 为模板，根据项目需要调整 `naming.instances` 与 `gates`：

```bash
# 1) 初始化元数据仓（Git）与内容寻址 Blob 仓（CAS）
sramver init \
  --repo /data/sramver/macro_a_meta \
  --spec examples/symlink_drop_sramver.yaml \
  --blob-store /data/sramver/macro_a_cas

# 2) 将当前 macro_a/ 正式目录录入为基线 release
sramver ingest /data/sram_release/P1A/DemoP1A/macro_a \
  --repo /data/sramver/macro_a_meta \
  --release R0_baseline \
  --maturity rel \
  --description "initial macro_a baseline"
```

## 2. 每日日期目录：Plan 预览与 Ingest 录入

直接把每日交付目录（如 `20261115/`）传给 `plan` / `ingest` 即可，**无需手动剥离软链接或删掉 `cksum`**：

- **软链接自动跳过**：`avm -> .../macro_a/avm/` 等目录软链接和文件软链接都不会被递归或重复录入，未改动的 slot 自动从上一个 release 继承，并在输出中列出 `skipped symlinks`。
- **`cksum` 自动排除**：配置里的 `exclude_globs` 已屏蔽 `cksum`、`cksum/**`、`*.cksum`、`*.md5`、`*.sha256`，不会卡住采集。
- **陌生交付件自动判定**：当日期目录出现新视图目录（如 `timing_rpt/`）且开启了 `auto_detect_views: true`（或命令行加 `--auto-detect-views`）时，会按该目录下出现最多的扩展名自动判定视图、采样判断文本/二进制与是否带 corner，并跳过零散杂项文件。确认无误后建议把新视图固化写入 `sramver.yaml`。

```bash
# 预览当日变更与门禁检查（不写入仓库）
sramver plan /data/sram_release/P1A/DemoP1A/20261115 \
  --repo /data/sramver/macro_a_meta \
  --release 20261115 \
  --maturity rel

# 确认无误后正式录入（支持 --auto-detect-views 显式开启陌生视图探测）
sramver ingest /data/sram_release/P1A/DemoP1A/20261115 \
  --repo /data/sramver/macro_a_meta \
  --release 20261115 \
  --maturity rel \
  --auto-detect-views \
  --description "daily drop 20261115"
```

## 3. QC 审阅差异（GUI / TUI / CLI）

```bash
# 命令行查看指定 instance 差异
sramver diff <instance_name> --repo /data/sramver/macro_a_meta --from R0_baseline --to 20261115

# 启动只读 Web GUI（支持百级 corner 折叠与 Top-8 差异排名）
python -m sramver.webapp --repo /data/sramver/macro_a_meta --port 8050

# 或在终端启动只读 TUI
sramver tui --repo /data/sramver/macro_a_meta
```

## 4. QC 通过后：增量原子合入 `macro_a/`

使用 `--layout flat-by-view --only-changed` 将当日变更安全合入正式目录：
- **`--layout flat-by-view`**：按 `<out>/<view_dir>/<filename>` 扁平输出（若 `sramver.yaml` 配置了 `dir_name` 别名，例如 `verilog -> vlog`，自动使用别名目录）。
- **`--only-changed`**：只导出相对父 release（或 `--base` 指定基线）新增或字节发生变化的文件（含 `METADATA_ONLY` 刷头更新），跳过未变的大文件（如未改动的 `.gds` / `.db`）。
- **原子替换（默认开启）**：先写同目录临时文件再 `os.replace()`，避免下游 EDA 工具读到半截文件。
- **防碰撞保护**：若不同 instance 在同一视图下出现同名但内容不同的文件，直接报错中止，防止静默覆盖。

```bash
# 第一步：先用 --dry-run 确认将写入和跳过的文件清单
sramver export \
  --repo /data/sramver/macro_a_meta \
  --release 20261115 \
  --out /data/sram_release/P1A/DemoP1A/macro_a \
  --layout flat-by-view \
  --only-changed \
  --dry-run

# 第二步：正式增量原子合入 macro_a/
sramver export \
  --repo /data/sramver/macro_a_meta \
  --release 20261115 \
  --out /data/sram_release/P1A/DemoP1A/macro_a \
  --layout flat-by-view \
  --only-changed
```

## 常见注意事项
- **关于 `vlog` vs `verilog`**：`symlink_drop_sramver.yaml` 采用关闭内置 `verilog`（`enabled: false`）并新增 `vlog` 的方式；如果团队希望内部 slot 仍叫 `verilog` 但导出到 `vlog/`，可以保留 `verilog` 并设置 `dir_name: vlog`。
- **关于 `cksum`**：sramver 内部基于 SHA-256 做内容寻址与元数据/语义双哈希校验，`cksum` 目录无需入库；若下游流程需要，可在合入完成后按需重新生成。
- **关于自动探测出的陌生视图**：自动探测只作用于当次 `plan`/`ingest`，不会擅自改写仓库里已提交的 `sramver.yaml`；当扩展名出现频次平票时会在输出中列出所有候选频次，请人工确认后写入 `sramver.yaml`。
