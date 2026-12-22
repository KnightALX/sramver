# sramver 多平台多项目统一管控指南（Phase 1）

本指南面向 **多平台（如 `P1A` / `P1B` / `P1C`）× 30+ SRAM 项目** 的集中版本管理与只读 Web 门户部署。所有单仓 `--repo` CLI / Web / TUI 命令继续 100% 兼容。

---

## 1. 目录与数据隔离架构

```text
/data/sramver/
├── workspace.yaml                  # 统一工作区注册表（schema: sramver.workspace.v1）
├── index.sqlite                    # 轻量只读汇总缓存（按各仓 HEAD commit 自动失效）
├── cas/                            # 全局共享 CAS（或 cas/P1A、cas/P1B 按平台物理隔离）
└── meta/                           # 各项目独立 Git 元数据仓（互不锁仓）
    ├── P1A/
    │   ├── macro_a/                 # 独立 Git 仓（唯一主键：P1A/macro_a）
    │   ├── beacon/
    │   └── ...
    ├── P1B/
    │   ├── macro_a/                 # 即使与 P1A 同名、同 instance、同 release，也完全隔离
    │   └── ...
    └── P1C/
        └── ...
```

### 全局共享 CAS vs 按平台独立 CAS 选型
- **全局共享 CAS（默认推荐）**：CAS 以文件字节内容的 `SHA-256` 为键（不可变只读对象）。不同平台、不同项目的相同文件安全去重，不同内容哈希不同绝不覆盖，节省存储且无需重复拷贝。
- **按平台独立 CAS**：若不同工艺平台存在磁盘配额、权限隔离或归档迁移需求，只需在 `workspace.yaml` 的 `platforms.<NAME>.blob_store` 中指定独立目录（如 `./cas/P1A`），即可覆盖全局 `blob_store`。

---

## 2. `workspace.yaml` 核心字段

参考模板：`examples/workspace_multiplatform.yaml`。

- `schema`: 固定为 `sramver.workspace.v1`
- `meta_root`: 各项目独立 Git 元数据仓根目录（结构固定为 `meta_root/<platform>/<project>/`）
- `blob_store`: 全局默认 CAS 目录
- `cache_path`: 可选 SQLite 汇总缓存路径；只读挂载或不可写时自动降级为直接读取，不报错
- `default_spec`: 初始化新项目时默认复制的 `sramver.yaml` 模板
- `exclude_projects`: 全局忽略目录名通配符（如 `.*`、`_*`、`tmp*`）
- `platforms.<NAME>`:
  - `data_root`: 该平台数据采集根目录（例如 `/data/sram/P1A/data_collect`），即使离线未挂载，已初始化的元数据仓仍可正常浏览
  - `blob_store`（可选）: 平台级 CAS 路径覆盖
  - `spec_template`（可选）: 平台级 `sramver.yaml` 模板覆盖
  - `exclude_projects`（可选）: 平台级排除规则

---

## 3. 日常操作命令

### 3.1 扫描全平台新项目与待处理日期目录（只读）
```bash
sramver workspace scan --workspace /data/sramver/workspace.yaml
sramver workspace scan --workspace /data/sramver/workspace.yaml --platform P1A --json
```

### 3.2 幂等初始化项目元数据仓
```bash
# 初始化单个项目
sramver workspace init --workspace /data/sramver/workspace.yaml --platform P1A --project macro_a

# 一键初始化全部已发现项目（已初始化项目自动跳过，保证幂等）
sramver workspace init --workspace /data/sramver/workspace.yaml --all
```

### 3.3 查看全平台项目汇总
```bash
sramver workspace overview --workspace /data/sramver/workspace.yaml
sramver workspace overview --workspace /data/sramver/workspace.yaml --platform P1B --no-cache --json
```

