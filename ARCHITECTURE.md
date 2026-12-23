# 系统架构设计说明书（ARCHITECTURE）— 尺寸质量管理系统 (DQMS)

> **项目标识**：`vehicle-dim-qms`  
> **技术栈预设**：`python-sqlite`（零外部依赖单机 / 工厂内网开箱即跑栈）  
> **版本**：`v1.0`  
> **更新日期**：2026-12-18

---

## 1. 总体分层架构

系统采用 **「零依赖单进程全栈分层架构」**，前后端同源托管，无外网 CDN 依赖，适配汽车工厂内网私有化部署与 macOS / Windows 工程端开箱运行：

```mermaid
flowchart LR
    UI["Web 工程端 / 安灯大屏 (static/*)\n3D 轻量化渲染 + CATIA/Mac触控板 + SPC/地毯图/六合图"] -->|REST JSON| HTTP["HTTP 路由与鉴权层 (server.py)\nRBAC + 数据范围隔离 + 错误码规范"]
    HTTP --> SVC["统一服务入口与领域模块 (service.py)\n批次/报警状态机 + SoD校验 + 幂等防重"]
    SVC --> PARSER["6 大三坐标测量接口解析层 (cmm_parsers.py)\nQ-DAS / PC-DMIS / CALYPSO / Metrolog / PolyWorks / CSV"]
    SVC --> SPC["统计与公式计算引擎 (spc_engine.py)\nAIAG-VDA SPC / Nelson / 受限AST公式 / 梯度色差 / 数模管道"]
    SVC --> DB["SQLite 持久化与防篡改层 (db.py)\nWAL模式 + 外键约束 + audit_logs 只增触发器"]
```

---

## 2. 目录结构说明

| 路径 | 职责 | 对应 PRD / FR |
| :--- | :--- | :--- |
| `05_app/server.py` | 多线程 HTTP 服务、REST API 路由、身份/角色会话解析与静态资源托管 | `API-101 ~ API-116` |
| `05_app/db.py` | SQLite 建表、索引、不可变审计触发器（`BEFORE UPDATE/DELETE ABORT`）及独立演示库初始化 | `FR-012`, `FR-013`, `FR-015` |
| `05_app/cmm_parsers.py` | 市面 6 大主流三坐标/通用测量接口解析器 + `AUTO` 嗅探 + 标准示例文件生成器 | `FR-004`, `FR-005` |
| `05_app/spc_engine.py` | IEEE-754 双精度 SPC / 六合图 / Nelson R1~R4 / CII / 正态 AD 检验 / 受限 AST 安全公式求值器 / 轻量化数模转码适配器 | `FR-001`, `FR-006`, `FR-007`, `FR-008`, `FR-009`, `FR-014` |
| `05_app/service.py`、`service_core.py` | VDQSService 统一入口、主数据、追溯、色差、事务与公共异常 | `FR-012 ~ FR-015` |
| `access_service.py`、`scene_service.py` | 登录、RBAC、对象权限、样本窗口与三维场景 | `FR-001 ~ FR-003`、`FR-015` |
| `ingestion_service.py`、`device_check.py` | 实测导入、隔离与红冲，脱敏文件离线对照 | `FR-004 ~ FR-005` |
| `analysis_service.py`、`analysis_cache.py`、`functional_service.py` | 地毯图、六合图、批量 SPC、批量查询复用和功能尺寸 | `FR-006 ~ FR-009` |
| `alert_service.py`、`static/monitoring.js` | 报警处置与职责分离、安灯刷新、规则配置和报警详情 | `FR-010 ~ FR-011` |
| `05_app/static/` | 联调真实 REST API 的高保真 Web 前端（含 3D 视口、三模式操控、多悬浮红线卡、测量接口选择器、全套分析与管理模块） | `UI-001 ~ UI-011` |
| `05_app/sample_files/` | 预置 6 类主流三坐标测量接口真实可上传示例文件（`.dfq`/`.dmo`/`.txt`/`.csv`） | `FR-004` |
| `05_app/tests/test_vdqs_e2e.py` | 端到端自动化测试套件（临时端口 + 独立 SQLite 实例，覆盖全部核心 FR/TC/异常/安全防线） | `TC-001 ~ TC-038` |

---

