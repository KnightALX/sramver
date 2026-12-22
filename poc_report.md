# SRAM Compiler 交付件版本管理 PoC 实测报告

- **测试对象**: `sky130_sram_2kbyte_1rw1r_32x512_8`（来自 `VLSIDA/sky130_sram_macros`）
- **验证剧本**: 4 个主干版本（`v0.1_early` -> `v0.5_pre` -> `v1.0_rel` -> `v1.1_eco`）+ 1 个客户分叉分支（`custA`: `v1.0_rel-custA`）

## 1. Git LFS 实测（`git lfs ls-files -l HEAD`）
```
bef24582e7426a12f99eab27e116cd12cf62533c6c51e3826e45149dacc9201f * archive/sky130_sram_2kbyte_1rw1r_32x512_8/db/sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.db
8de7253a56b874906b7904a8e2eb0d58f3ca7cbbf0ad1b95a9fd23e1ec9a6446 * archive/sky130_sram_2kbyte_1rw1r_32x512_8/gds/sky130_sram_2kbyte_1rw1r_32x512_8.gds
4bbfb74258f24d0f4e3f30e850263b57c8eb54de9de8c03facc60a8d6eb38846 * archive/sky130_sram_2kbyte_1rw1r_32x512_8/nldm/sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib
```

## 2. 原生 `git diff` Textconv 去噪验证（`v0.1_early` vs `v0.5_pre` 的 Verilog 文件）
- **开启 `sram_strip_header` textconv（默认 `git diff`）输出字节数**: `0` bytes（空输出，Header 刷新被完全去噪）
- **关闭 textconv（`git diff --no-textconv`）输出**:
```diff
diff --git a/archive/sky130_sram_2kbyte_1rw1r_32x512_8/verilog/sky130_sram_2kbyte_1rw1r_32x512_8.v b/archive/sky130_sram_2kbyte_1rw1r_32x512_8/verilog/sky130_sram_2kbyte_1rw1r_32x512_8.v
index 2042cdf..c9d84ca 100644
--- a/archive/sky130_sram_2kbyte_1rw1r_32x512_8/verilog/sky130_sram_2kbyte_1rw1r_32x512_8.v
+++ b/archive/sky130_sram_2kbyte_1rw1r_32x512_8/verilog/sky130_sram_2kbyte_1rw1r_32x512_8.v
@@ -1,10 +1,10 @@
 //==============================================================================
-// Create by : eng00001
-// Date : 2026-05-10 09:15:00
+// Create by : eng00002
+// Date : 2026-06-02 14:25:00
 //==============================================================================
 // Tool Name : DemoSRAM Compiler(STD)
-// Version : 100a
-// Build Date : 2026-05-01
+// Version : 100c
+// Build Date : 2026-05-28
 // Tag : 
 //==============================================================================
```

## 3. Git 分叉版本树（`git log --all --graph --oneline --decorate`）
```
* b7bedec (tag: sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel-custA, custA) release(sky130_sram_2kbyte_1rw1r_32x512_8): v1.0_rel-custA [eco] - Customer-A branch from v1.0_rel: added PD_RET_CUSTA retention domain & PM_SLEEP_CUSTA
| * 00a3610 (HEAD -> main, tag: sky130_sram_2kbyte_1rw1r_32x512_8/v1.1_eco) release(sky130_sram_2kbyte_1rw1r_32x512_8): v1.1_eco [eco] - Metal-4 ECO patch (4.0x2.5um on L71/D20) + synced CDL X4 W=0.22
|/  
* 08e3d2a (tag: sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel) release(sky130_sram_2kbyte_1rw1r_32x512_8): v1.0_rel [rel] - Production release: +3.5% cell_rise corner re-char, synced .db, CDL bitcell X0 W=0.24
* b039b8d (tag: sky130_sram_2kbyte_1rw1r_32x512_8/v0.5_pre) release(sky130_sram_2kbyte_1rw1r_32x512_8): v0.5_pre [pre] - Pre-release full 8-view completion; LEF PIN/OBS update; Verilog metadata-only refresh
* a04af7d (tag: sky130_sram_2kbyte_1rw1r_32x512_8/v0.1_early) release(sky130_sram_2kbyte_1rw1r_32x512_8): v0.1_early [early] - Early floorplan & RTL drop (lef/verilog/cpf/avm)
* b8522a7 chore: initialize sramver git-lfs repo and textconv diff rules
```

