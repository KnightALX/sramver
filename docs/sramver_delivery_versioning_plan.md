# SRAM Compiler 交付件版本管理方案（sramver）

> 版本：v1.0（方案稿）　编写基线：2026-12-21 本机实测  
> 工作区：`/path/to/sramver`  
> 验证对象：VLSIDA/sky130_sram_macros 中 `sky130_sram_2kbyte_1rw1r_32x512_8` 的 OpenRAM 预生成交付件（LEF / Verilog / NLDM .lib / GDS / CDL .sp）  
> 实测环境：Windows，Python 3.13.8，git 2.53.0.windows.1，git-lfs 3.7.1，gdstk 1.0.3，PyYAML 6.0.3，Textual 8.2.4，Dash 4.1.0

---

## 0. 结论摘要

1. **现有项目不是空壳，已经是一个可运行的 Git + Git LFS + 声明式 manifest 的 PoC**：本机 `scripts/run_poc.py` 已跑通 4 个主干版本 + 1 个客户分支（共 6 个 commit、5 个版本 tag），能输出版本树、逐视图来源、LEF/NLDM/GDS/DB/CDL/CPF/Verilog 差异，以及 3 张 TUI 界面截图。详见 [poc_report.md](../poc_report.md)。
2. **最关键的缺口是"工程化"而非"从零建设"**：
   - 采集侧：目前只能读 `release.yaml` 里的显式 `views`，不能扫描交付目录、按扩展名归类、按 corner 拆分多文件（G1/G2）。
   - 事务与门禁：成熟度门禁在 `archive` 已被覆盖之后才检查，门禁失败会留下脏工作区（G3）；没有 dry-run/plan（G4）。
   - 来源语义：`origin_release` 同时承担"内容来源"和"交付来源"，导致 METADATA_ONLY 刷新后"来源版本 ≠ 文件头版本"的歧义（G5）。
   - Git 规则：`commit_and_tag` 使用 `git tag -f` 会覆盖已有 tag，且不是 annotated tag；`manifest.commit_sha` 在落盘后才赋值，未写入文件（G6）。
   - 视图集合与 TUI 都存在硬编码 8 视图（G7）。
3. **推荐基线组合**：
   - **存储与版本树**：直接沿用 **Git + Git LFS**（已本地验证；远端 GitLab/Gitee 接入 [假设 A1/A2]）。
   - **发布声明/门禁**：沿用现有 `release.yaml` + `manifest.json`，吸收 **git-plm/gitplm** 的"声明式 required 检查、每次发布留 log、模板化声明"，并吸收 **SiliconCompiler manifest 模型** 的"manifest 为唯一事实源、按 fileset/filetype/hash/dataroot 记录来源"；不采用 gitplm 的 CSV partmaster、IPN 编码、KiCad HTTP 库。
   - **TUI**：保留现有 Textual 三 Tab（Provenance/Diff/Audit），借鉴 gitplm TUI 的**模式状态机、居中 overlay、参数化 AND 搜索（p）、动态帮助行、即时过滤**；同时补齐真正的 Git DAG 轨线（当前是分支 lane 的简化画法）。
4. **落地路径**：P0 修 5 个确定性缺陷（1–2 天）→ P1 采集/规格/manifest v2/门禁前置（3–5 天）→ P2 差异与溯源增强（3–5 天）→ P3 TUI/Web/远端接入（约 1 周）。每阶段都有可直接运行的验收命令（见第 8 章）。
5. **OpenRAM 试验证据**：本机已验证 LEF PIN/OBS、NLDM 8 表 2 变、+3.5% / 0.018515 ns、GDS L71/D20 XOR 10.0 µm²、CDL X0 W 0.21→0.24、CPF 新增 PD_RET_CUSTA/PM_SLEEP_CUSTA、DB 血缘 verified=True，以及 textconv 让纯 header 变化的 git diff 输出 0 字节。可直接按第 7 章命令复现。

---

## 1. 现状判断

### 1.1 目录结构（当前工作区）

| 路径 | 行数/大小 | 作用 | 结论 |
| --- | --- | --- | --- |
| `sramver/header.py` | 132 行 | 解析文本交付件顶部编译器 tag、去头、计算 raw/canonical sha256、textconv | **直接复用**，补单测与健壮性 |
| `sramver/git_ops.py` | 152 行 | git init、.gitattributes、textconv 配置、LFS smudge 读 blob、提交/打 tag、读提交历史 | **复用 + 改造**（tag、原子性、提交元数据） |
| `sramver/manifest.py` | 277 行 | release.yaml → archive 覆盖、状态判定、继承、db 血缘、门禁、manifest/Provenance/log、commit+tag | **核心改造对象** |
| `sramver/diff_engine.py` | 482 行 | LEF/Liberty/GDS XOR/DB/CDL/CPF/Verilog 差异 | **复用 + 扩展** |
| `sramver/cli.py` | 243 行 | init/ingest/provenance/tree/diff/tui/textconv 子命令与表格输出 | **小改**（v2、plan、export、硬编码） |
| `sramver/tui.py` | 510 行 | Textual TUI：DAG 列表 + 3 Tab | **复用 + 增强** |
| `sramver/webapp.py` | – | Dash + Plotly Web 视图 | 可选保留 |
| `scripts/inject_header.py` | 104 行 | 向 OpenRAM 原始文件注入模拟编译器 tag（4 种注释风格） | **直接复用**（试验工具） |
| `scripts/run_poc.py` | 404 行 | 端到端 PoC 剧本（5 个版本、真实 OpenRAM 宏、写 `poc_report.md`） | **复用**（本机已验证） |
| `scripts/tui_smoke.py` | 约 75 行 | Textual `run_test` 无头冒烟 + 导出 3 张 SVG | **复用**（本机已验证） |
| `staging/` | 5 个版本目录 | PoC 输入：每个版本的 `release.yaml` 与注入后文件 | 试验产物 |
| `samples/sky130_sparse/<macro>/` | 约 17 MB | 从 VLSIDA/sky130_sram_macros 拉取的 5 个原始文件 | 试验输入 |
| `demo_repo/` | 含 `.git` | PoC 版本库（archive + git 历史 + LFS 对象） | 已验证产物 |
| `demo_screenshots/` | 3 张 SVG | TUI Provenance / Diff / Audit 截图 | 文档证据 |
| `poc_report.md` | 230 行 | 本机实测报告 | 已有证据 |
| `README.md` | 5899 B | 使用说明 | **需更新**（见 G10） |

### 1.2 已实现能力（可复用资产）

| 能力 | 实现位置 | 实测状态（本机） |
| --- | --- | --- |
| 编译器 header 解析（`Create by/Date/Tool Name/Version/Build Date/Tag`） | `sramver/header.py:10-23`（`HEADER_FIELD_MAP`、`RULE_LINE_RE`、`KV_RE`）、`:27-85` `parse_header_and_span` | 正常；PoC 中解析到 `100a/100c/100e/100e-eco1/100e-custA` |
| 去头与 canonical 哈希（.lib 额外剔除 date/comment 噪声） | `header.py:24` `LIB_NOISE_RE`、`:88-94` `strip_header_text`、`:101-125` `analyze_file` | 正常；HEADER-only 刷新被识别为 `METADATA_ONLY` |
| Git LFS 托管二进制（`*.gds/*.db/*.lib`） | `git_ops.py:12-24` `GITATTRIBUTES_CONTENT` | `git lfs ls-files -l HEAD` 显示 3 个文件；`.git/lfs/objects` 6 文件 29,868,890 B |
| textconv 去头 diff | `git_ops.py:46-95` `init_repo`（Windows 生成 `.git/sramver-textconv.py`，POSIX 生成 `.sh`）、`header.py:128-132` `textconv_file` | 本机实测：v0.1→v0.5 的 Verilog diff 带 textconv 输出 0 字节；`--no-textconv` 输出 14 行 header 变化 |
| 从任意 rev 读取 blob（自动 smudge LFS pointer） | `git_ops.py:98-114` `read_blob_at_rev/read_text_at_rev/file_exists_at_rev` | 正常（GDS 14.7 MB 可读并做 XOR） |
| 提交历史枚举 | `git_ops.py:130-147` `list_all_commits`（`git log --all --topo-order`） | 正常，6 个 commit、5 个 tag、1 个分支 |
| 声明式进版（archive 覆盖、继承、状态机） | `manifest.py:130-196` | 正常；5 个版本 `views_by_status` 正确 |
| .db 血缘标记 | `manifest.py:199-216`、`_extract_db_embedded_lineage`（`SRAMVER_DB_META:`） | 模拟 .db 验证 `lineage_verified=True`；**真 .db 未验证 [假设 A3]** |
| 结构化 diff | `diff_engine.py:83` `diff_lef`、`:181` `diff_liberty`、`:253` `diff_gds`、`:338-368` `_structural_summary_text`、`:371-482` `diff_revisions` | 见 §5.2 实测表 |
| 版本树 | `cli.py:17-42` `build_tree_data` | 输出 5 行（release → maturity → views n/8 → change summary） |
| 来源追溯 | `manifest.py:40` `render_provenance_md`、`cli.py:82` `provenance` | 8/8 视图来源、成熟度、编译器版本、Create By、Header Date |
| TUI | `tui.py`（`_build_dag_rows:60-117`、`DagCommitItem:120-150`、`SramverTUI:153`、`_refresh_diff:403-463`、`_refresh_audit:479-494`） | `tui_smoke.py` 无头验证 + 3 张 SVG；**未做人工交互验证 [假设 A9]** |
| Web 视图 | `webapp.py` | 本机未启动验证 [假设 A10] |

### 1.3 现有代码的缺口清单（G1–G12）

| ID | 缺口 | 证据/位置 | 影响 | 对应改造 |
| --- | --- | --- | --- | --- |
| G1 | 不能从目录自动收集交付件，只能手写 `views` | `manifest.py:95`、`:130`；`release.yaml` 只有显式映射 | 上游 compiler 产出 8 类文件时需要人工维护声明，易漏收、错收 | 新建 `sramver/collector.py` + `sramver/spec.py` |
| G2 | 每个视图只允许一个文件 | `manifest.py:139-145` 旧文件全删后复制单品；`views[view]` 是字符串 | 多 corner NLDM（TT/SS/FF）无法共存 | manifest v2：`views.<view>.files.<slot>` |
| G3 | 门禁在覆盖 archive 之后执行，失败留脏工作区 | `manifest.py:139-145` 先删/复制，`:218-225` 才检查 `missing_required`；失败只写 `release.log` | 失败后 archive 与 HEAD 不一致，需要人工回滚 | 先 plan/gate，后临时目录原子 apply（§4.4） |
| G4 | 无 dry-run/plan | `cli.py` 只有 `ingest` 直接落盘 | 不能预审交付包 | 新增 `sramver plan`、`ingest --dry-run` |
| G5 | 来源语义混合 | `manifest.py:158-165`：METADATA_ONLY 保留旧 `origin_release`，但 `:167-178` 覆盖了 `header`、`last_touched_release` | PoC 中 verilog 在 v1.1_eco 显示 `origin=v0.1_early` 但 header 是 v0.5_pre 刷新的 `100c/eng00002/2026-06-02`，无法区分"内容来自哪版"与"文件头来自哪版" | 拆分字段：`content_origin_release` / `delivered_release` / `header_origin_release` / `inherited_from`（§3.3） |
| G6 | tag 可被覆盖、非 annotated；`commit_sha` 未落盘 | `git_ops.py:122-127` `git tag -f`；`manifest.py:274-276` 在写文件之后才赋值 | 重跑同一 release 会改写历史 tag；manifest 中无 commit 绑定 | 改为 annotated tag + 存在即失败；tag message/notes 记录 manifest sha；删除未持久化的 `commit_sha` 字段（§4.4） |
| G7 | 硬编码 8 视图 | `manifest.py:16` `CANONICAL_VIEWS`、`:187` 继承循环仅遍历 CANONICAL_VIEWS；`cli.py:17-42` `views n/8`；`tui.py` 8 列 | 新增交付类型（如 .sdc/.spef/CDL 变体）要改多处 | 收敛到 `spec.py` 的视图注册表，manifest/CLI/TUI 共用 |
| G8 | 归档只有"当前树"，无按版本组织的物理目录 | `manifest.py:101-104` `archive/<macro>/<view>/<file>`；历史只存在于 Git | 下游要按版本取整套交付件时需 checkout；不满足"按交付版本组织归档目录"的直观浏览 | 保留当前树为唯一最终归档；新增 `sramver export` 从 tag 物化版本目录 `deliveries/<macro>/<release>/`；可选 `archive_layout` 配置（§3.2/§4.5） |
| G9 | 差异分析深度有限 | `diff_engine.py`：NLDM 只解析 4 组 LUT（`_parse_liberty_luts:126`），CDL/CPF/Verilog 仅摘要 + unified diff（`:338-368`），LEF 只解析 SIZE/PIN/OBS（`:33-80`） | 看不出 PPA/单元级语义变化；多 corner NLDM 不支持 | 按优先级扩展（§5.2） |
| G10 | README 与实测状态不一致 | `README.md:83-93` 声称"对接公司内网 GitLab/Gitee 可直接 git remote add + push"（未验证）；目录树未列 `scripts/tui_smoke.py`、`samples/`、`staging/`、`scratch/`；截图只提 1 张 | 新用户按 README 操作可能失败 | 更新 README；远端接入前删除"可直接"表述（§9 A1） |
| G11 | 自动化测试缺失 | 仅有 `scripts/tui_smoke.py`；无 `tests/` | 改动 `manifest.py/diff_engine.py` 回归风险高 | 新建 `tests/`（§8） |
| G12 | 远端 GitLab/Gitee、LFS 配额与权限未验证 | 本地无 remote；仅本地 LFS | 不能承诺跨团队协作流程 | 明确为 [假设 A1/A2]，P3 验证 |

### 1.4 现状判断结论

- **可直接复用**：`header.py`、`inject_header.py`、`tui_smoke.py`，以及 `git_ops.py` 的仓库初始化/textconv/读取/LFS 能力、`diff_engine.py` 的各视图算法、`manifest.py` 的状态机与 Provenance 渲染思路。
- **需要小改**：`cli.py`（v2 适配、plan/export、去硬编码）、`tui.py`（字段与视图数、DAG、交互）、`webapp.py`（可选）。
- **需要实质改造**：`manifest.py` 的采集入口、多槽位模型、门禁顺序、来源字段；`git_ops.py` 的 tag 语义与提交原子性。
- **需要新建**：`sramver/collector.py`（目录扫描/分类/槽位）、`sramver/spec.py`（视图注册表与成熟度策略）、`sramver/export.py`（按版本物化目录）、`tests/`。

---

## 2. 基线调研结论

调研时间 2026-12-21。资料来源：
- git-plm/gitplm：<https://github.com/git-plm/gitplm>，TUI 章节 <https://github.com/git-plm/gitplm#-terminal-user-interface-tui>；README 已存档 `scratch/research/gitplm_README.md`。
- git-lfs/git-lfs：<https://github.com/git-lfs/git-lfs>（本机 git-lfs 3.7.1）。
- Manifest 模型：SiliconCompiler 数据模型文档 <https://docs.siliconcompiler.com/en/latest/user_guide/data_model.html>，以及本项目现有 `sramver/manifest.py`。
- OpenRAM：<https://github.com/VLSIDA/OpenRAM>（VERSION 1.2.50，默认分支 stable，1116 文件）。
- sky130_sram_macros：<https://github.com/VLSIDA/sky130_sram_macros>（默认分支 main，5 个宏目录 + `configs/` + 多 corner 的 `sram_1rw1r_32_256_8_sky130`）。

### 2.1 git-plm/gitplm（重点：TUI）

**项目事实**（Go 编写，使用 Bubble Tea / lipgloss / bubbles）：
- 核心是 **YAML 发布声明**：每个 IPN（`CCC-NNN-VVVV`）对应一个 release 配置文件，支持 `remove/add/copy/move/hooks/postHooks/required`（`required` 为 glob 校验），模板变量 `RelDir/SrcDir/IPN`；每次发布写 `<IPN>.log` 留痕；`MFG.md` / `CHANGELOG.md` 等特殊文件额外复制。
- **TUI 是 partmaster（CSV）编辑器，不是 Git 版本树浏览器**：`tui.go` 内实现模式状态机（`modeNormal/Search/Edit/ConfirmDelete/ParametricSearch`）、居中 overlay 弹窗（编辑/详情/发布输出可滚动）、动态帮助行、按 IPN 即时排序与保存；键位：`/` 快速搜索、`p` 按列参数化搜索（AND）、`e` 编辑、`a` 新增下一个 IPN、`c` 复制、`d` 删除（需确认）、`Tab` 切焦点、`q` 退出；设计记录见 `plans/2026-02-27-tui-interactive-features.md`。
- 它面向零件号/BOM/KiCad 库（含 HTTP 库服务），不管理 GDS/Liberty/LEF，也不做二进制差异或来源追溯。

**逐项适用性判断**：

