# 开发与测试

[项目首页](../README.md) · [使用指南](guide.md)

## 本地架构

```mermaid
flowchart LR
    PC[电脑浏览器] -->|本机 8432| API[FastAPI]
    Phone[已配对手机] -->|HTTPS 8433| API
    API --> UI[Vue 3 静态页面]
    API --> Engine[asyncio 任务调度器]
    Engine --> DB[(SQLite)]
    Engine -->|受限线程池| Adapter[场馆接口适配器]
    Adapter --> School[北邮体育系统]
    Engine --> OCR[本地验证码识别]
    Engine --> Tray[Windows 托盘通知]
    Engine -->|SSE| API
```

`launch.py` 用 Windows 命名互斥量限制重复启动。一个 Python 进程同时运行托盘和服务，电脑与手机复用同一个 `Engine`。仅本机服务启动调度器。不要为同一个数据目录启用多个 Uvicorn worker，否则各进程可能重复执行同一任务。

| 位置 | 职责 |
| --- | --- |
| `Start-Gym.cmd`、`launch.py` | 环境检查、前端构建、启动服务、打开浏览器和托盘菜单 |
| `src/App.vue`、`src/store.ts` | 页面导航、Pinia 状态、请求合并和事件连接 |
| `src/Venues.vue`、`src/Manage.vue`、`src/Preferences.vue` | 场馆与时段、任务与订单、账号和设备管理 |
| `gym/web.py` | FastAPI 路由、请求校验、设备权限与 SSE |
| `gym/engine.py` | 余量缓存、候选场次匹配、任务状态、异常恢复 |
| `gym/upstream.py` | 登录会话、数据转换、资格确认、提交和订单查询 |
| `gym/capture.py` | 从 mitmproxy 文件解析所需字段 |
| `gym/storage.py`、`gym/security.py` | SQLite、DPAPI、证书和设备配对 |
| `tests/` | 模拟场馆接口、任务调度和 HTTP 集成测试 |

## 开发环境

建议用 Windows、Python 3.12 和 Node.js 22.12 或兼容版本。依赖 Windows DPAPI 和系统托盘，当前没有提供 Linux 或 macOS 启动器。

在项目根目录执行以下命令。如已使用启动脚本安装依赖，可以直接运行测试。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci
npm.cmd run build
.\.venv\Scripts\python.exe -m pytest -q
```

生产构建先运行 `vue-tsc --noEmit`，再由 Vite 生成 `dist/`。首次启动脚本只在缺少 `dist/index.html` 时构建。更新前端源码后需要再次执行 `npm.cmd run build`。

日常联调时先启动 `.\Start-Gym.cmd`，再开一个终端执行 `npm.cmd run dev`。Vite 将 `/api` 代理到本机 `8432`。开发页面连接的是正在运行的后端，确认预约或取消会影响真实账号。请将开发服务器保留在回环地址。

## 请求和任务

API 前缀为 `/api/v1`。网页请求与 API 同源，写请求需要 `X-Gym: 1`。本机入口要求回环来源及匹配的主机名。手机业务请求需携带配对后发放的安全会话 Cookie。账号导入、重新验证和设备管理仅开放给本机。

| 入口 | 用途 |
| --- | --- |
| `GET /auth/status`、`POST /auth/import`、`POST /auth/refresh` | 登录状态、导入和重新验证 |
| `GET /venues`、`GET /venues/{sid}`、`GET /venues/{sid}/slots` | 目录、介绍和指定场馆余位 |
| `POST /bookings`、`GET /tasks`、`POST /tasks` | 创建单场预约，查询和创建任务 |
| `PATCH /tasks/{tid}`、`DELETE /tasks/{tid}` | 暂停、恢复、停止、核对或删除任务 |
| `GET /tasks/{tid}/captcha`、`POST /tasks/{tid}/captcha` | 查看、刷新或提交人工验证码 |
| `GET /orders`、`GET /orders/{oid}`、`GET /orders/{oid}/qr` | 分页查询、详情与有效入场码 |
| `POST /orders/{oid}/cancel` | 取消指定订单，会影响真实预约 |
| `GET /notifications`、`GET /events` | 通知记录与实时事件 |
| `GET /settings`、`PUT /settings` | 任务间隔和桌面通知 |
| `POST /admin/pair`、`GET /admin/qr/{kind}`、`POST /pair` | 创建配对码、展示二维码、设备配对 |
| `GET /admin/devices`、`DELETE /admin/devices/{key}` | 查看及撤销设备 |

### 修改调度代码时需保留的行为

1. 目录和 SSE 重连不触发全场馆余位查询。同一场馆的并发请求应复用近期数据。学校会话中的场馆详情查询和时段查询保持相邻执行。
2. 提前预约按北京时间解释日期。参考排期不携带可提交的价格和时段编号，必须等真实场次发布后重新匹配。指定开始时间后，修改间隔或暂停再恢复不能使任务提前启动。
3. 同一任务按选中顺序处理备选。已有订单的时间冲突由学校判定。下单时重新确认余位和资格，订单结果以学校状态为准，不能仅凭付款链接判断是否待付款。
4. 提交前先持久化状态。服务重启或响应丢失时先查订单，无法核实则进入待核对状态，禁止直接重发。取消后不能继续展示原入场码。
5. 学校接口结构未知、网络失败或登录失效时，不得将错误解释成有空位。

## 提交前检查

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm.cmd run build
git diff --cached --check
git diff --cached --stat
```

测试使用临时数据库和模拟接口。请使用合成样本或彻底脱敏的最小样本补充测试。不要提交真实请求头、学号、Cookie、Token、验证码、配对链接、订单号、支付链接或入场二维码。

`.gitignore` 排除了常见抓包、证书、数据库和构建产物。提交前仍需人工核对文件清单，特别留意改名后的无扩展名抓包文件。排查问题时可提供复现操作、任务状态、脱敏报错和版本号。