## 4. `sramver tree` 输出
```
SHA     | Branch | Release        | Maturity | Base       | Views | Change Summary                                                               
--------+--------+----------------+----------+------------+-------+------------------------------------------------------------------------------
b7bedec | custA  | v1.0_rel-custA | eco      | v1.0_rel   | 8/8   | MODIFIED:cpf, INHERITED:avm,nldm,lef,db,verilog,gds,cdl                      
00a3610 | main   | v1.1_eco       | eco      | v1.0_rel   | 8/8   | MODIFIED:gds,cdl, INHERITED:avm,nldm,lef,db,cpf,verilog                      
08e3d2a | main   | v1.0_rel       | rel      | v0.5_pre   | 8/8   | MODIFIED:nldm,db,cdl, INHERITED:avm,lef,cpf,verilog,gds                      
b039b8d | main   | v0.5_pre       | pre      | v0.1_early | 8/8   | MODIFIED:lef, METADATA_ONLY:verilog, ADDED:nldm,db,gds,cdl, INHERITED:avm,cpf
a04af7d | main   | v0.1_early     | early    | -          | 4/8   | ADDED:lef,verilog,cpf,avm
```

## 5. 终态 8 类 Provenance 矩阵

### 5.1 主干最新 `v1.1_eco`
```
Macro: sky130_sram_2kbyte_1rw1r_32x512_8 | Release: v1.1_eco [eco] | Branch: main | Rev: sky130_sram_2kbyte_1rw1r_32x512_8/v1.1_eco
View    | File                                              | Status    | Origin Release | Maturity | Compiler Ver | Create By | Header Date        
--------+---------------------------------------------------+-----------+----------------+----------+--------------+-----------+--------------------
avm     | sky130_sram_2kbyte_1rw1r_32x512_8.avm             | INHERITED | v0.1_early     | early    | 100a         | eng00001 | 2026-05-10 09:15:00
nldm    | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib | INHERITED | v1.0_rel       | rel      | 100e         | eng00001 | 2026-06-25 18:38:51
lef     | sky130_sram_2kbyte_1rw1r_32x512_8.lef             | INHERITED | v0.5_pre       | pre      | 100c         | eng00001 | 2026-06-02 14:20:00
db      | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.db  | INHERITED | v1.0_rel       | rel      | -            | -         | -                  
cpf     | sky130_sram_2kbyte_1rw1r_32x512_8.cpf             | INHERITED | v0.1_early     | early    | 100a         | eng00001 | 2026-05-10 09:15:00
verilog | sky130_sram_2kbyte_1rw1r_32x512_8.v               | INHERITED | v0.1_early     | early    | 100c         | eng00002 | 2026-06-02 14:25:00
gds     | sky130_sram_2kbyte_1rw1r_32x512_8.gds             | MODIFIED  | v1.1_eco       | eco      | -            | -         | -                  
cdl     | sky130_sram_2kbyte_1rw1r_32x512_8.cdl             | MODIFIED  | v1.1_eco       | eco      | 100e-eco1    | eng00001 | 2026-07-08 11:05:30
```