| 项 | 结论 | 借鉴/改造说明 |
| --- | --- | --- |
| 声明式发布 + `required` 校验 | **借鉴** | 对应现有 `release.yaml.required_views` 与 `manifest.py:218-226` 的门禁；把校验从"事后"移到"事前"（修 G3），并允许 `required_globs` 扩展文件级检查 |
| 每次发布留 `.log` | **借鉴** | 已有 `release.log`，保留；建议同时写失败日志到 `.sramver/failures/`（不入库） |
| `hooks/postHooks` | **改造后借鉴** | 用于交付前/后的 DRC/CDC 检查与通知；但默认关闭，避免在 TUI 进程里执行任意命令（安全边界）；只在 `ingest` 服务端钩子配置中启用 |
| 模板变量 `RelDir/SrcDir/IPN` | **借鉴** | 映射为 `${macro}/${release}/${maturity}`；不引入 IPN 编号体系（SRAM 用 `macro/release` 已足够） |
| TUI 模式状态机（Normal/Search/Edit/Confirm/Parametric） | **借鉴** | 现有 TUI 只有 `BINDINGS:240-250` 的直键；改造成显式模式机：Normal 下 `/`→Search、`p`→Parametric、`Enter`→Detail overlay、`b`→Pin、`q`→Confirm |
| `p` 参数化 AND 搜索 | **借鉴（高价值）** | 在 Provenance 表支持 `view=, status=, maturity=, origin=, header_version=` 的 AND 过滤；实现为 `ParametricFilterScreen(ModalScreen)` |
| 居中 overlay 弹窗 | **借鉴（高价值）** | 现有详情直接挤在右栏（`tui.py:274-299`）；新增 `ReleaseDetailScreen` / `HelpScreen` / `ConfirmScreen`，可滚动显示 release 元数据 + 来源矩阵 + git show --stat |
| 动态帮助行 / 上下文键位提示 | **借鉴** | 替换固定 Footer，按当前模式/焦点显示可用键 |
| `/` 即时过滤 + 即时保存/排序 | **部分借鉴** | 过滤即时生效已有（`Input#filter-input`）；"立即保存"不采用——交付件只读不可变，TUI 不写源文件 |
| CSV partmaster / IPN 编码 / KiCad HTTP 库 | **不采用** | 与 SRAM 交付模型不匹配，且引入外部服务依赖 |
| TUI 直接编辑源文件 | **不采用** | 交付件必须经 `ingest` + git 提交形成审计链，TUI 只读 |
| Go 重写 | **不采用** | 现有 Python/Textual 栈已可用，重写成本大于收益 |

**gitplm 缺失、必须自建的部分**：Git DAG 与提交图（gitplm TUI 不显示）、git-lfs 大文件处理、header tag 解析、canonical 去头 diff、GDS XOR、.db 血缘。

### 2.2 git-lfs/git-lfs

- **定位**：存储层。已在本机验证 `.gitattributes` 规则、pointer 文件、`git lfs ls-files -l`、`git lfs smudge` 读取历史 blob。
- **可借鉴**：
  - `.gitattributes` 模式（已有 `*.gds/*.db/*.lib filter=lfs diff=lfs merge=lfs -text`）；
  - LFS pointer 检测（`git_ops.py:26,98-105`）与历史读取；
  - `git lfs ls-files -l <rev>` 做审计（`tui.py:479-494` 的 Audit Tab 已用）；
  - 可选 `git lfs lock` 用于未来多 writer 场景。
- **需要改造的地方**：
  - **LFS 与大文本的分界**：当前 `.lib` 进了 LFS（因为通常较大）。但 `.lib` 是文本且需要 textconv/diff；本机实测 textconv 只对 `.v/.lef/.cdl/.cpf/.avm` 配置，而 `.lib` 走 `diff=lfs`，不能直接用 git 文本 diff（当前由 `diff_liberty` 做语义 diff，可接受）。建议在 `spec.py` 将 `.lib` 标为 `lfs=true, semantic_diff=true`，并明确"由 sramver diff 而不是 git diff 看语义变化"；若希望 `git diff` 可读，可改为按大小阈值（如 >1 MB）进 LFS，但这会破坏 `*.lib` 通配规则，列为待决策项。
  - **远端配置**：`git lfs install --local` 后需 `git remote add` + `git lfs push`；GitLab/Gitee 的 LFS 开关、配额、SSH/HTTPS 凭据本机均未验证 **[假设 A1/A2]**。
  - **LFS 文件在 `git archive` 中只有 pointer**：按版本导出目录（§4.5 `sramver export`）必须用 smudge 读取，不能直接用 `git archive`；`export` 实现应复用 `read_blob_at_rev`。
- **不适用**：版本树/差异语义/来源追溯（LFS 不提供）；LFS 本身不解决"进版门禁"与"manifest 一致性"。

### 2.3 Manifest 式发布声明（本项目 + SiliconCompiler）

**两类 Manifest 基线**：
1. **本项目 `sramver.manifest.v1`**（`manifest.py:229-240`）：每次 ingest 生成 `archive/<macro>/manifest.json` + `release_meta.yaml` + `PROVENANCE.md` + `release.log`，把 release、maturity、branch、base_release、required_views 与每个视图的来源/哈希/header 固化；配合 `git tag <macro>/<release>` 形成不可变发布点。
2. **SiliconCompiler manifest 模型**（data_model 文档）：manifest 是运行与交付的唯一事实源；文件按 **fileset/filetype** 归类，记录 **hash** 与来源 **dataroot**（即记录"文件来自哪个根目录/包"，而不是只记录当前路径）；可记录输入依赖、工具参数与导入导出关系，支持跨流程审计与复现。

**可借鉴**：
- 发布声明（`release.yaml`）+ 生成物清单（`manifest.json`）+ 不可变发布点（annotated tag）"三件套"；
- manifest 记录**来源根**而不只是归档路径：在 v2 中增加 `source` 字段（来源文件相对配置路径、dataroot、声明文件哈希），实现"最新版本来源追溯"；
- **fileset/filetype 映射**：对应 `view`（avm/nldm/lef/db/cpf/verilog/gds/cdl）与 `filetype`（扩展名/用途），映射规则集中到 `spec.py`；
- 哈希完整性：raw + canonical 双哈希（已有）用于幂等与"仅元数据变化"识别。

**需改造**：
- v1 的 `views[view]` 为单文件，改为 `views[view].files.<slot>`，支持多 corner；
- 增加 `source`/`declaration`/`gate` 字段；
- 补齐版本标识：v1 的 `commit_sha` 未落盘（G6）；v2 不把 commit sha 写进自身（避免循环），由 tag + tag message 中的 `manifest_sha256` 绑定；`sramver provenance --rev <tag>` 解析；
- 明确 manifest 只由 `ingest` 生成，禁止 TUI/人工修改；diff/tree/provenance 全部从 rev 处读取 manifest（已如此，`manifest.py:77-81`）。

**不直接采用**：
- SiliconCompiler 的完整 schema 图/参数系统/工具驱动体系——本场景只需要交付件清单与来源，引入会过度设计；
- 以 manifest 取代 Git 历史：版本树仍由 Git 提交图提供，manifest 只是每个 release 的"快照清单"；
- 禁止把 commit_sha 回写进被 commit 的文件（鸡生蛋问题）：用 tag 注解/notes 绑定。

### 2.4 三基线对比与采用结论

| 维度 | Git + Git LFS | git-plm/gitplm | Manifest 式声明 | 本项目结论 |
| --- | --- | --- | --- | --- |
| 版本树/历史 | 原生 DAG、tag、分支、reflog | 仅用 Git 存储，TUI 不展示 DAG | 不提供 | 用 Git 原生 DAG；TUI 自建 DAG 视图 |
| 二进制大文件 | LFS pointer + smudge | 无 | 记录 hash | GDS/DB（及 .lib）走 LFS |
| 发布声明/门禁 | 无 | YAML required/hooks/模板 | manifest 唯一事实源 | release.yaml + spec 策略 + 前置门禁 |
| 留痕 | commit/tag（不可变） | 每 release `.log` | manifest + provenance | tag + manifest + PROVENANCE + release.log |
| 来源追溯 | `git log`/`blame` 弱 | 无 | fileset/hash/dataroot | manifest 来源字段 + provenance/history 命令 |
| 差异 | Git 文本 diff（binary 需 textconv） | 无 | 无 | 专用 diff 引擎（LEF/Liberty/GDS/CDL/CPF/Verilog/DB） |
| TUI 交互 | 无 | 模式机/overlay/参数化搜索/动态帮助 | 无 | 借鉴 gitplm 交互 + 自建 DAG/Provenance/Diff/Audit |
| 不适合直接用 | 无法表达语义差异、大文件仓库膨胀 | partmaster/IPN/KiCad/TUI 写文件 | 全量参数系统过重 | – |

**一句话结论**：**Git + LFS 做"事实存储"，Manifest 做"单版本事实源与来源账本"，gitplm 只借"发布声明与 TUI 交互模式"；差异、版本树、来源追溯由 sramver 自建。**

---

## 3. 总体架构与数据模型

### 3.1 架构分层与数据流

```
incoming/ 交付目录（compiler 输出或人工整理）
   │  scan + classify（collector.py + spec.py）
   ▼
release.yaml / plan（声明式输入，支持显式 views 覆盖自动扫描）
   │  plan（plan.py）：解析 + 继承推演 + 门禁预检（不写 archive）
   ▼
ingest（manifest.py）：临时目录 prepare → 原子 apply → manifest v2 / PROVENANCE / log
   │
   ▼
git_ops.py：git add/commit → annotated tag <macro>/<release>（tag message 绑定 manifest_sha256）
   │
   ├── cli.py tree / provenance / diff / history / export
   ├── diff_engine.py（LEF / Liberty / GDS XOR / CDL / CPF / Verilog / DB）
   ├── tui.py（Textual：DAG + Provenance + Diff + Audit + Detail overlay）
   └── webapp.py（可选 Dash 视图）
```

| 模块 | 文件 | 职责 | 状态 |
| --- | --- | --- | --- |
| 规格注册表 | `sramver/spec.py` | 视图名、扩展名、二进制/LFS、多槽位正则、成熟度门禁策略；唯一硬编码点 | **新建** |
| 采集器 | `sramver/collector.py` | 扫描 incoming、按扩展名归类、识别 slot、冲突检测、生成/合并 release.yaml 草稿 | **新建** |
| 计划器 | `sramver/plan.py` | 读声明 + 采集结果，计算 next manifest（含继承/删除/门禁），输出 plan JSON/表格；对应 `ingest --dry-run` | **新建** |
| 进版器 | `sramver/manifest.py` | 应用 plan（临时目录 + 原子替换）、写 manifest v2/Provenance/log、继承与门禁 | **改造** |
| Git 适配 | `sramver/git_ops.py` | 初始化、textconv、LFS 读取、commit、annotated tag、历史枚举（保留完整 parents） | **改造** |
| 差异引擎 | `sramver/diff_engine.py` | 各视图语义 diff（支持 slot 过滤） | **改造** |
| 导出器 | `sramver/export.py` | 按 tag 物化 `deliveries/<macro>/<release>/`（经 LFS smudge） | **新建** |
| CLI | `sramver/cli.py` | 子命令路由 | **改造** |
| TUI | `sramver/tui.py` | 交互界面 | **改造** |
| 测试 | `tests/` | 单测 + 集成 + TUI 无头测试 | **新建** |

### 3.2 目录与归档布局

```
<repo>/
├── archive/                              # 唯一事实归档（Git 跟踪，覆盖式当前树）
│   └── <macro>/
│       ├── manifest.json                 # manifest v2（每个 release 的快照）
│       ├── PROVENANCE.md
│       ├── release.log
│       ├── avm/<slot>.<ext>
│       ├── lef/<slot>.lef
│       ├── verilog/<slot>.v
│       ├── cpf/<slot>.cpf
│       ├── nldm/<slot>.lib                # 多 corner 时多个文件，如 TT_1p8V_25C.lib
│       ├── db/<slot>.db
│       ├── gds/<slot>.gds
│       └── cdl/<slot>.sp
├── deliveries/                           # 按交付版本物化（由 sramver export 生成，.gitignore）
│   └── <macro>/<release>/<view>/<slot>.*
├── .sramver/
│   ├── tmp/                              # 进版临时目录（原子 apply 用）
│   └── failures/                         # 门禁失败日志（不入库）
└── .gitattributes
```

**归档布局取舍**：

| 布局 | 目录形态 | 优点 | 缺点 | 结论 |
| --- | --- | --- | --- | --- |
| `overlay`（默认，现有实现） | `archive/<macro>/<view>/<slot>` 只保留当前版本，历史在 Git | 无重复存储（GDS 14.7 MB × N 版不重复占工作区）；diff/来源天然基于 `<rev>:path`；与现有 `manifest.py` 和 `git_ops.read_blob_at_rev` 兼容 | 不能用文件管理器直接浏览旧版目录 | **采用** |
| `versioned`（可选） | `archive/<macro>/<release>/<view>/<slot>` 每版本一份 | 直观看到版本目录 | 每版复制大文件，Git 对象膨胀、LFS 重复存储；与"覆盖刷新"语义冲突 | 作为 `sramver export` 的**非入库产物** `deliveries/`，而不是主归档 |
| `snapshot`（可选） | `archive/<macro>/<view>/<slot>/<release>/` | 单视图可追溯 | 下游取整套交付需拼装；manifest 路径与当前模型不一致 | 不采用 |

> 因此"按交付类型（view）和交付版本（release）组织归档目录"由两层满足：**类型维**在 `archive/<macro>/<view>/`，**版本维**通过 `git tag <macro>/<release>` 与 `sramver export` 生成的 `deliveries/<macro>/<release>/` 满足；同时可选子命令 `sramver archive --rev <tag>` 可把某个 tag 的 archive 树导出到任意目录。[假设 A14：下游若要求 Git 仓库内同时存在多版本目录，可把 `archive_layout: versioned` 作为配置项实现，但默认不启用]

### 3.3 规格注册表与数据模型

#### 3.3.1 `sramver/spec.py`（新建）

把当前分散在 `manifest.py:16-18`、`git_ops.py:12-24` 的常量收敛为唯一注册表：

```python
# sramver/spec.py
VIEW_SPECS = {
    "avm":     {"exact": [".avm"], "binary": False, "lfs": False, "multi_slot": False},
    "nldm":    {"exact": [".lib"], "binary": False, "lfs": True,  "multi_slot": True,
                "slot_regex": r"_(?P<slot>(?:TT|SS|FF)_\d+p\d+V_\d+C)\.lib$", "default_slot": "default"},
    "lef":     {"exact": [".lef"], "binary": False, "lfs": False, "multi_slot": False},
    "db":      {"exact": [".db"],  "binary": True,  "lfs": True,  "multi_slot": True, "default_slot": "default"},
    "cpf":     {"exact": [".cpf"], "binary": False, "lfs": False, "multi_slot": False},
    "verilog": {"exact": [".v", ".sv", ".vg"], "binary": False, "lfs": False, "multi_slot": False},
    "gds":     {"exact": [".gds", ".gds2", ".oas"], "binary": True, "lfs": True, "multi_slot": False},
    "cdl":     {"exact": [".cdl", ".sp", ".spi", ".cir"], "binary": False, "lfs": False, "multi_slot": False},
}

MATURITY_ORDER = ["early", "pre", "rel", "eco"]

MATURITY_POLICY = {
    "early": {"required_views": ["avm", "lef", "verilog", "cpf"], "allow_downgrade": False},
    "pre":   {"required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"], "allow_downgrade": False},
    "rel":   {"required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"],
              "require_all_nldm_slots": True, "allow_downgrade": False},
    "eco":   {"required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"],
              "allowed_deliver_views": None,  # None=不限制；可配置为 ["gds","cdl"] 白名单
              "allow_downgrade": False},
}
```

说明：
- `slot` 规则：`multi_slot` 为真时按 `slot_regex` 提取（如 `sram_1rw1r_32_256_8_FF_1p7V_0C.lib` → `FF_1p7V_0C`）；无法匹配则用 `default_slot`，但同一视图出现第二个 `default` 文件即报冲突。非多槽位视图固定 `slot="default"`；OpenRAM 的 `_TT_1p8V_25C.lib` 正好匹配正则，得到 `TT_1p8V_25C`。
- 现有 PoC 的多 corner 支持尚未实测，`slot_regex` 与 `require_all_nldm_slots` 为设计 **[假设 A4]**。
- 现有实现把 `.lib` 设为 LFS（`git_ops.py:14`），此处保持 `lfs=True` 以兼容已有仓库；若要 `git diff` 可读需另评估（见第 2.2 节）。

#### 3.3.2 `release.yaml` v2 声明

```yaml
declaration_version: 2
macro: sky130_sram_2kbyte_1rw1r_32x512_8
release: v1.1_eco
maturity: eco
base_branch: main
description: "ECO: widen CDL poly and add filler GDS shape"
incoming_dir: ./incoming/v1.1_eco       # 可选；存在则自动扫描
required_views: [avm, nldm, lef, db, cpf, verilog, gds, cdl]  # 可选；缺省取 MATURITY_POLICY
views:                                  # 可选：显式声明覆盖自动扫描（优先级最高）
  gds: ./incoming/v1.1_eco/sky130_sram_2kbyte_1rw1r_32x512_8.gds
  cdl: ./incoming/v1.1_eco/sky130_sram_2kbyte_1rw1r_32x512_8.sp
slots:                                  # 可选：显式指定 slot
  nldm:
    TT_1p8V_25C: ./incoming/v1.1_eco/lib/sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib
remove: []                              # 可选：显式删除的 view/slot，如 [{view: cdl, slot: default}]
db_source_lib: nldm                     # 可选：db 血缘对比的源视图
tags: ["ECO-MET4-FIX"]                  # 可选：附加到 git tag annotation / manifest
```

兼容性：v1 的 `views: {avm: path, ...}` 仍被接受，按 `slot="default"` 归一化（`manifest.py` 读入时检测 `declaration_version` 缺省或 1）。

#### 3.3.3 `manifest.json` v2 模型

```json
{
  "schema": "sramver.manifest.v2",
  "macro": "sky130_sram_2kbyte_1rw1r_32x512_8",
  "release": "v1.1_eco",
  "maturity": "eco",
  "branch": "main",
  "base_release": "v1.0_rel",
  "description": "ECO: widen CDL poly and add filler GDS shape",
  "ingested_at": "2026-12-21T12:10:00+08:00",
  "declaration": {
    "path": "staging/v1.1_eco/release.yaml",
    "sha256": "…"
  },
  "gate": {
    "required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"],
    "required_slots": {"nldm": ["TT_1p8V_25C"]},
    "missing_required": [],
    "passed": true
  },
  "views": {
    "avm": {
      "files": {
        "default": {
          "filename": "sky130_sram_2kbyte_1rw1r_32x512_8.avm",
          "rel_path": "archive/sky130_sram_2kbyte_1rw1r_32x512_8/avm/sky130_sram_2kbyte_1rw1r_32x512_8.avm",
          "source": "incoming/v0.1_early/sky130_sram_2kbyte_1rw1r_32x512_8.avm",
          "status": "INHERITED",
          "content_origin_release": "v0.1_early",
          "delivered_release": "v0.1_early",
          "header_origin_release": "v0.1_early",
          "inherited_from": "v1.0_rel",
          "last_touched_release": "v0.1_early",
          "size_bytes": 512,
          "raw_sha256": "…",
          "canonical_sha256": "…",
          "header": {"create_by": "eng00001", "date": "2026-05-10 09:15:00", "version": "100a"}
        }
      }
    }
  },
  "db_lineage": {
    "nldm_slots": ["TT_1p8V_25C"],
    "declared_source_lib": "nldm",
    "embedded_db_meta": {"format": "Synopsys-Liberty-DB-Sim", "source_lib": "…"},
    "lineage_verified": true
  }
}
```

