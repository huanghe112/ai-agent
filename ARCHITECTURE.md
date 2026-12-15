# Repository-to-Production Agent · 系统架构（v2）

> **一句话定义**：输入 Git 仓库 URL，输出运行中的 K8s service。中间所有决策与执行由 Agent + Pipeline 协作完成。

---

## 0. 设计原则

| 原则 | 含义 | 反面案例 |
|---|---|---|
| **Pipeline 提供骨架，Agent 提供决策** | 阶段是固定的，每阶段内的"怎么做"交给 LLM | 纯 ReAct：agent 满地跑，无法回滚 |
| **每个阶段是可重试 + 可回滚的单元** | 失败要么自愈，要么干净退出 | 中途挂掉留下半成品容器 |
| **Strategy 模式区分"做法"** | 一个 Stage 可以有多种实现，由 Detector 选 | 写死 docker build 不支持别的 |
| **事件流式向外暴露** | 任何执行都通过 on_event 推出去 | 静默执行，挂了不知道挂哪 |
| **状态全部可序列化** | PipelineContext 可 dump 成 JSON，便于复盘和审计 | 状态散落在变量里 |

---

## 1. 核心抽象

```
                         ┌───────────────────┐
                         │   Pipeline (DAG)  │   ← 编排器
                         └─────────┬─────────┘
                                   │
              ┌────────────────────┼────────────────────┐
              ▼                    ▼                    ▼
         ┌────────┐           ┌────────┐           ┌────────┐
         │ Stage  │ ──────►   │ Stage  │ ──────►   │ Stage  │
         │ clone  │           │ build  │           │ deploy │
         └───┬────┘           └───┬────┘           └───┬────┘
             │                    │                    │
             ▼                    ▼                    ▼
         Strategy             Strategy             Strategy
         (git_clone)     (dockerfile|generated)   (docker|k8s)
             │                    │                    │
             └──────────┬─────────┴──────────┬─────────┘
                        ▼                    ▼
                 PipelineContext        on_event(...)
                 (artifacts, state)     (UI / trace)
```

### 1.1 概念字典

| 概念 | 定义 | 类比 |
|---|---|---|
| **Pipeline** | 有序的 Stage 列表，定义部署"骨架" | Argo Workflow / GitLab Pipeline |
| **Stage** | 一次原子操作，有 `run` / `rollback` / `can_skip` 三个钩子 | k8s Job |
| **Strategy** | 同一 Stage 的不同实现（如 Dockerfile vs Buildpack） | Strategy Pattern |
| **Detector** | 看仓库结构，决定用哪个 Strategy | 类似 Heroku Buildpack 自动识别 |
| **PipelineContext** | 跨 Stage 共享的状态（仓库路径、image tag、检测结果……） | Workflow params |
| **Agent** | LLM-driven 决策器，被 Stage 内部调用做"软判断" | 用 LLM 替代 if-else |
| **Event** | `{type, stage, ...}` 结构化事件，推到 trace 和 UI | OpenTelemetry span |

### 1.2 Stage 接口（伪代码）

```python
class Stage(ABC):
    name: str
    description: str
    retry_policy: RetryPolicy

    def can_skip(self, ctx: PipelineContext) -> bool:
        """e.g. push 阶段在 docker_local 模式下跳过。"""
        return False

    @abstractmethod
    def run(self, ctx: PipelineContext, emit) -> StageResult: ...

    def rollback(self, ctx: PipelineContext, emit) -> None:
        """默认无 op；deploy 阶段会停掉新容器，clone 阶段会删目录。"""
```

### 1.3 RetryPolicy

```python
@dataclass
class RetryPolicy:
    max_attempts: int = 3
    backoff_seconds: float = 2.0
    backoff_multiplier: float = 2.0
    retry_on: tuple[type[Exception], ...] = (TransientError,)
```

每个 Stage 默认 1 次（不重试），关键阶段（health_check、push）显式覆盖为 3 次指数退避。

---

## 2. 主 Pipeline：`repo_to_prod`

```
┌─────────┐   ┌─────────┐   ┌─────────┐   ┌─────────┐   ┌─────────┐   ┌─────────┐
│  clone  │──>│ detect  │──>│  build  │──>│  push   │──>│ deploy  │──>│ verify  │
└─────────┘   └─────────┘   └─────────┘   └─────────┘   └─────────┘   └─────────┘
     │             │             │             │             │             │
   workspace    repo meta      image:tag    (skip in     container     URL/health
   /repo/*      lang/fw       in registry   docker_local) running          ok
                build_strategy
                deploy_strategy
```

### 2.1 各阶段职责

