// Render the report subset as React text. Model output never becomes HTML.
function workerInline(line) {
  return line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) =>
    i % 2 === 0 ? part : part.startsWith('`') ?
      <code key={i}>{part.slice(1, -1)}</code> : <strong key={i}>{part.slice(2, -2)}</strong>);
}

function WorkerMarkdown({ text }) {
  const lines = String(text || '').split(/\r?\n/).map(s => s.trim());
  const cells = s => s.slice(1, -1).split('|').map(c => c.trim());
  const row = s => s && s.startsWith('|') && s.endsWith('|') && s.length > 2;
  const blocks = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i], key = i;
    if (!line) continue;
    if (row(line) && row(lines[i + 1]) && cells(lines[i + 1]).every(c => /^:?-+:?$/.test(c))) {
      const headers = cells(line), body = [];
      i++;
      while (row(lines[i + 1])) body.push(cells(lines[++i]));
      blocks.push(<div className="wr-table" key={key}><table>
        <thead><tr>{headers.map((c, j) => <th key={j}>{workerInline(c)}</th>)}</tr></thead>
        <tbody>{body.map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j}>{workerInline(c)}</td>)}</tr>)}</tbody>
      </table></div>);
    } else if (/^#{1,3} /.test(line)) {
      blocks.push(<h3 className={line.startsWith('# ') ? 'wr-title' : ''} key={i}>{workerInline(line.replace(/^#+ /, ''))}</h3>);
    } else if (/^[-*] /.test(line)) {
      const items = [line];
      while (/^[-*] /.test(lines[i + 1])) items.push(lines[++i]);
      blocks.push(<ul key={key}>{items.map((s, j) => <li key={j}>{workerInline(s.slice(2))}</li>)}</ul>);
    } else if (line === '---') blocks.push(<hr key={i} />);
    else blocks.push(<p key={i}>{workerInline(line)}</p>);
  }
  return <div className="wr-document">{blocks}</div>;
}

const WORKER_TITLES = {
  'DE-01': '租赁报价', 'DE-02': '起租合规', 'DE-03': '变更稽核', 'DE-04': '套表调平', 'DE-05': '经营分析'
};
const WORKER_STATES = {
  planning: '模型规划中', executing: '本机核算中', reporting: '模型复核中',
  done: '已完成', error: '未通过', uncertain: '结果待核查', needs_review: '待人工复核'
};
const WORKER_DOCS = ['模型报告', '核算报告', '执行回执'];
const workerTime = iso => iso ? iso.slice(0, 19).replace('T', ' ') : '—';
const workerTokens = d => (d?.model_calls || []).reduce((n, x) => n + (x.usage?.total_tokens || 0), 0);

function WorkerDocument({ run, index }) {
  const [result, setResult] = React.useState({});
  const demo = run.demo && run.detail.demo_documents?.[index];
  const id = run.detail.artifact_ids?.[index];
  React.useEffect(() => {
    if (demo || !id) return;
    const controller = new AbortController();
    hzFetch('/api/artifacts/' + encodeURIComponent(id), { cache: 'no-store', signal: controller.signal })
      .then(r => {
        if (!r.ok) throw Error('HTTP ' + r.status);
        return r.text();
      })
      .then(text => setResult({ text }))
      .catch(e => { if (!controller.signal.aborted) setResult({ error: e.message }); });
    return () => controller.abort();
  }, [demo, id]);
  const text = demo ? demo.content : result.text;
  if (result.error) return <p role="alert">加载失败 · {result.error}</p>;
  if (!demo && !id) return <p>本次运行未归档此文件。</p>;
  if (text === undefined) return <p>正在读取报告…</p>;
  if (index === 2) return <div className="wr-document">
    <h3 className="wr-title">{demo ? '模拟响应明细' : '模型响应明细'}</h3>
    <div className="wr-table"><table>
      <thead><tr><th>阶段</th><th>模型</th><th>输入</th><th>输出</th><th>总 Tokens</th></tr></thead>
      <tbody>{run.detail.model_calls.map((call, i) => <tr key={i}>
        <td>{['规划', '复核'][i] || '响应'}</td>
        <td>{call.model || run.detail.model}</td>
        <td>{call.usage?.prompt_tokens ?? '—'}</td>
        <td>{call.usage?.completion_tokens ?? '—'}</td>
        <td>{call.usage?.total_tokens ?? '—'}</td>
      </tr>)}</tbody>
    </table></div>
    <h3>原始回执</h3><pre className="wr-json">{text}</pre>
  </div>;
  return <WorkerMarkdown text={text} />;
}

function WorkerReport({ selection, onClose }) {
  const { run, initial } = selection;
  const [index, setIndex] = React.useState(initial);
  const dialog = React.useRef(null);
  const d = run.detail, id = d.artifact_ids?.[index];
  function selectReport(i) {
    setIndex(i);
    const url = new URL(location.href);
    if (url.searchParams.has('run')) {
      url.searchParams.set('report', ['model', 'kernel', 'receipt'][i]);
      window.history.replaceState(window.history.state, '', url);
    }
  }
  React.useEffect(() => {
    const el = dialog.current;
    el.showModal();
    return () => el.close();
  }, []);
  function downloadExample() {
    const doc = d.demo_documents[index], a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([doc.content], { type: 'text/plain;charset=utf-8' }));
    a.download = 'demo-' + doc.filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  return <dialog className="wr-dialog" ref={dialog} aria-labelledby="wr-heading" onCancel={onClose}
    onClick={e => { if (e.target === dialog.current) onClose(); }}>
    <div className="wr-shell">
      <header>
        <div>
          <span className="wr-kicker">{run.demo ? '合成示例 · 未实际运行' : '隔离验收 · 需人工复核'}　/　Run #{run.pipeline_run_id}</span>
          <h2 id="wr-heading">{WORKER_TITLES[run.code]} <small>{run.code}</small></h2>
        </div>
        <button type="button" className="wr-close" onClick={onClose} aria-label="关闭报告">×</button>
      </header>
      <div className="wr-meta">
        <span>{workerTime(run.started_at)}</span><span>{d.provider} / {d.model}</span>
        <span>{d.model_calls.length} 次{run.demo ? '模拟' : '模型'}响应</span>
        <span>{workerTokens(d).toLocaleString()} Tokens</span><span>{d.output_count} 份产物</span>
      </div>
      <div className="wr-tabs">
        {WORKER_DOCS.map((label, i) => <button key={label} aria-pressed={i === index} onClick={() => selectReport(i)}>{label}</button>)}
        {run.demo ? <button className="wr-download" onClick={downloadExample}>下载示例</button>
          : id && <a className="wr-download" href={'/api/artifacts/' + id + '/download'} download>下载原件</a>}
      </div>
      <div className="wr-body" key={index} aria-live="polite" tabIndex={0}>
        <WorkerDocument run={run} index={index} />
      </div>
    </div>
  </dialog>;
}

function WorkerExecutionPanel({ me, readonly = false }) {
  const [frame, setFrame] = React.useState(null);
  const [error, setError] = React.useState('');
  const [submitting, setSubmitting] = React.useState(false);
  const [selection, setSelection] = React.useState(null);
  const [history, setHistory] = React.useState(false);
  const deepLink = React.useRef(new URLSearchParams(location.search));
  React.useEffect(() => {
    let active = true, timer;
    const controller = new AbortController();
    async function load() {
      try {
        const r = await hzFetch('/api/workers/runs', { cache: 'no-store', signal: controller.signal });
        if (!r.ok) throw Error('HTTP ' + r.status);
        const next = await r.json();
        if (!active) return;
        setFrame(next);
        setError('');
        const query = deepLink.current;
        if (query?.has('run')) {
          const run = next.runs.find(x => String(x.pipeline_run_id) === query.get('run'));
          const initial = ['model', 'kernel', 'receipt'].indexOf(query.get('report'));
          if (run?.status === 'done' && initial >= 0 && !!run.demo === (query.get('demo') === '1')) {
            setSelection({ run, initial });
          }
          deepLink.current = null;
        }
        if (next.demo) return;
      } catch (e) {
        if (active) {
          setError('执行记录暂不可用 · ' + e.message);
          if (/HTTP 40[13]/.test(e.message)) { setFrame(null); setSelection(null); }
        }
      }
      if (active) timer = setTimeout(load, 2500);
    }
    load();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, []);
  const [dispatchError, setDispatchError] = React.useState('');
  if (!frame?.configured && !frame?.runs?.length && !error) return null;
  const runs = frame?.runs || [], demo = !!frame?.demo;
  const canRun = !readonly && frame?.configured && !demo && hzCan(me?.role, 'create');
  const busy = submitting || runs.some(x => ['planning', 'executing', 'reporting'].includes(x.status));
  async function dispatch(code) {
    setSubmitting(true);
    setDispatchError('');
    try {
      const r = await hzFetch('/api/workers/' + code + '/run', { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ request_id: crypto.randomUUID() }) });
      const j = await r.json();
      if (!r.ok) throw Error(j.detail || 'HTTP ' + r.status);
      setFrame(f => f && ({ ...f, runs: [j, ...f.runs.filter(x => x.id !== j.id)] }));
    } catch (e) { setDispatchError('请先核对运行记录再重试 · ' + e.message); }
    finally { setSubmitting(false); }
  }
  const items = history ? runs : Object.keys(WORKER_TITLES).map(code => runs.find(x => x.code === code) || { code });
  function closeReport() {
    setSelection(null);
    const url = new URL(location.href);
    if (url.searchParams.has('run')) {
      for (const key of ['run', 'report', 'demo']) url.searchParams.delete(key);
      window.history.replaceState(window.history.state, '', url);
    }
  }
  const showActions = canRun && !history;
  return <section className="worker-panel" aria-label="五岗运行记录">
    <div className="worker-head">
      <h3>五岗运行记录</h3>
      <span className="worker-source">{demo ? '合成示例 · 未实际运行' : '真实调用 · 隔离验收输入'}</span>
      <div className="worker-switch">
        <button aria-pressed={!history} onClick={() => setHistory(false)}>各岗最新</button>
        <button aria-pressed={history} onClick={() => setHistory(true)}>最近记录</button>
      </div>
    </div>
    {(error || dispatchError) && <div role="alert" className="av-fetch-warn">{error || dispatchError}</div>}
    <div className={'worker-grid' + (showActions ? ' with-actions' : '')}>
      <div className="worker-columns" aria-hidden="true">
        <span>岗位</span><span>运行 / 开始时间</span><span>状态</span><span>模型 / 响应</span>
        <span>Tokens</span><span>产物</span><span>报告与回执</span>{showActions && <span>派工</span>}
      </div>
      {items.map(run => {
        const { code, detail: d, status } = run;
        const complete = status === 'done';
        return <article key={run.id || code} className="worker-item" data-worker={code} data-status={status || 'idle'}>
          <b><small>{code}</small> {WORKER_TITLES[code]}</b>
          <span className="worker-time" title={run.started_at || ''}>{run.id ? <>#{run.pipeline_run_id}　{workerTime(run.started_at).slice(5)}</> : '—'}</span>
          <span className="worker-status">{WORKER_STATES[status] || '近期无记录'}</span>
          <span title={d?.provider}>{d?.model || '—'}{d?.model_calls && <> · {d.model_calls.length} 次</>}</span>
          <span className="worker-num">{d?.model_calls?.length ? workerTokens(d).toLocaleString() : '—'}<i> Tokens</i></span>
          <span>{d?.output_count ?? '—'} 份</span>
          <div className="worker-links">{complete ? WORKER_DOCS.map((label, i) =>
            <button key={label} onClick={() => setSelection({ run, initial: i })}>{label}</button>) : '—'}</div>
          {showActions && <button className="worker-dispatch" aria-label={'真实调用 ' + code} disabled={busy || !!error} onClick={() => dispatch(code)}>真实调用</button>}
          {run.error && <div className="worker-alert" role="alert">{run.error} · 请先核查回执，避免重复派工</div>}
          {complete && !demo && d.counts_sync !== 'published' && <div className="worker-alert">统计待同步</div>}
        </article>;
      })}
      {!items.length && <p className="cm-empty">尚无运行记录</p>}
    </div>
    <div className="worker-note">{demo ? '示例仅用于预览，不计入实测用量。' :
      '模型规划 → 本机核算 → 模型复核　·　' + (history ? '最近 30 条记录' : '显示最近 30 条中的各岗最新记录') + (runs.length && runs.every(x => x.detail?.counts_sync === 'published') ? '　·　统计已同步' : '')}</div>
    {selection && <WorkerReport selection={selection} onClose={closeReport} />}
  </section>;
}
Object.assign(window, { WorkerExecutionPanel, WorkerMarkdown });
