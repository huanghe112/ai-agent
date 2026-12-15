# PRD：Agent-Driven CI/CD 智能体（7 天版）

> 版本：v0.1（待评审）
> 作者：—
> 日期：2026-05-27
> 状态：Draft

---

## 0. 一句话目标

用一个由 LLM 驱动的 Agent，把 `docker build → push → kubectl deploy → health check → 失败处理` 这条原本写死的 pipeline，改造为"输入一句自然语言、Agent 自主决策并执行"的工作流。

---

## 1. 背景与动机

传统 CI/CD pipeline 的痛点：

- 步骤写死在 YAML / 脚本里，改流程要改文件
- 出错只能告警，不能自愈，靠人肉看日志
- 跨工具（docker / kubectl / helm / git）要写一堆胶水

Agent-driven 的核心差异：

- **决策从"编排时"搬到"运行时"**：Agent 根据上下文决定下一步做什么
- **能力工具化**：build / deploy / health-check 各是一个 tool，可任意组合
- **失败可解释**：LLM 读日志 → 提假设 → 自动重试或上报

---

## 2. 范围

### 2.1 In-Scope（7 天必交付）

- 一个 Python CLI：`agent deploy <service>`
- 至少 3 个 tool：`docker_build`、`kubectl_apply`、`health_check`
- 一个 ReAct / function-calling loop（思考 → 选 tool → 执行 → 观察 → 再思考）
- 失败重试 + 日志分析 + 错误归类
- 端到端 demo：`agent deploy ci-hello` 一句话跑通
- 一篇可对外讲的"故事文档" + 架构图 + 60–90s demo 视频

### 2.2 Out-of-Scope（明确不做）

- 不做 Web UI（CLI 优先）
- 不做多 Agent 协作
- 不接企业 IAM / 审计
- 不上生产 K8s（用本地 kind / minikube）
- **不用** LangChain / LangGraph / AutoGen / CrewAI（手写才能讲清"Agent 是什么"）

---

## 3. 用户与场景

**用户**：开发者 + 演讲者，目标是把"Agent-driven CI/CD"这件事讲透。

**典型一句话**：

- "把 ci-hello 部署到 staging"
- "ci-hello 部署失败了，看下原因并重试"
- "把 ci-hello 回滚到上一个版本"

---

## 4. 架构设计

### 4.1 核心抽象

```
User Input
   │
   ▼
┌───────────────── Agent Loop ─────────────────┐
│  LLM(messages, tools)  ──►  tool_call         │
│         ▲                      │              │
│         │                      ▼              │
│   observation  ◄──  Executor.run(tool_call)   │
└───────────────────────────────────────────────┘
   │
   ▼
Final Answer + Markdown 部署报告
```

三个核心对象：

- **Tool**：`name + description + json_schema + run(args) → str`
- **Agent**：持有 `messages / tools / llm_client`，跑 loop
- **Executor**：把 `tool_call` 翻译成 subprocess / k8s SDK 调用

### 4.2 协议选择

- 主：OpenAI / Claude **原生 function calling**（最稳，省心）
- 备：文本 ReAct 协议（适配 DeepSeek / 本地模型）

### 4.3 状态与可观测

- 单任务：内存 messages
- Trace：每轮 loop 落盘到 `runs/<task_id>.jsonl`——既用于复盘，也是 Day 7 讲故事的弹药

---

## 5. 7 天交付计划

### Day 1–2：最小 Agent（无框架）

**交付**：`agent.py`，能跑通玩具任务。

- [ ] LLM client 封装（OpenAI / DeepSeek 二选一，`.env` 配置）
- [ ] `Tool` 抽象 + 注册装饰器
- [ ] 1 个真实 tool：`run_shell(cmd)`（白名单）
- [ ] ReAct loop（`max_iterations=10`，防死循环）
- [ ] Trace 落盘

**验收**：

```bash
$ python agent.py "看看当前目录有哪些 Python 文件"
[think] 我需要列出 .py 文件
[tool ] run_shell("ls *.py") → agent.py tools.py
[final] 共 2 个 .py 文件：agent.py、tools.py
```

### Day 3–4：接入 CI/CD 工具

**交付**：3 个领域 tool + 一个最小 demo 项目 `ci-hello`。

- [ ] `ci-hello`：FastAPI hello world + `Dockerfile` + `k8s/*.yaml`
- [ ] Tool：`docker_build(image, tag, context)`
- [ ] Tool：`kubectl_apply(manifest)` / `kubectl_rollout_status(deploy)`
- [ ] Tool：`health_check(url, expect_status=200, timeout=30)`
- [ ] 本地 kind 一键脚本 `scripts/kind-up.sh`

**验收**：在 prompt 引导下，agent 能把 4 个 tool 串起来跑通一次部署（不要求一句话）。

### Day 5：失败处理

**交付**：Agent 能"看懂错误并自己处理"。

