# 土壤污染详查数据系统

环境工程师、采样员和数据分析师共同管理农用地和建设用地土壤污染详查，记录样品检测结果和风险分级，核验修复效果后按地块编制污染管控方案。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/review_package.py  复审材料包/范围修订/补审联专用接口
│   ├── app/review_package/      材料包领域服务、SQLite 仓库与 PLOT-004 交接场景种子
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   ├── app/store.py          内存数据仓库与示例数据
│   ├── tests/                 复审材料包 pytest 场景（16 项）
│   └── scripts/               纯标准库端到端验收脚本（38 项断言）
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 地块登记 | `plot_register` | 地块档案 | 地块编号、地块位置、地块类型 |
| 采样布点 | `sample_point` | 采样点位 | 关联地块、点位编号、经纬度 |
| 样品流转 | `sample_dispatch` | 流转档案 | 采样点位、样品编号、样品类型 |
| 检测结果 | `detect_result` | 检测报告 | 样品编号、检测项目、分析方法 |
| 风险分级 | `risk_grade` | 分级结果 | 关联地块、污染物种类、污染程度 |
| 修复方案 | `remedy_plan` | 方案文档 | 关联地块、修复目标、修复技术 |
| 修复进展 | `remedy_progress` | 实施记录 | 关联方案、施工阶段、完成进度 |
| 效果评估 | `effect_assess` | 评估报告 | 关联方案、评估指标、修复前值 |
| 管控措施 | `control_measure` | 管控档案 | 关联地块、管控类型、管控范围 |
| 监测井管理 | `monitor_well` | 监测井档案 | 井位编号、关联地块、井深 |
| 地下水检测 | `groundwater_test` | 地下水数据 | 关联监测井、检测项目、检出值 |
| 农用地安全 | `agriculture_safe` | 安全利用 | 关联地块、农作物、超标元素 |
| 技术评审 | `tech_review` | 评审档案 | 评审项目、评审专家、评审意见 |
| 企业监管 | `enterprise_super` | 监管档案 | 企业名称、所属行业、监管地块 |
| 信息公开 | `public_disclose` | 公开档案 | 公开事项、公开内容、公开渠道 |
| 数据汇总 | `data_summary` | 汇总报表 | 汇总范围、时间周期、详查地块 |
| 质量控制 | `quality_control` | 质控记录 | 质控项目、质控措施、平行样 |
| 技术培训 | `training_record` | 培训记录 | 培训主题、培训对象、培训讲师 |

## 复审材料包与修复方案补审

技术评审的「清单 CSV 导出」之外，新增了从**退改意见**导出可提交复审材料的完整链路
（后端 `app/review_package/`，前端 `/review-packages` 页面 `ReviewPackageView.vue`）：

```text
技术评审(tech_review#2 PLOT-004，需修改)
        │  导出退改复审材料包（幂等原下载请求）
        ▼
复审材料包下载联  RMP-DL-YYYYMMDD-XXXX（= 材料包原下载编号 = 补审核验凭据）
        │  冻结同一版本套 VS-RA-2026-0002-V1：退改章节 + 证据摘录 + 方案范围
        │  每个组件带 processing_id（同次处理号 PROC-RMP-DL-…）与 bundle/package 哈希
        ▼
另一操作端提交新修复范围 → 范围版本 V2（旧包仍锚定 V1，并返回调整与接续指引）
        │  编制人持下载联到修复方案补审入口提交
        ▼
补审联  RMP-BS-YYYYMMDD-XXXX（一个下载联至多一张「已受理」补审联，重复提交返回原联）
```

关键规则（均有自动化验收覆盖）：

- **下载幂等**：同一原下载请求（`idempotency_key/request_id`、`Idempotency-Key` 头或相同请求体指纹）
  重复提交（含并发双击、失败重试）只生成一个下载编号；6 线程并发重复请求只生效一次。
- **版本不混装**：材料包在导出时冻结章节、证据摘录与方案范围快照；范围修订只新增 V2，不回改旧包。
  补审提交声明的范围版本与下载联绑定版本不一致时返回 `409 VERSION_MIXED`。
- **章节门槛**：范围修订前已单独确认的符合章节（种子 CH-01）自动沿原结论携带，可通过
  `GET /api/review-packages/chapters/CH-01` 与历史冻结文件单独复查；未确认且缺必备附件的
  章节（种子 CH-02 缺《小试实验报告.pdf》）即使导出成功，补审也返回 `422 SUPPLEMENT_VALIDATION_FAILED`，
  不生成补审联；补交附件随补审载荷提交并计算哈希。
- **回包丢失不重复受理**：补审成功后，同幂等键重试或换新键但同一下载联重试，都返回原补审联
  （`replayed=true`），同一方案/下载联只有一张已受理补审联。
- **历史可复查**：`GET /api/review-packages/downloads/{no}/archive` 返回冻结包与补审联，
  `package_sha256` 三方一致；包内 F01–F05 文件（清单/章节汇编/证据摘录/范围说明/完整 JSON）
  可逐件查看或下载。
- **失败重试模拟**：`POST /api/review-packages/faults/arm {"download_no": "...", "fail_times": 1}`
  后首次取包返回 `503 DOWNLOAD_PACKAGE_FETCH_FAILED`，用同一编号重试即取回同一冻结包。

主要接口（FastAPI 自动文档见 `http://127.0.0.1:8000/docs`）：

| 方法与路径 | 作用 |
| --- | --- |
| `POST /api/review-packages/download-requests` | 发起导出（幂等）；body 支持 `application_key` 或 `review_id`/`plan_id`、`scope_version`、`request_id` |
| `GET  /api/review-packages/applications` | 退改申请、版本、章节、下载联、补审联聚合 |
| `GET  /api/review-packages/downloads/{no}/package` | 取材料包回包（含 adjustment/continuation；受故障注入影响） |
| `GET  /api/review-packages/downloads/{no}/verify` | 校验同处理号、同版本套、哈希与文件自洽 |
| `GET  /api/review-packages/downloads/{no}/archive` | 历史下载＋补审联档案复查 |
| `GET  /api/review-packages/downloads/{no}/files/{file_no}?download=1` | 复查/下载冻结文件 |
| `GET  /api/review-packages/chapters/{chapter_no}` | 章节当前状态与确认历史 |
| `POST /api/review-packages/chapters/{chapter_no}/confirm` | 单独确认符合章节 |
| `POST /api/remedy_plan/{plan_id}/scope-revisions` | 技术负责人提交新覆盖范围版本 |
| `POST /api/remedy_plan/{plan_id}/supplement-reviews` | 修复方案补审提交（核验下载联，幂等受理） |
| `POST /api/review-packages/supplement-reviews` | 同上（body 带 `plan_id` 的通用入口） |
| `GET  /api/review-packages/supplement-reviews/{slip_no}` | 补审联详情 |
| `POST /api/review-packages/faults/arm` / `POST /api/review-packages/reset` | 失败模拟 / 演示场景重置 |

前端入口：侧边栏「复审材料包」（`/review-packages`）；技术评审行的「复审材料包」链接带
`?review_id=<id>` 直达对应申请，修复方案行的「方案补审」链接带 `?plan_id=<id>`。

### 验收脚本与测试

```bash
# 后端单元/场景测试（需要 httpx、pytest，见 backend/requirements-dev.txt）
cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest tests/ -q

# 对运行中的服务复现题述完整交接场景（纯标准库脚本，38 项断言）
cd backend
WORKBENCH_DB=/tmp/rp-accept.sqlite3 .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8231 &
.venv/bin/python scripts/acceptance_review_package.py --base-url http://127.0.0.1:8231
```

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
