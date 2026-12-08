# 交付说明：展馆在场人数峰值核查页（含录像逐分钟人数核对）

交付日期：2026-12-08
工作目录：`/workspace`
技术栈：Python 3.11（开发实测）/ Python 3.12（Docker 镜像）、Flask 3.1.1、
SQLite（标准库 `sqlite3`）、Gunicorn 23.0.0；前端为服务端渲染 Jinja 模板 +
自包含 SVG（无 CDN/无前端构建，离线可用）。

---

## 0. 本次新增：录像组逐分钟人数曲线核对

在原有峰值核查（已保留全部 72 项断言并通过）之上，按值班员新需求新增：

1. **场次页上传录像 CSV**（`分钟号,人数`，第 0..T 分钟每分钟一条、非负整数、开场为 0）；
2. 整条曲线与全场抄表 + 人工点数**相容**时，给出一组可行的逐分钟
   进、出闸**累计读数**（整数、不递减、命中全部抄表锚点、差减基线恰为录像人数）；
3. 对不上时用现场资料定位**从开场逐分钟纳入录像人数后首次无解的分钟**（二分前缀可行性），
   标记**待重查**并附负环冲突链，供录像组返查；
4. 每场只留存**最近一份格式合格**的曲线（`video_curves` 表，session 唯一）；
   格式不合格（缺分钟/重复/负数/非整数/开场非 0）一律 409，不替换留存曲线；
5. 抄表或人工点**更正生效后在同一事务内自动复核**留存曲线；更正被退回（整事务回滚）时
   继续沿用已生效资料的判断；
6. **峰值仍只按现场抄表与人工点数计算**，录像仅做相容性核对，不参与 Pmin/Pmax。

新增 40 项端到端断言（交付核查由 72 项增至 **112 项全部通过**），详见第 4 节。

## 1. 任务要求与落实对照