注：上例只展开 `avm`，其余视图（`nldm/db/gds/cdl/...`）按 `files.<slot>` 同构展开。

**视图/槽位字段语义**（解决 G5）：

| 字段 | 定义 | 更新时机 | 与 v1 `origin_release` 的关系 |
| --- | --- | --- | --- |
| `status`（聚合） | 该视图本版最终状态：`ADDED/MODIFIED/METADATA_ONLY/UNCHANGED/INHERITED`；有多个 slot 时任一 slot 变化取最大（优先级 ADDED>MODIFIED>METADATA_ONLY>UNCHANGED>INHERITED） | 每次 ingest 计算 | 同 v1 |
| `content_origin_release` | canonical 内容（去头后）最近一次发生变化的 release | ADDED/MODIFIED 时=当前 release；否则保持 | 即 v1 `origin_release` 的"内容语义" |
| `delivered_release` | 该文件最近一次随交付声明进入（任何刷新，含 header-only）的 release | 本次交付出现时=当前 release；继承时保留 | v1 缺失 |
| `header_origin_release` | 文件顶部 header 最近一次变化的 release | 原始字节 raw_sha256 变化且含 header 时=当前 release；否则保持 | v1 缺失；用于解释"header 100c 来自 v0.5_pre，而内容来自 v0.1_early" |
| `last_touched_release` | 该文件/视图最后一次被本工具处理的 release（兼容字段） | 本次交付时=当前 release；继承保持 | 同 v1 名义，但 v2 继承时不再改写 |
| `inherited_from` | 最近一次"未交付而直接继承"的来源版本（链式追溯用） | 继承时=上一 manifest release | v1 缺失 |
| `source` | 声明/扫描得到的原始来源路径（相对 repo 根） | 本次交付出现时写；继承保留 | v1 缺失（SiliconCompiler dataroot 思想） |
| `slot` / `files` | `files.<slot>` 键 | 多槽位按 slot 覆盖 | v1 单文件无法表达 |

**兼容读取**：`load_manifest_at_rev` 对 `schema == "sramver.manifest.v1"` 做内存适配：`views[v]` → `{"files": {"default": {…, content_origin_release: origin_release, delivered_release: last_touched_release, header_origin_release: last_touched_release if header else None}}}`；新写入一律 v2。`cli.py`、`diff_engine.py` 只面向 v2 归一化结构。

#### 3.3.4 Git 对象与发布点

- 每个 release 生成 **annotated tag**，不再使用 `-f`：
  - `git_ops.commit_and_tag(repo_dir, message, tag_name, tag_message)` 改为 `git tag -a <tag> -m <tag_message>`；若 `git rev-parse -q --verify refs/tags/<tag>` 已存在则 **失败**（除非显式 `--retag`，且重打只用于修复损坏 tag 并用新 tag 名）。
  - `tag_message` 示例：
    ```
    release v1.1_eco (maturity=eco)
    macro=sky130_sram_2kbyte_1rw1r_32x512_8
    manifest_sha256=<sha256 of archive/<macro>/manifest.json at this commit>
    parent_release=v1.0_rel
    ```
- **不再把 `commit_sha` 写进 manifest**：它无法自洽（commit 在 manifest 之后）。删除 `manifest.py:274-276` 的 `commit_sha`/`tag` 赋值；读取方通过 `git rev-parse <tag>` 取得提交、`git show <tag>:archive/<macro>/manifest.json` 取得清单，并通过 `git tag -n20 <tag>` 校验 `manifest_sha256`。可选 `git notes add -m "manifest_sha256=…" <commit>` 作为不改 tag 的冗余备份。
- 提交前 `git status --porcelain` 必须只包含本次 plan 涉及文件；禁止 `git add -A` 吞入无关改动（改为 `git add -- <paths>`，`git_ops.py:122-127`）。

### 3.4 改造映射（文件级）

| 文件 | 新建/改动 | 具体改动 | 验收点 |
| --- | --- | --- | --- |
| `sramver/spec.py` | 新建 | `VIEW_SPECS`、`MATURITY_POLICY`、`slot_for(view, filename)`、`view_for_ext(ext)`、`extension_map()` | `pytest tests/test_spec.py` |
| `sramver/collector.py` | 新建 | `scan_incoming(path, macro)`→候选 `{view, slot, src, filename}`；冲突/未知扩展名报告；`merge_declaration(scanned, explicit)` | `python -m sramver scan --incoming ... --json` |
| `sramver/plan.py` | 新建 | `build_plan(repo_dir, config_path)` 调 collector + 读 prev manifest + 继承推演 + 门禁预检，返回 `{actions, next_manifest, gate, errors}`；不写任何文件 | `sramver plan --dry-run` 对 `staging/v1.0_rel` 输出 8 视图最终清单 |
| `sramver/manifest.py` | 改造 | `ingest_release` 拆为 `plan → apply`；archive 写入用 `.sramver/tmp/<release>/` 准备后原子替换；门禁在 apply 前；v2 字段；删除 `CANONICAL_VIEWS` 硬编码（引自 spec）；`render_provenance_md` 增列；失败写 `.sramver/failures/<release>-<ts>.log` 且不触碰 archive | `pytest tests/test_manifest.py`；故意缺视图时 archive 不变 |
| `sramver/git_ops.py` | 改造 | `commit_and_tag` 改 annotated + 禁止覆盖 + 定向 add；`list_all_commits` 输出保留完整 `parents`（现为每个父的 short 7 位，需同时保留 full 供 DAG 布局）；从 spec 生成 `.gitattributes`；`git lfs ls-files` 保持 | `git cat-file -t <tag>` = `tag`；重复 tag 报错；`tests/test_git_ops.py` |
| `sramver/diff_engine.py` | 改造 | 适配 v2 `files.<slot>`；`--view` 支持 `nldm:TT_1p8V_25C`；新增 slot 级对比；扩展 CDL 实例级/CPF/Verilog 端口差异；GDS 多 slot 循环 | `python -m sramver diff … --json` 在 slot 上输出 |
| `sramver/cli.py` | 改造 | 新增 `scan`、`plan`、`export`、`history`；`ingest --dry-run`；`build_tree_data` 视图总数取自 `len(VIEW_SPECS)`（G7）；`provenance` 输出新列 | 命令冒烟 |
| `sramver/export.py` | 新建 | `export_release(repo_dir, macro, rev, out_dir, views=None)` 用 `read_blob_at_rev`（LFS smudge）写 `<out>/<view>/<slot><ext>` + 复制 manifest/PROVENANCE | `python -m sramver export …` 产出一套可读文件 |
| `sramver/tui.py` | 改造 | v2 字段；视图列数动态；DAG 泳道；`ModalScreen` overlay；模式状态机（第 6.3 节） | `scripts/tui_smoke.py` 扩展断言 |
| `README.md` | 改造 | 更新目录树、补 `tui_smoke.py`/`docs/` 链接、删除未验证的"直接 push"承诺、注明假设 | 文档评审 |
| `tests/` | 新建 | `test_header.py`、`test_spec.py`、`test_collector.py`、`test_manifest.py`、`test_diff_engine.py`、`test_dag_layout.py` | `pytest -q` 退出码 0 |

---

## 4. 交付件收集与进版刷新流程

### 4.1 按交付类型与交付版本组织归档

| 交付类型（view） | 归入路径 | 扩展名 | 二进制 | LFS | 槽位 |
| --- | --- | --- | --- | --- | --- |
| avm | `archive/<macro>/avm/` | `.avm` | 否 | 否 | `default` |
| nldm | `archive/<macro>/nldm/` | `.lib` | 否 | 是 | 多 corner |
| lef | `archive/<macro>/lef/` | `.lef` | 否 | 否 | `default` |
| db | `archive/<macro>/db/` | `.db` | 是 | 是 | `default`（可扩展多工艺库） |
| cpf | `archive/<macro>/cpf/` | `.cpf` | 否 | 否 | `default` |
| verilog | `archive/<macro>/verilog/` | `.v/.sv/.vg` | 否 | 否 | `default` |
| gds | `archive/<macro>/gds/` | `.gds`（可扩 `.oas`） | 是 | 是 | `default` |
| cdl | `archive/<macro>/cdl/` | `.cdl/.sp/.spi/.cir` | 否 | 否 | `default`（可扩展多工艺） |

命名约定：`archive/<macro>/<view>/<slot><ext>` 中，单槽位视图 slot 取源文件名主干（如 `sky130_sram_2kbyte_1rw1r_32x512_8`）；多槽位视图取识别出的 corner 串（如 `TT_1p8V_25C`）；扩展名保持源扩展名。**同一 view 下出现不同扩展名视为潜在冲突**（如 `.cdl` 与 `.sp` 同时出现）——collector 报 `CONFLICT`，需在 `slots:` 显式指定或改名后再进版。

按**交付版本**组织：
1. Git 内：每个 release 是一个 commit + annotated tag `<macro>/<release>`；`git show <tag>:archive/<macro>/manifest.json` 即该版本的清单与来源。
2. 文件系统内（物化）：`python -m sramver export --repo demo_repo --macro <macro> --rev <macro>/<release> --out deliveries/<macro>/<release>` 生成：

```
deliveries/<macro>/<release>/
├── manifest.json
├── PROVENANCE.md
├── avm/…  lef/…  verilog/…  cpf/…  nldm/…  db/…  gds/…  cdl/…
```

3. 若需要"一个目录下同时看到所有历史版本"，由 `deliveries/<macro>/<release>/` 并列自然形成，可随时从 tag 重建。

### 4.2 交付件自动收集（`collector.py`）

**扫描规则**：
- 输入：`incoming_dir`（`release.yaml` 指定）或 `--incoming <dir>`（`sramver scan/plan` 参数）。
- 递归扫描，忽略：`.git/`、隐藏目录、`__pycache__/`、`*.log`、`*.html`、`*.py`、`run_*.sh`、`setup.tcl`（可由 `spec.IGNORE_NAMES/IGNORE_EXT` 配置）。对应 sky130_sram_macros 每个宏目录里混有 HTML 报告、DRC/LVS 脚本与日志的现状，避免误收。
- 扩展名→view 映射取自 `spec.VIEW_SPECS`；未知扩展名记入 `unknown[]` 报告（不静默忽略）。
- slot 识别：`multi_slot` 视图按 `slot_regex` 从文件名提取；否则 `default`。同名 slot 多文件 → `CONFLICT`。
- **解析优先级**：`views` 显式声明 > `slots` 显式声明 > `incoming_dir` 自动扫描。显式声明与扫描到同一 view 时以显式为准并告警 `SHADOWED`。
- 校验清单：
  1. 文件存在、可读、大小 > 0；
  2. 二进制视图不做 UTF-8 解码（现有 `analyze_file(is_binary=True)` 已处理，`header.py:101-125`）；
  3. 文本视图 header 解析结果：缺失时不阻断，写 `header_missing: true` 并在 `release.log` 告警（对应 OpenRAM 原始文件无 tag 的现状，见第 7.1 节）；`header.version` 与 `manifest.release` 不一致时保留原值并告警 `HEADER_VERSION_MISMATCH`（不自动改写文件头）；
  4. 必需视图/槽位满足 `MATURITY_POLICY`（见第 4.3 节）。

**扫描结果数据结构**（plan 内部）：
```json
{
  "macro": "sky130_sram_2kbyte_1rw1r_32x512_8",
  "candidates": [
    {"view": "lef", "slot": "default", "ext": ".lef",
     "src": "incoming/v0.2_early/sky130_sram_2kbyte_1rw1r_32x512_8.lef",
     "target": "archive/sky130_sram_2kbyte_1rw1r_32x512_8/lef/sky130_sram_2kbyte_1rw1r_32x512_8.lef"}
  ],
  "unknown": [],
  "conflicts": [],
  "warnings": []
}
```

`sramver/collector.py` 建议接口：`scan_incoming(incoming_dir, macro, specs=VIEW_SPECS) -> ScanResult`、`merge_with_declaration(scan, cfg) -> list[Candidate]`；CLI 新增 `python -m sramver scan --incoming <dir> --macro <macro> --json`。

### 4.3 成熟度进版与门禁

| maturity | 语义 | required_views（缺省，可由 release.yaml 覆盖） | 额外校验 | 说明 |
| --- | --- | --- | --- | --- |
| `early` | 早期样片/预研 | `avm, lef, verilog, cpf` | – | 与 PoC v0.1_early 一致 |
| `pre` | 预发布 | 全部 8 视图 | – | 允许 nldm 只有部分 corner（设计） |
| `rel` | 正式发布 | 全部 8 视图 | `require_all_nldm_slots` | 缺任一必需视图/槽位则阻断 |
| `eco` | 工程变更 | 全部 8 视图（继承可补齐） | 可配置 `allowed_deliver_views` 白名单（如只允许 `gds/cdl`） | 实际只交付改动视图，其余继承 |

**门禁语义（修复 G3 并与现有行为对齐）**：
- 现有实现（`manifest.py:218-226`）检查的是 `new_views`，而 `new_views` 在步骤 2 已并入 `INHERITED` 视图，因此"required 全 8 但本版只交付 3 个"可以通过（`v1.0_rel` 实测通过）。v2 保留该语义（**required 指最终 manifest 必须具备**），但把检查提前到 plan 阶段；另加**交付完整性**可选策略 `require_delivered_views`（默认关闭，避免破坏现有增量交付习惯）。
- **成熟度单调不降级**：新 release 的 `MATURITY_ORDER` 排名不得低于 `base_release`（否则报 `MATURITY_DOWNGRADE`）**[假设 A5：当前代码未实现，为 v2 策略]**；客户分支从旧 tag 分叉（如 `custA` 从 `v1.0_rel` 起）时，`base_release` 为分叉点，按分叉点比较。
- `eco` 允许的可交付视图白名单默认 `None`（不限制）；若配置为 `["gds","cdl"]`，则其余视图只能继承或保持不变，显式交付不在白名单的视图则阻断（`OUT_OF_SCOPE_VIEW`）**[假设 A5]**。
- 所有不满足项写入 `.sramver/failures/<release>-<timestamp>.log`，**不修改 archive、不创建 commit/tag**。

### 4.4 进版流程（scan → plan → gate → apply → manifest → commit/tag → verify）

| 步骤 | 动作 | 实现位置 | 命令/产物 |
| --- | --- | --- | --- |
| 1 scan | 扫描 incoming（或取显式 views），生成候选清单 | `collector.py` | `python -m sramver scan --incoming incoming/v0.2_early --macro <macro> --json` |
| 2 plan | 读 prev manifest，推演每个 view/slot 的状态、继承、slot 继承、删除、门禁；输出 actions | `plan.py` | `python -m sramver plan --repo demo_repo --config staging/v0.2_early/release.yaml --json`；**不写文件** |
| 3 gate | 校验 required/槽位/成熟度/冲突；失败写 `.sramver/failures/` 并退出非 0 | `plan.py` + `manifest.py` | 失败输出 `gate: missing_required=[...]` |
| 4 apply | 在 `.sramver/tmp/<release>/` 下生成完整 `archive/<macro>/` 新树（未变文件复制/硬链接，变更文件来自 incoming），复算哈希后原子替换 `archive/<macro>/` | `manifest.py` | 文件系统 rename；Windows rename 失败时回退为"逐文件替换 + 失败恢复备份" |
| 5 manifest | 写 `manifest.json`、`PROVENANCE.md`、`release_meta.yaml`、`release.log` | `manifest.py` | 写入 `.sramver/tmp` 后随 apply 一起换入 |
| 6 commit/tag | `git add -- archive/<macro>`；`git commit -m "release <macro>/<release>: …"`；`git tag -a <macro>/<release> -m "…manifest_sha256=…"` | `git_ops.py` | `git log` / `git tag -n` |
| 7 verify | 校验 tag 为 annotated、manifest 可读、gate.passed、工作区 clean | `cli.py`/`manifest.py` | `git status --porcelain` 为空；`git cat-file -t <tag>` = `tag` |

**失败与回滚**：
- apply 前失败：archive 未动，删除 tmp 即可；`sramver plan` 可重复执行。
- commit 前失败：从备份恢复（或 `git checkout -- archive/<macro>`），删除 tmp。
- commit 后校验失败：不移除/不改写 tag；用新 release 或 `git revert <commit>` 修复，**禁止 `git tag -f` 重写发布点**。
- 现有 `git_ops.py:122-127` 的 `tag -f` 改为报错：`ERROR: tag <macro>/<release> already exists; release tags are immutable`。

### 4.5 覆盖刷新与历史保留规则

