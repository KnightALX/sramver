# sramver (`rev3` / `0.3.0-rev3`)

面向 **SRAM Compiler 多工艺平台 × 多项目 × 多视图交付件**（`avm` / `nldm` / `lef` / `db` / `cpf` / `gds` / `cdl` / `vlog` / `ascii` / `fastscan` / `masis` 等）的轻量级只读版本管理、溯源与异构 Diff 平台。

采用 **Git 元数据仓 + 内容寻址 CAS Blob Store** 架构：Git 仅记录轻量 JSON 索引、分支/Tag 拓扑与交付血缘，大文件与二进制视图全部去重落盘至 CAS，可直接对接 **GitHub / GitLab / Gitee**，无需额外数据库服务。

---

## 实机界面预览（`rev3` 精简高信噪比界面）

### 1. 多工艺平台 / 多项目总览（`--workspace` 模式）
4 KPI + 5 列核心表，`+N pending` 仅在 >0 时显示，支持顶部 `Overview` 与 `[Platform] [Project] [Instance]` 级联切换：

![多平台多项目总览](docs/screenshots/rev3_proof_01_multiplatform_overview.png)

### 2. `P1A/macro_a` 项目详情（紧凑 DAG + 5 列 Provenance + 折叠 Diff 卡片）
首卡展开、其余 1 行量化结论直出，支持多分支 ECO 追踪与百级 Corner 异常优先聚合：

![P1A/macro_a 项目详情](docs/screenshots/rev3_proof_02_p1a_macro_a.png)

### 3. `P1B/macro_a` 跨平台同名隔离
与 `P1A/macro_a` 同项目名、同 instance、同 `release_id`，元数据仓、CAS 与缓存严格按 `(platform, project)` 隔离：

![P1B/macro_a 跨平台同名隔离](docs/screenshots/rev3_proof_03_p1b_macro_a.png)

### 4. 单仓 `--repo` 精简模式
直接检视单个项目的独立元数据仓：

![单仓 --repo 精简模式](docs/screenshots/rev3_proof_04_single_repo_slim.png)

---

## 快速安装与 30 秒开箱体验

### 1. 安装依赖
- Git（建议 2.30+）
- Python 3.10+

```bash
pip install -r requirements.txt
python -m sramver --version   # sramver 0.3.0-rev3
```

### 2. 30 秒体验多工艺平台 / 多项目门户
无需准备任何外部数据，直接运行内置演示生成脚本，3 秒内即可生成 **3 工艺平台（`P1A` / `P1B` / `P1C`）× 15 项目**（含 `P1A/macro_a` 与 `P1B/macro_a` 同名同 instance 同 `release_id` 隔离验证、多分支 ECO、PASS/FAIL/EMPTY/UNINIT 全状态与 Pending Drops）：

```bash
# 1. 生成多工艺平台演示工作区
python scripts/make_multiplatform_demo.py --out /tmp/sramver_ws_demo

# 2. 命令行查看全局汇总
python -m sramver workspace overview --workspace /tmp/sramver_ws_demo/workspace.yaml

# 3. 启动多工艺平台统一 Web 门户
python -m sramver.webapp --workspace /tmp/sramver_ws_demo/workspace.yaml --port 8050
```

浏览器打开：
- 全局总览首页：`http://127.0.0.1:8050/`
- `P1A/macro_a` 详情：`http://127.0.0.1:8050/?platform=P1A&project=macro_a`
- `P1B/macro_a` 跨平台独立详情：`http://127.0.0.1:8050/?platform=P1B&project=macro_a`

---

## ⚠️ 两种 Web 启动模式

`sramver.webapp` 支持两种严格隔离的启动模式，启动时终端会自动打印当前模式：

| 模式 | 启动命令 | 适用场景 | 顶部导航与界面 |
|---|---|---|---|
| **多工艺平台 / 多项目门户（推荐）** | `python -m sramver.webapp --workspace <workspace.yaml>` | 同时管理 `P1A` / `P1B` / `P1C` 等多个工艺平台与 30~100+ 项目 | 全局总览首页（4 KPI + 5 列核心表）+ 顶部 `Overview` + `[Platform] [Project] [Instance]` 级联切换 + URL 直达 |
| **单仓模式** | `python -m sramver.webapp --repo <meta_repo> [--blob-store <cas>]` | 仅检视单个项目的独立元数据仓 | 直接进入单项目 DAG / Provenance / Diff / Slot Provenance（**不含**多平台/多项目选择器） |