## 3. 核心工程安全与合规防线

1. **数据库层防篡改审计（`RULE-023`）**：`audit_logs` 表配置 `trg_audit_no_update` 与 `trg_audit_no_delete` 触发器，任何 SQL `UPDATE`/`DELETE` 直接抛出 `ABORT` 异常。
2. **自定义公式零 `eval()` 安全求值（`RULE-015`）**：使用 Python 标准库 `ast.parse(..., mode="eval")` 构建严格节点白名单，仅允许算术运算符与 `abs/sqrt/min/max/avg`，任何属性访问、导入或未授权调用返回 `422`。
3. **服务端状态机与 SoD 强制校验（`RULE-009`, `RULE-018`）**：所有状态跃迁（上传批次 6 态、报警闭环 8 态）与紫色/MRB 职责分离校验由 `ingestion_service.py` 与 `alert_service.py` 强制执行，前端仅做体验辅助。
4. **数模版本保护**　[model_geometry.py](model_geometry.py) 校验 GLB 静态网格，历史演示网格单独标识。上传失败、重复版本号不会切换原生效模型。
5. **请求事务**　服务端会话映射到用户名，逐请求查询启用状态、角色和数据范围。独立连接的写请求从 `BEGIN IMMEDIATE` 开始，响应序列化成功后提交，异常关闭连接时回滚。审计记录与对应变更同事务。
6. **测量与版本**　`staged_values` 与 `quarantine_items` 保存待处理条目。`committed_values` 限定已核准批次，`effective_values` 排除撤销、被替代数据，`current_values` 为测点和 VIN 选取最新版本。`substitutions` 记录替代关系。`tolerance_versions` 固化限值与变更依据。`alert_events` 通过实测 ID 关联触发证据和规则版本。
7. **维护与验证**　[数据库工具](database_tool.py) 负责备份、恢复与重置密码。[P0 回归测试](tests/test_p0.py) 补充迁移、隔离、并发、红冲、ECN、SPC 和权限用例。

8. **生产化平滑演进路径**：
   - 数据库：将 `db.py` 替换为 `PostgreSQL 16 + TimescaleDB`（按 `measure_time` 分区存储千万级实测记录）；
   - 数模转码：挂载商业 `HOOPS Exchange` 或 `Open CASCADE / JT Open` 微服务至 `spc_engine.ModelConverterAdapter`；
   - 实时集成：将 `upload_measurements()` 与 `webhook_deliveries` 接入工厂 Kafka/MQTT 产线消息总线与企业微信/飞书网关。


## P1 数据读取与增量计算

[measurement_window.py](measurement_window.py) 维护按测量对象、VIN、班次聚合的样本索引。读取时先从索引选取样本，然后分批读取窗口内的实测和功能尺寸，跨批按时序排列。长历史下仍会读取对象的 VIN 索引，全量窗口仍需加载全部有效明细。

写入、隔离核准、版本替代、红冲、飞点变更与索引刷新处于同一事务。公差调整会重建该对象的索引以同步按现行公差统计的超差数。功能尺寸根据源测点依赖关系和受影响 VIN 重算，仍要求同批次、同复测序号、同班次。新增公式仍回算历史。直接用 SQL 改写明细会绕过这些维护逻辑。

[carpet.js](static/carpet.js) 管理地毯图双向滚动和点击定位。紧凑响应将颜色与标签去重，按 VIN 顺序传递数值、色板序号和飞点标识，缺测用 JSON null。首屏和单车回放以同一场景请求序号及审计版本检查结果，切换对象或回放时忽略过期响应。审计版本为全库序号，其他对象的写入也可能触发场景刷新。3D 画布复用当前对象、当前版本的轻量模型。


## P2 数据边界