1. **单文件视图（single_slot）**：本版交付该视图 → 覆盖 `archive/<macro>/<view>/<file>`；旧内容由 Git 历史保留；状态判定：无 prev → `ADDED`；canonical 变化 → `MODIFIED`；仅 raw 变化 → `METADATA_ONLY`；完全相同 → `UNCHANGED`（更新 `delivered_release`、`source`，不更新 `content_origin_release`）。
2. **多槽位视图（multi_slot，如 nldm）**：本版交付某 slot → 仅覆盖该 slot 文件，未交付 slot 继承保留；若槽位命名变化（如 `TT_1p8V_25C` → `tt_1p8v_25c`）视为新 slot + 旧 slot 仍在（需显式 `remove` 才删）；冲突检测在 plan 阶段。
3. **未交付视图**：整体继承 prev 的 `files`，`status=INHERITED`，`inherited_from=prev.release`；`content_origin_release/delivered_release/header_origin_release` 保持；`last_touched_release` 保持（v2 继承不再改写，避免误导）。
4. **显式删除**：`remove: [{view, slot}]` 在 apply 阶段删除对应文件并从 manifest `files` 移除，记录 `REMOVED` 到 `release.log`；若删除的是 required 视图且无继承来源，门禁失败。历史版本中该文件仍可通过旧 tag 读取（Git 不 rewrite）。
5. **不变量**：
   - 任意 tag 下 `archive/<macro>/manifest.json` 与归档文件哈希一致（apply 后校验）；
   - 同一 tag 不可覆盖；历史提交不做 rebase/amend 重写；
   - 回归修复用**新 release**（如 `v1.2_eco1`）表达，不删除旧 tag；
   - `last_touched_release`/`delivered_release` 只记录"交付事件"，不等于内容来源（G5 修复见第 3.3.3 节）。
6. **历史保留的两种读取路径**：
   - `python -m sramver diff --repo <repo> --macro <macro> <tagA> <tagB>`（读 Git 对象，不依赖工作区）；
   - `python -m sramver export --repo <repo> --macro <macro> --rev <tag> --out deliveries/<macro>/<release>`（物化目录；LFS 文件经 `read_blob_at_rev` 自动 smudge）。
7. **.db 血缘**：现有 `manifest.py:199-216` 从 `.db` 内嵌 `SRAMVER_DB_META:` 提取（PoC 模拟文件）；真实 Synopsys/Cadence `.db` 为二进制闭源格式，不能解析内嵌标记，需在 `release.yaml` 提供 sidecar 声明（`db_source_lib: nldm` + 生成脚本登记的 `source_lib_sha256`）**[假设 A3]**；`diff_revisions` 中 `db` 分支只比 SHA256 + 血缘，v2 增加 `db.stale` 判定（nldm 变化而 db 未变时告警）。

---

## 5. Tag 解析、差异对比与来源追溯

### 5.1 文本交付件顶部 tag 的解析方式

**输入形态**（用户给定样例，也是 `scripts/inject_header.py:21-71` 生成的格式）：

```
#==============================================================================
# Create by : eng00001
# Date : 2026-06-25 18:38:51
#==============================================================================
# Tool Name : DemoSRAM Compiler(STD)
# Version : 100e
# Build Date : 2026-06-17
# Tag :
#==============================================================================
```

**解析字段与映射**（`sramver/header.py:10-17` `HEADER_FIELD_MAP`）：

| 文件头字段 | manifest 键 | 类型 | 示例 | 说明 |
| --- | --- | --- | --- | --- |
| `Create by` | `create_by` | string | `eng00001` | 交付人（工号），原样保留 |
| `Date` | `date` | string | `2026-06-25 18:38:51` | 交付时间；不强行转 datetime，保留原格式以便原文比对 |
| `Tool Name` | `tool_name` | string | `DemoSRAM Compiler(STD)` | 生成工具名 |
| `Version` | `version` | string | `100e` / `100e-eco1` / `100e-custA` | **按字符串处理**，不能用浮点；支持后缀 |
| `Build Date` | `build_date` | string | `2026-06-17` | 编译器构建日期 |
| `Tag` | `tag` | string | `ECO-MET4-FIX`（空则为空串） | 交付标签/变更单号，可为空 |

**解析算法（已实现，可直接复用）**：
1. 只扫描文件前 `max_lines=40` 行（`parse_header_and_span`，`header.py:27-85`）；支持 `#`、`//`、`/* ... */`、`*` 四种注释前缀。
2. 用 `RULE_LINE_RE`（`header.py:19`，`^\s*(?:#|//|/\*|\*)?\s*={10,}\s*(?:\*/)?\s*$`）识别分隔线（至少 10 个 `=`）；累计 3 条规则线后视为 header 结束（若下一行是 `*/` 一并计入）。
3. 用 `KV_RE`（`header.py:20-23`，大小写不敏感）匹配 `Create by|Date|Tool Name|Version|Build Date|Tag`，允许前缀 `#`/`//`/`/*`/`*` 与尾部 `*/`。
4. 遇到空行且已在 header 块内、规则线 ≥ 3 条则停止；遇到非 header 行退出；无 header 返回 `(None, 0)`，`body_start=last_header_line+1` 并跳过空行。
5. 文本 `raw_sha256` 与去头后的 `canonical_sha256` 分别计算（`analyze_file`，`header.py:101-125`）；`.lib` 额外剔除 `date : ...;` / `comment : ...;` 噪声行（`LIB_NOISE_RE`，`header.py:24`，`strip_header_text` `header.py:88-94`）。

**验证命令**（在项目根目录执行；Windows PowerShell）：

```powershell
# 1) 原始 OpenRAM 文件没有编译器 header（预期 header=None, body_start=0）
python -c "import json; from sramver.header import analyze_file; r=analyze_file(r'samples/sky130_sparse/sky130_sram_2kbyte_1rw1r_32x512_8/sky130_sram_2kbyte_1rw1r_32x512_8.lef'); print(json.dumps({'header': r['header'], 'raw': r['raw_sha256'][:12], 'canonical': r['canonical_sha256'][:12]}, ensure_ascii=False, indent=2))"

# 2) 注入 header 后的 staging 文件可解析出 6 个字段
python -c "import json; from sramver.header import analyze_file; r=analyze_file(r'staging/v1.1_eco/sky130_sram_2kbyte_1rw1r_32x512_8.cdl'); print(json.dumps(r['header'], ensure_ascii=False, indent=2))"
```

预期（v1.1_eco CDL）：`version="100e-eco1"`、`tag="ECO-MET4-FIX"`、`create_by="eng00001"`、`date="2026-07-08 11:05:30"`、`build_date="2026-07-06"`。

**字段边界与增强建议**：
- `Tag` 为空（`Tag :`）时保持空串，不填 `None`，避免 diff 中无意义的 null/"" 抖动。
- `Version` 是编译器版本（如 `100e`）还是交付版本（如 `v1.1_eco`）**是两个概念**：manifest 的 `release` 由发布声明决定，header.version 只作为文件属性记录；两者不一致时仅告警（`HEADER_VERSION_MISMATCH`），不阻断。
- 建议新增 `header.schema_version` 与 `header.line_no` 供溯源；支持带 BOM/CRLF 读取（现为 `utf-8 errors=replace`）；若未来出现 `# @version: ...` 等变体，可在 `KV_RE` 增加别名但保持 `HEADER_FIELD_MAP` 向后兼容。
- 注入工具 `scripts/inject_header.py` 的样式映射（`STYLE_MAP` `:9-18`）：`.lef/.cpf/.avm → #`、`.v/.sv → //`、`.cdl/.sp → *`、`.lib → /* */`；试验中用它为 OpenRAM 原始文件补 tag（原文件无 tag，见第 7.1 节）。

### 5.2 版本间差异对比

**总览**（实现与实测结果均来自本机 `demo_repo`，命令见本节末尾）：

| 视图 | 实现位置 | 本机实测（版本对） | 输出要点 | 现有局限/扩展方向 |
| --- | --- | --- | --- | --- |
| LEF | `diff_engine.py:33` `_parse_lef_structure`、`:83` `diff_lef` | `v0.1_early → v0.5_pre` | PIN `din0[0]`（`met4`）RECT `115.6 0.0 115.98 1.06 → 115.6 0.0 116.10 1.20`；OBS `met3` 矩形数 `61 → 62`，新增 `10.00 10.00 20.00 20.00` | 仅 SIZE/PIN/OBS；扩展 MACRO 属性、PIN 增删、层统计、通孔 |
| NLDM (.lib) | `diff_engine.py:126` `_parse_liberty_luts`、`:181` `diff_liberty` | `v0.5_pre → v1.0_rel` | 8 张查找表，2 张变化（`cell_rise`，`dout0`/`dout1`）；`max_abs_delta=0.018515 ns`，`max_rel_pct=+3.5%` | 只解析 4 类模板（`cell_rise/cell_fall/rise_transition/fall_transition`）；扩展 pin 电容/约束、`area`、多 corner 按 slot 对比 |
| GDS | `diff_engine.py:253` `diff_gds`（`gdstk.boolean(..., "xor")`） | `v1.0_rel → v1.1_eco` | 顶层单元 161 个 cell；`L71/D20` 多边形 `3987 → 3988`，XOR 多边形数 1，`xor_area=10.0 µm²`，XOR bbox `[[685.0,10.0],[689.0,12.5]]`；整体 bbox 从 `683.1` 变到 `689.0` | 按 (cell, layer, datatype) 聚合 XOR；大 GDS 耗时线性上升；gdstk 为可选依赖（惰性 import，未安装时该视图返回 error 不影响其它视图） |
| DB | `diff_revisions` 的 db 分支（比 SHA256 + 血缘） | `v0.5_pre → v1.0_rel` | `raw_sha256` 前缀 `3019b8f8adfa → bef24582e742`；`lineage_verified=True`；源 lib 哈希来自 nldm | 真 `.db` 为闭源二进制，当前为 PoC 模拟文件（含 `SRAMVER_DB_META:`）[假设 A3] |
| CDL | `diff_engine.py:338-368` `_structural_summary_text` + unified diff | `v0.5_pre → v1.0_rel` | `X0 W 0.21 → 0.24`；`subckt=94 / instance=18029` 不变 | 改为实例级解析（X 实例名、master、W/L 参数表），支持多行续行 |
| CDL（ECO） | 同上 | `v1.0_rel → v1.1_eco` | `X4 W 0.21 → 0.22` | 同上 |
| CPF | `_structural_summary_text`（正则 `create_power_domain/mode -name`） | `v1.0_rel → v1.0_rel-custA` | `power_domains [PD_CORE] → [PD_CORE, PD_RET_CUSTA]`；`power_modes [PM_ACTIVE] → [PM_ACTIVE, PM_SLEEP_CUSTA]` | 扩展 isolation/level_shifter/state 表、domain 电压属性 |
| Verilog | `_structural_summary_text`（parameter_count）+ unified diff | `v0.1_early → v0.5_pre` | `METADATA_ONLY`：header `100a/eng00001/2026-05-10 09:15:00 → 100c/eng00002/2026-06-02 14:25:00`；textconv git diff 0 字节 | 增加端口/参数列表结构 diff；与 `git diff` 互补 |
| AVM | `diff_revisions` else 分支（strip header 后 unified diff） | 已进版，未在 PoC 单独改 AVM | 通用文本 diff | 格式为 PoC 自造样例 [假设 A6]；真实 AVM 语法需补充结构解析 |

**GDS 的 XOR 验收推断**：注入矩形 `(685,10)-(689,12.5)` 属于 `L71/D20`，面积 `4 × 2.5 = 10.0 µm²`，与实测 `xor_area=10.0`、`xor_polygon_count=1` 吻合，说明 GDS 差异是几何层 XOR，而非字符串比较。

**调用命令**（完整 tag 名；`--view` 可限定单视图；`--json` 输出结构化结果）：

```powershell
$M = "sky130_sram_2kbyte_1rw1r_32x512_8"
python -m sramver diff --repo demo_repo --macro $M "$M/v0.1_early" "$M/v0.5_pre"
python -m sramver diff --repo demo_repo --macro $M "$M/v0.5_pre" "$M/v1.0_rel" --json
python -m sramver diff --repo demo_repo --macro $M "$M/v1.0_rel" "$M/v1.1_eco" --view gds
python -m sramver diff --repo demo_repo --macro $M "$M/v1.0_rel" "$M/v1.0_rel-custA" --view cpf
```

**textconv 去噪验证**（HEADER-only 的 Verilog 刷新不应产生 diff 噪声）：

```powershell
git -C demo_repo diff --stat "$M/v0.1_early" "$M/v0.5_pre" -- "archive/$M/verilog/$M.v"
git -C demo_repo diff --no-textconv "$M/v0.1_early" "$M/v0.5_pre" -- "archive/$M/verilog/$M.v"
```

预期：带 textconv（默认，依据 `diff=sram_strip_header`）输出为空/0 行变更；加 `--no-textconv` 输出 header 变化（Create by / Date / Version 100a→100c / Build Date，实测约 14 行）。实现见 `git_ops.py:46-95`（Windows 写 `.git/sramver-textconv.py`，POSIX 写 `.sh`；`textconv_file` 在 `header.py:128-132`）。

**本机做过的最小修复**（使上述验证在 Windows 可复现）：
- `sramver/diff_engine.py`：`import gdstk` 改为 `diff_gds` 内惰性导入，未安装时仅 GDS 视图报错（`gdstk is not installed; run: python -m pip install gdstk`），不拖垮 `import sramver.cli`。
- `sramver/git_ops.py` `init_repo`：Windows 生成 `.git/sramver-textconv.py` 并用 `"<python>" "<script>"` 配置 textconv（原 bash `.sh` 在 Windows 下路径反斜杠被吞）。
- `sramver/cli.py` `cmd_textconv` 与 `scripts/tui_smoke.py`：输出改为 UTF-8，避免 Windows gbk 下 `▸` 编码错误。

### 5.3 最新版本来源追溯

**来源追溯要回答的三个问题**：
1. 当前 `archive/<macro>/<view>/<slot>` 里的文件**最初内容**来自哪个 release？（`content_origin_release`）
2. 它的**文件头/元数据**最后一次刷新来自哪个 release？（`header_origin_release` + `delivered_release`）
3. 它从哪个 release **继承**而来、由哪个 commit/tag 固化？（`inherited_from`、`base_release`、annotated tag）

**实测溯源输出（v1.1_eco，v1 manifest）**：`python -m sramver provenance --repo demo_repo --macro $M --rev "$M/v1.1_eco"` 显示 8/8 视图（本机输出）：

| View | Status | Origin Release | Header Version | Header Create By / Date | 说明 |
| --- | --- | --- | --- | --- | --- |
| avm | INHERITED | v0.1_early | 100a | eng00001 / 2026-05-10 09:15:00 | 自 v0.1_early 后未再交付 |
| nldm | INHERITED | v1.0_rel | 100e | – | v1.0_rel 交付后继承 |
| lef | INHERITED | v0.5_pre | 100c | – | v0.5_pre 覆盖 LEF 后继承 |
| db | INHERITED | v1.0_rel | –（二进制） | – | v1.0_rel 生成 |
| cpf | INHERITED | v0.1_early | 100a | eng00001 / 2026-05-10 09:15:00 | 仅 custA 分支改过 |
| verilog | INHERITED | **v0.1_early** | **100c** | **eng00002 / 2026-06-02 14:25:00** | **语义歧义案例**（见下） |
| gds | MODIFIED | v1.1_eco | –（二进制） | – | 本版 ECO 修改 |
| cdl | MODIFIED | v1.1_eco | 100e-eco1 | eng00001 / 2026-07-08 11:05:30 | Tag: ECO-MET4-FIX |

（“–”表示 manifest 该字段为空/二进制无 header；完整值以 `--json` 输出为准。）

**歧义案例与 v2 修复**：v0.5_pre 对 Verilog 做了一次**只改 header** 的刷新（100a→100c，交付人 eng00001→eng00002）。按 v1 逻辑（`manifest.py:158-165`）：canonical 未变 → `METADATA_ONLY` → `origin_release` 保留 `v0.1_early`，但 `header` 被新值覆盖、`last_touched_release=v0.5_pre`。于是 v1 的 provenance 同时显示“Origin Release = v0.1_early”与“Header Version = 100c / eng00002”，看似矛盾。v2 拆分后应为：

```json
{
  "status": "INHERITED",
  "content_origin_release": "v0.1_early",
  "delivered_release": "v0.5_pre",
  "header_origin_release": "v0.5_pre",
  "inherited_from": "v1.0_rel",
  "last_touched_release": "v0.5_pre",
  "header": {"version": "100c", "create_by": "eng00002", "date": "2026-06-02 14:25:00"}
}
```

（在 v0.5_pre 当时 `delivered_release=v0.5_pre`、`inherited_from=null`；到 v1.1_eco 继承后 `inherited_from=v1.0_rel`。）

**完整追溯命令链**：

```powershell
# 1) 当前 HEAD 的逐视图来源（或指定 tag）
python -m sramver provenance --repo demo_repo --macro $M
python -m sramver provenance --repo demo_repo --macro $M --rev "$M/v1.1_eco"
python -m sramver provenance --repo demo_repo --macro $M --rev "$M/v1.1_eco" --json

# 2) 查看某版本 manifest 原文（Git 对象，不依赖工作区）
git -C demo_repo show "$M/v1.1_eco:archive/$M/manifest.json"

# 3) 某文件路径的完整变更历史（谁在哪个 release 动过它）
git -C demo_repo log --all --oneline --decorate -- "archive/$M/verilog/$M.v"
git -C demo_repo log --all -p -- "archive/$M/cdl/$M.cdl"

# 4) 某提交由哪些 tag 指向 / 哪些 tag 包含它
git -C demo_repo tag --points-at HEAD
git -C demo_repo tag --contains "$M/v1.0_rel"

# 5) 对比两个版本的来源差异（v2 建议新增 history 子命令）
python -m sramver history --repo demo_repo --macro $M --view verilog --slot default
```

**“最新版本”的定义与判定 [假设 A13]**：
- 默认：当前工作区分支的 `HEAD`（工作区 clean 时）对应的 `archive/<macro>/manifest.json`；TUI/CLI 中“最新”即版本树最上方节点（首行）。
- 显式：`--rev <tag>` 指定；跨分支比较时，以 `list_all_commits` 的拓扑序第一项/main 分支最新 tag 为“主干最新”。
- 本机实测 HEAD 是 `main` 的 `v1.1_eco`（commit `00a3610`），全部 tag 见第 1.2/6.1 节；不假定 tag 名称天然可排序（如 `v1.10` vs `v1.9`），以 Git 图与 manifest `ingested_at` 为准。
- v2 新增 `sramver history`：遍历所有 tag 的 manifest，输出单文件/单视图事件流：`release, status, content_origin_release, delivered_release, header_origin_release, inherited_from, header.version, commit`；同时给出 `header_origin_release ≠ content_origin_release` 的告警列表。