| 任务要求 | 落实位置与方式 |
|---|---|
| 用 Flask 做核查页 | `app/routes.py`（蓝图）、`app/templates/*.html`、`app/static/app.css`；`wsgi.py`/`app/__main__.py` 两种启动方式 |
| SQLite 保存一场从空馆开始、至多 180 分钟的数据 | `app/db.py` 四张表；`solver.MAX_MINUTE=180` 与 `validate_dataset` 强制分钟范围、第 0 分钟开场、`N(0)=0` |
| 上传进、出闸机累计读数 CSV（分钟号、读数） | `app/csvio.py` 严格两列整数解析（兼容表头/BOM/空行）；`POST /upload`，页面 `upload_card.html` |
| 两表都须有开场和结束读数，中间抄表时刻可错开 | 校验两表均含第 0 分钟；结束分钟须同为 T（≤180）；中间分钟任意、两表时刻独立（样例即错开） |
| 缺报读数只补整数 | 模型变量为整数差分约束，BF/SPFA 势函数与最短路权均为整数，见证曲线逐分钟为整数 |
| 两路累计数各自不递减 | 相邻分钟零权边 + 录入期显式校验，递减直接返回中文冲突 |
| 按开场以来进出差算在场人数，每分钟末非负且对得上人工点数 | `N_t=A_t−B_t`（已减各自第 0 分钟基线，支持非零开场计数器原值）；`A_t→B_t w=0` 强制非负；人工点等式双向边精确锁定 |
| 给出可达最低/最高峰值，各附一条逐分钟曲线 | `app/solver.py`：Pmax=max 最短路、Pmin=二分 cap；各构造一条真实可行整数见证曲线；`app/charts.py` 画 SVG，页面含明细 `<details>` 与合并对照表 |
| 网页可更正读数或增改人工点数 | 读数整表编辑表单（`/sessions/<id>/readings`）；人工点新增/行内改/删（`/sessions/<id>/manuals`、`/manuals/<id>/update|delete`），均带“先求解候选、冲突不写库”语义 |
| 新数据无解时提示冲突，保留原数据和结论 | 所有变更/上传先在内存构造候选并 `solve`；冲突返回 409 JSON 或 flash+302；**不执行任何写库**；页面始终展示最近一次成功结论快照（`verifications` 表）。交付脚本对此有断言 |
| Docker Compose 启动 | `Dockerfile`（python:3.12-slim + gunicorn + HEALTHCHECK + 入口播种）、`docker-compose.yml`（命名卷持久化 `/data`、8000 端口、健康检查）、`entrypoint.sh`（幂等 `python -m app.seed` 后启动 gunicorn） |
| 附一份可在网页核查峰值的样例 | `sample/in_readings.csv`、`sample/out_readings.csv`、`sample/manual_counts.csv`；容器首启/`python -m app.seed` 自动入库并核查，打开 `http://localhost:8000` 即见 110/220 与两条曲线 |
| 交付前对照改动试跑峰值核查和冲突更正 | `tests/delivery_check.py`（112 项断言，`bash scripts/run_delivery_check.sh`）；另用真实 gunicorn + curl 做了 HTTP 闭环，见第 4 节 |
| 场次页上传录像分钟号、人数 CSV，开场到结束每分钟一条、非负整数 | `app/csvio.py::parse_video_csv` + `app/solver.py::validate_video_curve`（每分钟一条、不重不漏、非负、开场为 0）；`POST /sessions/<id>/video`，模板 `video_card.html` |
| 相容时列一组可行的逐分钟进、出闸累计读数 | `check_video_curve` 在录像等式约束图上取 BF 整数势函数构造见证，断言非负/不递减/命中抄表锚点/差减基线等于录像人数后返回 `feasible_in/out`，页面明细表展示 |
| 对不上时用全场抄表和人工点数找首次无解分钟供返查 | 前缀可行性二分最小无解分钟 `k*` + SPFA 负环中文诊断；状态 `pending_recheck`（待重查），页面高亮首解分钟与冲突链 |
| 每场留存最近一份格式合格曲线，不符标待重查 | `video_curves` 表 `session_id UNIQUE` + upsert 覆盖；格式不合格 409 不写库；状态 `ok`/`pending_recheck` |
| 现场资料更正生效后按新资料重新判断；退回时沿用已生效资料 | `reevaluate_stored_video` 在 verify/读数/人工点成功事务内复核；冲突分支整事务 rollback，留存判断不变（有自动化断言） |
| 峰值仍按现场抄表和人工点数计算 | 录像仅加入相容性核对路径，`solve()` 签名与 Pmin/Pmax 逻辑零改动；测试断言峰值不引用录像 |
| Docker Compose 启动并在网页试跑 | `Dockerfile`/`docker-compose.yml`/`entrypoint.sh` 无需改动即承载新表（`CREATE TABLE IF NOT EXISTS` 自动建表）；沙箱无 Docker，用容器同款 gunicorn 入口实测 HTTP 闭环 |
| 写清实现内容、实测结果和未完成项 | 本文件 + `README.md` |

---

## 2. 实现内容

### 2.1 核心求解器 `app/solver.py`（纯标准库，无第三方求解器）

将问题建成**差分约束图**。节点：`A_t`（进闸基线减累计，t=0..T）、
`B_t`（出闸同理）、平移锚点 `Z`，共 `2(T+1)+1 ≤ 363` 个节点。
每条约束 `x_v − x_u ≤ w` 对应有向边 `u→v, w`：

- 累计不递减：`A_t→A_{t-1}`、`B_t→B_{t-1}`，权 0；
- 在场非负：`A_t→B_t`，权 0；
- 抄表定点（原始读数 R、开场 R0、增量 v=R−R0）：`Z→A_m w=v` 与 `A_m→Z w=−v`（出闸同理）；
- 人工点 `N_c=h`：`B_c→A_c w=h` 与 `A_c→B_c w=−h`；
- 峰值上限 P：`B_t→A_t w=P`（二分用）。

算法：

1. **可行性**：Bellman–Ford（全零初始距离等价超级源）判负环；
   冲突时 SPFA 前驱链提取负环，并做两层**针对性诊断**：
   先在“仅抄表+非负”图上判定是否抄表自身矛盾（如结束进出差为负），
   否则逐条人工点计算抄表约束下该分钟可达区间 `[lo, hi]`，
   输出“第 c 分钟登记 h，可达区间 [lo, hi]，无法对上”。
2. **最高峰值**：对每个 t 跑单源 SPFA 求 `dist(B_t→A_t)`，
   这正是 `N_t=A_t−B_t` 的紧上界（差分约束对偶）；
   `Pmax=max_t`；取 `t*` 的源点最短路势函数 `x_v=dist(B_{t*}→v)` 作为
   达到 Pmax 的整数见证赋值，曲线 `N_t=x[A_t]−x[B_t]`。