| Stage | 输入 | 输出 | Strategy 选项 | 回滚 |
|---|---|---|---|---|
| **clone** | repo_url | workspace path | git_clone | rm workspace |
| **detect** | workspace | RepoMeta | LLM 看文件 + 规则 | — |
| **build** | workspace + RepoMeta | image:tag | `existing_dockerfile` / `llm_generated_dockerfile` | docker rmi |
| **push** | image:tag | pushed ref | `docker_push` / `kind_load` / `skip_local` | — |
| **deploy** | image, env | running ref（container_id / k8s deploy name） | `docker_local` / `kubernetes` | 删容器 / kubectl delete |
| **verify** | service URL | health_ok | `http_probe` | trigger rollback up-stream |

### 2.2 Strategy 决策（Detector 内部）

```
if Dockerfile exists:
    build_strategy = existing_dockerfile
elif language detected and no Dockerfile:
    build_strategy = llm_generated_dockerfile   # 让 LLM 生一份
else:
    build_strategy = unknown  → 抛 NeedHumanError

if env == "prod" or k8s manifests exist:
    deploy_strategy = kubernetes
else:
    deploy_strategy = docker_local
```

---

## 3. Pipeline + Agent 的边界

> **Pipeline 说 WHAT，Agent 说 HOW。**

| 决策 | 谁来做 |
|---|---|
| 走 clone → detect → build → ... 这条线 | Pipeline（hard-coded） |
| 这个仓库是 Python 还是 Node？ | **Agent** (看 package.json / requirements.txt) |
| Dockerfile 不存在，要不要生成一份？ | **Agent**（read README + lang）→ 生 Dockerfile 文本 |
| build 失败了，错误是什么？怎么改？ | **Agent**（读 stderr 摘要，给修复建议） |
| 重试几次？退避多久？ | RetryPolicy（hard-coded） |
| 健康检查超时了，要不要回滚？ | Pipeline 策略（超过阈值就触发回滚） |

> 把 LLM 用在**真的需要判断力**的地方，剩下的用代码控制。这是 production-grade agent 的关键。

---

## 4. 多环境（dev / staging / prod）

```
EnvConfig:
  dev:
    deploy_strategy: docker_local
    port_map: "8000:8000"
    rollback_on_verify_fail: false
  staging:
    deploy_strategy: kubernetes
    namespace: ci-hello-staging
    replicas: 1
    rollback_on_verify_fail: true
  prod:
    deploy_strategy: kubernetes
    namespace: ci-hello-prod
    replicas: 3
    rollback_on_verify_fail: true
    require_manual_approval: true   # 留位，未来加 webhook
```

Demo 默认 `dev`。

---

## 5. 事件流（on_event 规约）

```jsonc
// Pipeline 级
{ "type": "pipeline_start", "pipeline": "repo_to_prod", "ctx": {...} }
{ "type": "pipeline_done",  "status": "success" | "failed" | "rolled_back" }

// Stage 级
{ "type": "stage_start",       "stage": "build", "strategy": "existing_dockerfile" }
{ "type": "stage_attempt",     "stage": "build", "attempt": 2 }
{ "type": "stage_done",        "stage": "build", "outputs": {"image": "ci-hello:abc123"} }
{ "type": "stage_failed",      "stage": "build", "error": "..." }
{ "type": "stage_rolled_back", "stage": "build" }

// Agent 级（Stage 内部嵌入 Agent 时）
{ "type": "think",       "step": 1, "content": "..." }
{ "type": "tool_call",   "step": 1, "name": "...", "args": {...} }
{ "type": "tool_result", "step": 1, "name": "...", "result": "..." }
```

UI 同时订阅所有事件：上半部分 Pipeline 进度条，下半部分 Agent 思考流。

---

## 6. 回滚策略

```
Pipeline 执行栈：[clone, detect, build, push, deploy, verify]
                                                    ↑
                                                  失败！

回滚顺序（栈反向）：
1. deploy.rollback()  → docker rm -f / kubectl delete
2. push.rollback()    → 删 registry tag（mock 时跳过）
3. build.rollback()   → docker rmi（可选，省时间可不做）
4. detect.rollback()  → no-op
5. clone.rollback()   → 不删，留着排查

并保留：失败的 stage、stderr 摘要、上一个成功版本的引用 → 供下次"自动回滚到上一个版本"
```

---

## 7. 目录结构