**DB 血缘追溯**：
- `manifest.db_lineage`（`manifest.py:199-216`）记录 `nldm_filename/slot`、`derived_from_lib_raw_sha256/canonical_sha256`、`declared_source_lib`、`embedded_db_meta`、`lineage_verified`；
- `sramver diff --view db <revA> <revB>` 输出 `raw_sha256` 前后值与 `lineage_verified_after`；
- `sramver provenance` 的 Audit Tab 中展示 `git lfs ls-files -l HEAD` 与 `db_lineage`；真实 `.db` 以 sidecar 声明替代内嵌标记 [假设 A3]。

---

## 6. 版本树与 TUI 可视化

### 6.1 版本树（Git 原生 + sramver tree）

**本机实测 Git 提交图**（`git -C demo_repo log --all --graph --oneline --decorate`，6 个 commit、5 个 release tag）：

```
* b7bedec (custA) testA: customize CPF for custA
| * 00a3610 (HEAD -> main, tag: sky130_sram_2kbyte_1rw1r_32x512_8/v1.1_eco) release v1.1_eco: ECO ...
| * 08e3d2a (tag: sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel) release v1.0_rel: ...
| * b039b8d (tag: sky130_sram_2kbyte_1rw1r_32x512_8/v0.5_pre) release v0.5_pre: ...
| * a04af7d (tag: sky130_sram_2kbyte_1rw1r_32x512_8/v0.1_early) release v0.1_early: ...
|/  
* b8522a7 chore: initialize sramver git-lfs repo and textconv diff rules
```

（上例省略号代表实际 subject 的其余部分；实测完整为 6 行。custA 从 `v1.0_rel` 分叉，main 继续到 `v1.1_eco`。）

**`python -m sramver tree --repo demo_repo --macro $M` 实测输出（5 行）**：

```
SHA      Branch  Release         Maturity  Base          Views  Change Summary
b7bedec  custA   v1.0_rel-custA  eco       v1.0_rel      8/8    MODIFIED:cpf
00a3610  main    v1.1_eco        eco       v1.0_rel      8/8    MODIFIED:gds,cdl
08e3d2a  main    v1.0_rel        rel       v0.5_pre      8/8    MODIFIED:nldm,db,cdl
b039b8d  main    v0.5_pre        pre       v0.1_early    8/8    MODIFIED:lef, METADATA_ONLY:verilog, ADDED:nldm,db,gds,cdl
a04af7d  main    v0.1_early      early     -             4/8    ADDED:lef,verilog,cpf,avm
```

（SHA 为 7 位短哈希；`tree` 数据由 `cli.py:17-42` `build_tree_data` 从各 commit 的 `manifest.json` 汇总，视图总数 8 取自当前硬编码。）

### 6.2 TUI 现状

实现：`sramver/tui.py`（510 行），基于 Textual。

- 布局（`compose` `tui.py:274-299`）：左栏 `ListView#dag-list`（每项 `DagCommitItem`，`tui.py:120-150`）；右栏顶部横幅 `#node-banner` + 三 Tab：
  1. `tab-prov`：`Input#filter-input` + `DataTable#prov-table`（8 列固定视图，行=view）
  2. `tab-diff`：`#diff-banner` + `VerticalScroll#diff-detail-scroll/#diff-detail-view`
  3. `tab-audit`：`VerticalScroll#audit-scroll/#audit-view`（`release_meta.yaml` + `git lfs ls-files` + `release.log`）
- 键位（`BINDINGS` `tui.py:240-250`）：`q` 退出、`1/2/3` 切 Tab、`b` 将当前节点设为对比基线（pin base）、`/` 聚焦 Provenance 过滤框、`Tab` 切换焦点、`j/k` 上下移动。
- 选中节点行为：`on_list_view_highlighted` → `load_manifest_at_rev` 实时读取该 commit 的 manifest；Diff Tab 由 `_refresh_diff`（`tui.py:403-463`）根据 `pinned_base_release` 或节点 `base_release` 计算，支持 GDS/NLDM/DB/metadata_only/LEF/其余统一 diff；`_append_udiff`（`466-477`）最多显示 22 行。
- 本机无头冒烟（`scripts/tui_smoke.py`，Textual `run_test`）：`tree_nodes=5`（轨线字符串 `● / │ ● / ●─╯ / ● / ●`）、`prov_rows=8`、按 `2` 切到 `tab-diff`、`b` pin `v1.1_eco`、`j` 选中 `v1.0_rel-custA` 后 diff 横幅为 `v1.1_eco → v1.0_rel-custA · 3 changed (cpf, gds, cdl), 5 unchanged`、按 `3` 切到 `tab-audit` 且内容含 `Release Meta`/`Git LFS`/`Release Log`。导出 3 张 SVG：`demo_screenshots/tui_provenance.svg`（约 90 KB）、`tui_diff.svg`（约 97 KB）、`tui_audit.svg`（约 103 KB）。

**截图**：

![TUI Provenance](../demo_screenshots/tui_provenance.svg)

![TUI Diff](../demo_screenshots/tui_diff.svg)

![TUI Audit](../demo_screenshots/tui_audit.svg)

**已知限制**（对应 G7 与 TUI 体验）：
- DAG 轨线是 `_build_dag_rows`（`tui.py:60-117`）按 branch lane 的**简化拼接**，只处理 `base_release` 分叉（如 `custA` 显示 `●─╯`）；遇到 merge commit、多分支同行、octopus、无 base_release 的手工分支时不可靠。
- Provenance 固定 8 视图 8 行，看不到多 slot（多 corner）；列中没有 `delivered/header_origin` 字段；无来源版本差异提示。
- 无参数化搜索、无详情 overlay、无帮助面板；Diff 区在右栏内滚动，长 diff 阅读体验差；键位固定提示在 Footer，不随焦点变化。
- 仅 `run_test` 无头验证，未在真实终端人工交互验证 [假设 A9]；Audit 内容渲染对象是 `textual.content.Content`（`.plain` 取文本），未做小屏适配。

### 6.3 目标 TUI 形态（借鉴 gitplm）

**信息架构**：保留“左版本树 + 右三 Tab”，把右栏 Diff 升级为可滚动面板，把“详情/帮助/确认/参数化搜索”做成**居中 overlay 弹窗（ModalScreen）**，完全只读（不修改源文件、不执行 git 写操作）。

**模式状态机**（对应 gitplm `modeNormal/Search/Edit/ConfirmDelete/ParametricSearch` 的裁剪版）：

| 模式/屏幕 | 进入 | 退出 | 行为 |
| --- | --- | --- | --- |
| `Normal`（主屏） | 默认/`Esc` | `q`（可配置确认）、`?`、`p`、`/`、`Enter` | j/k 选提交，1/2/3 切 Tab，b pin 基线 |
| `SearchScreen(ModalScreen)` | `/` | `Enter` 应用 / `Esc` 取消 | 快速过滤 Provenance 表（子串，匹配 view/file/header 字段）；实时过滤预览 |
| `ParametricScreen(ModalScreen)` | `p` | `Enter` 应用 / `Esc` 取消 | 多字段 AND 过滤：`view=`、`status=`、`maturity=`、`origin=`、`header_version=`、`slot=`；例：`view=nldm status=MODIFIED` |
| `ReleaseDetailScreen(ModalScreen)` | `Enter` / `d` | `Esc` / `q` | 居中可滚动 overlay：release 元数据、gate 结果、逐 slot 来源矩阵、`git show --stat`、header 版本不一致告警 |
| `HelpScreen(ModalScreen)` | `?` | `Esc` | 按当前焦点/模式显示键位表（取代固定 Footer 帮助） |
| `ConfirmScreen(ModalScreen)` | 清空过滤、退出等可逆操作前 | `y`/`n` | 只做轻确认；TUI 不提供破坏性 Git 写操作 |

**目标键位表**：

| 键 | Normal | Search | Parametric | Detail/Help |
| --- | --- | --- | --- | --- |
| `j`/`k` 或 `↓`/`↑` | 移动提交节点 | 移动候选 | 字段切换 | overlay 内滚动 |
| `g`/`G` | 跳到最早/最新 | – | – | 顶部/底部 |
| `1`/`2`/`3` | Provenance / Diff / Audit | – | – | `Tab` 切换面板 |
| `b` | 将选中提交设为 diff 基线（再次按取消） | – | – | – |
| `/` | 打开快速搜索 | 输入 | – | – |
| `p` | 打开参数化搜索 | – | 输入 `k=v` 表达式 | – |
| `Enter` | 打开 release 详情 overlay | 应用过滤并关闭 | 应用过滤并关闭 | 关闭 |
| `r` | 重新读取 git（刷新树与 manifest） | – | – | – |
| `c` | 复制选中 tag/SHA 到剪贴板（状态栏提示） | – | – | – |
| `?` | 打开帮助 overlay | – | – | 关闭 |
| `Esc` | 清除过滤 / 返回 | 取消 | 取消 | 关闭 |
| `q` | 退出（若已有过滤先清过滤，二次退出） | 取消 | 取消 | 关闭 |

**Provenance 表 v2 列**（动态视图与 slot；`/` 与 `p` 过滤作用于整表）：

| 列 | 说明 | 示例 |
| --- | --- | --- |
| View | 视图名 | `nldm` |
| Slot | 默认或 corner | `TT_1p8V_25C` / `default` |
| Status | 聚合状态（带色标） | `MODIFIED` / `INHERITED` / `METADATA_ONLY` |
| Content Origin | 内容来源 release | `v1.0_rel` |
| Delivered | 最后交付事件 release | `v1.1_eco` |
| Header Origin | 文件头来源 release | `v0.1_early` |
| Header Ver | `header.version` | `100e` |
| Create By / Date | 交付人 / 交付时间 | `eng00001 / 2026-05-10` |
| Note | 告警标记 | `header≠content`、`header missing` |

**Release Detail overlay 示意**：

```
┌─ Release Detail ───────────────────────────────────────────┐
│ sky130_sram_2kbyte_1rw1r_32x512_8 / v1.1_eco  (eco, main) │
│ base: v1.0_rel    commit: 00a3610    tag: .../v1.1_eco     │
│ gate: passed      required: 8 views, 8 final               │
│ ── Changed this release ─────────────────────────────────  │
│ gds  MODIFIED  (gds)      cdl  MODIFIED  tag=ECO-MET4-FIX  │
│ ── Inherited ─────────────────────────────────────────────  │
│ nldm INHERITED v1.0_rel   lef INHERITED v0.5_pre           │
│ avm  INHERITED v0.1_early cpf INHERITED v0.1_early         │
│ ── Warnings ──────────────────────────────────────────────  │
│ verilog: header 100c from v0.5_pre, content from v0.1_early│
└────────────────────────────────────────────────────────────┘
```

**实现要点（`tui.py`）**：
- 新增 `ModalScreen` 子类（`SearchScreen/ParametricScreen/ReleaseDetailScreen/HelpScreen/ConfirmScreen`）；主屏用 `push_screen` / `pop_screen` 管理，键位在各类 `BINDINGS` 中声明（Textual 原生，参考 gitplm 的模式分层）。
- 参数化过滤：解析 `key=value` 片段（空格分隔，AND），对归一化后的 `manifest.views.<view>.files.<slot>` 字段匹配；非法表达式在输入框下方显示错误提示，不关闭屏幕。
- 焦点/键位帮助：主屏 `Footer` 只留 4 个最常用键；完整键位放 `HelpScreen`；各 overlay 显示自己的底部提示行。
- Provenance 表在 `Normal` 下用 `DataTable` 渲染 v2 列；`Tab` 仍切换右栏焦点与三 Tab；`b` pin 基线时在横幅显示 `BASE=<release>`，Diff 标题给出 `<base> → <selected>`。
- 保持只读：所有数据经 `manifest.load_manifest_at_rev` 与 `diff_engine.diff_revisions` 获取；不写 `manifest.json`、不写交付件。

### 6.4 真正的泳道 DAG 布局（`sramver/dag_layout.py`，新建）

**现有实现与目标**：现有 `_build_dag_rows` 仅用分支 lane 字符串拼接；目标是在任意 DAG（分叉、合并、多根、octopus）上稳定分配 lane 并绘制连续连接线。

**输入**：`git_ops.list_all_commits` 需要保留每个提交的**完整 parents 数组**（当前输出 `parents` 为 short 7 位，扩展为同时保留 `parents_full` 与 `parents_short`），以及 `refs`、`release`、`maturity`、`branch`。

**算法（自上而下、新→旧）**：
1. 提交按 `--topo-order` 排序，取新→旧；维护 `lanes: list[Optional[str]]`（lane 上当前“期待的子提交”）。
2. 对每个提交 `c`：
   - 若 `c` 已在某 lane 的期待位置，取该 lane 为 `node_lane`；否则在 `lanes` 追加新 lane（分支起点）。
   - 为 `c` 的第一个父分配 `node_lane`（同一 lane 延续）；其余父（合并/Merge）若已在某 lane 则复用该 lane，否则追加新 lane。
   - 记录该行每个 lane 的绘制符：活跃且未结束 `│`；本行节点 `●`；与节点相连的转折 `├─╯` / `╰─┬` 等；被合并关闭的 lane 画 `╯`。
   - 移除本行“已无期待子提交”的 lane（末尾 lane 可压缩，但需保持标签列对齐）。
3. 输出渲染模型（供 TUI 列表、CLI `--graph`、Web 共用）：

```json
{
  "rows": [
    {"sha": "b7bedec…", "short": "b7bedec", "lane": 0, "lanes": 1,
     "refs": ["custA"], "release": "v1.0_rel-custA", "maturity": "eco",
     "line": "●─╮"}
  ],
  "edges": [
    {"from": "00a3610", "to": "08e3d2a", "lane_from": 0, "lane_to": 0, "type": "parent"}
  ]
}
```

**伪代码（可落地为 `dag_layout.py: layout(commits) -> DagModel`）**：

```python
def layout(commits):  # commits: 新→旧 topo 顺序，含 full parents
    lanes = []            # lane -> commit sha expected next (the child's parent)
    rows = []
    for c in commits:
        if c.sha in lanes:
            node_lane = lanes.index(c.sha)
        else:
            lanes.append(c.sha)
            node_lane = len(lanes) - 1
        parents = c.parents_full
        # first parent stays on node_lane
        if parents:
            lanes[node_lane] = parents[0]
            extra = parents[1:]
        else:
            lanes[node_lane] = None
            extra = []
        for p in extra:
            if p in lanes:
                continue          # merge into existing lane
            lanes.append(p)       # new lane for extra parent
        rows.append(render_row(c, node_lane, lanes))
        lanes = [s for s in lanes if s is not None and s != c.sha]
        # 可按需在末尾不压缩，保证列对齐稳定
    return rows
```

**测试用例**（`tests/test_dag_layout.py`）：
- 线性 2 提交：轨线 `●` / `●`（或带 `│`）；
- 分叉（v1.0_rel 后 custA 与 main 各自提交）：`●─╯` 形如 PoC；
- 合并（branch 合并回 main）：节点行出现 `├─╯`/`╯` 且后续 lane 收敛；
- 两个分支各自分叉再合并（双 merge）；
- 无 `base_release` 的临时分支（lane 由父关系推断而非 release 字段）；
- 多根仓（初始提交父为空）不崩溃。

**CLI 补充**：`python -m sramver tree --repo demo_repo --macro $M --graph` 以纯 ASCII 打印同一 `layout()` 结果（Windows 终端无 Nerd Font 也可用）；`--json` 输出 `DagModel`。**Web 视图**（`webapp.py`）目前用 Plotly 手工双泳道；可改为消费 `DagModel.edges/rows`，但本机未启动验证 [假设 A10]。

### 6.5 可视化形态总结

| 形态 | 入口 | 适用 | 状态 |
| --- | --- | --- | --- |
| Git 原生图 | `git log --all --graph --oneline --decorate` | 开发/排障，权威事实 | 已验证（第 6.1 节） |
| 文本版本树 | `python -m sramver tree` | 表格化回顾每版视图与变更 | 已验证（5 行实测） |
| TUI 泳道图 + 三 Tab | `python -m sramver tui --repo demo_repo --macro $M` | 日常巡检：节点、来源、Diff、审计 | 无头验证 + SVG，未人工交互 [A9] |
| ASCII 图 | `python -m sramver tree --graph`（v2 新增） | SSH/Windows 终端、CI 日志 | 待实现（第 6.4 节） |
| Web | `python -m sramver.webapp --repo demo_repo --macro $M` | 演示/跨团队只读浏览 | 代码存在，未本机验证 [A10] |

---


## 7. 在 OpenRAM / sky130_sram_macros 预生成宏交付件上的试验方案

> 本章给出两套实验：**实验 A** 一键 PoC（本机已验证，exit=0）；**实验 B** 手工两版（本机已验证，脚本 `scratch/manual_b_test.ps1`，exit=0）。两者都在 Windows + Git 2.53.0 + Git LFS 3.7.1 + Python 3.13.8 + gdstk 1.0.3 上执行过。实验 B 同时可作为团队“拿到一批新交付件后如何手工进版”的操作手册。

### 7.1 试验对象与前置事实

| 项 | 实测事实 |
|---|---|
| 仓库 | `VLSIDA/sky130_sram_macros`，默认分支 `main`（GitHub API 查询得到 5 个宏目录） |
| 宏 | `sky130_sram_2kbyte_1rw1r_32x512_8` |
| 原始交付件 | `.lef` 26,311 B、`.v` 3,161 B、`_TT_1p8V_25C.lib` 15,916 B、`.gds` 14,736,910 B、`.sp` 2,114,886 B（均为预生成文件，非现场编译） |
| 顶部 header | 原始 OpenRAM 交付件**没有** SRAM compiler header：`.lef` 第 1 行是 `VERSION 5.4`，`.v` 第 1 行是 `// OpenRAM SRAM model`，`.lib` 第 1 行是 `library (...)`，`.sp` 第 1 行是星号注释。因此试验前必须用 `scripts/inject_header.py` 注入模拟 tag；**不能**把注入的 tag 当作 OpenRAM 原生元数据。 |
| 参考仓库 | `VLSIDA/OpenRAM` 默认分支 `stable`，`VERSION` 文件为 `1.2.50`（只读取了仓库文件，未在本机编译；见 [A11]） |
| 环境 | Windows，`git 2.53.0.windows.1`、`git-lfs/3.7.1`、`Python 3.13.8`、`gdstk 1.0.3`、`PyYAML 6.0.3`、`textual 8.2.4` |

