(() => {
  const $ = (id) => document.getElementById(id);
  const statusEl = $('status');

  // -------------------------------------------------------- tab switching
  const tabButtons = document.querySelectorAll('.tab');
  const modePipeline = $('mode-pipeline');
  const modeAgent = $('mode-agent');

  tabButtons.forEach((b) => {
    b.addEventListener('click', () => {
      tabButtons.forEach((x) => x.classList.toggle('active', x === b));
      const mode = b.dataset.mode;
      modePipeline.classList.toggle('mode-active', mode === 'pipeline');
      modeAgent.classList.toggle('mode-active', mode === 'agent');
    });
  });

  // ==================================================================== AGENT (v1)
  const agent = {
    taskInput: $('task-input'),
    runBtn: $('run-btn'),
    stopBtn: $('stop-btn'),
    clearBtn: $('clear-btn'),
    feed: $('feed'),
    traceInfo: $('trace-info'),
    scenariosEl: $('scenarios'),
    toolsEl: $('tools'),
    socket: null,
    running: false,
  };

  loadJSON('/api/scenarios', (data) => {
    agent.scenariosEl.innerHTML = '';
    data.forEach((s) => {
      const el = document.createElement('button');
      el.className = 'chip';
      el.innerHTML = `<span class="chip-title">${escapeHtml(s.title)}</span><span class="chip-desc">${escapeHtml(s.description)}</span>`;
      el.addEventListener('click', () => {
        agent.taskInput.value = s.task;
        agent.taskInput.focus();
      });
      agent.scenariosEl.appendChild(el);
    });
  });

  loadJSON('/api/tools', (data) => {
    agent.toolsEl.innerHTML = '';
    data.forEach((t) => {
      const el = document.createElement('span');
      el.className = 'tool-badge';
      el.textContent = t.name;
      el.title = `${t.description}\n\n参数: ${t.params.join(', ') || '(无)'}`;
      agent.toolsEl.appendChild(el);
    });
  });

  agent.runBtn.addEventListener('click', startAgent);
  agent.stopBtn.addEventListener('click', stopAgent);
  agent.clearBtn.addEventListener('click', () => {
    agent.feed.innerHTML = '';
    agent.traceInfo.textContent = '';
  });
  agent.taskInput.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      if (!agent.running) startAgent();
    }
  });

  function startAgent() {
    const task = agent.taskInput.value.trim();
    if (!task || agent.running) return;
    const token = window.prompt("Local demo access token (see server console):");
    if (!token) return;
    agent.feed.innerHTML = '';
    agent.traceInfo.textContent = '';
    setStatus('running', '● 运行中…');
    agent.running = true;
    agent.runBtn.disabled = true;
    agent.stopBtn.disabled = false;
    appendAgentEvent({ type: 'user', step: 0, content: task });

    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    agent.socket = new WebSocket(`${proto}://${location.host}/api/stream`);
    agent.socket.addEventListener('open', () => agent.socket.send(JSON.stringify({ task, token })));
    agent.socket.addEventListener('message', (ev) => {
      let data; try { data = JSON.parse(ev.data); } catch { return; }
      handleAgentEvent(data);
    });
    agent.socket.addEventListener('close', (ev) => { if (agent.running) finishAgent(ev.code === 1000 ? 'done' : 'error'); });
    agent.socket.addEventListener('error', () => {
      appendAgentEvent({ type: 'error', message: 'WebSocket 出错' });
      finishAgent('error');
    });
  }

  function stopAgent() {
    if (agent.socket && agent.socket.readyState === WebSocket.OPEN) agent.socket.close();
    finishAgent('done');
  }

  function finishAgent(state) {
    agent.running = false;
    agent.runBtn.disabled = false;
    agent.stopBtn.disabled = true;
    setStatus(state === 'error' ? 'error' : 'done', state === 'error' ? '● 出错' : '● 完成');
  }

  function handleAgentEvent(ev) {
    switch (ev.type) {
      case 'start':
        if (ev.task_id) agent.traceInfo.textContent = `trace: runs/${ev.task_id}.jsonl`;
        break;
      case 'think':
      case 'tool_call':
      case 'tool_result':
      case 'final':
      case 'error':
        appendAgentEvent(ev);
        break;
      case 'done':
        finishAgent('done');
        break;
    }
  }

  function appendAgentEvent(ev) {
    if (agent.feed.firstElementChild?.classList.contains('placeholder')) agent.feed.innerHTML = '';
    const card = document.createElement('div');
    card.className = `event ${ev.type}`;

    const head = document.createElement('div');
    head.className = 'event-head';
    const stepStr = ev.step ? `step ${ev.step} ·` : '';
    head.innerHTML = `<span class="step">${stepStr}</span> ${prettyEventName(ev.type)}`;
    if ((ev.type === 'tool_call' || ev.type === 'tool_result') && ev.name) {
      head.innerHTML += ` · <span class="args">${escapeHtml(ev.name)}</span>`;
    }
    card.appendChild(head);

    const body = document.createElement('div');
    body.className = 'event-body';
    body.textContent = renderEventBody(ev);
    card.appendChild(body);

    agent.feed.appendChild(card);
    agent.feed.scrollTop = agent.feed.scrollHeight;
  }

  function renderEventBody(ev) {
    switch (ev.type) {
      case 'user':         return ev.content || '';
      case 'think':        return ev.content || '';
      case 'tool_call':    return JSON.stringify(ev.args || {}, null, 2);
      case 'tool_result':  return ev.result || '';
      case 'final':        return ev.content || '';
      case 'error':        return ev.message || '';
      default:             return JSON.stringify(ev, null, 2);
    }
  }

  // ==================================================================== PIPELINE (v2)
  const pipe = {
    repoInput: $('repo-input'),
    serviceInput: $('service-input'),
    envInput: $('env-input'),
    deployBtn: $('deploy-btn'),
    cancelBtn: $('cancel-btn'),
    clearBtn: $('clear-pipeline-btn'),
    presetsEl: $('pipeline-presets'),
    vizEl: $('pipeline-viz'),
    feed: $('pipeline-feed'),
    summary: $('pipeline-summary'),
    socket: null,
    running: false,
    stages: [],
  };

  loadJSON('/api/pipeline-presets', (data) => {
    pipe.presetsEl.innerHTML = '';
    data.forEach((s) => {
      const el = document.createElement('button');
      el.className = 'chip';
      el.innerHTML = `<span class="chip-title">${escapeHtml(s.title)}</span><span class="chip-desc">${escapeHtml(s.description)}</span>`;
      el.addEventListener('click', () => {
        pipe.repoInput.value = s.repo;
        pipe.serviceInput.value = s.service;
        pipe.envInput.value = s.env;
      });
      pipe.presetsEl.appendChild(el);
    });
    // Auto-fill first preset for instant gratification
    if (data.length > 0 && !pipe.repoInput.value) {
      pipe.repoInput.value = data[0].repo;
      pipe.serviceInput.value = data[0].service;
      pipe.envInput.value = data[0].env;
    }
  });

  pipe.deployBtn.addEventListener('click', startPipeline);
  pipe.cancelBtn.addEventListener('click', stopPipeline);
  pipe.clearBtn.addEventListener('click', () => {
    pipe.feed.innerHTML = '';
    pipe.summary.textContent = '';
    pipe.vizEl.innerHTML = '';
    pipe.stages = [];
  });

  function startPipeline() {
    const repo = pipe.repoInput.value.trim();
    if (!repo || pipe.running) return;
    const token = window.prompt("Local demo access token (see server console):");
    if (!token) return;
    pipe.feed.innerHTML = '';
    pipe.summary.textContent = '';
    pipe.vizEl.innerHTML = '';
    setStatus('running', '● Pipeline 运行中…');
    pipe.running = true;
    pipe.deployBtn.disabled = true;
    pipe.cancelBtn.disabled = false;

    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    pipe.socket = new WebSocket(`${proto}://${location.host}/api/pipeline-stream`);
    pipe.socket.addEventListener('open', () => {
      pipe.socket.send(JSON.stringify({
        repo, token,
        service: pipe.serviceInput.value.trim(),
        env: pipe.envInput.value,
      }));
    });
    pipe.socket.addEventListener('message', (ev) => {
      let data; try { data = JSON.parse(ev.data); } catch { return; }
      handlePipelineEvent(data);
    });
    pipe.socket.addEventListener('close', (ev) => { if (pipe.running) finishPipeline(ev.code === 1000 ? 'done' : 'error'); });
    pipe.socket.addEventListener('error', () => {
      appendPipelineEvent({ type: 'error', message: 'WebSocket 出错' });
      finishPipeline('error');
    });
  }

  function stopPipeline() {
    if (pipe.socket && pipe.socket.readyState === WebSocket.OPEN) pipe.socket.close();
    finishPipeline('done');
  }

  function finishPipeline(state) {
    pipe.running = false;
    pipe.deployBtn.disabled = false;
    pipe.cancelBtn.disabled = true;
    setStatus(state === 'error' ? 'error' : 'done', state === 'error' ? '● 出错' : '● 完成');
  }

  function handlePipelineEvent(ev) {
    switch (ev.type) {
      case 'pipeline_start':
        renderPipelineStages(ev.stages || []);
        appendPipelineEvent(ev);
        break;
      case 'stage_start':
        updateStage(ev.stage, 'running', '运行中…');
        appendPipelineEvent(ev);
        break;
      case 'stage_attempt':
        if (ev.attempt > 1) updateStage(ev.stage, 'running', `attempt ${ev.attempt}`);
        appendPipelineEvent(ev);
        break;
      case 'stage_done':
        updateStage(ev.stage, 'done', ev.summary || 'ok');
        appendPipelineEvent(ev);
        break;
      case 'stage_skipped':
        updateStage(ev.stage, 'skipped', ev.reason || 'skipped');
        appendPipelineEvent(ev);
        break;
      case 'stage_failed':
        updateStage(ev.stage, 'failed', ev.error || 'failed');
        appendPipelineEvent(ev);
        break;
      case 'stage_rolled_back':
        updateStage(ev.stage, 'rolled_back', 'rolled back');
        appendPipelineEvent(ev);
        break;
      case 'stage_log':
        appendPipelineEvent(ev);
        break;
      case 'pipeline_context':
        if (ev.k8s_namespace && pipe.summary) {
          pipe.summary.textContent = `Env: ${ev.env || ''} · NS: ${ev.k8s_namespace} · ${ev.service_name || ''}`;
        }
        break;
      case 'pipeline_result':
        renderPipelineSummary(ev);
        appendPipelineEvent({ type: 'pipeline_done', ...ev });
        break;
      case 'pipeline_done':
        appendPipelineEvent(ev);
        renderPipelineSummary(ev);
        break;
      case 'done':
        finishPipeline('done');
        break;
      case 'error':
        appendPipelineEvent(ev);
        break;
      default:
        appendPipelineEvent(ev);
    }
  }

  function renderPipelineStages(stages) {
    pipe.stages = stages.map((s, i) => ({
      name: s.name,
      description: s.description,
      idx: i,
      el: null,
    }));
    pipe.vizEl.innerHTML = '';
    pipe.stages.forEach((s) => {
      const card = document.createElement('div');
      card.className = 'stage-card pending';
      card.innerHTML = `
        <div class="stage-name">
          <span>${escapeHtml(s.name)}</span>
          <span class="stage-icon">⏳</span>
        </div>
        <div class="stage-meta">${escapeHtml(s.description || '')}</div>
      `;
      pipe.vizEl.appendChild(card);
      s.el = card;
    });
  }

  const STAGE_ICONS = {
    pending: '⏳',
    running: '🔄',
    done: '✅',
    skipped: '⏭️',
    failed: '❌',
    rolled_back: '↩️',
  };

  function updateStage(stageName, state, meta) {
    const s = pipe.stages.find((x) => x.name === stageName);
    if (!s || !s.el) return;
    s.el.classList.remove('pending', 'running', 'done', 'skipped', 'failed', 'rolled_back');
    s.el.classList.add(state);
    const icon = s.el.querySelector('.stage-icon');
    if (icon) icon.textContent = STAGE_ICONS[state] || '•';
    const metaEl = s.el.querySelector('.stage-meta');
    if (metaEl && meta) metaEl.textContent = meta;
  }

  function renderPipelineSummary(ev) {
    const status = ev.status || 'unknown';
    if (status === 'success') {
      const url = ev.service_url || '';
      const img = ev.image_ref || '';
      const access = ev.access_urls || {};
      const inCluster = access.in_cluster_url || '';
      let html = `<span style="color: var(--result);">✓ 部署成功 (${ev.duration_s || '?'}s)</span>`;
      if (url) html += ` · <a href="${escapeHtml(url)}" target="_blank" style="color: var(--accent);">${escapeHtml(url)}</a>`;
      if (inCluster && inCluster !== url) html += ` · 集群内: <code>${escapeHtml(inCluster)}</code>`;
      if (img) html += ` · image: <code>${escapeHtml(img)}</code>`;
      pipe.summary.innerHTML = html;
    } else if (status === 'rolled_back') {
      pipe.summary.innerHTML =
        `<span style="color: var(--warn);">↩ 已回滚 (${ev.duration_s || '?'}s)</span>` +
        (ev.failed_stage ? ` · 失败阶段: <code>${escapeHtml(ev.failed_stage)}</code>` : '') +
        (ev.error ? ` · ${escapeHtml(String(ev.error).slice(0, 120))}` : '');
    } else if (status === 'failed') {
      pipe.summary.innerHTML =
        `<span style="color: var(--error);">✗ 失败（未回滚）</span>` +
        (ev.failed_stage ? ` at <code>${escapeHtml(ev.failed_stage)}</code>` : '') +
        (ev.error ? ` · ${escapeHtml(String(ev.error).slice(0, 120))}` : '');
    } else {
      pipe.summary.innerHTML = `<span style="color: var(--error);">✗ ${escapeHtml(status)}</span>`;
    }
  }

  function appendPipelineEvent(ev) {
    if (pipe.feed.firstElementChild?.classList.contains('placeholder')) pipe.feed.innerHTML = '';
    const card = document.createElement('div');
    card.className = `event ${ev.type}`;
    const head = document.createElement('div');
    head.className = 'event-head';
    const stageStr = ev.stage ? `${ev.stage} ·` : (ev.pipeline ? `${ev.pipeline} ·` : '');
    head.innerHTML = `<span class="step">${escapeHtml(stageStr)}</span> ${prettyEventName(ev.type)}`;
    card.appendChild(head);

    const body = document.createElement('div');
    body.className = 'event-body';
    body.textContent = renderPipelineBody(ev);
    card.appendChild(body);

    pipe.feed.appendChild(card);
    pipe.feed.scrollTop = pipe.feed.scrollHeight;
  }

  function renderPipelineBody(ev) {
    switch (ev.type) {
      case 'pipeline_start':
        return `Repo: ${ev.ctx?.repo_url || ''}\nEnv:  ${ev.ctx?.env || ''}\nStages: ${(ev.stages || []).map(s => s.name).join(' → ')}`;
      case 'stage_log':
        return ev.message || '';
      case 'stage_done':
        return ev.summary || JSON.stringify(ev.outputs || {}, null, 2);
      case 'stage_failed':
        return ev.error || '';
      case 'stage_attempt':
        return `attempt ${ev.attempt}`;
      case 'stage_skipped':
        return ev.reason || '';
      case 'pipeline_done':
        return `status=${ev.status}  duration=${ev.duration_s}s` +
          (ev.failed_stage ? `\nfailed_stage=${ev.failed_stage}` : '') +
          (ev.error ? `\nerror=${ev.error}` : '') +
          (ev.service_url ? `\nservice_url=${ev.service_url}` : '') +
          (ev.image_ref ? `\nimage=${ev.image_ref}` : '');
      case 'error':
        return ev.message || '';
      default:
        return JSON.stringify(ev, null, 2);
    }
  }

  // ==================================================================== shared
  function loadJSON(url, cb) {
    fetch(url).then((r) => r.json()).then(cb).catch(() => {});
  }

  function setStatus(cls, text) {
    statusEl.className = `status ${cls}`;
    statusEl.textContent = text;
  }

  function prettyEventName(t) {
    return {
      user: '用户输入',
      think: '思考',
      tool_call: '工具调用',
      tool_result: '工具结果',
      final: '最终答案',
      error: '错误',
      pipeline_start: 'Pipeline 启动',
      pipeline_done: 'Pipeline 完成',
      stage_start: '阶段开始',
      stage_attempt: '阶段尝试',
      stage_done: '阶段完成',
      stage_skipped: '阶段跳过',
      stage_failed: '阶段失败',
      stage_rolled_back: '阶段回滚',
      stage_log: '日志',
      agent_healing_start: 'Agent 自愈开始',
      agent_healing_done: 'Agent 自愈结束',
      rule_healing: '规则自愈（免 LLM）',
    }[t] || t;
  }

  function escapeHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[c]);
  }
})();