### 3.4 单项目日常入库与增量合入（沿用原单仓命令）
```bash
sramver plan /data/sram/P1A/data_collect/macro_a/20261201 \
  --repo /data/sramver/meta/P1A/macro_a --release 20261201 --auto-detect-views

sramver ingest /data/sram/P1A/data_collect/macro_a/20261201 \
  --repo /data/sramver/meta/P1A/macro_a --release 20261201 --auto-detect-views
```

---

## 4. 启动统一 Web 门户与团队并发部署

### 4.1 单服务快速启动
```bash
python -m sramver.webapp --workspace /data/sramver/workspace.yaml --host 0.0.0.0 --port 8050
```

### 4.2 多人并发访问建议（Gunicorn）
Dash 底层是标准 WSGI Flask 应用，团队多人同时浏览时建议使用多 worker 启动（如 4 个 worker）：
```bash
gunicorn -w 4 -b 0.0.0.0:8050 "sramver.webapp:create_workspace_app('/data/sramver/workspace.yaml').server"
```

### 4.3 URL 直达与分享示例
- 全局总览首页：`http://<host>:8050/`
- 直达指定平台项目：`http://<host>:8050/?platform=P1A&project=macro_a`
- 直达指定版本：`http://<host>:8050/?platform=P1A&project=macro_a&release=20261201`


---

## 5. 性能优化与压测结果（Phase 2）

Phase 2 针对 **多平台（P1A / P1B / P1C）× 30~100 项目门户** 与重项目高频只读链路做了系统性性能优化，**不引入任何后台定时任务或自动化入库**，100% 保持单仓 `--repo` 与多平台 `--workspace` 契约不变。

### 5.1 缓存与加速架构

| 优化层级 | 模块 | 机制说明 | 失效与隔离策略 |
|---|---|---|---|
| **零子进程 HEAD 解析** | `sramver/store.py` | `resolve_head_fast()` 直接解析 `.git/HEAD` → loose ref 或 `.git/packed-refs`，支持 symbolic ref 与 detached HEAD；遇 `reftable` 或异常自动回退 `git rev-parse --verify HEAD` | 实时读取磁盘文件，新 commit 立即感知 |
| **批量 Git 读取** | `sramver/store.py` / `tree.py` / `index.py` | 以单次 `git for-each-ref` 与 `git cat-file --batch` 取代 N+1 次 `git show`，消除重项目与全量汇总时的子进程风暴 | 按需拉取并在 `communicate()` 后立即回收子进程，无僵尸进程泄漏 |
| **并行汇总 + SQLite WAL 缓存** | `sramver/workspace.py` | `build_overview()` 对冷启动/HEAD 变更的未命中项目启用 `ThreadPoolExecutor(max_workers=...)` 并行汇总（单项目异常隔离、输出按 `(platform, name)` 稳定排序）；`SummaryCache` 开启 `WAL` + `synchronous=NORMAL` + `busy_timeout=5000` + `schema_version=2` + `get_many`/`set_many` 批量事务 | 键包含 `(platform, project_name, head_commit)`，且支持只读不可写优雅降级；`list_date_drops` 按目录 `mtime_ns` + 5s TTL 缓存，目录变更即时失效 |
| **有界进程内 LRU 缓存** | `sramver/cache.py` | 线程安全 `BoundedLRU`（`TREE_CACHE` / `TAGS_CACHE` / `REVISIONS_CACHE` / `STATE_CACHE` / `PROVENANCE_CACHE` / `DIFF_INSTANCE_CACHE` / `DIFF_ARTIFACT_CACHE`），返回 `deepcopy` 防止调用方误改污染缓存 | 仓级查询键严格包含 `(repo_dir.resolve(), head_commit, ...)`；内容级 diff 键为不可变 `("v1", view, sha_a, sha_b, opts)`；跨平台同名同 instance 同 release 零串扰 |

### 5.2 运行开关与配置

- **一键关闭进程内缓存**（用于排查或基准测试）：
  ```bash
  SRAMVER_DISABLE_CACHE=1 python -m sramver.webapp --workspace /data/sramver/workspace.yaml
  ```