3. **最低峰值**：`lo=max(0, max人工点)`、`hi=Pmax` 二分最小可行 cap P
   （每次用加入全部 cap 边的 Bellman–Ford 判负环）；
   在 `Pmin` 下取 BF 势函数生成 Pmin 见证曲线。
4. 两条曲线返回前自检：长度 T+1、全整数、非负、`N_0=0`、
   逐个人工点精确相等、曲线最大值等于所报峰值。

正确性依据：差分约束系统可行 iff 无负环；整数权下 BF/SPFA 势函数为整数解；
最短路给出差变量的紧上界且势函数构造达到该界；二分单调性保证 Pmin 为
`min_合法补全 max_t N_t`。另用独立 Floyd–Warshall 全源最短路交叉核对
样例全部 121 个 `dist(B_t,A_t)`，**零差异**；并逐条边验证两条见证势函数
满足全部边不等式（零违规）。

### 2.2 Web 与数据层

- `app/db.py`：`sessions / readings / manual_counts / verifications` 四表；
  核查结论以 JSON 快照保存两条曲线、峰值分钟、上界数组与冲突列表；
  页面取“最近一次核查”和“最近一次成功核查”两个视图，冲突时仍展示上次有效结论。
- `app/routes.py`：页面与 API；所有写操作遵循
  **解析候选 → `solve` → 成功才在同一事务写数据行+结论快照并提交；
  冲突 `rollback` 并返回原因**。表单走 flash+302（PRG），
  JSON/`?format=json`/`Accept: application/json` 走 409 JSON。
- `app/charts.py`：纯 Python 生成 SVG（自适应坐标、nice 刻度、网格、
  折线+面积、峰值虚線/圆点/标注、人工点橙色菱形、图例、`<title>` 可访问提示）。
- `app/seed.py`：幂等播种样例（已有会话则跳过），容器入口与本地 CLI 共用。
- 模板：`base/session/welcome/404/upload_card`；样式 `static/app.css` 响应式。
- 安全/健壮性：上传文件只在内存解析、不落盘、不按文件名读路径；
  所有输入整数严格解析；404/健康检查；SQLite 外键开启；Gunicorn 多 worker
  各自连接、请求结束关闭。

### 2.3 容器化

- `Dockerfile`：`python:3.12-slim`，先拷 `requirements.txt` 装依赖利用层缓存，
  拷 `app/ sample/ wsgi.py entrypoint.sh`；非 root 未额外创建用户（演示用途）；
  `HEALTHCHECK` 调 `/healthz`；`ENTRYPOINT entrypoint.sh`。
- `entrypoint.sh`：`mkdir -p /data` → `python -m app.seed`（幂等）→
  `exec python -m gunicorn -b 0.0.0.0:${PORT:-8000} -w ${GUNICORN_WORKERS:-2} wsgi:app`。
- `docker-compose.yml`：服务 `venue-peak-check`，构建当前目录，
  端口 `8000:8000`，环境 `VENUE_DB=/data/venue.db`、`SECRET_KEY`、`PORT`、
  `GUNICORN_WORKERS`，命名卷 `venue-peak-check-data:/data`，`restart: unless-stopped`。
- `.dockerignore` 排除 `.git/`、`data/`、`*.db`、`__pycache__`、测试与文档等。

### 2.4 录像曲线核对（本次新增）

**求解层 `app/solver.py`**

- `validate_video_curve(points, T)`：把 CSV 解析点校验为第 0..T 分钟每分钟一条的
  非负整数曲线（不重不漏、开场为 0），不合格抛 `ConflictError`（中文原因）。
- `check_video_curve(in, out, manuals, video_points)`：
  - 先复用 `validate_dataset` 校验现场资料；
  - 在现场约束图（单调、非负、抄表定点、人工点等式）上为每分钟追加录像等式
    `N_t = video[t]` 的双向边 `B_t→A_t(w=n)`、`A_t→B_t(w=−n)`；
  - Bellman–Ford 判整图可行性：**无负环即相容**，用 BF 整数势函数构造见证——
    `A_t = pot[A_t] − pot[Z]` 加回进闸开场基线、`B_t` 同理，得到一组计数器原值口径的
    逐分钟进、出闸累计读数；返回前断言：非负、两路不递减、开场等于基线、
    差减基线逐分钟等于录像人数、每个抄表分钟与原始读数精确一致；
  - 有负环时利用“前缀可行性对分钟单调”（k 前缀可行 ⇒ 更短前缀必可行），
    **二分最小无解前缀**得到首次无解分钟 `k*`（仅 O(log T) 次 BF），
    再对该前缀跑 SPFA 前驱链提取负环，输出录像/抄表/人工点冲突链中文说明。