- `model_geometry` 保存版本对应的已解析三角网格及归一化参数。各节点的平移、旋转、缩放或矩阵先按层级合成，再换算至项目 mm 坐标。测点使用相同的包围盒中心与比例。前端只请求有权访问的当前生效版本，服务端不提供原始 CAD 文件下载。浏览器仍需接收渲染网格，禁止下载原文件不能消除几何泄露风险。
- `spatial_samples` 按批次和源行关联原始 XYZ。空间求值绕过自定义表达式语法，仅接受固定模板与完整同次坐标。自定义标量表达式继续执行 AST 白名单。隔离、复测、红冲和飞点变更继续通过有效版本视图与功能尺寸增量计算生效。
- `monitoring` 保存全局监控参数。`alert_delivery.py` 在报警事务内写入通知快照，通过短期租约领取任务，在数据库事务外发送，再凭租约写入 `delivery_receipts`。服务重启可恢复等待任务。目标地址仅通过进程环境变量指定，队列用指纹约束目标。交付语义为至少一次，接收端需要实现幂等。
- `static/scene-assets.js` 处理几何加载及导出合成。`POST /api/v1/objects/{id}/export-stamp` 校验对象、视图权限、样本范围和审计版本，签发个人标识和审计编号。所有角色均叠加水印。浏览器端水印仅用于识别来源，不能保证防篡改。


## P3-1 三维显示与交互

- `POST /api/v1/objects/{id}/models/glb` 接收 `model/gltf-binary`，版本号与文件名按 URI 组件编码置于 `X-Model-Version` 和 `X-File-Name`，`X-Unit-Scale` 表示每文件单位的毫米数。读取前校验登录、编辑权限和对象范围，进入写事务后重新校验。兼容既有 JSON 上传。静态 GLB 限制为 200 MiB、50 万三角面、150 万顶点、512 个图元，JSON 块最多 2 MiB。文件仍需在服务端内存中解析，暂未验证多终端同时上传大文件。
- [scene-assets.js](static/scene-assets.js) 保留顶点索引，按版本缓存类型化数组。[mesh-renderer.js](static/mesh-renderer.js) 使用 WebGL2 索引绘制与深度纹理，一次批量检查当前视口内测点的遮挡。缺失 WebGL2 时使用软件深度缓冲。两种路径都保留全部三角面，并合成到原二维画布供标注导出。内置演示模型继续使用原生 Canvas。
- [engine3d.js](static/engine3d.js) 合并高频输入事件，按视角复用投影。定位、平移、旋转和缩放只改变观察参数，不改动测点名义坐标。卡片按打开顺序分组，[card-layout.js](static/card-layout.js) 按投影位置分配侧边空位，窗口变化后重新计算容量。仅当前页生成卡片、加载趋势及绘制引线。

## P3-2 规则与证据

- [alert_rules.py](alert_rules.py) 复用 `measurement_window` 与 `compute_spc`，安灯看最新窗口，写入时逐个检查受影响的窗口末端。比较刷新前后的相邻 VIN，可识别补录、替代和撤回后新形成的连续窗口。读看板不触发建单。
- 在同一测量事务中写入 `dimension_alerts`、`alert_events`、`rule_hits`、审计日志和通知队列。触发记录依据规则、实测 ID 序列和阈值去重，记录触发时的 VIN 和指标。`alert_events` 关联完整证据，支持追溯和 MRB 红冲校验。合格率工单的测点 ID 为空，统计量不写入毫米偏差字段。
- `GET /api/v1/alerts/dashboard` 可用 `rule_type` 选择 `SINGLE_OOT`、`CONSECUTIVE_OOT`、`LOW_CPK`、`LOW_PASS`、`DRIFT`。旧版 `CPK_DROP` 归入能力筛选。`hits[].changed` 标记实测失效、窗口顺序或有效分母变化。`PUT /api/v1/monitoring` 增加 `run_severity`、`batch_severity`，继续由管理员维护全局参数。
- `alert_delivery` 在入队时冻结对应通道的消息格式。通用 Webhook 延续已有地址指纹，机器人格式将格式名纳入指纹。目标不符的任务不参与投递。v4 迁移只在副本备份完成后重建报警表，提交前检查外键。

## P3-3 并发、数据一致性与部署边界

