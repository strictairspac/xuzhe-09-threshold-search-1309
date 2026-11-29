# 界声译制·普通话配音片段联检

基础设施 / 数据库 · 分索引 Top-K 阈值查询 · 小型纯后端服务

界声译制有 18 名编辑和录音助理，语速标注组、收音复核组和词表校对组分别给候选配音片段评分。排班前剪辑助理需要交一份可用片段短名单。过去逐表导出后人工拼接排名，只有单项排得够前的片段才会入围，同分时交接结果随表格顺序变化，权重一改还要完整重扫。本系统从同一版本的三份分数衍生有序索引，向剪辑导演交付精确候选和可核对的截停证据。

## 模块

1. 分组评分单版本
2. 按录制批号封批
3. 分项倒序索引
4. 阈值选段
5. 全扫对照回执

## 核心机制

三个组各自提交带递增版本号的评分单，旧版本只能追加为历史，不能覆盖同号的更正。封批在同一次读取中取三份单的当前版本，校验组齐全且片段编号一致后写入一个排班批次；任何一项不满足就整笔退回，排班指针保持原批次。

MySQL 三个复合降序索引按语速、收音和词表分别逐位读取。Python 只对首次见到的片段按主键补全并计算非负整数加权分。第 K 名严格高于当前分数上界时可停止，同分按编号升序。另用一次独立 SQL 全量排序核对实际候选。

三个指标都覆盖同一套片段，每项是 0 到 100 整数。索引放在同一 MySQL 实例的会话私有临时表，请求逐项读取的数量是查询调用计数。全扫用于交付对照。封批按录制批号幂等：相同快照与参数的重试返回原批次；排班指针只前进，晚完成但快照更旧的封批不会把排班切回旧批次。

## 启动

```bash
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T backend python -m scripts.seed_demo
```

API 网关 `http://127.0.0.1:18478`。直接后端端口为 `19478`，数据库端口为 `17978`。
查看 `/health`、`/api/profile` 和 `/openapi.json`。各端口默认仅监听本地回环地址。

| 服务 | 职责 |
|---|---|
| gateway | NGINX API 反向代理 |
| backend | Python 3.11、FastAPI、Pydantic、SQLAlchemy |
| worker | SQL 持久队列、业务执行和运行证据 |
| db | MySQL 8.0 / 输入、任务、证据和审计 |
| redis | Worker 心跳与依赖健康 |

## 演示权限

三个账户共用本地演示密码 `Xuzhe-lab-2026`。关闭 `SEED_DEMO` 后启动时跳过演示种子。
如需接入其他客户端，使用实际配置覆盖示例签名密钥及数据库口令。

| 账户 | 能力 |
|---|---|
| `viewer@demo.local` | 读取输入、任务和下载已完成证据 |
| `operator@demo.local` | 读取并提交输入和执行任务 |
| `admin@demo.local` | 以上权限及读取审计记录 |

## 业务交班剧本

1. 访问 `http://127.0.0.1:18478/health`，确认数据库与 worker 就绪。
2. POST `/api/auth/login` 取得操作员 JWT。随后的鉴权请求使用 `Authorization: Bearer <access_token>`。
3. GET `/api/batches` 获取交班样本 ID，再 GET `/api/batches/{id}` 读取输入和校验和。
4. 三个组分别 PUT `/api/sheets/{录制批号}/{timing|cleanliness|terminology}` 交评分单，见下文「评分单与封批」。
5. POST `/api/seals` 带上 `{"recording_batch":"DUB-SC27"}` 按录制批号封批。若只需一次性快照，仍可用 POST `/api/batches` 传入 `label` 与 `data`（请求示例如下）。
6. POST `/api/runs` 携带 `{"input_id":"<封批 ID 或快照 ID>"}` 创建后台执行。
7. GET `/api/runs/{id}` 直到状态为 `succeeded`，检查证据。
8. GET `/api/runs/{id}/export` 下载 JSON。管理员可以从 `/api/audit` 查到创建、排队和完成记录。

## 评分单与封批

三个组各自维护一张评分单，每张单按语速、收音、词表分别递增编号。新版本只能追加，
带旧编号的迟到提交不会覆盖已有更正。