- 返回 `VideoCheckResult(status, T, video, first_bad_minute, feasible_in, feasible_out, reasons)`，
  状态取值 `ok` / `conflict`（求解层），持久化时映射为库内 `ok` / `pending_recheck`。

**数据层 `app/db.py`**

- 新表 `video_curves`：`session_id UNIQUE`（每场一份）、`video` JSON、
  `status CHECK(ok/pending_recheck)`、`first_bad_minute`、`feasible_in/out` JSON、
  `reasons` JSON、创建/更新时间；`upsert_video_curve` 用 `ON CONFLICT(session_id) DO UPDATE`
  保证“留存最近一份格式合格曲线”。
- `list_sessions` 增加 `video_status` 列供导航使用。

**路由层 `app/routes.py`**

- `POST /sessions/<id>/video`（multipart，字段 `video_file`）：
  CSV 词法错误（`CsvFormatError`）或语义不合格（`validate_video_curve`）→ 409/flash，
  **不写库**；合格则核对并 upsert 留存，JSON 返回完整视图，表单走 PRG 到 `#video`。
- `reevaluate_stored_video(...)`：在 `verify`、读数更正、人工点增/改/删**成功提交前**
  的同一事务内调用，按新现场资料重判并覆盖留存结论；这些接口的冲突分支先 `rollback`，
  天然保证“更正被退回时录像判断不变”。
- `GET /api/sessions/<id>/video` 查询；`GET /api/sessions/<id>/result` 内嵌 `video` 字段。

**展示层**

- 新模板 `app/templates/video_card.html`（在峰值卡片与数据管理区之间）：
  上传表单、绿色“核对相容”/琥珀色“待重查”徽章、首次无解分钟与冲突链、
  录像曲线 SVG（`charts.render_curve_svg` 复用）、相容时逐分钟可行累计读数 `<details>` 表。
- `app/static/app.css` 新增 `.video-*` 样式，响应式随原有栅格折叠。
- 随附样例 `sample/video_curve.csv`（121 条，由样例现场资料的最低峰值见证曲线生成，
  已断言相容），供网页一键试跑。

---

## 3. 样例与预期核查结论

`sample/`（T=120，开场空馆；进闸开场计数器原值 1000、出闸 5000，
用于验证“减各自开场基线”）：

- 进闸：`0→1000, 30→1120, 60→1260, 90→1400, 120→1480`
  （基线增量 0/120/260/400/480）
- 出闸：`0→5000, 20→5060, 50→5180, 80→5300, 120→5420`
  （基线增量 0/60/180/300/420）
- 人工点数：`(45,90)、(75,110)、(100,70)`

求解实测：

- **Pmin = 110 人**，峰值分钟为第 61–75 分钟末（下界由第 75 分钟人工点 110 锁定，
  二分验证 cap=109 不可行）；
- **Pmax = 220 人**，仅第 61 分钟末达到。机理：第 60 分钟进闸定点增量 260、
  第 90 分钟 400，第 50 分钟出闸定点 180、第 80 分钟 300；
  极值补全把 60→90 的 140 个进人集中在第 61 分钟、把 50→80 的出人后移，
  使 `N_61 = 400 − 180 = 220`，同时满足第 75 分钟人工点 110（见证曲线随后回落）。
- 两条曲线在第 45/75/100 分钟分别精确为 90/110/70，端点第 120 分钟为
  `(480−420)=60`。

冲突更正演示链路（已被自动化脚本覆盖）：

1. 把进闸第 0 分钟读数 1000 改成 500（仍单调，但基线整体移动）→
   三个手工点全部冲突，诊断给出第 45/75/100 分钟可达区间
   `[440,700] / [460,720] / [480,680]`，接口 409、库内原值与 110/220 结论不变；
2. 表单提交第 60 分钟读数 1260→1100（相对第 30 分钟 1120 递减）→
   flash 提示“进闸 累计读数递减：第 30 分钟 1120 -> 第 60 分钟 1100”，输入框仍为 1260；
