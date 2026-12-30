# DQMS — 制造业开源尺寸质量管理系统

> **Dimensional Quality Management System (Open-Source Edition)**  
> 面向离散制造业（汽车白车身 BIW、动力总成、冲压、压铸、航空航天及精密机加工）的 **零依赖、私有化、全栈开源三维尺寸数据管理与质量分析解决方案**。

[![Live Demo](https://img.shields.io/badge/Live%20Demo-open--dqms.onrender.com-0284c7?logo=render&logoColor=white)](https://open-dqms.onrender.com/)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-0%20External%20Packages-16a34a)](#技术架构与零依赖设计)
[![Database](https://img.shields.io/badge/Storage-SQLite%20WAL-003b57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b.svg)](LICENSE)

> **在线体验（Live Demo）**：👉 **[https://open-dqms.onrender.com/](https://open-dqms.onrender.com/)**  
> 演示账号：`dqe.demo`（尺寸工程师） / `sys.admin`（管理员） · 密码：`dqms2026`  
> *（托管于 Render 免费云沙盒，首次访问唤醒约需 15~30 秒，服务重启后演示数据自动重置）*

---

## 为什么选择开源 DQMS？

在离散制造业现场，尺寸质量团队长期面临三坐标（CMM）、在线视觉（Vision）、激光跟踪仪和外观间隙面差（FVS/BVS）等多源测量数据分散、传统商业尺寸软件授权昂贵、二次开发封闭、且难以在物理隔离工厂内网快速部署的痛点。

**DQMS** 致力于提供一套**开箱即用、工程严谨、完全可控**的开源尺寸数据管理底座：

- **零第三方依赖，内网一键启动**：后端仅使用 Python `3.9+` 标准库（`sqlite3` + `http.server` + `ast`），前端零构建、零外网 CDN，满足汽车主机厂与 Tier-1 工厂物理隔离内网的私有化部署要求。
- **三维轻量化数模与测点同屏联动**：原生支持 `3DXML`（保留 CATIA 整车坐标系）、`GLB`、`STL`、`OBJ` 轻量化数模解析与 WebGL2 深度遮挡渲染，兼容 **CATIA / Mac 触控板 / 标准 Web** 三套三维交互手势。
- **开箱支持 6 大主流三坐标测量接口**：内置 `Q-DAS (.dfq)`、`PC-DMIS (.dmo)`、`ZEISS CALYPSO (.chr/.txt)`、`Metrolog X4`、`PolyWorks Inspector` 与通用标准 CSV 解析器及异常隔离区核准闭环。
- **符合 AIAG-VDA 规范的统计分析引擎**：提供地毯图、测点六合图（6-Pack）、批量 SPC（`Cp/Cpk/Pp/Ppk/6σ/CII/Nelson R1~R4`）、双周期改善对比、尺寸质量驾驶舱、多维度对标分析及受限 AST 安全公式自定义功能尺寸。
- **数据字典 × 质量本体一体化**：内置 3 大领域、11 类质量本体实体与语义关系图谱，支持测点与定位夹具/RPS 绑定、报警根因知识推荐与处置闭环强化。
- **企业级合规与安全防线**：多工厂/供应商数据范围隔离（RBAC）、紫警/MRB 职责分离（SoD）、ECN 公差版本追溯、防篡改 SQLite 只增审计触发器（`audit_logs`）及动态人员水印。

---

## 界面预览

### 1. 三维轻量化数模工作台（测点 + 功能尺寸 + 数模一体化交互）
支持 500+ 测点三维球体渲染、穿透/非穿透深度遮挡切换、多测点框选梯度色差、多悬浮 SPC 红线卡片与自动防交叉排布、左侧集成快速创建功能尺寸及数模零件显隐控制。

![DQMS 三维轻量化数模工作台](docs/screenshots/3d_workbench.png)

### 2. 尺寸质量驾驶舱（跨车型 / 工厂 / 对象全局监控）
实时汇总多车型与多测量对象的综合合格率、CII 尺寸综合指数、关键特性（CC/SC）达标率、Cpk 分布与 Top 风险测点，一键穿透至六合图与 3D 现场定位。

![DQMS 尺寸质量驾驶舱](docs/screenshots/cockpit.png)

### 3. 质量本体与数据字典中心（交互式知识图谱）
将「组织产品字典 + 过程工艺基准 + 失效模式与根因对策」统一建模，自动关联 3D 测点、夹具/RPS 与报警工单，支持交互式关系图谱与根因闭环沉淀。

![DQMS 质量本体与数据字典图谱](docs/screenshots/ontology_graph.png)

### 4. 尺寸质量分析工作台（本体 × 统计联合根因排查 + 3D 联动 + 公式构建）
提供独立三栏分析工作台与全局 `⌘J` 右侧辅助分析抽屉，所有统计指标均由后端确定性引擎按实测记录计算，支持 3D 视口联动高亮与弹卡、基于质量本体历史权重的候选根因排序、功能尺寸公式草案生成、每日质量简报与 8D 报告起草，可在系统设置中切换内置离线引擎、外部 OpenAI 兼容接口或工厂内网 Ollama / vLLM。

![DQMS 尺寸质量分析工作台](docs/screenshots/ai_workbench.png)

---

## 核心功能模块

| 模块分类 | 核心能力 |
| :--- | :--- |
| **三维展示工作台 (`3D`)** | • 原生解析 `.3dxml`（保留 CATIA 整车坐标系）/ `.glb` / `.stl` / `.obj` 轻量化数模，支持 50 万三角面 WebGL2 深度遮挡<br>• 测点三维球体渲染、可调测点尺寸、法向矢量、剖切面、框选批量梯度色差、单车历史回放与自动异常洞察<br>• 多悬浮红线 SPC 卡片（带悬停 Last 1 偏差与趋势图）、左侧一体化工作台（测点 / 功能尺寸 / 数模零件树全选全隐藏） |
| **尺寸分析工具箱** | • **尺寸质量驾驶舱**：跨品牌/车型/车间/供应商总览、日趋势、CII 与 Top 风险穿透<br>• **多维度对标分析**：按品牌、车型、工厂、产线、车间、设备、供应商多维横向对比<br>• **地毯图（Carpet Plot）**：支持虚拟滚动、转置、按区域折叠、连续超差段高亮与一键穿透六合图<br>• **测点六合图（6-Pack）**：I-MR 控制图、正态分布直方图、概率图、能力汇总与 Nelson 判异<br>• **批量 SPC 与双周期改善对比**：`Cp/Cpk/Pp/Ppk/CII` 批量计算、ECN 前后公差对照与 CSV 导出<br>• **自定义功能尺寸**：内置间隙、面差、对称度、平行度、平面度、空间实测 XYZ 距离等类型及安全 AST 公式引擎 |
| **报警与闭环治理** | • **分层报警规则中心**：支持全局 / 车型 / 对象 / 区域 / KPC 多级规则覆盖、试算预览与版本管理<br>• **安灯大屏与状态机闭环**：`Open → Acknowledged → InDisposition → PendingVerify → Closed/Reopened`，紫警 & MRB 强制职责分离（SoD）<br>• **通知投递队列**：内置 Webhook / 机器人消息租约投递与重试回执 |
| **测量数据接入** | • **6 大三坐标接口**：`Q-DAS (.dfq)`、`PC-DMIS (.dmo)`、`ZEISS CALYPSO`、`Metrolog X4`、`PolyWorks`、`Standard CSV`，支持 `AUTO` 格式嗅探<br>• **异常隔离区（Quarantine）**：自动拦截未知测点、重复 VIN 复测件与探针飞点，支持永久别名映射与逻辑红冲 |
| **主数据、本体与合规** | • **四级主数据层级**：`品牌 → 项目/车型 → 车间/供应商 → 测量对象`，与数据字典严格级联校验<br>• **质量本体知识库**：11 类实体字典、语义关系与交互式知识图谱，驱动报警处置推荐与经验强化<br>• **权限与不可变审计**：自定义角色功能权限、外协供应商 `403` 数据隔离、VIN 正反向追溯、SQLite 只增不改 `audit_logs` 触发器 |

---

## 30 秒快速体验（演示模式）

### 方式 A：一键免费部署云端在线演示站（Render，无需本地电脑开机）

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/hczhou-cn/open-dqms)

点击上方按钮并关联本仓库即可在约 1 分钟内获得独立的免费 HTTPS 分享链接（自动读取 `render.yaml`，服务重启后演示数据自动重置，默认账号 `dqe.demo` / 密码 `dqms2026`）。

### 方式 B：本机零依赖直跑（Python 3.9+）

无需安装任何第三方 Python 包或 Node.js 环境：

```bash
git clone https://github.com/hczhou-cn/open-dqms.git
cd open-dqms
python3 server.py --demo
```

终端输出 `Server running at http://localhost:8003/ (本机临时演示)` 后，浏览器访问 **[http://localhost:8003/](http://localhost:8003/)** 即可体验完整功能。

> **说明**：`--demo` 模式会自动在临时目录生成脱敏仿真数据集（包含白车身 500 测点、在线视觉、整车外观间隙面差、外协压铸件与四缸发动机缸体 5 类典型制造业测量对象），停止服务（`Ctrl + C`）后自动清理。

### 内置演示账号（密码均为 `dqms2026`）

| 角色 ID | 登录账号 | 角色定位 | 数据范围与权限亮点 |
| :--- | :--- | :--- | :--- |
| `dqe` | `dqe.demo` | 尺寸工程师 (DQE) | 示范基地全项目：3D 工作台 / SPC / 功能尺寸 / 本体字典 / 主数据 / 隔离区 |
| `cmm` | `cmm.demo` | 测量工程师 (CMM) | 三坐标测量室：测量文件上传、隔离区核准映射 |
| `shop_qa` | `qa.demo` | 焊装质量班长 (QA) | 焊装/总装车间：报警认领与返工 / MRB 提交（触发 SoD 防止自审关闭） |
| `qm_manager` | `qm.demo` | 质量经理 (QM) | 全基地全域：紫色严重超差 & MRB 审批关闭、反关闭重开 |
| `sqe` | `sqe.demo` | 外协工程师 (SQE) | **仅限授权外协压铸件**：越权访问白车身接口严格返回 `403 Forbidden` |
| `admin` | `sys.admin` | 平台系统管理员 | 全权配置、角色/用户管理、报警规则保存与不可变审计日志查阅 |

---

## 生产环境私有化部署

生产环境请省略 `--demo` 并指定持久化 SQLite 数据库路径。新建持久库默认为空白洁净库，仅包含 `sys.admin` 管理员账号与内置角色，**自动禁用所有演示密码**。

```bash
# 1. 首次初始化持久库并设置管理员强密码（至少 12 位）
python3 database_tool.py password data/dqms.sqlite3 sys.admin

# 2. 启动本机生产服务
python3 server.py --db data/dqms.sqlite3

# 3. （可选）受控内网 HTTPS 监听部署
python3 server.py --host 0.0.0.0 --port 8003 --db data/dqms.sqlite3 \
  --tls-cert /path/to/fullchain.pem --tls-key /path/to/server.key
```

> 完整的 Linux `systemd` 常驻服务、Nginx + HTTPS 反向代理、Windows NSSM、每日自动热备份与客户现场交付验收清单，请参阅 **[企业内网私有化部署与交付手册 (docs/DEPLOYMENT.md)](docs/DEPLOYMENT.md)**。

### 在线热备份与恢复

系统提供基于 SQLite 在线备份 API 与完整性校验的维护工具（版本升级前亦会自动生成 `.bak` 备份）：

```bash
python3 database_tool.py backup data/dqms.sqlite3 backups/dqms-backup.db
python3 database_tool.py restore backups/dqms-backup.db data/dqms-restored.db
```

---

## 技术架构与零依赖设计

```mermaid
flowchart LR
    UI["Web 工程端 / 安灯大屏 (static/*)\nWebGL2 轻量化 3D + 矢量 SPC/地毯图/六合图/本体图谱"] -->|Same-Origin REST JSON| HTTP["HTTP 路由与鉴权层 (server.py)\nHttpOnly 会话 + RBAC + 对象范围隔离 + TLS"]
    HTTP --> SVC["领域服务编排层 (service.py / *_service.py)\n批次/报警状态机 + SoD 校验 + 数据字典与本体服务"]
    SVC --> PARSER["6 大三坐标测量接口解析层 (cmm_parsers.py)\nQ-DAS / PC-DMIS / CALYPSO / Metrolog / PolyWorks / CSV"]
    SVC --> CAD["轻量化数模解析层 (model_geometry.py)\n3DXML / GLB / STL / OBJ 坐标配准与网格提取"]
    SVC --> SPC["统计与公式引擎 (spc_engine.py)\nAIAG-VDA SPC / Nelson / 受限 AST 安全求值"]
    SVC --> DB["SQLite WAL 持久化与防篡改层 (db.py)\nSchema v10 迁移 + 外键约束 + audit_logs 只增触发器"]
```

### 目录结构

```text
open-dqms/
├── server.py               # 多线程 HTTP/HTTPS 服务、REST API 路由与零外网静态托管
├── db.py                   # SQLite Schema v10 建模、自动版本迁移与只增审计触发器
├── cmm_parsers.py          # 6 大主流三坐标/扫描接口解析器与 AUTO 嗅探
├── model_geometry.py       # 3DXML / GLB / STL / OBJ 轻量化数模解析与坐标系配准
├── spc_engine.py           # AIAG-VDA 统计引擎、Nelson 判异与安全 AST 公式求值器
├── dictionary_service.py   # 质量本体与数据字典服务（11 类实体 + 语义关系图谱）
├── cockpit.py              # 尺寸质量驾驶舱聚合计算
├── benchmarking.py         # 多维度横向对标分析引擎
├── improvement.py          # 双周期改善与 ECN 公差变化对比引擎
├── alert_rules.py          # 分层报警规则计算与证据链生成
├── alert_service.py        # 报警状态机闭环与 SoD 职责分离校验
├── ingestion_service.py    # 实测批次导入、异常隔离区核准与逻辑红冲
├── database_tool.py        # 数据库密码重置、在线备份恢复与健康检查 CLI
├── sample_files/           # 6 类主流三坐标接口脱敏示例文件与演示 GLB 模型
├── static/                 # 零构建前端（3D 引擎、WebGL2 渲染器、SVG 图表与全业务界面）
├── tests/                  # 112 项单元与全栈 E2E 自动化测试套件
├── ARCHITECTURE.md         # 详细系统架构与工程边界说明书
└── docs/WALKTHROUGH.md     # 端到端自动化验证记录
```

---

## 运行自动化测试

项目内置 **112 项**自动化单元测试与端到端 API 回归测试（覆盖 6 类 CMM 接口、3DXML/GLB/STL/OBJ 数模、SPC 双精度核验、AST 注入拦截、状态机与 SoD、数据字典与质量本体、SQLite 防篡改触发器与生产加固校验）：

```bash
python3 -m unittest discover -s tests -v
```

---

## 演进路线（Roadmap）

- [x] 三维轻量化数模（`3DXML`/`GLB`/`STL`/`OBJ`）与 500+ 测点 WebGL2 深度遮挡渲染
- [x] 6 大主流三坐标接口解析、异常隔离区与逻辑红冲闭环
- [x] AIAG-VDA SPC、地毯图、六合图、驾驶舱、多维对标与分层报警规则中心
- [x] 质量本体与数据字典中心（Phase 1：11 类实体 + 语义图谱 + 报警根因推荐闭环）
- [x] 尺寸质量 AI 工作台（Phase 1：3D 联动查数 + 本体×统计根因诊断 + NL2Formula + 早会简报与 8D 草稿 + 内网 Ollama / OpenAI 兼容双模）
- [ ] PostgreSQL / TimescaleDB 分布式存储适配器（面向千万级实测记录的多基地集团部署）
- [ ] STEP / JT 商业与开源转码微服务插件接口（Open CASCADE / HOOPS Exchange）
- [ ] 多智能体尺寸根因诊断助手（结合质量本体图谱与 SPC 变点自动生成 8D 报告草稿）

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎制造业质量工程师、工业软件开发者与高校研究团队提交 Issue 与 Pull Request，共同构建开放、透明、好用的制造业尺寸质量基础设施。