> 如果启动 Web 后看不到多个工艺平台或多个项目切换，请确认启动命令使用的是 `--workspace <workspace.yaml>` 而非 `--repo`。

---

## 项目目录结构

```text
sramver/
├── sramver/
│   ├── __init__.py          # 版本号 (__version__ = "0.3.0-rev3")
│   ├── __main__.py          # python -m sramver 入口
│   ├── cli.py               # 全量 CLI：init / plan / ingest / export / tree / provenance / diff / tui / workspace
│   ├── workspace.py         # 多工艺平台多项目发现、跨平台隔离、WAL SQLite 摘要缓存、并行汇总
│   ├── cache.py             # 线程安全有界 LRU 缓存（按 repo+head_commit / 不可变 sha256 隔离）
│   ├── store.py             # Git 元数据仓（resolve_head_fast 零子进程校验、for-each-ref / cat-file --batch）
│   ├── corner_view.py       # 百级 Corner 异常优先聚合与 Top-N Diff 排序
│   ├── webapp.py            # Dash Web UI（支持 --workspace 多平台门户 与 --repo 单仓模式）
│   ├── tui/                 # Textual 终端 TUI（app.py / pretty.py，支持 u 切换未变项、m 切换全量展开）
│   ├── diff_engine.py       # 异构 Diff 引擎（Liberty LUT / LEF 结构 / GDS XOR / Header 去噪 / Binary）
│   ├── collector.py         # 视图采集（支持 symlink 安全跳过、cksum 排除、auto_detect_views）
│   ├── export.py            # 多布局导出（by-instance / flat-by-view / --only-changed / --dry-run）
│   ├── index.py / tree.py / spec.py / header.py / blobstore.py / models.py
├── scripts/
│   ├── make_multiplatform_demo.py   # 一键生成 3 平台 × 15 项目可运行演示工作区
│   ├── inject_header.py             # 标准 Compiler Header Tag 注入工具
│   └── openram_fixture.py           # 测试夹具生成
├── examples/
│   ├── workspace_multiplatform.yaml # 多工艺平台 workspace.yaml 配置模板
│   └── symlink_drop_sramver.yaml    # 扁平视图与软链接交付门禁 spec 模板
├── benchmarks/
│   └── bench_workspace.py           # 31 / 50 项目 + 重项目压测基准脚本
├── docs/screenshots/                # rev3 实机 2x 高清验证截图
├── tests/                           # 完整回归、跨平台隔离、WAL 并发、性能与精简 UI 测试套件
├── requirements.txt                 # Python 依赖清单
├── WORKSPACE_GUIDE.md               # 多工艺平台配置、部署、性能优化与压测指南
├── WORKFLOW_SYMLINK_DROP.md         # 扁平目录与软链接日期交付工作流操作手册
└── RELEASE_REV3.md                  # rev3 发布说明与修订记录
```

---

## 常用命令速查

### 1. 运行测试
```bash
python -m sramver --version
pytest -q
```

### 2. 多工艺平台 Workspace CLI
```bash
# 扫描多平台项目与待入库日期目录
python -m sramver workspace scan --workspace examples/workspace_multiplatform.yaml

# 批量初始化元数据仓（也可指定 --platform P1A）
python -m sramver workspace init --workspace examples/workspace_multiplatform.yaml --all

# 全局汇总表（支持 --json / --no-cache）
python -m sramver workspace overview --workspace examples/workspace_multiplatform.yaml
```

### 3. 单项目交付入库、查询与导出
```bash
# 预览入库计划（不写盘）
python -m sramver plan /data/sram/P1A/data_collect/macro_a/20261201 --repo /data/sramver/meta/P1A/macro_a --release 20261201

# 正式入库（支持 --auto-detect-views 与 --maturity early|pre|rel|eco）
python -m sramver ingest /data/sram/P1A/data_collect/macro_a/20261201 --repo /data/sramver/meta/P1A/macro_a --release 20261201 --maturity rel

# 树状版本拓扑 / 溯源 / 异构 Diff / 导出
python -m sramver tree --repo <repo>
python -m sramver provenance --repo <repo> --slot lef:- --rev <release> <inst>
python -m sramver diff --repo <repo> --from <from_rel> --to <to_rel> <inst>
python -m sramver export --repo <repo> --release <release> --out ./out_dir --layout flat-by-view

# 启动交互式终端 TUI（快捷键：1-3 切面板，u 切换未变更视图，m 展开详情/元数据，q 退出）
python -m sramver tui --repo <repo>
```