3. 把第 75 分钟人工点改成 500 → 409，诊断“可达区间 [0,220]”；
4. 改为可行的 `(60,80)` 新增人工点 → 200，曲线第 60 分钟=80；
   再把该点改成 9999 → 409 且未生效；删除该点 → 结论回到 110/220；
5. 上传 `in: (0,0),(120,0)` + `out: (0,0),(120,100)`（结束进出差 −100）→
   页面提示抄表自身违反非负（负环三约束链），不创建会话；
   上传含 `0,x` 的坏 CSV → 中文“不是整数”解析错误；
   上传合法 T=30 两表 → 201 并得到自洽峰值（实测 Pmin=20、Pmax=60、端点 N=10）。

---

## 4. 实测结果

### 4.1 自动化交付核查

命令：`python3 tests/delivery_check.py`（脚本自建临时 SQLite 与 Flask 测试客户端，
覆盖渲染、API、冲突拒绝、更正、人工点增改删与合并、上传、T=0 边界、404，
以及录像曲线的格式校验/相容见证/首解分钟/更正联动全链路）。

最终结果（本机 Python 3.11.2，Flask 3.1.1）：

```
== 交付核查：112/112 项通过
全部通过 ✅
real  0m1.5s
```

原 72 项断言全部保留且通过；新增 40 项录像断言，关键项包括：

- 密集 T=4 会话（每分钟抄表，N 被锚点锁定）相容录像：状态 `ok`，
  见证进/出读数与抄表逐点相等、差减基线恰为录像人数、整数且不递减；
- 页面渲染第 3 张 SVG、绿色“核对相容”徽章与逐分钟见证表；
- 缺分钟/开场非 0/负数/非整数四类格式错误均 409，且**留存曲线不被替换**；
- 录像 N[3]=9 与锚点 N[3]=2 冲突 → `pending_recheck`、**首次无解分钟=3**、
  不返回见证读数、原因点名第 3 分钟录像/抄表约束、页面显示首解分钟；
- 递减读数更正被 409 退回后，录像状态与首解分钟保持不变；
- 读数更正生效（进闸 114/115→121/121）后同一事务自动复核，录像转 `ok`
  且新见证命中新锚点；峰值仍只由现场资料计算；
- 越界人工点 409 退回不改判断；相容人工点增/删后录像复核仍正确；
- 样例会话（T=120）上传最低峰值见证曲线相容（121 个见证点，结束读数 1480/5420 命中）；
  篡改第 40 分钟为 900 → 待重查并给出首解分钟；每场仅留存一份（覆盖语义）；
- 表单上传走 PRG + flash；`GET /api/sessions/<id>/video` 200、未知会话 404、
  结果 API 内嵌 `video` 字段。

### 4.2 求解器正确性与性能（独立原型脚本，已删除临时脚本，结论如下）

- Floyd–Warshall 全源最短路（363 节点，约 0.54–0.65 s）与 SPFA 逐源结果
  在样例 121 个目标对上 **0 差异**；Floyd 给出的 `Pmax=220` 一致。
- 最高/最低两条见证势函数对全部边不等式校验：**0 违规**；
  `cap=109` 判定不可行、`cap=110` 可行，与 Pmin=110 一致。
- 冲突场景全部正确检出并给出中文原因：不可能人工点、结束负差、读数递减、
  结束分钟不一致、第 0 分钟人工点非 0、分钟 181 超界。
- 性能：样例求解平均约 **29 ms/次**（20 次均值，含二分与两次见证构造）；
  极限密集数据（T=180、两路每分钟都有读数共 362 行 + 每分钟人工点 181 个）
  约 **63 ms**，且因人工点逐分钟锁定，两条曲线与构造真值路径**逐点完全相等**，
  `Pmin=Pmax=357`（随机种子 7 的构造）。

### 4.3 真实 WSGI/HTTP 冒烟（Gunicorn，等同容器入口命令）

沙箱无 Docker（见第 6 节），改为在本机用容器同款 WSGI 入口启动：

```
VENUE_DB=/tmp/venue-live.db python3 -m app.seed
VENUE_DB=/tmp/venue-live.db python3 -m gunicorn --bind 127.0.0.1:8000 \
  --workers 2 --timeout 60 wsgi:app
```

curl 实测：

- `GET /healthz` → 200 `{"ok":true,"service":"venue-peak-check"}`；
- `GET /` → 302 `/sessions/1`；`GET /sessions/1` → 200，页面含 3 个 `<svg>`
  （峰值两条 + 录像一条）；