| 方法 | 路径 | 说明 |
|---|---|---|
| PUT | `/api/sheets/{录制批号}/{分项}` | 交一张单。`revision` 省略时自动取下一号；显式传入必须是新号，重复提交同一份内容会幂等返回 |
| GET | `/api/sheets/{录制批号}` | 读取三张单的当前版本号与是否齐全 |
| GET | `/api/sheets/{录制批号}/{分项}/{版本}` | 读取某张单的某个历史版本 |
| POST | `/api/seals` | 按录制批号封批。可用 `weights`、`top_k` 覆盖默认值，`request_key` 供客户端去重 |
| GET | `/api/seals/{录制批号}` | 该录制批号的历次封批 |
| GET | `/api/schedule/{录制批号}` | 排班当前使用的封批批次，返回的 `input_id` 可直接提交 `/api/runs` |

封批规则：

- 三组必须都已有评分单，且三张单的片段编号完全一致；缺组或编号对不上整笔退回（409），排班继续使用旧批次。
- 三份单的当前版本在同一次读取中取定，封批与更正并发时不会拼出不同时点的组合；各组交单不受封批阻塞。
- 封批成功后重试（相同快照、权重与 `top_k`，或相同的 `request_key`）返回原批次，不新增批次。
- 封批成功后排班接口一次性切换到新批次；排班指针只前进，晚完成但快照更旧的封批不会把排班切回旧批次。

```json
{
  "recording_batch": "DUB-SC27",
  "dimension": "timing",
  "clips": [
    {"code": "DUB-18A", "score": 96},
    {"code": "DUB-18B", "score": 95}
  ]
}
```

```json
{
  "label": "交班验证",
  "data": {
    "recording_batch": "DUB-SC27",
    "clips": [
      {
        "code": "DUB-18A",
        "timing": 96,
        "cleanliness": 95,
        "terminology": 97
      },
      {
        "code": "DUB-18B",
        "timing": 95,
        "cleanliness": 97,
        "terminology": 96
      },
      {
        "code": "DUB-18C",
        "timing": 100,
        "cleanliness": 90,
        "terminology": 89
      },
      {
        "code": "DUB-18D",
        "timing": 91,
        "cleanliness": 100,
        "terminology": 89
      },
      {
        "code": "DUB-18E",
        "timing": 91,
        "cleanliness": 89,
        "terminology": 100
      },
      {
        "code": "DUB-18F",
        "timing": 83,
        "cleanliness": 81,
        "terminology": 85
      },
      {
        "code": "DUB-18G",
        "timing": 87,
        "cleanliness": 83,
        "terminology": 77
      },
      {
        "code": "DUB-18H",
        "timing": 80,
        "cleanliness": 85,
        "terminology": 85
      },
      {
        "code": "DUB-18J",
        "timing": 89,
        "cleanliness": 90,
        "terminology": 80
      },
      {
        "code": "DUB-18K",
        "timing": 60,
        "cleanliness": 96,
        "terminology": 70
      },
      {
        "code": "DUB-18L",
        "timing": 80,
        "cleanliness": 80,
        "terminology": 82
      },
      {
        "code": "DUB-18M",
        "timing": 74,
        "cleanliness": 77,
        "terminology": 78
      }
    ],
    "weights": {
      "timing": 1,
      "cleanliness": 1,
      "terminology": 1
    },
    "top_k": 2
  }
}
```

## 目录与配置

- `backend/src/domain/` 包含业务规格、输入、样本、评分单合并和机制实现。
- `backend/src/routes/`、`services/`、`repositories/` 对应接口、执行和存取；`sheets.py`、`seals.py` 分别处理评分单版本与封批排班。
- `backend/src/models.py` 定义用户、批次、评分单版本、封批批次与排班指针、任务、运行证据与审计表。
- `backend/src/constants.py` 和 OpenAPI 定义角色、运行状态和审计动作。任务状态依次为 queued、running、succeeded 或 failed。
- `.env.example` 包含回环端口、数据库驱动、Redis 地址、JWT 与 seed 配置。
- 开发时可以用 `docker compose up -d --build backend worker` 单独迭代 Python 服务。BI 或其他下游可读取导出的 JSON。
- 停止并清除本次演示数据使用 `docker compose down -v --remove-orphans`。

## 许可证

本批项目使用 MIT License，见 LICENSE。