样本下载（实验 A 与实验 B 共用；若 `samples/sky130_sparse/<macro>/` 已存在可跳过）。本机实测 **PowerShell 的 `Invoke-WebRequest -OutFile` 对大文件曾返回假 404，使用 `curl.exe` 正常**：

```powershell
$M = "sky130_sram_2kbyte_1rw1r_32x512_8"
$RAW = "samples\sky130_sparse\$M"
New-Item -ItemType Directory -Force $RAW | Out-Null
$base = "https://raw.githubusercontent.com/VLSIDA/sky130_sram_macros/refs/heads/main/$M"
foreach ($f in @("$M.lef", "$M.v", "$($M)_TT_1p8V_25C.lib", "$M.gds", "$M.sp")) {
    curl.exe -L -f -o (Join-Path $RAW $f) "$base/$f"
}
Get-ChildItem $RAW | Select-Object Name, Length
```

### 7.2 实验 A：一键 PoC 复现（本机已验证）

**目的**：用真实 sky130 宏交付件构造 `v0.1_early → v0.5_pre → v1.0_rel → v1.1_eco` 四个主干版本，以及从 `v1.0_rel` 分叉的 `custA` 分支（`v1.0_rel-custA`）；对文本交付件做注入修改（LEF 几何、Verilog header-only、Liberty LUT、CDL 晶体管 W、CPF 电源域）、对 `.db` 做与 Liberty 血缘同步的模拟、对 `.gds` 用 `gdstk` 增删图形，然后验证 LFS、textconv、版本树、来源矩阵、异构 diff 与 TUI 无头冒烟。

**执行命令**：

```powershell
Set-Location /path/to/sramver
python -m pip install gdstk pyyaml textual
python scripts/run_poc.py
if ($LASTEXITCODE -ne 0) { throw "run_poc failed" }
$env:PYTHONIOENCODING = "utf-8"
python scripts/tui_smoke.py
if ($LASTEXITCODE -ne 0) { throw "tui_smoke failed" }
```

> 说明：`scripts/run_poc.py` 会**清空重建** `staging/`、`demo_repo/` 并覆盖 `poc_report.md`；`scripts/tui_smoke.py` 会覆盖 `demo_screenshots/tui_*.svg`。如只想看结果不要先手工改这些目录。

**本机已落地的 Windows/PoC 修复**（为了让上述命令可复现）：

| 文件 | 修复内容 |
|---|---|
| `scripts/run_poc.py` L17 | `ROOT` 从硬编码 `/path/to/sramver` 改为 `Path(__file__).resolve().parent.parent` |
| `scripts/run_poc.py` L120-134 | 新增 `_rmtree()`：清理只读 Git 对象时 `chmod(S_IWRITE)`，避免 Windows 上 `shutil.rmtree` 失败 |
| `sramver/git_ops.py` L46-95 | `init_repo` 在 `os.name == "nt"` 时写入 `.git/sramver-textconv.py` 并把 `diff.sram_strip_header.textconv` 设为 `"<python>" "<script>"`（POSIX 仍写 `.sh`）。原因：Git 经 `sh` 执行带反斜杠的 Windows 路径会被吞，报 `D:sramver-demo...: command not found` |
| `sramver/cli.py` L188/234 | `cmd_textconv` 改为 `sys.stdout.buffer.write(...encode("utf-8"))`，避免 Windows gbk 控制台编码错误 |
| `sramver/diff_engine.py` L253 起 | `gdstk` 改为 `diff_gds()` 内惰性导入；未安装时 `diff_revisions` 返回 `{"kind":"gds","error":"gdstk is not installed; run: python -m pip install gdstk"}`，不再拖垮整个 CLI |
| `scripts/tui_smoke.py` | Textual `run_test` 无头冒烟：校验节点/来源行/Tab 切换/pin base/j 移动/diff 横幅/audit 文本，并导出 3 张 SVG 截图；以 UTF-8 输出 |
| `sramver/cli.py` 与 `scripts/tui_smoke.py` | Windows 控制台需 `$env:PYTHONIOENCODING = "utf-8"`，否则 Rich 输出 `▸` 会触发 `UnicodeEncodeError: 'gbk'` |

**检查清单与实测结果（13 项）**：

| # | 检查项 | 命令 | 本机实测预期 |
|---|---|---|---|
| 1 | 一键 PoC 跑通 | `python scripts/run_poc.py` | exit 0；`staging/` 生成 5 个版本；`poc_report.md` 被重写为约 17.5 KB 实测报告 |
| 2 | 提交图与 tag | `git -C demo_repo log --all --graph --oneline --decorate` | 6 个提交、5 个版本 tag、1 条 `custA` 分叉：`b8522a7` init → `a04af7d` v0.1_early → `b039b8d` v0.5_pre → `08e3d2a` v1.0_rel → `00a3610` v1.1_eco（`main`/HEAD）与 `b7bedec` v1.0_rel-custA（`custA`） |
| 3 | Git LFS 跟踪 | `git -C demo_repo lfs ls-files -l HEAD` | 3 个文件：`gds`、`nldm/*.lib`、`db/*.db`；`.git/lfs/objects` 共 6 个对象、29,868,890 bytes |
| 4 | GDS 以 pointer 入库 | `git -C demo_repo show HEAD:archive/$M/gds/$M.gds` | 内容以 `version https://git-lfs.github.com/spec/v1` 开头，`size 15089312`；工作区实际文件 15,089,312 B |
| 5 | `sramver tree` | `python -m sramver tree --repo demo_repo --macro $M` | 5 行：v1.0_rel-custA(eco, 8/8, MODIFIED:cpf)；v1.1_eco(eco, 8/8, MODIFIED:gds,cdl)；v1.0_rel(rel, 8/8, MODIFIED:nldm,db,cdl)；v0.5_pre(pre, 8/8, MODIFIED:lef, METADATA_ONLY:verilog, ADDED:nldm,db,gds,cdl)；v0.1_early(early, 4/8, ADDED:lef,verilog,cpf,avm) |
| 6 | `sramver provenance` | `python -m sramver provenance --repo demo_repo --macro $M --rev "$M/v1.1_eco"` | 8/8 视图：`avm`/`cpf`/`verilog` INHERITED v0.1_early；`lef` v0.5_pre；`nldm`/`db` v1.0_rel；`gds`/`cdl` MODIFIED v1.1_eco（CDL 100e-eco1 / Tag ECO-MET4-FIX）。`verilog` 显示 origin v0.1_early 但 header 已刷新为 100c / eng00002 / 2026-06-02 —— v1 语义歧义，见第 5.3 节与第 3.3.3 节 |
| 7 | textconv 去噪 | `git -C demo_repo diff "$M/v0.1_early" "$M/v0.5_pre" -- "archive/$M/verilog/$M.v"`；再执行 `--no-textconv` | 默认 textconv 输出 **0 bytes**；`--no-textconv` 输出非空 diff，只包含 Create by / Date / Version 100a→100c / Build Date 变化 |
| 8 | diff v0.1_early → v0.5_pre | `python -m sramver diff --repo demo_repo --macro $M "$M/v0.1_early" "$M/v0.5_pre"` | LEF：PIN `din0[0]` `met4` `115.6 0.0 115.98 1.06 → 115.6 0.0 116.10 1.20`；OBS `met3` 61→62、新增 `10.00 10.00 20.00 20.00`。Verilog：`METADATA_ONLY`，header 100a/eng00001/2026-05-10 09:15:00 → 100c/eng00002/2026-06-02 14:25:00 |
| 9 | diff v0.5_pre → v1.0_rel | `python -m sramver diff --repo demo_repo --macro $M "$M/v0.5_pre" "$M/v1.0_rel"` | NLDM：`Tables: 8 -> 8 | Changed: 2`，`max_abs_delta=0.018515 ns`，`max_rel_pct=+3.5000%`（cell_rise dout0/dout1）；DB：raw `3019b8f8adfa → bef24582e742`，`lineage_verified=True`；CDL：`X0 ... W=0.21 → W=0.24`，`subckt 94 / instance 18029` 不变 |
| 10 | diff v1.0_rel → v1.1_eco | `python -m sramver diff --repo demo_repo --macro $M "$M/v1.0_rel" "$M/v1.1_eco"` | GDS：`Cells: 161 -> 161`，`L71/D20` polys `3987 → 3988`，`xor_polys=1`，`xor_area=10.0 um^2`，`xor_bbox=[[685.0,10.0],[689.0,12.5]]`，整体 bbox x2 `683.1 → 689.0`；CDL：`X4 ... W=0.21 → W=0.22` |
| 11 | diff 主干 → 客户分支 | `python -m sramver diff --repo demo_repo --macro $M "$M/v1.0_rel" "$M/v1.0_rel-custA"` | CPF：`power_domains [PD_CORE] → [PD_CORE, PD_RET_CUSTA]`；`power_modes [PM_ACTIVE] → [PM_ACTIVE, PM_SLEEP_CUSTA]` |
| 12 | 单视图聚焦 diff | `python -m sramver diff --repo demo_repo --macro $M "$M/v0.5_pre" "$M/v1.0_rel" --view nldm` | 仅输出 NLDM 一行与 Liberty LUT 明细 |
| 13 | TUI 无头冒烟 | `$env:PYTHONIOENCODING="utf-8"; python scripts/tui_smoke.py` | exit 0；`tree_nodes=5`、`prov_rows=8`、`active_after_2=tab-diff`、`pinned_base=v1.1_eco`、`selected_after_j=…v1.0_rel-custA`、`diff_banner_after_j="v1.1_eco → v1.0_rel-custA · 3 changed (cpf, gds, cdl), 5 unchanged"`、`active_after_3=tab-audit`；导出 `demo_screenshots/tui_provenance.svg`(90,261 B)、`tui_diff.svg`(97,435 B)、`tui_audit.svg`(103,054 B) |

`poc_report.md` 是实验 A 的文本存档（本机执行后重写）；如果某人重新执行了 `run_poc.py`，提交 SHA 可能因时间戳变化，但提交数量、视图状态与 diff 数值应保持一致。

### 7.3 实验 B：手工两版试验（本机已验证）

**目的**：不依赖 `run_poc.py` 的一键剧本，演示“自己准备一批新交付件 → 注入 header → 写 `release.yaml` → `init`/`ingest` → 看版本树、来源与 diff”。与实验 A 的区别：第一版就交付 7 个视图（缺 `db`），第二版只交付 5 个视图，让 `avm`/`cpf` 走**继承**而非重新交付；同时重演 Verilog **header-only** 刷新，观察 v1 manifest 的 `origin_release` 与 header 歧义。

**输入与变量**：复用 `samples/sky130_sparse/<macro>/` 的 5 个原始文件；产出放在 `scratch/manual_exp/`（`in/v0.1_early`、`in/v0.2_early`、`repo`、`tools`）。以下命令块按顺序贴入 PowerShell 即可（本机已验证版见 `scratch/manual_b_test.ps1`；为节省篇幅去掉了逐条 `$LASTEXITCODE` 断言）：

**第 1 步：准备变量与辅助脚本**

```powershell
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
$M = "sky130_sram_2kbyte_1rw1r_32x512_8"
$RAW = Join-Path (Get-Location) "samples\sky130_sparse\$M"
$WORK = Join-Path (Get-Location) "scratch\manual_exp"
if (Test-Path $WORK) { Remove-Item -Recurse -Force $WORK }
$TOOLS = Join-Path $WORK "tools"
$V1 = Join-Path $WORK "in\v0.1_early"
$V2 = Join-Path $WORK "in\v0.2_early"
$REPO = Join-Path $WORK "repo"
New-Item -ItemType Directory -Force $TOOLS,$V1,$V2 | Out-Null

@'
create_power_domain PD_CORE
create_power_mode PM_ACTIVE
end_design
'@ | Set-Content -Encoding utf8 (Join-Path $TOOLS "body.cpf")

@'
MACRO sky130_sram_2kbyte_1rw1r_32x512_8
ARCH openram
WORDS 512
BITS 32
PORT 1rw1r
END_MACRO
'@ | Set-Content -Encoding utf8 (Join-Path $TOOLS "body.avm")

@'
import re, sys
from pathlib import Path
src, dst, factor = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
text = src.read_text(encoding="utf-8")
pat = re.compile(r"(cell_rise\s*\([^)]*\)\s*\{.*?values\s*\()(.*?)(\)\s*;.*?\})", re.DOTALL)
float_re = re.compile(r"\d+\.\d+")
def repl_block(m):
    scaled = float_re.sub(lambda fm: f"{float(fm.group(0)) * factor:.6f}", m.group(2))
    return m.group(1) + scaled + m.group(3)
new, n = pat.subn(repl_block, text)
if n == 0:
    raise SystemExit("no cell_rise table matched")
dst.write_text(new, encoding="utf-8")
print(f"scaled {n} cell_rise tables by {factor}")
'@ | Set-Content -Encoding utf8 (Join-Path $TOOLS "scale_cell_rise.py")

@'
import sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
s = src.read_text(encoding="utf-8")
a = "RECT  115.6 0.0 115.98 1.06 ;"
b = "RECT  115.6 0.0 116.10 1.20 ;"
c = "   LAYER  met3 ;\n"
d = "   LAYER  met3 ;\n      RECT  10.00 10.00 20.00 20.00 ;\n"
if a not in s or c not in s:
    raise SystemExit("LEF pattern not found")
dst.write_text(s.replace(a, b, 1).replace(c, d, 1), encoding="utf-8")
'@ | Set-Content -Encoding utf8 (Join-Path $TOOLS "lef_v2.py")

@'
import sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
s = src.read_text(encoding="utf-8")
a = "X4 Q_bar WL1 BR1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15"
b = "X4 Q_bar WL1 BR1 GND sky130_fd_pr__special_nfet_latch W=0.22 L=0.15"
if a not in s:
    raise SystemExit("CDL pattern not found")
dst.write_text(s.replace(a, b, 1), encoding="utf-8")
'@ | Set-Content -Encoding utf8 (Join-Path $TOOLS "patch_cdl.py")

@'
import sys, gdstk
src, dst = sys.argv[1], sys.argv[2]
layer, dt = int(sys.argv[3]), int(sys.argv[4])
x1, y1, x2, y2 = map(float, sys.argv[5:9])
lib = gdstk.read_gds(src)
top = lib.top_level()[0]
top.add(gdstk.rectangle((x1, y1), (x2, y2), layer=layer, datatype=dt))
lib.write_gds(dst)
print(f"added rect ({x1},{y1})-({x2},{y2}) layer={layer}/{dt} to {top.name}")
'@ | Set-Content -Encoding utf8 (Join-Path $TOOLS "edit_gds.py")

$rawLef = Join-Path $RAW "$M.lef"
$rawV   = Join-Path $RAW "$M.v"
$rawLib = Join-Path $RAW "$($M)_TT_1p8V_25C.lib"
$rawSp  = Join-Path $RAW "$M.sp"
$rawGds = Join-Path $RAW "$M.gds"
```

**第 2 步：生成并进版第一版 `v0.1_early`（7 个视图，required 4 个）**

```powershell
python scripts/inject_header.py $rawLef -o (Join-Path $V1 "$M.lef") --version 100a --date "2026-05-10 09:15:00" --build-date 2026-05-01
python scripts/inject_header.py $rawV -o (Join-Path $V1 "$M.v") --version 100a --date "2026-05-10 09:15:00" --build-date 2026-05-01
python scripts/inject_header.py $rawLib -o (Join-Path $V1 "$($M)_TT_1p8V_25C.lib") --version 100a --date "2026-05-10 09:15:00" --build-date 2026-05-01
python scripts/inject_header.py $rawSp -o (Join-Path $V1 "$M.cdl") --version 100a --date "2026-05-10 09:15:00" --build-date 2026-05-01
python scripts/inject_header.py (Join-Path $TOOLS "body.cpf") -o (Join-Path $V1 "$M.cpf") --version 100a --date "2026-05-10 09:15:00" --build-date 2026-05-01
python scripts/inject_header.py (Join-Path $TOOLS "body.avm") -o (Join-Path $V1 "$M.avm") --version 100a --date "2026-05-10 09:15:00" --build-date 2026-05-01
Copy-Item $rawGds (Join-Path $V1 "$M.gds")

@"
macro: $M
release: v0.1_early
maturity: early
description: Manual early drop (7 views, required 4)
required_views:
- lef
- verilog
- cpf
- avm
views:
  avm: $M.avm
  nldm: $($M)_TT_1p8V_25C.lib
  lef: $M.lef
  verilog: $M.v
  cpf: $M.cpf
  gds: $M.gds
  cdl: $M.cdl
"@ | Set-Content -Encoding utf8 (Join-Path $V1 "release.yaml")

python -m sramver init $REPO
python -m sramver ingest --repo $REPO --config (Join-Path $V1 "release.yaml")
```

> 注意 `init` 的位置参数是 `repo_dir`（没有 `--repo` 选项）；`ingest` 才使用 `--repo`。`release.yaml` 中 `views` 的相对路径按 **release.yaml 所在目录**解析（`sramver/manifest.py` L133-137）。
> 第一版注入的 `100a` header 共有 6 个字段；`.gds` 是二进制，不注入 header，由 `Copy-Item` 原样复制；`.sp` 在归档中命名为 `<macro>.cdl`（与 `CANONICAL_VIEWS` 的 `cdl` 对齐）。

