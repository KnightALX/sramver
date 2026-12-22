# sramver rev2 · GUI / TUI 视觉与交互优化说明

本次只改展示层，后端模块（models / spec / collector / naming / plan / store / blobstore / index / tree / diff_engine / export / cli）与测试未改动。

## 改动文件
- `sramver/webapp.py`：重做 Dash 展示层（组件 id、回调契约、查询函数、CLI 参数保持不变；新增“点击 DAG 节点切换 release”和 Provenance 矩阵两个只读回调）。
- `sramver/tui/app.py`：重做 Textual 展示层（保留全部状态属性、模式机、overlay、快捷键与 `_details` / `overlay_body` 文本，测试断言不受影响）。
- `sramver/tui/pretty.py`：新增，TUI 的纯展示渲染函数。

## 启动（演示数据：`scratch/gui_demo`，其 `.sramver/config.json` 记录的是 Windows 路径，请显式传 `--blob-store`）
```bash
python -m sramver.webapp --repo scratch/gui_demo/meta --blob-store scratch/gui_demo/cas --port 8050
python -m sramver tui     --repo scratch/gui_demo/meta --blob-store scratch/gui_demo/cas
```
若 `scratch/gui_demo` 不存在，可重建：
```bash
python -c "from pathlib import Path; from tests._repo_fixture import build_demo_repo; build_demo_repo(Path('scratch/gui_demo'), custA=True)"
```

## TUI 快捷键
`↑/↓` 或 `j/k` 选版本 · `Tab` 切焦点 · `1` Provenance · `2` Diff · `3` Audit · `4` Overview · `5` Slots · `] / [` 切换 slot · `b` 固定 base · `c` 清除 base · `d` 完整 diff · `r` 完整 provenance · `/` 搜索 · `g` 跳转 · `p` 参数过滤 · `i` 选实例 · `?` 帮助 · `q` 退出。
Diff 面板默认预览“与父 release（或固定 base）”的差异，不会改变 `d` 的行为。

## 截图
见 `demo_screenshots/rev2_*`。

## 百级 corner 适配（第二轮精简）

新增纯展示模块 sramver/corner_view.py，Web GUI 与 TUI 共用同一套聚合逻辑；后端与既有测试不变，另新增 tests/test_corner_view.py。

### Provenance 矩阵：按 View 聚合 + 异常优先
- 主表默认每个 view 一行，与 corner 数量无关（7 个或 500+ 个 corner 都一样）。
- 单 slot 视图（avm / lef / db / cpf / verilog / gds / cdl）：一行，列为 View / Status / Delivered / Origin / Ver · Updated。
- 多 corner 视图（N > 1）：主行 nldm ×N，Status 为聚合统计（如 42 MODIFIED · 138 inherited，全继承时整行浅灰）；Delivered / Origin 一致时显示单一 release，不一致时显示 主导/次多 或 主导/次多+K（如 R1/R3+1）；Ver 显示最新版本（两个版本时 100h/100e），日期显示单日或区间。
- 主行下方只展开非 INHERITED 的 corner，最多 5 条，并与主表列对齐；超过 5 条时折叠为 ▸ +N more changed corners，展开后按工艺前缀（SS / TT / FF …）分组为 chip 网格。
- 所有 INHERITED corner 折叠为一行 ▸ 138 inherited corners (2 releases · 2 versions)；展开后按 SS / TT / FF 分组的 chip 网格，最多显示 60 个并提示使用 Slot provenance 选择器查看单个 corner。
- TUI 同样按 view 聚合：最多 5 条变动 corner + … +N more changed corners + 一行 ▸ N inherited corners (...)；列宽按终端面板宽度压缩，避免换行。

### Diff：按 View 聚合 + Top-N
- 某 view 变动 corner ≤ 3：保持原来的结构化 Diff 卡片。
- 某 view 变动 corner > 3：
  1. 一张 View 级概览卡：NLDM · 42 / 180 corners changed，KPI 为 worst corner、max rel change、max abs delta、by status；
  2. Top 8 排名表（先按状态严重度，再按 max rel change、max abs 降序）：# / Corner / Status / Tables / Max abs / Max rel；
  3. 其余 corner 折叠为 ▸ +N more changed corners；Web 可用上方 Corner 下拉框选单个 corner 查看完整 LUT 卡片，也可用折叠的 full cards 查看全部卡片；TUI 显示 … +N more changed corners (filter with p or inspect a single corner)。
- 分母（该 view 在目标 release 的 corner 总数）来自目标 release 的实例状态，只用于展示。

### 进一步精简
- Release 概览条：R4 · gate PASS · pre · 1 instance · 1 slot changed，日期/作者淡化；并修复了首次加载时概览条为空的问题（布局初始即渲染当前 release 的概览）。
- Slot provenance：raw_sha256、canonical_sha256、delivered_revision、semantic_revision、source 与完整记录统一收进默认折叠的 ▸ Technical metadata (SHA-256 / revision)。

### 截图
- demo_screenshots/rev2_web_01_dag_provenance.png、rev2_web_03_multicorners_R4.png、rev2_tui_01_provenance.png：gui_demo（nldm ×7）。
- demo_screenshots/rev2_web_05_180corners_scale.png、rev2_tui_04_180corners_scale.png：临时 180-corner 压测仓（R2 改 1 个 corner，R3 改 42 个 corner）；TUI 图为 Provenance 与 Diff 两个页签上下拼接。