### 5.2 分支 `custA` (`v1.0_rel-custA`)
```
Macro: sky130_sram_2kbyte_1rw1r_32x512_8 | Release: v1.0_rel-custA [eco] | Branch: custA | Rev: sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel-custA
View    | File                                              | Status    | Origin Release | Maturity | Compiler Ver | Create By | Header Date        
--------+---------------------------------------------------+-----------+----------------+----------+--------------+-----------+--------------------
avm     | sky130_sram_2kbyte_1rw1r_32x512_8.avm             | INHERITED | v0.1_early     | early    | 100a         | eng00001 | 2026-05-10 09:15:00
nldm    | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib | INHERITED | v1.0_rel       | rel      | 100e         | eng00001 | 2026-06-25 18:38:51
lef     | sky130_sram_2kbyte_1rw1r_32x512_8.lef             | INHERITED | v0.5_pre       | pre      | 100c         | eng00001 | 2026-06-02 14:20:00
db      | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.db  | INHERITED | v1.0_rel       | rel      | -            | -         | -                  
cpf     | sky130_sram_2kbyte_1rw1r_32x512_8.cpf             | MODIFIED  | v1.0_rel-custA | eco      | 100e-custA   | eng00003 | 2026-07-10 16:40:00
verilog | sky130_sram_2kbyte_1rw1r_32x512_8.v               | INHERITED | v0.1_early     | early    | 100c         | eng00002 | 2026-06-02 14:25:00
gds     | sky130_sram_2kbyte_1rw1r_32x512_8.gds             | INHERITED | v0.5_pre       | pre      | -            | -         | -                  
cdl     | sky130_sram_2kbyte_1rw1r_32x512_8.cdl             | INHERITED | v1.0_rel       | rel      | 100e         | eng00001 | 2026-06-25 18:38:51
```

## 6. 相邻版本异构 Diff 实测

### 6.1 `v0.1_early` -> `v0.5_pre`（LEF 结构变化 + Verilog `METADATA_ONLY` + 补齐 4 视图）
```
Diff sky130_sram_2kbyte_1rw1r_32x512_8: sky130_sram_2kbyte_1rw1r_32x512_8/v0.1_early (v0.1_early[early]) -> sky130_sram_2kbyte_1rw1r_32x512_8/v0.5_pre (v0.5_pre[pre])
View    | Diff Status   | Origin A   | Origin B   | File                                             
--------+---------------+------------+------------+--------------------------------------------------
avm     | UNCHANGED     | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.avm            
nldm    | ADDED         | -          | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib
lef     | MODIFIED      | v0.1_early | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8.lef            
db      | ADDED         | -          | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.db 
cpf     | UNCHANGED     | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.cpf            
verilog | METADATA_ONLY | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.v              
gds     | ADDED         | -          | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8.gds            
cdl     | ADDED         | -          | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8.cdl            

--- [LEF] (lef) ---
  SIZE: (683.1, 416.54) -> (683.1, 416.54) (changed=False)
  Changed PINs (1): [{'pin': 'din0[0]', 'before': [('met4', '115.6 0.0 115.98 1.06')], 'after': [('met4', '115.6 0.0 116.10 1.20')]}]
  OBS changes  (1): [{'layer': 'met3', 'count_before': 61, 'count_after': 62, 'added_rects': ['10.00 10.00 20.00 20.00'], 'removed_rects': []}]
--- sky130_sram_2kbyte_1rw1r_32x512_8/v0.1_early:sky130_sram_2kbyte_1rw1r_32x512_8.lef
+++ sky130_sram_2kbyte_1rw1r_32x512_8/v0.5_pre:sky130_sram_2kbyte_1rw1r_32x512_8.lef
@@ -14,5 +14,5 @@
       PORT
          LAYER met4 ;
-         RECT  115.6 0.0 115.98 1.06 ;
+         RECT  115.6 0.0 116.10 1.20 ;
       END
    END din0[0]
@@ -907,4 +907,5 @@
       RECT  0.62 0.62 682.48 415.92 ;
    LAYER  met3 ;
+      RECT  10.00 10.00 20.00 20.00 ;
       RECT  1.66 140.16 682.48 141.74 ;
       RECT  0.62 141.74 1.66 149.0 ;

--- [VERILOG] (metadata_only) ---
  Canonical content identical; only compiler header tag / metadata changed.
  Before header: {'create_by': 'eng00001', 'date': '2026-05-10 09:15:00', 'tool_name': 'DemoSRAM Compiler(STD)', 'version': '100a', 'build_date': '2026-05-01', 'tag': ''}
  After  header: {'create_by': 'eng00002', 'date': '2026-06-02 14:25:00', 'tool_name': 'DemoSRAM Compiler(STD)', 'version': '100c', 'build_date': '2026-05-28', 'tag': ''}
```