- `server.py` 保持单进程同源服务，默认监听 `127.0.0.1:8003`。连接队列设为 256，最多使用 128 个请求线程，套接字超时 60 秒。接收实测文件前校验上传权限，完整读取后再取得 SQLite 写锁，在同一事务重新校验会话、权限和对象范围。锁繁忙返回 503。
- 场景、地毯图和批量 SPC 在各自的读事务内鉴权。对同一服务实例，`AnalysisCache` 串行执行批量计算，复用相同审计版本、对象、角色、路径和全部查询参数的 JSON 字节，最多 32 项、共 16 MiB。另保留一个最多 1,000 个 VIN、25,000 行的只读实测窗口，按版本、对象、班次匹配，对子集再过滤 VIN。两类缓存有效期均为 3 秒。局部测点查询独立读取。
- 版本取除 `VIEW_EXPORT` 外最新审计 ID，应用写入与审计同事务提交。当前读事务保持自身快照，新事务按新版本读取。禁止在运行中直接改库或替换文件。缓存属于单个进程，未实现跨节点会话或分布式一致性。
- 可选 PEM 证书与私钥启用 TLS 1.2 及以上，直接 HTTPS 会话 Cookie 增加 `Secure`。`/api/v1/ready` 只检查数据库可读性。完整的离线检查、备份和恢复流程见 [README](README.md)。多用户部署前仍需在目标网络验证证书、容量、备份恢复和现场设备。

## 三维工程数据流（P4-1）

- [engineering.py](engineering.py) 统一校验 IJK、计算单位法向和右手旋转。v5 用 `measurement_points.normal_explicit` 区分默认列值与显式正 Z。接口省略法向保持原值，三个分量同时传 null 表示清空。单独变更法向产生 `POINT_NORMAL_UPDATE`，不生成公差版本。
- `PUT /api/v1/objects/{oid}/models/{mid}/alignment` 接受 `rotation_deg` 和 `translation_mm` 两个 XYZ 数组，校验主数据权限、对象范围和 GLB 版本归属。配置存入 `cad_models.alignment_json`，默认零变换，写入 `MODEL_ALIGNMENT` 审计并更新场景缓存版本。对象树及当前场景返回 `alignment`。
- [scene_service.py](scene_service.py) 以 `R = Rz Ry Rx` 计算 `model_xyz = R × nom_xyz + translation_mm`、`vector3d = R × normal`，再按 GLB 现有中心和比例投影视口。演示网格没有真实坐标配准，保留预置位置。GLB 单位换算与节点变换仍在导入时完成。
- [card-layout.js](static/card-layout.js) 与 SVG 绘制使用同一个矩形最近点和测点投影，功能尺寸取来源点中点。最多按当页卡片数迭代，每轮只接受严格减少线段内部交叉数的等尺寸自动槽位交换，同等改善时选总长度较短的方案。手动卡片参与计数且位置固定。拖动视角过程中只更新线段，停稳后再评估位置。

## 统一筛选与地毯图（P4-2）

- [measurement_window.py](measurement_window.py) 统一处理 `device_code` 与 `remeasure_seq`。默认走 `sample_index` 与 `current_values`，指定条件则在 `effective_values` 内先按设备及序号选取，再按 VIN 和测点去重。班次、时间范围、Last 1 与窗口仍由样本服务处理。二级测量缓存键包含设备和版本，防止相同 VIN 集合复用不同来源的数值。
- [functional_service.py](functional_service.py) 对指定设备或版本复用同一套公式按需计算，只读返回结果。未筛选时继续读取当前物化序列。筛选不影响入库、报警引擎或历史数据。
- `GET /api/v1/objects/{oid}/samples` 给出授权对象内的设备和版本候选及命中 VIN。`GET /api/v1/analytics/carpet-plot` 支持 `kpc_level`、`include_fd` 和 `only_runs`。`runs` 为当前 VIN 数组中从零开始、含两端的连续超差区间。紧凑测点单元格附来源字典索引，飞点附剔除原因。区域折叠和转置只修改 [carpet.js](static/carpet.js) 的可见行映射，保留原始矩阵用于导出。

## 双周期分析（P4-3）

- 新增只读 `GET /api/v1/analytics/improvement`，经分析权限、对象授权、版本缓存及 [ImprovementService](improvement.py) 处理。继承设备、复测序号和样本窗口。`mode` 支持 `half`、`shifts`、`split`（`split_at`）和 `ranges`（`a_start`、`a_end`、`b_start`、`b_end`）。自定义时段在 SQL 先按日期限制记录，再按实测时间精确分段，避免复用其他时段的测量缓存。
- `basis` 支持 `current`、`previous`、`recorded`。实测绑定的 `tolerance_id` 关联本测点版本，混合标准限制能力可比性。历史版本只用于复算，无写库操作。设备和版本仍在选取有效实测时生效，单点飞点在分组后剔除。统计复用 [compute_spc](spc_engine.py)。
- 批量请求返回两期指标、变化量及 B 期新旧公差对照。指定 `point_id` 后按需返回趋势点和全部版本。前端 [improvement.js](static/improvement.js) 校验数据修订号，避免把新明细覆盖到旧排名，查询条件变化时清除旧结果并停用导出。

