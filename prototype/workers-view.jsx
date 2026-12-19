// Actual model calls and local worker receipts; separate from seeded usage.
function WorkerExecutionPanel({ me, readonly = false }) {
  const [frame, setFrame] = React.useState(null), [error, setError] = React.useState(''), [submitting, setSubmitting] = React.useState(false);
  const identity = String(me?.tenant?.id) + String(me?.authenticated);
  React.useEffect(() => {
    let active=true;setFrame(null);
    async function load() { try { const r=await hzFetch('/api/workers/runs',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const j=await r.json();if(active){setFrame(j);setError('');} } catch(e){if(active)setError('执行记录暂不可用：'+e.message);} }
    load();const timer=setInterval(load,2500);return()=>{active=false;clearInterval(timer);};
  },[identity]);
  if (!frame?.configured && !error) return null;
  const labels={planning:'模型规划中',executing:'本机核算中',reporting:'模型复核中',done:'已完成',error:'未通过',uncertain:'结果待核查',needs_review:'待人工复核'};
  const busy=submitting || frame?.runs?.some(x=>['planning','executing','reporting'].includes(x.status));
  async function run(code){
    setSubmitting(true);setError('');
    try{const r=await hzFetch('/api/workers/'+code+'/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:crypto.randomUUID()})});const j=await r.json();if(!r.ok)throw Error(j.detail||'HTTP '+r.status);setFrame(f=>({...f,runs:[j,...(f?.runs||[]).filter(x=>x.id!==j.id)]}));}
    catch(e){setError('派工未完成：'+e.message);}finally{setSubmitting(false);}
  }
  return <section className="worker-panel" aria-label="五岗真实执行">
    <div className="av-head"><strong>五岗真实执行</strong><span className="av-count">模型规划 → 本机核算 → 复核报告 · 使用隔离验收输入</span></div>
    {error && <div role="alert" className="av-fetch-warn">{error}</div>}
    <div className="worker-grid">{['DE-01','DE-02','DE-03','DE-04','DE-05'].map(code=>{
      const r=frame?.runs?.find(x=>x.code===code),d=r?.detail;
      return <article key={code} className="worker-item" data-worker={code} data-status={r?.status||'idle'}>
        <div><b>{code}</b><span className="worker-status">{labels[r?.status]||'尚未执行'}</span></div>
        {d?.model && <p>{d.provider} · {d.model}</p>}
        {r && <p>模型成功响应 {d?.model_calls?.length||0} 次 · 产物 {d?.output_count??'—'} 份</p>}
        {d?.model_calls?.length > 0 && <p>Tokens {d.model_calls.reduce((n,x)=>n+(x.usage?.total_tokens||0),0)} · 模型回执</p>}
        {r?.status==='done' && <p>{d?.counts_sync==='published'?'统计已同步':'统计待同步'} · Run #{r.pipeline_run_id}</p>}
        {r?.error && <p role="alert">{r.error} · 请先核查回执，避免重复派工</p>}
        <div className="worker-links">{(d?.artifact_ids||[]).map((id,i)=><a key={id} href={'/api/artifacts/'+id+'/download'}>{['模型报告','核算报告','执行回执'][i]||'产物'}</a>)}</div>
        {!readonly && <button className="av-card-btn" disabled={busy||!hzCan(me?.role,'create')} onClick={()=>run(code)}>真实调用 {code}</button>}
      </article>;
    })}</div>
  </section>;
}
Object.assign(window,{WorkerExecutionPanel});