### 6.2 `v0.5_pre` -> `v1.0_rel`（Liberty +3.5% LUT + `.db` 血缘联动 + CDL 晶体管 W 修改）
```
Diff sky130_sram_2kbyte_1rw1r_32x512_8: sky130_sram_2kbyte_1rw1r_32x512_8/v0.5_pre (v0.5_pre[pre]) -> sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel (v1.0_rel[rel])
View    | Diff Status | Origin A   | Origin B   | File                                             
--------+-------------+------------+------------+--------------------------------------------------
avm     | UNCHANGED   | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.avm            
nldm    | MODIFIED    | v0.5_pre   | v1.0_rel   | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib
lef     | UNCHANGED   | v0.5_pre   | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8.lef            
db      | MODIFIED    | v0.5_pre   | v1.0_rel   | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.db 
cpf     | UNCHANGED   | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.cpf            
verilog | UNCHANGED   | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.v              
gds     | UNCHANGED   | v0.5_pre   | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8.gds            
cdl     | MODIFIED    | v0.5_pre   | v1.0_rel   | sky130_sram_2kbyte_1rw1r_32x512_8.cdl            

--- [NLDM] (nldm) ---
  Tables: 8 -> 8 | Changed: 2
  max_abs_delta=0.018515 ns | max_rel_pct=+3.5000% | mean_rel_pct=+3.5000%
    - cell:sky130_sram_2kbyte_1rw1r_32x512_8/bus:dout0/pin:dout0[31:0]/cell_rise: max_abs=0.018515 max_rel=3.5% ([0.383, 0.412, 0.529] -> [0.396405, 0.42642, 0.547515])
    - cell:sky130_sram_2kbyte_1rw1r_32x512_8/bus:dout1/pin:dout1[31:0]/cell_rise: max_abs=0.018515 max_rel=3.5% ([0.383, 0.412, 0.529] -> [0.396405, 0.42642, 0.547515])

--- [DB] (db) ---
  raw_sha256: 3019b8f8adfa -> bef24582e742
  derived_from_lib (canonical): 3e0102b541b0 -> e228fc5f7322 | verified=True

--- [CDL] (cdl) ---
  Structure: {'subckt_count_before': 94, 'subckt_count_after': 94, 'instance_count_before': 18029, 'instance_count_after': 18029}
--- sky130_sram_2kbyte_1rw1r_32x512_8/v0.5_pre:sky130_sram_2kbyte_1rw1r_32x512_8.cdl
+++ sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel:sky130_sram_2kbyte_1rw1r_32x512_8.cdl
@@ -27,5 +27,5 @@
 .SUBCKT sky130_fd_bd_sram__openram_dp_cell BL0 BR0 BL1 BR1 WL0 WL1 VDD GND
 
-X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15
+X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.24 L=0.15
 X4 Q_bar WL1 BR1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15
```

### 6.3 `v1.0_rel` -> `v1.1_eco`（GDS 真实 `gdstk` XOR 几何 diff + CDL 同步修改）
```
Diff sky130_sram_2kbyte_1rw1r_32x512_8: sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel (v1.0_rel[rel]) -> sky130_sram_2kbyte_1rw1r_32x512_8/v1.1_eco (v1.1_eco[eco])
View    | Diff Status | Origin A   | Origin B   | File                                             
--------+-------------+------------+------------+--------------------------------------------------
avm     | UNCHANGED   | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.avm            
nldm    | UNCHANGED   | v1.0_rel   | v1.0_rel   | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib
lef     | UNCHANGED   | v0.5_pre   | v0.5_pre   | sky130_sram_2kbyte_1rw1r_32x512_8.lef            
db      | UNCHANGED   | v1.0_rel   | v1.0_rel   | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.db 
cpf     | UNCHANGED   | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.cpf            
verilog | UNCHANGED   | v0.1_early | v0.1_early | sky130_sram_2kbyte_1rw1r_32x512_8.v              
gds     | MODIFIED    | v0.5_pre   | v1.1_eco   | sky130_sram_2kbyte_1rw1r_32x512_8.gds            
cdl     | MODIFIED    | v1.0_rel   | v1.1_eco   | sky130_sram_2kbyte_1rw1r_32x512_8.cdl            

--- [GDS] (gds) ---
  Top cell: sky130_sram_2kbyte_1rw1r_32x512_8 | Cells: 161 -> 161 | DBU: 1e-09 m
  BBox: [[0.0, 0.0], [683.1, 416.54]] -> [[0.0, 0.0], [689.0, 416.54]]
  Changed (cell, layer, datatype): 1 | Total XOR area: 10.0 um^2
    - cell=sky130_sram_2kbyte_1rw1r_32x512_8 L71/D20: polys 3987->3988 (delta +1), xor_polys=1, xor_area=10.0 um^2, xor_bbox=[[685.0, 10.0], [689.0, 12.5]]

--- [CDL] (cdl) ---
  Structure: {'subckt_count_before': 94, 'subckt_count_after': 94, 'instance_count_before': 18029, 'instance_count_after': 18029}
--- sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel:sky130_sram_2kbyte_1rw1r_32x512_8.cdl
+++ sky130_sram_2kbyte_1rw1r_32x512_8/v1.1_eco:sky130_sram_2kbyte_1rw1r_32x512_8.cdl
@@ -28,5 +28,5 @@
 
 X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.24 L=0.15
-X4 Q_bar WL1 BR1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15
+X4 Q_bar WL1 BR1 GND sky130_fd_pr__special_nfet_latch W=0.22 L=0.15
 
 X3 BL0 WL0 Q GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15
```