- [ ] Tool：`read_logs(pod, lines=200)`
- [ ] Retry 策略：可配置最大次数 + 指数退避
- [ ] Error parser：stderr 摘要 → LLM 分类（镜像拉不到 / 端口冲突 / 健康检查超时 / OOM / 其他）
- [ ] 让 LLM 输出"修复建议 + 是否自动尝试"
- [ ] **危险动作**（删除、回滚到旧版本）强制二次确认

**验收**：人为制造 3 种失败（拼错镜像名、端口冲突、health check 失败），Agent 分别能识别 + 采取合理动作。

### Day 6：端到端一句话部署

**交付**：

```bash
$ agent deploy ci-hello
```

Agent 自主完成：

1. 读 Dockerfile / k8s manifest
2. build & tag（自动选 tag 策略：`git sha` 或时间戳）
3. push（可选，本地 kind 可跳过）
4. `kubectl apply`
5. `rollout status` 等待
6. `health check`
7. 失败 → 走 Day 5 的处理路径
8. 输出 markdown 部署报告到 `runs/<task_id>.md`

**验收**：录屏 ≤90s，演示「一次成功部署」+「故意搞坏 → Agent 自愈」两个场景。

### Day 7：故事 & 演讲材料

**交付**：

- [ ] README / 博客（中文）：候选标题 **《我把 CI/CD 从固定 pipeline 改成了 agent-driven workflow》**
- [ ] 架构图：旧 pipeline ↔ 新 agent loop 对比
- [ ] 60–90s demo 视频
- [ ] 3 个金句（slide / 推文用）
- [ ] 挑一份 trace 文件贴出来，证明"它真的在思考"

**故事主线**：

1. **痛点**：YAML 越改越长，失败靠人肉
2. **顿悟**：pipeline 的本质是"决策序列"，决策能交给 LLM
3. **做法**：3 个 tool + 1 个 loop，不到 600 行 Python，零框架
4. **效果**：一句话部署、自动诊断、自动重试
5. **边界**：不是替代 CI/CD，是在它上面加一层"会思考的大脑"

---

## 6. 技术选型

| 维度       | 选择                                       | 理由                              |
| ---------- | ------------------------------------------ | --------------------------------- |
| 语言       | Python 3.11+                               | 生态最快，subprocess / k8s SDK 现成 |
| LLM        | OpenAI `gpt-4o-mini` 优先 / DeepSeek 备选 | function calling 成熟、便宜       |
| 工具协议   | OpenAI function calling                    | 不重复造 ReAct 轮子               |
| K8s        | 本地 `kind`                                | 零成本、可随时重置                |
| 包管理     | `uv` 或 `pip + venv`                       | 轻量                              |
| 配置       | `.env` + `pydantic-settings`               | 标准做法                          |
| 日志       | `rich` + `structlog`                       | demo 时好看                       |

**刻意不选**：LangChain / LangGraph / AutoGen / CrewAI——上来就用框架，你会讲不清"Agent 到底是什么"。

---

## 7. 风险与缓解

| 风险                            | 缓解                                                 |
| ------------------------------- | ---------------------------------------------------- |
| LLM 乱调危险命令（`rm -rf /`） | tool 白名单 + 危险操作二次确认 + 沙箱目录            |
| LLM 死循环                      | `max_iterations=10` + 重复 tool_call 检测            |
| Token 爆炸（日志太长）          | 日志截断 + 摘要 tool                                 |
| 本地 k8s 起不来                 | Day 0 先把 `kind` 一键脚本验证通过                   |
| 时间不够                        | 砍范围优先级：先保 Day 1–4 + Day 7，Day 5/6 可降级 |

---

## 8. 成功标准（一句话）

> 在不超过 600 行 Python、不依赖任何 Agent 框架的前提下，做出一个能"一句话完成 CI/CD 部署、能自己诊断失败、能讲清原理"的智能体。

---

## 9. 待评审决策

以下 6 个问题需要你拍板，才能进入 Day 1：

1. **LLM 选哪个？** OpenAI / Claude / DeepSeek / 其他？（决定 Day 1 的 client 实现）
2. **K8s 环境？** 本地 `kind` 还是你已有集群？
3. **`ci-hello`** 是新建的最小 demo，还是你已有的某个项目？
4. **故事受众？** 内部团队 / 公开社区 / 求职作品集？措辞会不一样。
5. **7 天是硬截止吗？** 决定砍范围的力度。
6. **是否需要中英双语 README？** 影响 Day 7 工作量。

---

## 10. 评审通过后下一步

1. 把这份 PRD 标记为 v1.0（去掉"待评审"状态）
2. 初始化项目骨架：
   - `pyproject.toml` / `requirements.txt`
   - `agent/`（核心代码）
   - `tools/`（工具实现）
   - `runs/`（trace 输出）
   - `scripts/kind-up.sh`
   - `.env.example`
   - `README.md`
3. 进入 **Day 1**：写最小 Agent