- **控制汇总并发线程数**：`build_overview(ws, use_cache=True, max_workers=8)`（默认 `min(8, max(1, os.cpu_count() or 4))`，传 `max_workers=1` 退化为纯串行）。
- **Gunicorn 多人并发推荐参数**（利用进程内 LRU + SQLite WAL 并发读，推荐多 worker 搭配适度线程数）：
  ```bash
  gunicorn -w 4 --threads 4 -b 0.0.0.0:8050 --timeout 60 \
    "sramver.webapp:create_workspace_app('/data/sramver/workspace.yaml').server"
  ```

### 5.3 Before vs After 实测对比

测试环境：同机同脚本 `benchmarks/bench_workspace.py` 实测。
- **31 项目演示工作区**（`ws_31`）：P1A / P1B / P1C 共 31 个项目（含跨平台同名项目 `P1A/macro_a` 与 `P1B/macro_a`）。
- **50 项目压测工作区**（`ws_50`）：3 平台共 50 个项目，其中重项目 `P1A/heavy_sram` 含 **25 个 release + 3 分支 + 60 corner NLDM + 多视图**。

| 场景（50 项目压测 `ws_50`） | Before (ms) | After (ms) | 加速比 | Git 子进程数 (B → A) |
|---|---:|---:|---:|---:|
| `overview_cold`（全量冷启动） | 540.82 | 138.84 | **3.9x** | 346 → 150 |
| `overview_warm_sqlite`（热 SQLite 缓存） | 81.03 | 8.10 | **10.0x** | 50 → **0** |
| `overview_hot_repeat`（重复刷新） | 81.62 | 7.43 | **11.0x** | 50 → **0** |
| `overview_incremental_1proj`（1 项目新提交） | 84.90 | 14.48 | **5.9x** | 57 → **3** |
| `heavy_build_tree_cold`（重项目冷树构建） | 83.94 | 18.19 | **4.6x** | 51 → **3** |
| `heavy_build_tree_warm`（重项目热查） | 85.29 | 1.32 | **64.6x** | 51 → **0** |
| `heavy_resolve_state_cold`（重项目冷状态解析） | 31.37 | 11.67 | **2.7x** | 18 → **5** |
| `heavy_resolve_state_warm`（重项目热状态解析） | 30.49 | 0.13 | **234.5x** | 18 → **0** |
| `heavy_provenance_cold`（重项目冷溯源） | 94.43 | 13.33 | **7.1x** | 68 → **5** |
| `heavy_provenance_warm`（重项目热溯源） | 104.13 | 0.16 | **650.8x** | 68 → **0** |
| `heavy_diff_cold`（重项目冷 Diff） | 63.05 | 23.42 | **2.7x** | 35 → **9** |
| `heavy_diff_warm`（重项目热 Diff） | 61.39 | 0.18 | **341.1x** | 35 → **0** |
| `concurrent_40ops_8threads`（8 线程混合并发） | 43.4 QPS / p95 477.2ms | **168.2 QPS / p95 182.2ms** | **3.9x QPS** | — |

| 场景（31 项目工作区 `ws_31`） | Before (ms) | After (ms) | 加速比 | Git 子进程数 (B → A) |
|---|---:|---:|---:|---:|
| `overview_cold` | 209.17 | 75.84 | **2.8x** | 132 → 88 |
| `overview_warm_sqlite` | 71.40 | 5.81 | **12.3x** | 30 → **0** |
| `overview_incremental_1proj` | 58.04 | 11.35 | **5.1x** | 37 → **3** |
| `concurrent_40ops_8threads` | 69.6 QPS / p95 281.2ms | **218.5 QPS / p95 131.8ms** | **3.1x QPS** | — |

### 5.4 自行复跑 Benchmark

```bash
# 仅跑当前基准并输出结果 JSON
python benchmarks/bench_workspace.py --out /tmp/bench_now.json

# 与历史基线 JSON 对比
python benchmarks/bench_workspace.py --out /tmp/bench_after.json --compare /tmp/bench_before.json
```