### 6.4 `v1.0_rel` -> `v1.0_rel-custA`（分支 CPF 电源域差异）
```
Diff sky130_sram_2kbyte_1rw1r_32x512_8: sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel (v1.0_rel[rel]) -> sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel-custA (v1.0_rel-custA[eco])
View    | Diff Status | Origin A   | Origin B       | File                                             
--------+-------------+------------+----------------+--------------------------------------------------
avm     | UNCHANGED   | v0.1_early | v0.1_early     | sky130_sram_2kbyte_1rw1r_32x512_8.avm            
nldm    | UNCHANGED   | v1.0_rel   | v1.0_rel       | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.lib
lef     | UNCHANGED   | v0.5_pre   | v0.5_pre       | sky130_sram_2kbyte_1rw1r_32x512_8.lef            
db      | UNCHANGED   | v1.0_rel   | v1.0_rel       | sky130_sram_2kbyte_1rw1r_32x512_8_TT_1p8V_25C.db 
cpf     | MODIFIED    | v0.1_early | v1.0_rel-custA | sky130_sram_2kbyte_1rw1r_32x512_8.cpf            
verilog | UNCHANGED   | v0.1_early | v0.1_early     | sky130_sram_2kbyte_1rw1r_32x512_8.v              
gds     | UNCHANGED   | v0.5_pre   | v0.5_pre       | sky130_sram_2kbyte_1rw1r_32x512_8.gds            
cdl     | UNCHANGED   | v1.0_rel   | v1.0_rel       | sky130_sram_2kbyte_1rw1r_32x512_8.cdl            

--- [CPF] (cpf) ---
  Structure: {'power_domains_before': ['PD_CORE'], 'power_domains_after': ['PD_CORE', 'PD_RET_CUSTA'], 'power_modes_before': ['PM_ACTIVE'], 'power_modes_after': ['PM_ACTIVE', 'PM_SLEEP_CUSTA']}
--- sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel:sky130_sram_2kbyte_1rw1r_32x512_8.cpf
+++ sky130_sram_2kbyte_1rw1r_32x512_8/v1.0_rel-custA:sky130_sram_2kbyte_1rw1r_32x512_8.cpf
@@ -12,3 +12,9 @@
 create_power_mode -name PM_ACTIVE -domain_conditions {PD_CORE@NC_TYP} -default
 
+# Customer-A Low-Power Retention ECO
+create_power_domain -name PD_RET_CUSTA -instances {bitcell_array}
+update_power_domain -name PD_RET_CUSTA -primary_power_net vccd1 -primary_ground_net vssd1
+create_nominal_condition -name NC_RET -voltage 1.20
+create_power_mode -name PM_SLEEP_CUSTA -domain_conditions {PD_CORE@NC_TYP PD_RET_CUSTA@NC_RET}
+
 end_design
```
