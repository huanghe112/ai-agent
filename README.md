# Repository-to-Production Agent

A Python deployment automation prototype that combines a deterministic six-stage pipeline with an LLM-assisted remediation loop. It provides repository detection, Docker build and registry integration, Kubernetes deployment adapters, health checks, retries, rollback, and structured WebSocket events. The bundled demo supports local Docker and Kubernetes mock mode; real deployment requires explicitly configured infrastructure.

> **输入 Git 仓库 → 输出运行中的 K8s Service。**
> 由 **结构化 Pipeline（骨架）+ LLM Agent（决策）** 协作完成，零 Agent 框架依赖。

[![Python](https://img.shields.io/badge/Python-3.11+-blue)](https://python.org)
[![DeepSeek](https://img.shields.io/badge/LLM-DeepSeek-brightgreen)](https://deepseek.com)
[![Docker](https://img.shields.io/badge/Docker-✓-2496ED)](https://docker.com)
[![Kubernetes](https://img.shields.io/badge/Kubernetes-✓-326CE5)](https://kubernetes.io)

---

## 🎯 做什么

这是一个 **AI 驱动的 CI/CD 部署智能体**，将传统流水线改造为 Agent 自主决策执行的工作流：

```text
用户: 部署 https://github.com/xxx/service.git
         │
         ▼
   ┌─────────────┐     ┌──────────────┐     ┌───────────┐
   │ Clone 代码  │ ──► │ Detect 语言  │ ──► │ Build 镜像 │
   └─────────────┘     └──────────────┘     └─────┬─────┘
                                                  │
                   失败时 Agent 自主诊断修复 ◄─────┘
                                                  │
   ┌───────────┐     ┌─────────────┐     ┌──────────────┐
   │ Verify 验证│ ◄── │ Deploy 部署 │ ◄── │ Push 推送镜像 │
   └───────────┘     └─────────────┘     └──────────────┘
```

**部分构建与部署阶段支持规则优先、Agent 辅助的故障恢复；其他失败按策略重试或回滚。**

---

## 📦 项目结构

```
ai agent/
├── README.md               ← 本文件
├── ARCHITECTURE.md          ← 系统架构设计文档
├── PRD.md                   ← 产品需求文档
├── 汇报手册.md               ← 中文汇报材料 + 演示脚本
├── SETUP-HARBOR-K8S.md      ← Harbor + K8s 联调指南
├── requirements.txt         ← Python 依赖
├── .env.example             ← 环境变量模板
├── .gitignore
│
├── main.py                  ← v1 CLI：自由形态 ReAct Agent
├── deploy.py                ← v2 CLI：结构化 Pipeline 运行器
├── serve.py                 ← Web UI 启动器（FastAPI + WebSocket）
│
├── agent/                   ← v1 Agent 核心
│   ├── core.py              ← ReAct Loop（思考→工具→观察）
│   ├── llm.py               ← LLM 客户端（DeepSeek / OpenAI）
│   ├── tool.py              ← Tool 抽象 + 注册表
│   └── trace.py             ← JSONL 运行轨迹
│
├── pipeline/                ← v2 Pipeline 引擎
│   ├── context.py           ← 跨阶段共享状态
│   ├── stage.py             ← Stage 基类 + 重试策略 + 回滚
│   ├── runner.py            ← Pipeline 执行器
│   ├── healing.py           ← LLM 自愈 Agent
│   ├── healing_rules.py     ← 确定性自愈规则（端口/DB_HOST）
│   └── events.py            ← 事件类型 + EventEmitter
│
├── detectors/               ← 仓库自动识别
│   └── repo.py              ← 语言 / 框架 / 构建策略检测
│
├── strategies/              ← 6 个 Stage 实现
│   ├── clone.py             ← Git clone / 本地拷贝
│   ├── detect.py            ← 调用 detectors 识别
│   ├── build.py             ← Docker build + Agent 自愈
│   ├── push.py              ← Docker push Harbor
│   ├── deploy.py            ← Docker Run / kubectl set image
│   └── verify.py            ← HTTP 健康检查 + K8s 探活
│
├── tools/                   ← v1/v2 共用的底层工具
│   ├── shell.py             ← 白名单 shell 命令
│   ├── git.py               ← git clone 浅克隆
│   ├── docker.py            ← docker build / run / logs / stop
│   ├── kubectl.py            ← kubectl（Mock + 真实双模式）
│   └── http.py              ← HTTP GET 健康探活
│
├── server/                  ← Web 演示界面
│   ├── app.py               ← FastAPI + WebSocket
│   └── static/              ← 单页前端（双 Tab）
│       ├── index.html
│       ├── styles.css
│       └── app.js
│
├── ci-hello/                ← Demo 目标项目（被部署的微服务）
│   ├── app.py               ← FastAPI hello world
│   ├── Dockerfile
│   ├── requirements.txt
│   └── k8s/                 ← deployment.yaml + service.yaml
│
├── scripts/                 ← 辅助脚本
│   ├── preflight.ps1        ← 部署前检查
│   ├── run-demo.ps1         ← 批量演示运行器
│   ├── test-harbor.ps1      ← Harbor 连通性测试
│   └── pull-python-base.ps1 ← 预拉取 Python 基础镜像
│
└── runs/                    ← 运行 trace（每次生成一份 JSONL）
    └── .gitkeep
```

---

## 🚀 快速开始

### 1. 准备环境

```powershell
cd ai-agent

# 创建虚拟环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 安装依赖
pip install -r requirements.txt
```

### 2. 配置 API Key

```powershell
Copy-Item .env.example .env
# 编辑 .env，填入 DeepSeek 或 OpenAI API Key
```

`.env` 核心配置：

| 变量 | 说明 |
|------|------|
| `LLM_PROVIDER` | `deepseek` 或 `openai` |
| `DEEPSEEK_API_KEY` | DeepSeek API Key |
| `OPENAI_API_KEY` | OpenAI API Key |
| `HARBOR_REGISTRY` | Harbor 地址 |
| `HARBOR_USERNAME` / `HARBOR_PASSWORD` | Harbor 凭据 |
| `KUBECTL_MOCK` | `true`（Mock 模式）/ `false`（真实 K8s） |

### 3. 运行

**Web UI（推荐演示用）**

```powershell
python serve.py
```

浏览器打开 `http://localhost:8765`。执行前输入服务端终端显示的本地访问 token（或你在 .env 设置的 DEMO_ACCESS_TOKEN）。Web Agent 仅提供只读检查工具，Pipeline 网页仅支持内置 ci-hello 的 dev/staging 演示。

**v1 自由形态 Agent**

```powershell
python main.py "看看当前目录有哪些 Python 文件"
python main.py "部署 ci-hello 到 docker 并验证"
```

**v2 结构化 Pipeline**

```powershell
# dev 环境（本地 Docker）
python deploy.py ci-hello --env dev

# staging 环境（Harbor + K8s）
python deploy.py ci-hello --env staging

# 指定服务名
python deploy.py ci-hello --service my-service --env dev
```

---

## 🛠 技术栈

| 维度 | 选型 |
|------|------|
| **语言** | Python 3.11+ |
| **LLM** | DeepSeek（主）/ OpenAI（备）：复用同一 Function Calling 协议 |
| **Web** | FastAPI + WebSocket（后端）+ 纯 HTML/CSS/JS 单页（前端） |
| **容器** | Docker（真实执行） |
| **编排** | Kubernetes（Mock + 真实双模式） |
| **镜像仓库** | Configurable OCI registry |
| **美化** | Rich（彩色 CLI） |

**刻意不用的框架**：LangChain、LangGraph、AutoGen、CrewAI。  
手写 Core Loop 以讲清 Agent 原理，工具只用 `@tool` 装饰器 + JSON Schema。

---

## ⚙️ 核心设计

### Agent 自愈策略

| 层次 | 触发条件 | 修复方式 | 成本 |
|------|----------|----------|------|
| **规则层** | 端口冲突、DB_HOST 缺失 | 确定性地 `docker stop` / 注入 env | **零 API 调用** |
| **LLM 层** | Dockerfile 语法错误、依赖缺失 | Agent 读日志 → 修文件 → 重试（最多 3 轮） | 1-3 次 LLM 调用 |

### Pipeline vs Agent 的关系

| | Pipeline（v2） | Agent（v1） |
|---|---|---|
| 流程 | 6 阶段 DAG，骨架固定 | ReAct Loop，Agent 自由探索 |
| 失败处理 | RetryPolicy + 反向回滚 | Prompt 工程 |
| 适用场景 | 可重复部署、需审计 | 探索性任务、一次性操作 |
| 入口 | `python deploy.py <repo>` | `python main.py "..."` |
| Web Tab | `🚀 Pipeline 模式` | `🧠 自由形态` |

### 为什么不用 LangChain / AutoGen？

目标是把"Agent 到底是什么"**讲清楚**。框架会把核心循环藏在内部，反而讲不出三句话。核心 ReAct Loop 不到 30 行：

```python
for step in range(1, max_iterations + 1):
    response = llm.chat(messages, tools=tool_schemas)
    msg = response.choices[0].message
    messages.append(msg)

    if not msg.tool_calls:
        return msg.content          # 终止

    for tc in msg.tool_calls:
        result = registry[tc.name].run(json.loads(tc.arguments))
        messages.append(tool_observation(tc.id, result))
```

---

## 📋 路线图

- [x] **Day 1–2** 最小 Agent（LLM + 1 Tool + Loop + Trace）
- [x] **Day 3** Docker / Mock K8s / Health Check + `ci-hello` Demo
- [x] **Day 4 (v2)** Pipeline DAG + Stage / Strategy / RetryPolicy + 流水线
- [x] **Day 5** Agent 失败诊断 + 规则层优先的自愈决策
- [x] **Day 6** Registry push and optional Kubernetes integration
- [ ] **Day 7** 汇报文档 + 架构图 + Demo 视频

---

## ⚠️ 安全声明

`run_shell` 使用白名单 + 黑名单双层防御。  
即便如此，**不要在生产环境直接运行此项目**——这是教学与演示的原型系统。

---

## 📄 文档

| 文档 | 用途 |
|------|------|
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | 系统架构设计（必读） |
| [`PRD.md`](./PRD.md) | 产品需求文档 |
| [`汇报手册.md`](./汇报手册.md) | 流程图 + 演示脚本 + 能力清单 |
| [`SETUP-HARBOR-K8S.md`](./SETUP-HARBOR-K8S.md) | Harbor + 真 K8s 联调指南 |

## Security and scope

This is a **single-user, trusted-input development prototype**, not a hardened multi-tenant service. Run in an isolated environment, never with production credentials. CLI tools can execute Docker and Kubernetes operations; only use trusted repositories/images/manifests. The web launcher binds to loopback, requires an operator token and matching local origin, and restricts web execution. Filesystem scopes and tool permissions are checked per run. Event redaction is best-effort, not a DLP guarantee. Kubernetes mock results are not proof of live recovery. Closing a browser connection does not cancel a running deployment.

Run offline regression tests: `python -m unittest discover -s tests -v`.
