# DQMS 企业内网私有化部署与交付手册

> 本文档面向首次在制造企业客户内网交付 **DQMS（尺寸质量管理系统）** 的实施人员与企业 IT 运维工程师，覆盖 **环境申请、离线部署、Linux `systemd` / Windows 常驻服务、Nginx 反向代理与 HTTPS、每日自动热备份、版本升级** 及 **现场验收清单**。

---

## 1. 部署前准备（发给客户 IT 的资源清单）

DQMS 采用 **Python 3.9+ 标准库 + SQLite WAL** 零依赖架构，**服务器全程无需联网、无需安装 Docker / MySQL / Redis / Node.js**，天然适配汽车主机厂与 Tier-1 工厂物理隔离内网。

| 申请项 | 试点 / 单工厂最低配置 | 多车间正式推荐配置 | 说明 |
| :--- | :--- | :--- | :--- |
| 操作系统 | Ubuntu 22.04+ / Rocky Linux 9 / 麒麟 OS / Windows Server 2019+ | **Linux 64 位**（优先） | Linux 下 `systemd` 与定时备份最稳定 |
| CPU / 内存 | 4 vCPU / 8 GB RAM | 8 vCPU / 16 GB RAM | 满足多人同时查看 50 万面轻量化数模与批量 SPC |
| 磁盘空间 | 100 GB SSD | 500 GB SSD | 存放 SQLite 数据库、轻量化数模与 30 天滚动备份 |
| 运行环境 | **Python `3.9+`**（含内置 `sqlite3`） | Python `3.10+` | 执行 `python3 --version` 核验即可 |
| 网络与端口 | 放通内网 1 个端口（如 `8003` 或 `443`） | 内网域名（如 `dqms.factory.local`）+ 内网 TLS 证书 | 仅开放给受控内网/VPN 网段 |

---

## 2. 离线部署与正式库初始化（Linux 示例）

### 2.1 创建独立运行账号与部署目录

```bash
# 1. 创建无登录权限的专用服务账号（安全合规最佳实践）
sudo useradd -r -m -d /opt/open-dqms -s /sbin/nologin dqms || true

# 2. 将交付代码包解压至 /opt/open-dqms（确保不包含本地演示 data/ 目录）
sudo mkdir -p /opt/open-dqms/data /opt/open-dqms/backups
# 示例：sudo unzip open-dqms.zip -d /opt/open-dqms
sudo chown -R dqms:dqms /opt/open-dqms
```

### 2.2 初始化洁净正式库并设置管理员强密码

> **安全机制**：正式持久库默认**仅生成 `sys.admin` 管理员、内置角色与基础配色**，无任何演示假数据，并**强制禁用所有演示密码**。

```bash
cd /opt/open-dqms
sudo -u dqms python3 database_tool.py password /opt/open-dqms/data/dqms.sqlite3 sys.admin
```

按提示连续输入两次 **至少 12 位** 的高强度管理员密码（包含大小写、数字与符号），看到 `密码已更新` 即完成建库。

运行只读健康检查验证库结构：
```bash
sudo -u dqms python3 database_tool.py check /opt/open-dqms/data/dqms.sqlite3
# 预期输出：结构 v10，快速检查与外键检查通过，日志模式 wal
```

---

## 3. 配置后台常驻服务

### 方案 A：Linux `systemd` 常驻服务（推荐）

创建 `/etc/systemd/system/dqms.service`：

```ini
[Unit]
Description=DQMS Dimensional Quality Management System
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=dqms
Group=dqms
WorkingDirectory=/opt/open-dqms
# 若前置 Nginx 反向代理，建议 --host 127.0.0.1；若直接对外提供 HTTPS，改为 --host 0.0.0.0 并加 --tls-cert / --tls-key
ExecStart=/usr/bin/python3 /opt/open-dqms/server.py \
  --host 127.0.0.1 \
  --port 8003 \
  --db /opt/open-dqms/data/dqms.sqlite3
# 可选：若启用企微/飞书报警机器人，通过环境变量注入安全地址（不要写死在代码或库里）
# Environment="VDQS_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/xxxx"
Restart=always
RestartSec=3
LimitNOFILE=65535
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

启动服务并设为开机自启：
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dqms
sudo systemctl status dqms

# 验证就绪探针（返回 {"status":"ready"} 即表示读写链路正常）
curl -fsS http://127.0.0.1:8003/api/v1/ready
```

