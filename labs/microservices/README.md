# B 组微服务接入

对应本周实验包 `docs/02_本组项目接入.md`。API 保留原 E12 请求与产物接口，独立 Worker 调用原 `labs/e11e12/pipeline.py`，执行构建、基线检测、增量检测、修复和复验。监控配置及面板沿用实验包，未新增论文算法。

## 运行

服务器仓库是 `/root/devops-students/241880446/draft`。在本目录复制 `.env.example` 为 `.env`，填写已存在的课程环境镜像 ID 与 Grafana 密码。运行 `docker compose config --quiet`，再运行 `docker compose up -d --wait --wait-timeout 90`。核对 `docker compose ps` 及 `http://127.0.0.1:18085/health`。默认 API 端口为 18085，可用 `.env` 的 `LAB_PROJECT_API_PORT` 修改，避开 E13–E14 的 18081–18084。API 通过服务名 `http://worker:8080` 调用下游。

监控使用服务器回环端口 19090 和 13000，按实验包通过 SSH 转发查看。与样例端口相同，应先保存样例证据并关闭样例。用户已明确同意 API/Worker 沿用原 E12 容器的 root 运行方式；Worker 挂载原实验所需的 Docker 套接字，供 DRAFT 构建使用。

将已有 `data/real-request.json` 复制到实验包 `work/real-request.json`，执行实验包 `python3 scripts/project.py work/real-request.json --port 18085`，使用真实提交运行五个阶段并保存报告与补丁。输入项目和候选须在 `/course/data` 下。每次新任务使用新幂等键；重复提交同一请求与键复用旧任务。Worker 按任务编号去重，避免重试提交导致重复构建。

## 停机与恢复

正常任务通过后记录时间，执行 `docker compose stop worker`。等待 `up{job="devops-worker"}` 为 0，再用相同项目输入、新幂等键提交任务。API 最多尝试联系 Worker 三次，间隔 0.5 秒；不能连接时返回 `FAILED / DOWNSTREAM_UNAVAILABLE`。已接收的任务只轮询，不重新执行；连续三次查询连接失败也会结束。总轮询预算 900 秒，原有构建步骤继续使用原 E12 的时间限制。

执行 `docker compose start worker`，等健康检查及采集恢复，再提交同样输入的新任务。保存正常、停机、恢复的状态及时间。`devops_jobs_total` 和 `devops_job_duration_seconds` 按有限结果标签聚合；面板按 `job="devops-api"` 查询，避免把 API 与 Worker 的计数相加。任务编号只用于日志。

执行 `docker compose logs --timestamps --no-color api worker` 保存日志，按 `job_id` 筛选；API 和 Worker 使用相同的 `job_id` 与 `trace_id`。导出覆盖三阶段的 Prometheus 数据及 Grafana 面板后，执行 `docker compose down`，不加 `-v`。凭据和 `.env` 不提交。

## 执行环境与范围

Worker 日志记录实际课程服务镜像 ID，各阶段记录提交 SHA，DRAFT 报告记录候选构建镜像。当前流水线取得 DRAFT 返回的不可变镜像 ID 后，通过 `runtime_image.py` 把项目快照和受支持的教学工具复制进临时候选容器；全量检测、增量检测、补丁生成、验证和复检均在该镜像中执行。候选容器禁网、无 Docker socket，结束后删除，并为每一阶段保存 `runtime-execution.json`，其中包含镜像 ID 和实际工具版本。候选镜像必须提供 Python、Git、GNU Make、GCC 和 strace；缺项会以 `RUNTIME_CONTRACT_FAILED` 拒绝，不能回退到课程 Worker 环境冒充通过。

C 项目来自用户提供的示例包和此前建立的两个实验提交，不写成外部项目原始历史。本次本机服务调用不代替跨 A/B 组服务器联调。

设计优先复用课程样例，并对照 [Prometheus 官方 Python HTTP 实现](https://github.com/prometheus/client_python/blob/master/prometheus_client/exposition.py) 与 [耗时统计方式](https://prometheus.github.io/client_python/instrumenting/summary/)。未额外引入队列或数据库。`test_service.py` 检查有限重试、重复请求、冲突请求及输入路径；另跑原 E12 契约检查与真实项目实验。