## 尺寸质量驾驶舱（P4-4）

- 只读 `GET /api/v1/analytics/cockpit` 在同一 SQLite 读事务内校验 `viewAnalytics`，按登录账号的对象清单与 `vehicle`、`object_id` 取交集。跨对象请求不共享单对象响应缓存。未指定对象时使用 `ALL`，`window_n` 默认 30，传 0 取全部。`device_code`、`remeasure_seq` 和 `last1_vin` 仅适用于单对象。
- [cockpit.py](cockpit.py) 复用样本窗口、有效记录、单边公差判定与 [SPC 汇总](spc_engine.py)。按测点汇总分布，按对象内 VIN 汇总日趋势。预警以 `alert_events.value_id` 匹配有效实测，缺少关联证据的工单不计入。无需迁移数据库。
- [cockpit.js](static/cockpit.js) 接入工作台样本筛选、权限和跳转，按请求序号忽略过期结果。图表超过 32 天按等长日区间汇总，合格率用区间内的合格数和有效数重算。导出仅使用已加载的对象汇总。

## 多维度对标分析（P4-5）

- 只读 `GET /api/v1/analytics/benchmark` 使用 `dimension=vehicle|plant|line|device|supplier`，可选 `vehicle`、`object_id`、`window_n`、`start_time`、`end_time`、`shift`。先校验 `viewAnalytics` 及对象授权，仅枚举授权对象的设备。对标组不共享单一对象的响应缓存。
- [benchmarking.py](benchmarking.py) 与驾驶舱共用 [quality_window](cockpit.py) 和 `overview`，每个对象及其测点独立计算后合并统计分布。设备采用 `effective_values` 的设备编号和设备内有效版本窗口。无有效设备编号或无记录的对象通过 `unmatched` 提示。工单按组内实际关联的工单号去重。
- v6 在原有备份与事务迁移流程中向 `org_objects` 增加 `production_line`。新建与编辑继承主数据权限，对标信息使用当前归属。仅初始化临时演示库时设置示例产线及发动机供方。已有持久库不会获得模拟编码。
- [benchmark.js](static/benchmark.js) 按服务端提供的组级和对象级统计渲染。排名、基准、差值和 CSV 共用同一份结果。更换维度或样本范围时清空结果，丢弃过期响应。

## 报警规则中心（P4-6）

- `/api/v1/alert-rules?object_id={oid}` 支持 GET 读取、POST 只读试算和 PUT 事务保存。请求包含 `revision`、`vehicle`、`level`、`area`、`kpc`、`params`、`enabled`。服务端根据授权对象推导目标，校验范围、阈值、权限和版本。全局或车型保存要求管理员覆盖相应全部对象。POST 与 GET 使用读快照。
- [rule_profiles.py](rule_profiles.py) 在 v7 的 `monitoring` 全局参数上逐字段叠加 `alert_profiles`。按车型或对象编码及区域、KPC 精确匹配，优先级为全局、车型、对象、对象内 KPC、对象内区域、区域与 KPC 组合。空覆盖移除配置，停用保留配置。更新写入 `ALERT_RULE_UPDATE` 审计，旧监控设置与规则中心共用 `rules_revision`。
- [alert_rules.py](alert_rules.py) 在对象内按最长生效窗口取样，逐点使用实际窗口。试算、看板和入库共用窗口判定。漂移指标记录有符号首尾差，以绝对值比较阈值。按对象与测点合并同向漂移工单，沿用证据去重、红冲、复测和通知机制。试算与更改配置均不会回写历史工单。
- [rules.js](static/rules.js) 与 [monitoring.js](static/monitoring.js) 分别提供配置试算及看板。3D 物理测点和回放分级使用生效单点阈值，工程合格判定、梯度色差方案与预警分级分开计算。