### 方案 B：Nginx 反向代理 + 内网 HTTPS（企业标准架构）

创建 `/etc/nginx/conf.d/dqms.conf`（**务必将 `client_max_body_size` 设为 `250m`**，否则上传大型 `.3dxml`/`.glb` 轻量化数模时会被 Nginx 默认 1MB 限制拦截）：

```nginx
server {
    listen 443 ssl http2;
    server_name dqms.factory.local;

    ssl_certificate     /etc/ssl/dqms/fullchain.pem;
    ssl_certificate_key /etc/ssl/dqms/server.key;
    ssl_protocols       TLSv1.2 TLSv1.3;

    # 允许上传最高 200 MiB 的轻量化 CAD 数模与大批量 CMM 测量报告
    client_max_body_size 250m;
    proxy_read_timeout   120s;
    proxy_send_timeout   120s;

    location / {
        proxy_pass http://127.0.0.1:8003;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

重载 Nginx：
```bash
sudo nginx -t && sudo systemctl reload nginx
```

> **无 Nginx 时直启原生 HTTPS**：直接把 `ExecStart` 改为：
> ```bash
> /usr/bin/python3 /opt/open-dqms/server.py --host 0.0.0.0 --port 8003 \
>   --db /opt/open-dqms/data/dqms.sqlite3 \
>   --tls-cert /etc/ssl/dqms/fullchain.pem \
>   --tls-key /etc/ssl/dqms/server.key
> ```
> 直启 TLS 时，系统会自动启用 TLS 1.2+ 并为登录 Cookie 附加 `Secure` 属性。

### 方案 C：Windows Server 部署（NSSM 注册系统服务）

若客户仅提供 Windows Server：
1. 安装 Python 3.10+（勾选 `Add python.exe to PATH`）；
2. 将代码解压缩至 `D:\open-dqms`，在 PowerShell 中初始化正式库：
   ```powershell
   cd D:\open-dqms
   mkdir data, backups
   python database_tool.py password data\dqms.sqlite3 sys.admin
   ```
3. 使用轻量工具 [NSSM](https://nssm.cc/) 注册服务：
   ```powershell
   nssm install DQMS "C:\Python311\python.exe" "D:\open-dqms\server.py --host 0.0.0.0 --port 8003 --db D:\open-dqms\data\dqms.sqlite3"
   nssm set DQMS AppDirectory "D:\open-dqms"
   nssm set DQMS AppStdout "D:\open-dqms\backups\stdout.log"
   nssm set DQMS AppStderr "D:\open-dqms\backups\stderr.log"
   nssm start DQMS
   ```
4. 在 Windows 防火墙入站规则中放通 TCP `8003`（仅限企业内网网段）。

---

## 4. 自动热备份、恢复与版本升级 SOP

### 4.1 每日凌晨自动热备份（无需停服）

使用 `dqms` 用户配置定时任务（保留近 30 天滚动备份）：

```bash
sudo -u dqms crontab -e
```

写入以下两行：
```cron
# 每日 02:00 执行 SQLite 在线热备份并校验完整性
0 2 * * * /usr/bin/python3 /opt/open-dqms/database_tool.py backup /opt/open-dqms/data/dqms.sqlite3 /opt/open-dqms/backups/dqms-$(date +\%F).db >> /opt/open-dqms/backups/backup.log 2>&1

# 每日 03:00 自动清理 30 天前的历史备份
0 3 * * * find /opt/open-dqms/backups -name "dqms-*.db" -mtime +30 -delete
```

### 4.2 灾难恢复演练命令

```bash
# 1. 停止服务
sudo systemctl stop dqms