- `GET /api/sessions/1/result` → peaks `110 220`，曲线长度 121/121，内嵌 `video` 字段；
- `POST /sessions/1/manuals?format=json` `{"minute":75,"count":500}` → **HTTP 409**，
  原因含“可达人数区间为 [0, 220]”；
- `POST /sessions/1/verify?format=json` → 200 `peaks 110 220`；
- 运行中再做读数更正 1120→1150→恢复 1120、冲突人工点 9999（409）、
  可行点 (60,80) 新增（200）与删除（200）闭环；
- **录像曲线 HTTP 闭环（本次新增，实测）**：
  - `POST /sessions/1/video` 上传随附 `sample/video_curve.csv`（121 条）→
    `status=ok`、`first_bad=null`、见证读数长度 121，`feasible_in[120]=1480`、
    `feasible_out[120]=5420` 命中结束抄表；
  - 页面含“核对相容”徽章与“可行进闸累计读数”明细表；
  - 上传篡改曲线（第 40 分钟改为 900）→ `status=pending_recheck`、
    **首次无解分钟=50**，原因文案点名该分钟前缀无解；
  - 上传缺第 7 分钟的曲线 → **HTTP 409**，中文“每分钟一条…缺分钟 7”，
    再查 `GET /api/sessions/1/video` 留存仍为上一份待重查曲线（未被替换）；
  - 新建稀疏 T=4 会话上传 `N=[0,0,0,0,5]`（与结束锚点 N(4)=1 冲突）→
    待重查、首解分钟=4；`POST /sessions/2/readings` 把出闸结束读数 9→5（生效）→
    同事务复核后录像自动转 `ok`，见证 `fout=[0,5,5,5,5]`、`fin=[100,105,105,105,110]`；
  - 随后提交 out=100 的无解更正 → **409 退回**，录像判断保持 `ok`、`fout[4]=5` 不变；
  - 人工点 (4,5) 新增（200）与删除（200）后录像均自动复核，状态正确；
  - 表单（非 JSON）上传 → 302 重定向到 `/sessions/2#video`，带 cookie GET 后
    页面分别出现 `flash-success/核对通过` 与 `flash-conflict/待重查/首次无解分钟`；
  - 全程 Gunicorn 错误日志 **0 条 traceback/error**。

静态资源：`GET /static/app.css` → 200，`text/css`。
`docker-compose.yml` 已通过结构断言（沙箱无 PyYAML）；`entrypoint.sh` 通过 `sh -n` 语法检查；
所有 Python 文件 `py_compile` 通过。

---

## 5. 过程中发现并修复的问题

1. **`ConflictError` 定义行写入损坏**：一次文件写入把
   `super().__init__(...)` 落盘成了 `super().__init>(...)`，
   被 Python 解析为比较表达式并触发名字改写 AttributeError；
   已改为 `Exception.__init__(self, ...)`，并对全部 Python 文件编译扫描确认无同类损坏。
2. **负环诊断环边映射方向错误**：初版按错误的前驱方向映射，冲突只显示一条约束；
   重写前驱链回溯后，结束负差等冲突能完整列出 3 条环上约束。
3. **人工点跨分钟合并误删目标行**：`update_manual` 在把某点改到已被占用的分钟时，
   旧代码先 upsert 目标行又把“另一条占用行”删除，会导致两行都丢；
   已修正为只更新目标行、删除被编辑的旧行，并在 `tests/delivery_check.py`
   新增跨分钟合并回归用例（修复前该用例会失败）。
4. **SVG 刻度步长在 T=0 全零曲线时除零**：`_nice_step` 对极小 `raw_max=1`
   可能返回整数截断后的 0，导致页面渲染 500；已改为从正整数友好步长序列
   `(1,2,5,10,20,25,50,…)` 中选择，并为 T=0/大数值增加了 SVG 良构性与
   上传页面回归断言。
5. **录像功能落地过程中的两处落盘/映射问题（本次新增，均已修复并回归）**：
   - 一次编辑把 `solve()` 返回行落盘成 `peak_max_minutes=peak_max_min,`（变量名截断），
     运行期 NameError；已改回并以 `py_compile` + 全量 112 项测试回归；
   - 录像状态在求解层为 `ok/conflict`、库内 CHECK 约束为 `ok/pending_recheck`，
     初版直接写入触发 `IntegrityError`；已在 `db.upsert_video_curve` 边界做显式映射，
     模板判定同步改为 `pending_recheck`，并补页面徽章/首解分钟断言。