**第 3 步：生成并进版第二版 `v0.2_early`（覆盖 5 个视图，`avm`/`cpf` 继承）**

```powershell
python (Join-Path $TOOLS "lef_v2.py") $rawLef (Join-Path $TOOLS "lef_v2.body")
python scripts/inject_header.py (Join-Path $TOOLS "lef_v2.body") -o (Join-Path $V2 "$M.lef") --version 100b --date "2026-05-20 10:00:00" --build-date 2026-05-15
python scripts/inject_header.py $rawV -o (Join-Path $V2 "$M.v") --version 100b --create-by eng00002 --date "2026-05-20 10:05:00" --build-date 2026-05-15
python (Join-Path $TOOLS "scale_cell_rise.py") $rawLib (Join-Path $TOOLS "lib_scaled.body") 1.035
python scripts/inject_header.py (Join-Path $TOOLS "lib_scaled.body") -o (Join-Path $V2 "$($M)_TT_1p8V_25C.lib") --version 100b --date "2026-05-20 10:00:00" --build-date 2026-05-15
python (Join-Path $TOOLS "edit_gds.py") $rawGds (Join-Path $V2 "$M.gds") 71 20 685.0 10.0 689.0 12.5
python (Join-Path $TOOLS "patch_cdl.py") $rawSp (Join-Path $TOOLS "cdl_v2.body")
python scripts/inject_header.py (Join-Path $TOOLS "cdl_v2.body") -o (Join-Path $V2 "$M.cdl") --version 100b --date "2026-05-20 10:00:00" --build-date 2026-05-15

@"
macro: $M
release: v0.2_early
maturity: early
description: Manual second early drop (5 views delivered; avm/cpf inherited)
required_views:
- lef
- verilog
- cpf
- avm
views:
  lef: $M.lef
  verilog: $M.v
  nldm: $($M)_TT_1p8V_25C.lib
  gds: $M.gds
  cdl: $M.cdl
"@ | Set-Content -Encoding utf8 (Join-Path $V2 "release.yaml")

python -m sramver ingest --repo $REPO --config (Join-Path $V2 "release.yaml")
```

**第 4 步：验证命令**

```powershell
python -m sramver tree --repo $REPO --macro $M
python -m sramver provenance --repo $REPO --macro $M --rev "$M/v0.2_early"
python -m sramver diff --repo $REPO --macro $M "$M/v0.1_early" "$M/v0.2_early"
python -m sramver diff --repo $REPO --macro $M "$M/v0.1_early" "$M/v0.2_early" --view gds
git -C $REPO log --all --graph --oneline --decorate
git -C $REPO lfs ls-files -l HEAD
git -C $REPO diff "$M/v0.1_early" "$M/v0.2_early" -- "archive/$M/verilog/$M.v"
git -C $REPO diff --no-textconv "$M/v0.1_early" "$M/v0.2_early" -- "archive/$M/verilog/$M.v"
```

**本机实测结果（2026-12-21，exit=0）**：

| 验证项 | 实测输出 |
|---|---|
| 两次 ingest | v0.1_early commit `d423e9d`（ADDED 7 视图）；v0.2_early commit `7d8f839`；`git log` 3 个提交（含 init `557a013`） |
| `tree` | 2 行：`7d8f839 | main | v0.2_early | early | v0.1_early | 7/8 | MODIFIED:lef,nldm,gds,cdl, METADATA_ONLY:verilog, INHERITED:avm,cpf`；`d423e9d | main | v0.1_early | early | - | 7/8 | ADDED:avm,nldm,lef,verilog,cpf,gds,cdl` |
| `provenance v0.2_early` | 8 行（含 `db MISSING`）：`avm`/`cpf` INHERITED v0.1_early（Compiler Ver 100a, eng00001, 2026-05-10 09:15:00）；`lef`/`nldm`/`cdl` MODIFIED v0.2_early（100b, eng00001, 2026-05-20 10:00:00）；`gds` MODIFIED（header 为 `-`）；`verilog` **METADATA_ONLY**，Origin Release 仍为 `v0.1_early`，但 Compiler Ver 显示 `100b`、Create By `eng00002`、Header Date `2026-05-20 10:05:00`（这就是 v1 需要拆字段的直接证据） |
| diff 汇总 | 7 个已存在视图：`nldm/lef/gds/cdl` MODIFIED；`verilog` METADATA_ONLY；`avm/cpf` UNCHANGED（manifest 中无 `db`，diff 不输出 db 行） |
| NLDM | `Tables: 8 -> 8 | Changed: 2`；`max_abs_delta=0.018515 ns | max_rel_pct=+3.5000% | mean_rel_pct=+3.5000%`；cell_rise `dout0`/`dout1` 首行 `[0.383, 0.412, 0.529] -> [0.396405, 0.42642, 0.547515]` |
| LEF | PIN `din0[0]`：`115.6 0.0 115.98 1.06 → 115.6 0.0 116.10 1.20`；OBS `met3`：`count_before 61 / count_after 62`，`added_rects: ['10.00 10.00 20.00 20.00']`；unified diff 显示 2 个 hunk（L14-18 与 L907-911） |
| Verilog | `METADATA_ONLY`：canonical 内容一致，仅 header 变化：100a/eng00001/2026-05-10 09:15:00 → 100b/eng00002/2026-05-20 10:05:00 |
| GDS | `Top cell: sky130_sram_2kbyte_1rw1r_32x512_8 | Cells: 161 -> 161 | DBU: 1e-09 m`；BBox `[[0.0, 0.0], [683.1, 416.54]] -> [[0.0, 0.0], [689.0, 416.54]]`；`Changed (cell, layer, datatype): 1 | Total XOR area: 10.0 um^2`；`L71/D20: polys 3987->3988 (delta +1), xor_polys=1, xor_area=10.0 um^2, xor_bbox=[[685.0, 10.0], [689.0, 12.5]]` |
| CDL | 结构 `subckt_count 94/94、instance_count 18029/18029` 不变；unified diff 显示 `X4 ... W=0.21 → W=0.22`（L28-32 附近） |
| LFS | `git lfs ls-files -l HEAD` 2 个文件：`gds` 与 `nldm/*.lib`（本次无 `.db`；GDS 实际 14.7 MB 由 pointer 跟踪） |
| textconv | 默认 `git diff` 输出 0 bytes；`--no-textconv` 输出非空（只有 header 6 字段差异） |

> 实验 B 暴露的 v1 局限（本机实测）：① `verilog` 为 header-only 刷新时 `origin_release` 停留在 `v0.1_early`，而 `provenance` 的 Compiler Ver 列读的是新 header `100b`，两者矛盾——方案在第 3.3.3 节用 `content_origin_release / delivered_release / header_origin_release / inherited_from` 四个字段拆开；② 视图总数在 `tree`/`provenance` 中硬编码为 8，`v0.1_early` 实际只有 7 个视图却显示 `7/8`——需要从 `spec.py` 读取期望视图集；③ `db` 未在 manifest 中出现时 `provenance` 显示 `MISSING` 但 `diff` 直接跳过，需要统一“缺失视图”语义。

**第 5 步：清理实验目录**（先确认 `$WORK` 解析为 `/path/to/sramver\scratch\manual_exp` 后再删除）

```powershell
Write-Host $WORK
Remove-Item -Recurse -Force $WORK
```

### 7.4 试验覆盖边界

| 已在本机验证 | 未验证 / 假设 |
|---|---|
| Windows + Git 2.53 + LFS 3.7.1 下 `init/ingest/tree/provenance/diff/tui_smoke`；`gdstk` XOR；textconv；模拟 `.db` 血缘；单 corner `TT_1p8V_25C` | GitLab/Gitee 远端与 LFS 配额 [A1][A2]；真实 `.db`（Cadence `lc_shell`/`read_lib`）[A3]；多 corner NLDM/DB [A4]；成熟度单调/eco 白名单策略 [A5]；真实 compiler 的 AVM/CPF 格式 [A6]；真实 SRAM compiler 产物 [A7]；Linux/macOS 复测 [A8]；TUI 人工交互/大数据量性能 [A9]；Dash Web [A10]；OpenRAM 实际编译 [A11] |

---

## 8. 分阶段实施建议

> 排序原则：先修**正确性与安全底线**（P0，小改动、当天可完成），再补**模型与采集**（P1，sramver 主体升级），然后做**深度 diff 与 TUI 体验**（P2），最后做**协作与可视化增强**（P3）。每个阶段都给出文件、动作与验收命令，避免“大爆炸式重构”。

### P0：先止血（0.5–1 天）

| 项 | 现状问题（文件/行） | 改动 | 验收命令/信号 |
|---|---|---|---|
| P0-1 Tag 不可变 | `sramver/manifest.py` L266-274 调用 `commit_and_tag`；`sramver/git_ops.py` L122-127 用 `git tag -f`，同名 release 重跑会悄悄覆盖旧 tag，历史追溯失真 | `git_ops.py` L122-127 改为 annotated tag（`git tag -a <tag> -m "release=<release> manifest_sha256=<sha>"`）且 **不使用 `-f`**；`manifest.py` ingest 开头先检查 `git rev-parse -q --verify refs/tags/<macro>/<release>`，若已存在则报错退出、不修改任何文件 | 连续两次 `python -m sramver ingest --repo $REPO --config <release.yaml>`：第二次非零退出且 `git rev-parse <tag>` 不变；`git cat-file -p <tag>` 显示 tagger 与 manifest 摘要 |
| P0-2 删除假字段 | `sramver/manifest.py` L275-276 在 commit/tag 之后才给 `manifest["commit_sha"]/["tag"]` 赋值且未写回，`manifest.json` 永远没有这两个键 | 从 manifest 写入逻辑删除这两行；commit SHA 通过 annotated tag 消息保存，tag 名本身即 `<macro>/<release>` | `python -c "import json;m=json.load(open('demo_repo/archive/<macro>/manifest.json',encoding='utf-8'));print('commit_sha' in m)"` 输出 `False`（或确认 schema 文档同步） |
| P0-3 门禁前移 | `sramver/manifest.py` L218-226 在 copy/删除归档之后才检查 `required_views`，失败时 `archive/` 已被覆盖（只写 `release.log` 再 `raise`） | 把“读取 prev → 计算合并后视图 → 校验 required_views”提前到任何 `unlink/copy` 之前；失败日志写到 `.sramver/failures/<release>-<timestamp>.log`，不触碰 `archive/` 与 Git 工作区 | 构造缺少必选视图（且上一版也无继承）的 `release.yaml` 执行 ingest：非零退出；`git -C $REPO status --porcelain` 为空（或只有日志）；`archive/` 文件 SHA 不变 |
| P0-4 README 修正 | `README.md` L83-93 声称“直接 `git remote add + push` 对接 GitLab/Gitee”属未验证；目录树缺 `scripts/tui_smoke.py`、`samples/`、`staging/`、`scratch/`；`init` 示例需核对位置参数 | 更新 `README.md`：把 GitLab/Gitee 标为“待远端验证 [A1]”；补当前目录树、Windows 命令（`$env:PYTHONIOENCODING="utf-8"`）；`init` 写成 `python -m sramver init <repo_dir>` | `Select-String -Path README.md -Pattern "GitLab|gitee|tui_smoke|init"` 人工核对；按 README 从零复跑通过 |
| P0-5 回归基线 | 修复后需确认原 PoC 仍通过 | 重新执行实验 A（`run_poc.py`）与实验 B（`scratch/manual_b_test.ps1`） | 两个命令 exit 0；`poc_report.md` 与本章表格一致 |

### P1：模型与采集（2–4 天）

| 项 | 新建/修改文件 | 内容 | 验收命令/信号 |
|---|---|---|---|
| P1-1 规格注册表 | 新建 `sramver/spec.py` | `VIEW_SPECS`（8 类视图的扩展名、是否二进制、是否 LFS、是否多槽位与 `slot_regex`、多扩展名如 `.v/.sv/.vg`、`.sp/.cdl`）；`MATURITY_POLICY`（`early/pre/rel/eco` 的 `required_views`、`allowed_views`、`require_all_slots`）；默认 8 视图顺序；供 manifest/cli/diff/tui 共用，消除 `CANONICAL_VIEWS` 与“8”硬编码 | `python -c "from sramver.spec import VIEW_SPECS,MATURITY_POLICY;print(len(VIEW_SPECS),sorted(MATURITY_POLICY))"` 输出 `8 ['early','eco','pre','rel']`；`pytest tests/test_spec.py` |
| P1-2 自动收集器 | 新建 `sramver/collector.py` | 扫描 `incoming_dir`（默认 `.` 或配置目录一次性收集），按 `extension_map` 推断视图；多槽位（`TT_1p8V_25C.lib`→`nldm:TT_1p8V_25C`、`db:TT_1p8V_25C`）；同一视图多个候选冲突显式报错（不静默取最后一个）；找不到的视图标记为 `missing`；输出可序列化 `CollectPlan` | `python -m sramver collect --incoming staging\v0.5_pre --json`（规划命令）输出 6 个视图与槽位，且无冲突；`pytest tests/test_collector.py` |
| P1-3 `release.yaml` v2 | 修改 `sramver/manifest.py`（读配置段）+ 新 schema 文档 | 新增字段：`incoming_dir`（与 `views` 二选一/可叠加，`views` 优先）、`slots: {nldm: TT_1p8V_25C, db: TT_1p8V_25C}`、`remove: [views...]`（显式删除，写入 `removed` 审计）、`base_branch`（从指定分支/标签派生）、`tags`（附加 git tag 如 `ECO-MET4-FIX`）；保留 `views` 向后兼容 | 用 v1 `release.yaml` 跑 ingest 行为不变；v2 样例（第 7.3 节加 `slots`）通过 `pytest tests/test_config_v2.py` |
| P1-4 门禁与 plan/apply 分离 | 新建 `sramver/plan.py`；修改 `sramver/manifest.py` L84-277 | `plan_release(repo,cfg,prev_manifest,current_archive)→` 计算 ADDED/MODIFIED/METADATA_ONLY/UNCHANGED/INHERITED/REMOVED、校验 `required_views`、成熟度单调不降级（[A5]）、`eco` 白名单、`db` 血缘；`apply_plan` 先拷贝到 `.sramver/tmp/<release>/`，全部成功后再原子替换 `archive/<macro>/<view>/`；失败不污染工作区 | `python -m sramver ingest ... --dry-run` 打印计划不改文件；人为制造缺失视图，`archive/` 哈希不变；`pytest tests/test_gate.py` |
| P1-5 manifest v2 与字段拆分 | 修改 `sramver/manifest.py`（写入/读取）+ 更新 `sramver/cli.py`/`sramver/diff_engine.py`/`sramver/tui.py` 兼容读取 | `schema: "sramver.manifest.v2"`；每个视图改为 `views.<view>.files.<slot>`（`.files.default` 兼容单文件）；每条文件记录 `status`、`content_origin_release`（canonical 内容来源，MODIFIED/ADDED 更新）、`delivered_release`（最后一次在交付清单中出现的版本）、`header_origin_release`（raw header 来源，METADATA_ONLY 更新）、`last_touched_release`、`inherited_from`、`raw_sha256`、`canonical_sha256`、`header`；读取 v1 manifest 时自动包装为 `files.default` | 用 v1 `demo_repo` 跑 `tree`/`provenance`/`diff` 不报错；对新 ingest 的 `v0.2_early` 验证 `inherited_from` 与 `header_origin_release` 字段存在；`pytest tests/test_manifest_v2.py` |
| P1-6 每版本导出归档 | 新建 `sramver/export.py`；`sramver/cli.py` 加 `export` 子命令 | `export --repo --macro --rev <tag> --out deliveries/<macro>/<release>`：从 manifest v2 读取视图与槽位，`git show <tag>:...` + LFS `smudge` 原样导出为可交付目录，附 `manifest.json`、`PROVENANCE.md` 与 `export_checksums.sha256`；只读，不改 Git | `python -m sramver export --repo $REPO --macro $M --rev "$M/v0.2_early" --out scratch/export_test` 后对比 `sha256sum` 与 manifest；`pytest tests/test_export.py` |
| P1-7 单元测试 | 新建 `tests/test_header.py`、`test_manifest_gate.py`、`test_collector.py`、`test_export.py` | 固定样例覆盖 header 解析、门禁失败不写盘、槽位冲突、v1→v2 兼容、导出校验和 | `python -m pytest -q tests` 全绿（需要 `pip install pytest`，当前未安装，见假设） |

### P2：深度差异、历史与 TUI 字段（3–5 天）

| 项 | 文件 | 内容 | 验收 |
|---|---|---|---|
| P2-1 多槽位 diff | `sramver/diff_engine.py` L371-482 | `diff_revisions` 支持 `views.<view>.files.<slot>` 逐槽位配对；槽位新增/删除单独标 `SLOT_ADDED/SLOT_REMOVED`；NLDM 多 corner 分别出 LUT 指标；缺槽位不崩溃 | `python -m sramver diff ... --view nldm` 对 `TT`/`SS`/`FF` 分别输出；合成样例 `tests/test_diff_slots.py` |
| P2-2 结构级 diff 增强 | `sramver/diff_engine.py` L18-368 | CDL：按 `.subckt` 与 `X/M` 实例名解析，输出新增/删除/参数变更实例（现在只统计数量 + unified 文本）；Verilog：解析 `module` 端口与 `parameter` 变更；LEF：PIN/OBS/SIZE 摘要并输出 hunk；CPF：电源域/模式/低功耗单元摘要；`_unified_diff_lines` max_lines 可配（`--context`/`--max-lines`） | `python -m sramver diff ... --view cdl` 显示 `X4 W 0.21→0.22` 的实例级条目；`pytest tests/test_structural_diff.py` |
| P2-3 `.db` 血缘与 stale 检查 | `sramver/manifest.py` L199-216；`sramver/diff_engine.py` `db` 分支 | manifest v2 记录 `db.lineage.source_lib_sha256 / source_slot`；当同版本 `nldm` 已更新而 `db` 仍继承旧版时，标记 `db_lineage_stale: true` 并在 `provenance`/`diff` 告警；真实 `.db` 解析（[A3]）作为适配器接口 `DbInspector`，PoC 模拟格式仅作 fallback | 构造“NLDM 更新但 DB 未更新”的 release：`provenance` 有 `STALE` 标记；`pytest tests/test_db_lineage.py` |
| P2-4 来源追溯增强 | `sramver/cli.py` L82-133；`sramver/tui.py` L403-494 | `provenance` 列增加 `Content Origin / Header Origin / Inherited From`（v2 字段），保留原 `Origin Release` 列；新增 `sramver history --repo --macro --view <v>`（对 `manifest.json` 跨 tag 扫描，输出视图的来源演进）；`provenance --json` 输出完整字段 | `python -m sramver provenance --repo $REPO --macro $M --rev "$M/v0.2_early"` 中 `verilog` 同时显示内容来源 v0.1_early 与 header 来源 v0.2_early；`history` 列出 7.3 两版 |
| P2-5 TUI 适配 v2 | `sramver/tui.py` L274-299、L403-463 | Provenance 表列与 v2 字段对齐；Diff 详情显示 `content/header origin`；Audit 增加 `failure log` 与 `db stale`；修 `load_manifest_at_rev` 在 v1/v2 双格式下的兼容；空 `db` 显示 `MISSING` 而非异常 | `$env:PYTHONIOENCODING="utf-8"; python scripts/tui_smoke.py` exit 0，且对 v2 仓库输出 `prov_rows=8` |