### 4. 团队多人并发部署（Gunicorn）
```bash
gunicorn -w 4 --threads 4 -b 0.0.0.0:8050 --timeout 60 \
  "sramver.webapp:create_workspace_app('/data/sramver/workspace.yaml').server"
```

---

## 测例与复现指南（23 个测试文件 / 112 项通过）

所有测试均纯本地运行，无需外部数据集或内网路径。新用户克隆仓库后可直接按场景复现：

| 场景 | 复现命令 | 覆盖内容 |
|---|---|---|
| **全量回归** | `pytest -q` | 全部 23 个测试文件、112 项用例 |
| **多工艺平台门户 & 跨平台隔离** | `pytest tests/test_workspace.py -v` | `workspace.yaml` 发现/跳过软链接/离线元仓、同名同 instance 同 `release_id`（`P1A/macro_a` vs `P1B/macro_a`）隔离 |
| **30 秒可交互演示工作区** | `python scripts/make_multiplatform_demo.py --out /tmp/sramver_ws_demo` | 生成 `P1A` / `P1B` / `P1C` × 15 项目、双分支 ECO、PASS/FAIL/EMPTY/UNINIT 与 Pending Drops |
| **端到端发布包冒烟** | `pytest tests/test_release_smoke.py -v` | 自动生成演示工作区 → `scan`/`overview` → Web HTTP 200 & 隔离断言 → README 一致性检查 |
| **软链接日期交付 & 自动推断后缀** | `pytest tests/test_symlink_drop_workflow.py -v` | 仅扫真目录/`followlinks=False`、`cksum` 排除、`fastscan:.mdt`/`masis:.masis`/`vlog:.v`/`ascii:.ascii`、原子 `flat-by-view` 增量导出 |
| **百级 Corner 聚合与精简 UI** | `pytest tests/test_corner_view.py tests/test_ui_slim.py -v` | 百级 Corner 异常优先折叠、双模式零残留徽标与精简布局断言 |
| **Phase 2 性能优化 & 并发** | `pytest tests/test_performance.py -v` | WAL SQLite 事务批写、`resolve_head_fast`、有界 LRU 隔离与线程安全 |
| **Web / TUI / 异构 Diff / CAS / Header** | `pytest tests/test_webapp.py tests/test_tui.py tests/test_diff_engine.py tests/test_blobstore.py tests/test_header.py -v` | Dash 回调、Textual 交互、Liberty/LEF/GDS XOR/Binary diff、CAS 去重、Compiler Header Tag 解析与注入 |
| **OpenRAM 夹具与基准压测** | `pytest tests/test_openram_fixture.py -v` / `python benchmarks/bench_workspace.py --out /tmp/bench_now.json` | 合成多版本 SRAM 夹具验证与 50 项目 + 重项目吞吐压测 |

---

## 性能基准摘要（Phase 2，无后台自动化）

同机 `benchmarks/bench_workspace.py` 在 **50 项目 × 3 平台 + 25 release / 60 corner 重项目** 实测：

| 场景 | 优化前 | 优化后 | 加速比 | Git 子进程 |
|---|---:|---:|---:|---:|
| `overview_cold`（50 项目冷启动） | 540.82 ms | **138.84 ms** | **3.9x** | 346 → 150 |
| `overview_warm_sqlite`（热缓存） | 81.03 ms | **8.10 ms** | **10.0x** | 50 → **0** |
| `overview_incremental_1proj`（单项目更新） | 84.90 ms | **14.48 ms** | **5.9x** | 57 → **3** |
| `heavy_build_tree_cold / warm` | 83.94 / 85.29 ms | **18.19 / 1.32 ms** | **4.6x / 64.6x** | 51 → **3 / 0** |
| `heavy_provenance_cold / warm` | 94.43 / 104.13 ms | **13.33 / 0.16 ms** | **7.1x / 650.8x** | 68 → **5 / 0** |
| 8 线程混合并发吞吐 | 43.4 QPS (p95 477ms) | **168.2 QPS (p95 182ms)** | **3.9x** | — |

关闭进程内缓存排查问题：`SRAMVER_DISABLE_CACHE=1 python -m sramver.webapp --workspace ...`。
复跑基准：`python benchmarks/bench_workspace.py --out /tmp/bench_now.json`。

更多配置细节请参阅 [`WORKSPACE_GUIDE.md`](WORKSPACE_GUIDE.md)、[`WORKFLOW_SYMLINK_DROP.md`](WORKFLOW_SYMLINK_DROP.md) 与 [`RELEASE_REV3.md`](RELEASE_REV3.md)。
