# Devops_Migration

面向 C/Make 项目的自动构建、依赖检测、增量分析、修复验证与服务化运行实验仓库。

[![E7 B quality gate](https://github.com/IseRrat/Devops_Migration/actions/workflows/e7-quality-gate.yml/badge.svg?branch=main)](https://github.com/IseRrat/Devops_Migration/actions/workflows/e7-quality-gate.yml)
[![E8-E10 validation](https://github.com/IseRrat/Devops_Migration/actions/workflows/e8e10.yml/badge.svg?branch=main)](https://github.com/IseRrat/Devops_Migration/actions/workflows/e8e10.yml)
[![E11-E12 integration](https://github.com/IseRrat/Devops_Migration/actions/workflows/e11e12.yml/badge.svg?branch=main)](https://github.com/IseRrat/Devops_Migration/actions/workflows/e11e12.yml)
[![E13-E14 integration](https://github.com/IseRrat/Devops_Migration/actions/workflows/e13e14.yml/badge.svg?branch=main)](https://github.com/IseRrat/Devops_Migration/actions/workflows/e13e14.yml)

## 项目简介

本项目围绕构建依赖缺失、增量变更后构建描述未同步、自动修复结果难以验证等问题，形成了一条可运行、可追踪、可复验的 DevOps 流水线。

系统从 Git 基线与目标提交出发，构建候选运行环境，采集并比较依赖关系，生成构建描述补丁，在隔离环境中完成构建、测试和复检。运行过程使用统一的任务、追踪和产物协议保存请求、状态、日志、报告、补丁、提交 SHA 与文件哈希，并提供 CI、HTTP 服务、故障恢复和运行监控。

当前发布版本为 [`v0.9-rc`](https://github.com/IseRrat/Devops_Migration/releases/tag/v0.9-rc)。该版本的 E7、E8–E10、E11–E12 和 E13–E14 主分支工作流均已通过。

## 核心功能

- **候选环境构建：** 根据项目输入构建并验证 DRAFT 候选镜像，保存构建过程和不可变镜像 ID。
- **全量依赖检测：** 对指定提交执行干净构建，输出实际依赖、声明依赖及差异报告。
- **增量依赖分析：** 比较基线与目标提交，识别新增、保留和已解决的依赖问题。
- **自动修复与复检：** 生成 Makefile 补丁，在隔离副本中完成应用、构建、测试和再次检测；失败时拒绝补丁并保持源工程不变。
- **统一任务协议：** 使用 `job_id`、`trace_id`、状态、错误码、提交 SHA 和产物 SHA-256 关联各阶段结果。
- **候选镜像贯通：** 下游检测、修复和复检使用 DRAFT 返回的同一不可变候选镜像；环境不满足运行契约时直接失败。
- **服务化编排：** 支持本地管线、四服务 HTTP 编排以及 API/Worker 任务模式。
- **可靠性验证：** 覆盖正常、超时、停机、恢复、幂等、报告过期、产物篡改、回滚和凭据扫描等场景。
- **可观测性：** 提供结构化日志、Prometheus 指标和 Grafana 面板配置。

## 系统流程

```mermaid
flowchart LR
    A[项目仓库<br/>基线与目标提交] --> B[DRAFT<br/>候选运行镜像]
    B --> C[BuildChecker<br/>全量依赖检测]
    C --> D[EChecker<br/>增量依赖分析]
    D --> E[MDFixer<br/>补丁生成与验证]
    E --> F[Recheck<br/>修复后复检]
    F --> G[结果与证据<br/>报告、补丁、日志、哈希]
    H[API / Worker] --> B
    H --> I[Prometheus / Grafana]
```

各阶段使用统一的任务与产物信息。DRAFT 产生的不可变镜像 ID 会随任务向后传递，阶段运行记录中保存实际镜像和工具版本，避免接口成功但执行环境不一致。

## 仓库结构

```text
.
├── .github/workflows/       # GitHub Actions 质量门禁与集成验证
├── E1-E3/                   # 早期接口、契约、样例和历史材料
├── ci/                      # CI 配置参考、门禁材料和保护规则说明
├── docs/                    # 使用说明、阶段文档、运行记录和证据索引
│   ├── groups/B04/          # 组级联调、发布与最终加固记录
│   └── students/            # 各阶段实验记录和运行证据
├── labs/
│   ├── B-draft/             # DRAFT 服务、候选样例及 E5–E7 验证
│   ├── e8e10/               # 增量检测、修复和质量验证
│   ├── e11e12/              # 五阶段流水线、任务接口与候选镜像运行器
│   ├── e13e14/              # 四服务编排、交接适配和验收矩阵
│   └── microservices/       # API/Worker、Compose 与监控配置
├── templates/               # 报告、验收和 AI 使用记录模板
├── run_lab.py               # E8–E10 宿主机入口
└── run_e11e12.py            # E11–E12 构建、测试、运行和服务入口
```

历史运行材料按原始阶段保留。新运行必须使用新的 `work/` 子目录，避免覆盖已有证据。

## 环境要求

推荐在 Linux x86_64 环境运行：

- Git
- Docker Engine
- Docker Compose v2
- Python 3.10 或更高版本
- GNU Make
- 足够的镜像和证据存储空间

部分入口会读取本地 Git 用户名作为镜像标签，请先配置数字标识：

```bash
git config --local user.name "999999999"
git config --local user.email "999999999@example.invalid"
```

真实密码、访问令牌和 `.env` 文件不得提交到仓库。

## 快速开始

### 1. 获取发布版本

```bash
git clone https://github.com/IseRrat/Devops_Migration.git
cd Devops_Migration
git checkout v0.9-rc
```

### 2. 运行 E8–E10 教学验证

```bash
python3 run_lab.py build
python3 run_lab.py e10 --track B --out work/e10-b-local
```

`--out` 必须指向一个尚不存在的 `work/` 子目录。

### 3. 运行 E11–E12 五阶段流水线

```bash
python3 run_e11e12.py build
python3 run_e11e12.py test
python3 run_e11e12.py prepare
python3 run_e11e12.py run \
  --request data/integration-sample/e12.json \
  --out work/e12-local
```

成功运行会依次产生 DRAFT、全量检测、增量检测、修复和复检结果，并保存候选镜像运行记录。

### 4. 启动微服务与监控

```bash
cd labs/microservices
cp .env.example .env
# 在本机 .env 中填写已有课程镜像 ID 和 Grafana 密码
docker compose config --quiet
docker compose up -d --wait --wait-timeout 90
curl -fsS http://127.0.0.1:18085/health
```

默认端口：

| 服务 | 地址 |
|---|---|
| 项目 API | `127.0.0.1:18085` |
| Prometheus | `127.0.0.1:19090` |
| Grafana | `127.0.0.1:13000` |

结束后执行：

```bash
docker compose down
```

不要在需要保留证据时附加 `-v`。

## 运行结果

一次完整任务通常包含：

- `request.json` 和最终 `result.json`；
- DRAFT 候选构建报告及不可变镜像 ID；
- 全量与增量依赖报告；
- 修复计划和 `candidate.patch`；
- 构建、测试和复检结果；
- `job_id` / `trace_id` 关联日志；
- 产物 URI、长度和 SHA-256；
- 候选镜像下游运行记录 `runtime-execution.json`。

失败任务同样会保留状态、错误码和日志，便于定位和复验。

## 持续集成

| 工作流 | 验证范围 |
|---|---|
| [E7 B quality gate](https://github.com/IseRrat/Devops_Migration/actions/workflows/e7-quality-gate.yml) | DRAFT 服务、真实构建、故障注入、清理和凭据扫描 |
| [E8-E10 teaching validation](https://github.com/IseRrat/Devops_Migration/actions/workflows/e8e10.yml) | 增量检测、补丁语义、回归与教学样例 |
| [E11-E12 integration](https://github.com/IseRrat/Devops_Migration/actions/workflows/e11e12.yml) | 契约测试、五阶段集成和候选镜像贯通 |
| [E13-E14 integration gate](https://github.com/IseRrat/Devops_Migration/actions/workflows/e13e14.yml) | 四服务、交接适配、微服务协议和运行证据 |

工作流在 push、Pull Request 或手工触发时运行，并在失败时保留可用证据。

## 文档入口

- [公共环境准备](docs/00_公共准备.md)
- [E8 B 组说明](docs/8_E8_B组.md)
- [E9 B 组说明](docs/9_E9_B组.md)
- [E10 B 组说明](docs/10_E10_B组.md)
- [DRAFT 实验说明](labs/B-draft/README.md)
- [E11–E12 环境说明](labs/e11e12/environment/README.md)
- [E13–E14 候选发布说明](docs/groups/B04/e13-e14/候选发布说明.md)
- [最终加固说明](docs/groups/B04/最终加固说明.md)
- [微服务运行说明](labs/microservices/README.md)

## 已知边界

- 当前支持课程定义的 C/Make 项目配置，不是任意构建系统的通用分析器。
- 候选镜像需要提供 Python、Git、GNU Make、GCC 和 strace，缺少工具时按失败处理。
- 历史 tinygrad 项目本体与旧 E4 根工程未迁入当前仓库。
- 教师隐藏测试摘要尚未收到；可见测试和主分支 CI 结果不替代隐藏测试结论。
- `v0.9-rc` 是课程发布候选，不代表生产环境的安全、隔离和长期运维能力。

## 发布

版本、验证链接、运行契约、已知边界与回退说明见：

- [`v0.9-rc` GitHub Release](https://github.com/IseRrat/Devops_Migration/releases/tag/v0.9-rc)