### P3：真正的泳道 DAG、TUI 交互升级与协作（1–2 周）

| 项 | 文件 | 内容 | 验收 |
|---|---|---|---|
| P3-1 泳道 DAG 布局 | 新建 `sramver/dag_layout.py`；修改 `sramver/git_ops.py` L130-147（保留完整 `parents` 列表）与 `sramver/cli.py` `build_tree_data` L17-42 | 实现 lane 分配/释放/延续、merge 汇聚、fork 分叉的 ASCII/Unicode 轨线（`●│├─╮╯`），支持 `tree --graph` 与 `--ascii`；替换 `tui.py` L60-117 的简化轨线；用 `tests/test_dag_layout.py` 覆盖线性、单分叉、合并、三父 octopus、无 tag 提交 | `python -m sramver tree --repo demo_repo --macro $M --graph` 输出与 `git log --graph` 拓扑一致；`pytest tests/test_dag_layout.py` |
| P3-2 TUI 交互（参考 gitplm） | 新建 `sramver/tui_modals.py`（或扩展 `tui.py`） | 模式状态机 `Normal/Search/Parametric/Detail/Confirm/Help`；键位：`/` 搜索、`p` 按参数过滤（AND：view/status/origin/maturity）、`Enter` 详情 overlay、`g/G` 首尾、`r` 刷新、`?` 动态帮助、`b` 保留 pin base、`1/2/3` 保留 Tab；所有写操作禁止（交付件只读原则）；居中 overlay 可滚动；TUI 不直接改交付件/源码（与 gitplm 的关键差异） | 无头 `run_test` 增加搜/过滤/overlay 用例；人工在 Windows Terminal 验证 `q/1/2/3/b/j/k/Enter/Esc/?`；`scripts/tui_smoke.py` exit 0 |
| P3-3 可移植性与 CI | `sramver/git_ops.py` L46-95；新增 `.gitlab-ci.yml` 样例 | 在 Linux/macOS runner 重测 `.sh` textconv；CI 跑 `run_poc.py`（或 `run_poc --fast` 跳过 GDS 以外的慢步骤）+ `tui_smoke.py`；缓存 `pip`；Windows runner 用 `.py` textconv；确认 `git lfs install --local` 在 CI 可用 | Linux runner 上 `git diff` textconv 去噪 0 bytes；`tui_smoke` exit 0 |
| P3-4 远端 GitLab/Gitee 验证 | `README.md`、`.gitattributes`、文档 | 建测试项目：`git remote add origin <url>` → `git push -u origin main --tags`；若平台需 LFS 配额/权限，记录实际限制与替代方案（如自建制品库或导出包）；未验证前 README 保持“待验证”标识 [A1][A2] | `git lfs ls-files` 在远端页面可见；新克隆后 `sramver export` 通过 |
| P3-5 Web 与多 corner/真实 DB | `sramver/webapp.py`、`sramver/spec.py`、`sramver/diff_engine.py` | 启动 `python -m sramver.webapp --repo demo_repo --macro $M --port 8050` 并截图验证；多 corner 样例（`TT/SS/FF`）贯穿采集/进版/diff；真实 `.db` 解析适配器（若工具可用） | 浏览器打开 `http://127.0.0.1:8050` 看到 DAG 与 provenance；多 corner `tests` 通过；真实 `.db` 样本验证记录 |

---

## 9. 集中假设清单

> 以下假设在本文档中统一编号；正文用 `[A#]` 引用。未在本机验证的结论**不得**当作既成事实对外承诺；进入 P1/P3 前应按“验证方法”逐条关闭。

| 编号 | 假设/未验证项 | 影响范围 | 当前依据 | 验证方法（建议阶段） |
|---|---|---|---|---|
| A1 | GitLab/Gitee 远端接入、`git push`、平台对 LFS 的支持细节未验证；仅在本地 Git 仓库验证 | 协作、备份、CI 拉取 | `README.md` L83-93 曾声称可直接接入，未经本机验证 | P3-4：在测试项目 `git remote add` + push + clone 后跑 `export`/`tui_smoke` |
| A2 | 远端 Git LFS 配额、权限与单文件上限未验证；本地 LFS 3.7.1 已验证 | GDS/DB 等大文件存储、CI 缓存 | 本地 `.git/lfs/objects` 仅 29.9 MB | P3-4：检查目标平台 LFS 配额；推一个 14.7 MB GDS 与 2 MB CDL 压测 |
| A3 | 真实 `.db` 为 Synopsys/Cadence 二进制格式，本机无相应工具；PoC 的 `.db` 是自带 `SRAMVER_DB_META:` 文本前缀的模拟格式，`lineage_verified` 只证明模拟元数据一致 | 血缘校验、`.db` diff、采集 | `scripts/run_poc.py` L79-98；`sramver/diff_engine.py` `db` 分支只比 SHA 与 lineage | 提供 1 个真实 `lc_shell`/`read_lib` 产物；实现 `DbInspector` 适配器并比对库名/单元/时序表 |
| A4 | 多 corner NLDM（`TT/SS/FF×温度/电压`）与多 `.db` 槽位的采集、命名、继承、diff 未实测；PoC 只有 `TT_1p8V_25C` | 采集规则、manifest 槽位、diff | `sky130_sram_macros` 的 `sram_1rw1r_32_256_8_sky130` 存在多 corner lib，但本试验只用 2kbyte 宏的 TT lib | P1-2/P2-1：下载多 corner lib 构造 `slots` 样例，跑 `collect` 与 `diff` |
| A5 | 成熟度策略（`early/pre/rel/eco` 必选视图、单调不降级、`eco` 视图白名单）是**建议**，当前 `manifest.py` 只把 maturity 当标签校验 `VALID_MATURITIES`，不限制升级/降级 | 门禁、分支策略 | `sramver/manifest.py` L18、`release.yaml` 各自声明 `required_views` | P1-4：与交付负责人确认策略后写入 `spec.py` 并用 `test_gate.py` 固化 |
| A6 | `avm`/`cpf` 等格式样例为 PoC 手工构造的最小文本（`make_avm_body`/`make_cpf_body`），不是真实 SRAM compiler 输出；其内部语法、字段、编码、注释风格未验证 | 采集映射、`cpf` 结构摘要、diff | `scripts/run_poc.py` L31-76 | 取得真实 `avm/cpf` 样本后补充 `spec.py` 与结构解析测试 |
| A7 | 真实 SRAM compiler 产物的 header 可能出现在不同位置/注释风格（`#`/`//`/`*`/`/* */`）、缺字段或含额外字段；文中以 `inject_header.py` 生成的 6 字段样例验证 | `header.py` 解析鲁棒性、tag 解析 | `scripts/inject_header.py` L9-18 仅覆盖 4 种风格 | 收集真实产物 10+ 例跑 `parse_header_and_span`，按 [A12] 补测试 |
| A8 | 跨平台未重测：本机为 Windows；旧版 `poc_report.md` 来自 Linux `/workspace`，本机已用 Windows 重跑覆盖。POSIX 分支（`.git/sramver-textconv.sh` 与 `PYTHONPATH`）在当前代码中保留但未在 Linux/macOS 重跑 | textconv、`init`、CI | `sramver/git_ops.py` L64-84；本机只验证 Windows 分支 | P3-3：在 Linux/macOS 新环境从零执行实验 A/B，核对 textconv 0 bytes |
| A9 | TUI 仅用 Textual `run_test` 无头验证（节点、来源行、Tab、pin、diff 横幅、audit）并导出 SVG；未做人工键盘交互、中文终端宽度、超大版本树（>100 提交）性能与鼠标行为验证 | TUI 可用性、第 6.3 节交互设计 | `scripts/tui_smoke.py` 无头输出；SVG 为文本渲染快照 | P3-2：人工在 Windows Terminal 逐键验收；造 100+ 提交压测；增加无头交互测试 |
| A10 | `sramver/webapp.py`（Dash）仅做代码审阅，本机未启动验证；`python -m sramver.webapp --repo ... --macro ... --port ...` 是否可直接访问未证实 | 演示/Web 视图 | `sramver/webapp.py` 代码存在；本会话未启动服务 | P3-5：在隔离端口启动，浏览器验证 DAG/provenance/diff 回调并记录 |
| A11 | OpenRAM 未在本机实际编译；`VERSION=1.2.50` 仅来自仓库文件读取；`OpenRAM` 源码仓库与 `sky130_sram_macros` 预生成宏属不同仓库，不能用后者证明前者的构建产出 | 试验对象来源、文档引用 | 本机仅调用 `curl.exe` 下载 `sky130_sram_macros` 文件；GitHub API 文件清单 | 如需 OpenRAM 生成侧验证：按其 README 安装依赖并编译一个宏，或由团队提供真实 compiler 输出 |
| A12 | 旧 Linux 环境的 `poc_report.md` 结果不作为本机证据；本机已重写 `poc_report.md`（约 17.5 KB）并在第 7.2 节记录实测 | 证据有效性、验收基线 | 本机 2026-12-21 执行 `run_poc.py` exit 0 的输出 | 后续每次代码修改后重跑实验 A/B，对比关键数值与状态 |
| A13 | “最新版本”默认指当前分支 `HEAD`（或显式指定的 `--rev <tag>`）；跨分支/多客户分支下“最新”需要业务定义（例如主干最新 vs 某客户最新） | `provenance` 默认参数、`export` 默认值、展示 | `sramver/cli.py` L82-86 `--rev default="HEAD"`；本机实测展示 v1.1_eco 与 custA 各自来源 | 与用户确认定义；P2-4 在 `provenance`/`export` 文档中固定 `--rev` 必填或显式 `--branch` |
| A14 | 每版本独立只读导出目录 `deliveries/<macro>/<release>/` 为**可选规划**（`export.py` 尚未实现）；当前 v1 只保留 `archive/<macro>/<view>/` 的覆盖刷新快照 + Git 历史，所有历史均需经 `git show <tag>:...` 读取 | 归档布局、第 3.2/4.5 节、`export` | `sramver/manifest.py` 仅维护 `archive/<macro>/` 当前快照 | P1-6：实现 `export` 并验证每个 tag 可重建完整交付目录与校验和 |

---

## 附录 A：文件—能力—行号索引

| 文件 | 已有/规划 | 关键内容（行号为本机当前文件） |
|---|---|---|
| `sramver/header.py` | 已有 | `HEADER_FIELD_MAP` L10-17；`RULE_LINE_RE` L19；`KV_RE` L20-23；`LIB_NOISE_RE` L24；`parse_header_and_span` L27-85；`strip_header_text` L88-94；`analyze_file` L101-125；`textconv_file` L128-132 |
| `sramver/git_ops.py` | 已有 | `GITATTRIBUTES_CONTENT` L12-24；`run_git` L29-43；`init_repo` L46-95；`read_blob_at_rev` L98-105；`read_text_at_rev` L108-109；`current_branch` L117-119；`commit_and_tag` L122-127（P0-1 改）；`list_all_commits` L130-147；`get_lfs_files` L150-152 |
| `sramver/manifest.py` | 已有 | `CANONICAL_VIEWS` L16；`VALID_MATURITIES` L18；`_extract_db_embedded_lineage` L25；`render_provenance_md` L40；`load_manifest_at_rev` L77；`ingest_release` L84-277（覆盖刷新 L130-184、继承 L187-196、db 血缘 L199-216、门禁 L218-226、写盘 L229-263、commit/tag L266-276） |
| `sramver/diff_engine.py` | 已有 | `_unified_diff_lines` L18；`diff_lef` L83；`_parse_liberty_luts` L126；`diff_liberty` L181；`diff_gds` L253（gdstk 惰性导入）；`_structural_summary_text` L338-368；`diff_revisions` L371-482 |
| `sramver/cli.py` | 已有 | `build_tree_data` L17-42；子命令 `init` L58/196、`ingest` L68/201、`provenance` L82/207、`tree` L114/214、`diff` L135/220、`tui` L183/229、`textconv` L188/234 |
| `sramver/tui.py` | 已有 | `_build_dag_rows` L60-117；`DagCommitItem` L120-150；`SramverTUI` L153；CSS L154-238；`BINDINGS` L240-250；`compose` L274-299；`_refresh_diff` L403-463；`_refresh_audit` L479-494 |
| `sramver/webapp.py` | 已有（未本机启动） | Dash 应用 `create_app(repo_dir, macro)`：Plotly 双泳道 DAG、Provenance 表回调、结构化 Diff KPI 卡片 |
| `scripts/inject_header.py` | 已有 | `STYLE_MAP` L9-18；`format_header` L21-56；`inject_into_text` L59-71；CLI L74-104 |
| `scripts/run_poc.py` | 已有（本机已跑通） | `ROOT` L17；`make_cpf_body` L31-54；`make_avm_body` L57-76；`make_simulated_db` L79-98；`scale_cell_rise` L101-111；`_rmtree` L120-134；`run_cli` L137-145；5 个版本生成与验证 L148-400 |
| `scripts/tui_smoke.py` | 已有（新增/已修） | Textual `run_test` 无头冒烟，导出 `demo_screenshots/tui_*.svg`；需 UTF-8 环境 |
| `scratch/manual_b_test.ps1` | 试验脚本 | 实验 B 的本机自动化版本（输出到 `scratch/manual_exp/`，可用于回归；不属产品代码） |
| `poc_report.md` | 已有（本机重写） | 实验 A 的 LFS、textconv、提交图、tree、provenance、4 组 diff 实测记录 |
| `README.md` | 已有（待更新） | 项目介绍/目录/运行方式；L83-93 GitLab/Gitee 声明待改为假设 [A1]，`init` 示例需核对位置参数 |
| `staging/<release>/release.yaml` | 已有 | 5 个版本声明：`v0.1_early`(4 视图)、`v0.5_pre`(6 交付)、`v1.0_rel`(3 交付)、`v1.0_rel-custA`(cpf)、`v1.1_eco`(gds/cdl) |
| `sramver/spec.py`、`collector.py`、`plan.py`、`export.py`、`dag_layout.py`、`tests/` | 规划新建 | 见第 3.4 节与第 8 章 P1–P3 |

---

## 附录 B：命令速查（PowerShell，基于当前工作区）

```powershell
$M = "sky130_sram_2kbyte_1rw1r_32x512_8"

# 1) 复跑实验 A + TUI 无头
python scripts/run_poc.py
$env:PYTHONIOENCODING = "utf-8"
python scripts/tui_smoke.py

# 2) 只读查看 demo_repo（不会修改仓库）
python -m sramver tree --repo demo_repo --macro $M
python -m sramver provenance --repo demo_repo --macro $M --rev "$M/v1.1_eco"
python -m sramver provenance --repo demo_repo --macro $M --rev "$M/v1.0_rel-custA"
python -m sramver diff --repo demo_repo --macro $M "$M/v0.1_early" "$M/v0.5_pre"
python -m sramver diff --repo demo_repo --macro $M "$M/v0.5_pre" "$M/v1.0_rel"
python -m sramver diff --repo demo_repo --macro $M "$M/v1.0_rel" "$M/v1.1_eco"
python -m sramver diff --repo demo_repo --macro $M "$M/v1.0_rel" "$M/v1.0_rel-custA"
python -m sramver diff --repo demo_repo --macro $M "$M/v1.0_rel" "$M/v1.1_eco" --view gds
python -m sramver tui --repo demo_repo --macro $M
git -C demo_repo log --all --graph --oneline --decorate
git -C demo_repo lfs ls-files -l HEAD
git -C demo_repo show "$M/v1.1_eco:archive/$M/manifest.json"
git -C demo_repo log --all --oneline -- "archive/$M/cdl"
git -C demo_repo tag -l "$M/*"

# 3) 在新仓库手工进版（把 <repo> 换成 scratch\manual_exp\repo 等空目录）
python -m sramver init scratch\manual_exp\repo
python -m sramver ingest --repo scratch\manual_exp\repo --config scratch\manual_exp\in\v0.1_early\release.yaml

# 4) 规划中命令（P1/P2/P3 实现后可用，当前会报错属预期）
python -m sramver ingest --repo demo_repo --config <new-release.yaml> --dry-run
python -m sramver collect --incoming staging\v0.5_pre --json
python -m sramver export --repo demo_repo --macro $M --rev "$M/v0.2_early" --out scratch\export_test
python -m sramver history --repo demo_repo --macro $M --view verilog
python -m sramver tree --repo demo_repo --macro $M --graph
```

> 提示：对 `demo_repo` 再次执行 `ingest` 会按旧代码覆盖同名 tag（P0-1 修复前不要对已发布 release 重跑 ingest）；复跑实验 A 请直接执行 `run_poc.py`（它会重建 `demo_repo`）。