```
ai agent/
├── ARCHITECTURE.md          ← 本文档
├── PRD.md                   ← 产品定义
│
├── agent/                   ← 通用 Agent（v1 的 ReAct loop）
│   └── core.py
│
├── pipeline/                ← v2 新增：Pipeline 编排核心
│   ├── __init__.py
│   ├── context.py           # PipelineContext
│   ├── stage.py             # Stage 基类 + RetryPolicy
│   ├── runner.py            # Pipeline.execute(...) 含回滚
│   └── events.py            # 事件类型常量
│
├── detectors/               ← 仓库识别
│   ├── __init__.py
│   └── repo.py              # detect(workspace) -> RepoMeta
│
├── strategies/              ← 每个 Stage 的多种实现
│   ├── __init__.py
│   ├── build_dockerfile.py
│   ├── build_llm_generated.py
│   ├── deploy_docker_local.py
│   ├── deploy_kubernetes.py
│   └── verify_http.py
│
├── pipelines/               ← 完整 pipeline 定义
│   └── repo_to_prod.py
│
├── envs/
│   └── config.py            # EnvConfig dev/staging/prod
│
├── tools/                   ← Agent 工具
├── server/                  ← Web UI + WebSocket
└── ci-hello/                ← demo 目标仓库
```

---

## 8. 与 v1 (ReAct CLI) 的关系

v1（已有）：
- `main.py` + `agent/core.py` 的 ReAct loop
- 适合：自由形态任务（"帮我看一下 docker 容器"）
- 缺点：无结构、无回滚、依赖 prompt 工程

v2（本文档）：
- `pipelines/repo_to_prod.py` 的有序 DAG
- 适合：可重复、可审计的部署任务
- 内部仍用 v1 的 Agent 做"软判断"

**两者共存**，CLI 入口提供两个模式：
```bash
python main.py "free-form task..."         # v1 ReAct
python deploy.py <repo_url> [--env=dev]    # v2 Pipeline
```

---

## 9. 与传统 CI/CD 的对比

| 维度 | Jenkins / GitLab CI | v2 Repo-to-Prod Agent |
|---|---|---|
| 流程描述 | 写死的 YAML / Jenkinsfile | Python Pipeline 类 + LLM 决策点 |
| 适配新项目 | 改 YAML | Detector 自动识别 |
| 失败处理 | 重试或报警，人肉介入 | 自动重试 + 自动回滚 + LLM 诊断 |
| 跨语言支持 | 每种栈写一套模板 | Strategy 多态 + LLM 兜底 |
| 可观测 | 看日志 | 结构化事件流 + Agent 思考链 |
| 改流程的代价 | PR 改 YAML，review，部署 | 加一个 Stage，理论上即时生效 |

---

## 10. 未来扩展位（已留口子，未必现在做）

- **Buildpack 风格的 build strategy**（参考 Cloud Native Buildpacks）
- **GitHub Webhook**：push 自动触发 pipeline
- **Pipeline templates**：不止 repo_to_prod，再加 db_migrate / blue_green / canary
- **Multi-tenancy**：每个 user 一个 namespace + 配额
- **Sandbox**：gVisor / Firecracker 跑用户代码
- **Cost tracking**：每次 deploy 算 LLM token + compute 成本

---

## 11. Agent 自愈（Healing）— 真正的 AI DevOps 价值

> Pipeline 管 **WHAT**（先 clone 再 build 再 deploy）；**Healing** 管 **HOW to recover**。

### 11.1 Build 自愈

```
docker build → FAIL
    → Agent 读 build log + 当前 Dockerfile
    → write_text_file 修正（如 node 版本、缺系统包）
    → 再次 docker build
    → 最多 BUILD_HEALING_MAX 轮（默认 3）
```

### 11.2 Deploy 自愈（K8s）

```
kubectl apply → rollout OK 但 pod CrashLoopBackOff
    → kubectl_describe_pod + kubectl_logs
    → Agent 发现 DB_HOST 缺失 → patch deployment.yaml env
    → kubectl_apply 重新应用
    → 最多 DEPLOY_HEALING_MAX 轮（默认 3）
```

Mock 模式演示：Deployment yaml 里没有 `DB_HOST` 时，`describe` 返回 CrashLoopBackOff；Agent 补上 env 后 mock 状态变 Running。

### 11.3 实现位置

| 模块 | 文件 |
|------|------|
| Healing 循环 | `pipeline/healing.py` → `StageHealer` |
| Build 集成 | `strategies/build.py` |
| Deploy 集成 | `strategies/deploy.py` |
| 诊断工具 | `kubectl_describe_pod`, `kubectl_logs` |
| 改文件工具 | `tools/fs.py` → `read_text_file`, `write_text_file` |

事件类型：`agent_healing_start` / `agent_healing_done`（带 `healing: true`），Web UI 可高亮。

---

## 12. 关键非目标（不做的事）

- 不做完整的 K8s controller（用 mock + 真实 kubectl 两种模式即可）
- 不做用户系统 / 计费
- 不做企业级 IAM / 审计（事件流当 audit log 用即可）
- 不做 GitOps（不写回 git 状态）