# 2. 恢复到新文件并自动做完整性和外键校验
sudo -u dqms python3 /opt/open-dqms/database_tool.py restore \
  /opt/open-dqms/backups/dqms-2026-12-24.db \
  /opt/open-dqms/data/dqms-restored.sqlite3

# 3. 核验通过后切换文件并重启
sudo -u dqms mv /opt/open-dqms/data/dqms.sqlite3 /opt/open-dqms/data/dqms.sqlite3.old
sudo -u dqms mv /opt/open-dqms/data/dqms-restored.sqlite3 /opt/open-dqms/data/dqms.sqlite3
sudo systemctl start dqms
```

### 4.3 平滑升级新版本 SOP

1. 停服：`sudo systemctl stop dqms`
2. 升级前热备份：`sudo -u dqms python3 database_tool.py backup data/dqms.sqlite3 backups/pre-upgrade-$(date +%F-%H%M).db`
3. 覆盖新版代码文件（**切勿覆盖或删除 `data/` 目录**）
4. 启动服务：`sudo systemctl start dqms`（若存在 Schema 升级，程序会自动创建带时间戳的 `.bak` 副本并事务迁移）
5. 检查健康探针：`curl -fsS http://127.0.0.1:8003/api/v1/ready`

---

## 5. 客户首日业务冷启动与现场验收清单

用浏览器访问部署地址，以 `sys.admin` 登录后，按以下顺序逐项完成上线验收并由客户签字确认：

### 5.1 基础设施与安全验收
- [ ] `GET /api/v1/health` 返回 `"status": "ok", "demo": false`
- [ ] `GET /api/v1/ready` 返回 `200 {"status": "ready"}`
- [ ] 尝试使用演示密码登录失败，强密码登录正常；刷新浏览器后保持登录态
- [ ] 服务重启（`systemctl restart dqms`）后自动拉起，历史数据完好无损
- [ ] 手动触发一次 `database_tool.py backup` 与 `check`，备份文件大小正常、校验通过

### 5.2 主数据、本体与权限验收
- [ ] 在「质量本体与数据字典」完成客户真实 **品牌 → 项目/车型 → 工厂 → 车间/供应商 → 产线** 录入
- [ ] 点击「⚡ 导入行业质量知识模板」，确认本体关系图谱正常渲染
- [ ] 在「用户与功能权限管理」创建客户 DQE / CMM 测量员 / 车间 QA / 质量经理 / 外协 SQE 账号，验证外协 SQE 访问非授权对象返回 `403`

### 5.3 试点测量对象与三坐标数据联调验收
- [ ] 新建首个试点测量对象，绑定对应三坐标接口（如 `QDAS_DFQ` / `HEXAGON_PCDMIS` / `ZEISS_CALYPSO`）
- [ ] 上传客户真实轻量化数模（`.3dxml` / `.glb` / `.stl` / `.obj`），核对 3D 视图坐标系与测点位置对齐
- [ ] 导入客户真实测点清单 `.csv`
- [ ] 上传 1~2 份真实三坐标测量报告，与客户原三坐标软件报表逐点核对 **实测偏差、合格率、Cp/Cpk** 一致性
- [ ] 在 3D 工作台、地毯图、测点六合图、尺寸质量驾驶舱与预警看板完成全流程演练

---

## 6. 容量规划与架构演进参考

| 适用阶段 | 推荐架构 | 适用规模参考 |
| :--- | :--- | :--- |
| **Phase 1：单工厂 / 事业部私有化（当前内置）** | 单机 Python + SQLite WAL + Nginx | 10 ~ 80 名质量/工艺用户并发，百万级实测明细，500 测点对象毫秒级查询 |
| **Phase 2：集团多基地 / 高频在线视觉全量接入** | Python API 无状态多实例 + PostgreSQL 16 + TimescaleDB | 数百并发用户、数十条在线视觉 7×24h 实时写入、千万级以上实测明细 |