---

## 6. 未完成项 / 环境限制 / 已知限制

1. **本沙箱没有 Docker/Compose 运行时**（无 `docker`/`podman`/`nerdctl`，
   且无 sudo、无 rootless 容器工具），因此**未在本机实际 `docker compose build/up`**。
   已完成的替代验证：compose YAML 解析、entrypoint shell 语法、Dockerfile 指令审查、
   容器入口所使用的 `python -m app.seed` 与 `gunicorn wsgi:app` 已在本机以
   相同命令、2 worker 真实跑通 HTTP 全链路。在有 Docker 的环境执行
   `docker compose up --build` 即可按 README 验证；镜像基于官方 `python:3.12-slim`，
   依赖仅 Flask/Gunicorn（均有 wheel），构建需要访问 PyPI/ Docker Hub。
2. 未做真实浏览器的视觉/交互 E2E（未安装浏览器自动化）；页面 HTML/SVG 由测试客户端
   断言内容与结构，SVG 为服务端确定性生成，已通过结构与数据断言。
3. 应用为**单机单租户演示/工具形态**：无登录鉴权、无 CSRF  token
   （Flask 表单未启用 Flask-WTF）、无多用户权限与审计；`SECRET_KEY` 有内置演示默认值，
   生产部署请通过环境变量覆盖并置于反向代理之后。
4. SQLite + 2 sync worker 适合单场馆值班低频核查；高并发写入场景建议换 PostgreSQL
   或降低 worker 数/启用 WAL（当前未显式开启 WAL）。
5. 上传的新会话初始**不带人工点数**（需求只规定上传两张闸机 CSV；人工点是“已有”数据，
   样例中已预置）；用户需在网页补录。若后续需要，可再支持第三个 `manual_counts.csv` 上传。
6. 对两表结束分钟**对齐同一 T** 做了硬性校验（理由见 README“输入数据格式”）：
   这是峰值有限且语义明确的必要条件；若业务上确实允许某一闸机提前结束抄表，
   需要额外定义该闸机末尾段的计数假设（如保持不变或给出结束后流量边界），
   当前模型不接受无锚点尾部（会得到无界上界）。
7. 曲线图为每条极值各给一条**见证**曲线，未对曲线做平滑/最贴近实际流量的二次优化；
   极值本身是严格最优的，见证曲线仅需合法。页面提供逐分钟明细表供值班员核对。
8. 录像核对每场只留存**最近一份**格式合格曲线（覆盖语义，无历史版本列表）；
   相容时给出的逐分钟进/出闸累计读数是一组合法见证（同一录像曲线可能对应多组补全，
   页面不枚举全部）。首解分钟按“前缀约束图无解”的严格定义给出，在缺少中间抄表锚点的
   分钟段，无解可能直到下一个锚点分钟才显现（属约束系统的真实性质，文档与提示语已说明）。
9. 未提交 git commit（用户未要求）；所有交付文件在 `/workspace` 工作区，
   `data/venue.db`、`__pycache__/` 已被 `.gitignore` 排除。

---

## 7. 复现实验步骤（一键）

```bash
# A. 自动化交付核查（约 1.5 秒，临时库；112 项）
cd /workspace && bash scripts/run_delivery_check.sh

# B. 本地起网页看样例
pip install -r requirements.txt          # 已在用户站点安装时可跳过
python -m app.seed
python -m app                            # http://localhost:8000
# 打开样例会话，在“录像组逐分钟人数曲线核对”卡片选择 sample/video_curve.csv 上传

# C. 容器方式（在有 Docker 的机器上）
docker compose up --build                # http://localhost:8000
# 预期：页首两张卡片显示 Pmin=110（蓝）/ Pmax=220（红）与两条 SVG 曲线；
#       录像卡片上传 sample/video_curve.csv 后显示绿色“核对相容”与逐分钟累计读数

# D. 手工录像核对/更正联动冒烟
curl -s -X POST localhost:8000/sessions/1/video?format=json \
  -F "video_file=@sample/video_curve.csv;type=text/csv" | python3 -m json.tool
# 随后更正任一读数（可行值），GET /api/sessions/1/video 观察 status 自动刷新
```
```
