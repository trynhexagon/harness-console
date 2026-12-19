"""Real model → allowlisted local worker → grounded report → persisted receipt.
Only the read endpoint offers examples. Dispatch requires a real model and bridge.
Per-request idempotency; uncertain executions are never replayed automatically.
"""
import asyncio, json, os, sqlite3, uuid
from pathlib import Path
import httpx
from fastapi import HTTPException
from . import auth, db, deepseek_client as llm, skills_service

TASKS=set()
ACTIVE=('planning','executing','reporting')


def init():
    c=db.get_conn()
    with c:
        c.execute('''CREATE TABLE IF NOT EXISTS console_worker_run (
            id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL, request_id TEXT NOT NULL,
            code TEXT NOT NULL, status TEXT NOT NULL, pipeline_run_id INTEGER,
            detail_json TEXT NOT NULL DEFAULT '{}', error TEXT, started_at TEXT, finished_at TEXT,
            UNIQUE(tenant_id,request_id))''')
        c.execute("UPDATE pipeline_run SET status='error',finished_at=? WHERE id IN (SELECT pipeline_run_id FROM console_worker_run WHERE status IN ('planning','executing','reporting'))",(db.now_iso(),))
        c.execute("UPDATE console_worker_run SET status='uncertain',error='Process restarted; inspect receipt before dispatching again' WHERE status IN ('planning','executing','reporting')")


def guard(ctx):
    if ctx.tenant_id!=db.DEFAULT_TENANT_ID or ctx.role not in {'Admin','Engineer'}:
        raise HTTPException(403,'Worker execution is restricted to the configured organisation')


def rows(ctx):
    return [dict(r) for r in db.get_conn().execute('SELECT * FROM console_worker_run WHERE tenant_id=? ORDER BY id DESC LIMIT 30',(ctx.tenant_id,))]


def public(row):
    row=dict(row);row['detail']=json.loads(row.pop('detail_json'));return row


def configured():
    return bool(os.getenv('WORKER_BRIDGE_URL') and os.getenv('WORKER_BRIDGE_TOKEN'))


def list_runs(ctx):
    default_org = ctx.tenant_id == db.DEFAULT_TENANT_ID
    fake = os.getenv('HERMES_FAKE_LLM') == '1'
    bridge = configured()
    if default_org and fake and os.getenv('HERMES_DEMO_FIVE') == '1' and not bridge:
        # Never mix examples with saved jobs or resolve demo IDs against real artifacts.
        from .demo_five import example_runs
        return {'configured': False, 'demo': True, 'runs': example_runs()}
    return {'configured': default_org and bridge and not fake,
            'runs': [public(r) for r in rows(ctx)]}


def update(wid,status,detail=None,error=None):
    c=db.get_conn()
    with c:
        if detail is None:c.execute('UPDATE console_worker_run SET status=?,error=? WHERE id=?',(status,error,wid))
        else:c.execute('UPDATE console_worker_run SET status=?,detail_json=?,error=? WHERE id=?',(status,json.dumps(detail,ensure_ascii=False),error,wid))


def publish_counts():
    root=Path(db.DATA_DIR);path=root/'dsh-five-counts.json';baseline=root/'console-worker-counts-baseline.json'
    if not baseline.exists():
        content=path.read_text() if path.exists() else json.dumps({'version':1,'tenant':1,'days':{}})
        doc=json.loads(content)
        if doc.get('version')!=1 or doc.get('tenant')!=1 or not isinstance(doc.get('days'),dict):raise ValueError('Invalid count baseline')
        with baseline.open('x') as f:f.write(content)
    doc=json.loads(baseline.read_text())
    mapping={v['code']:k for k,v in skills_service.DSH_SKILL_AGENT_MAP.items()}
    for row in db.get_conn().execute("SELECT code,finished_at FROM console_worker_run WHERE tenant_id=1 AND status='done'"):
        counts=doc['days'].setdefault(row['finished_at'][:10],{}).setdefault(mapping[row['code']],{'seed':0,'live':0,'other':0})
        counts['live']+=1
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(doc,ensure_ascii=False));temp.replace(path)


async def execute(wid,ctx):
    c=db.get_conn();row=c.execute('SELECT * FROM console_worker_run WHERE id=?',(wid,)).fetchone();code=row['code'];runid=row['pipeline_run_id']
    detail={'provider':llm.PROVIDER,'model':llm.MODEL,'model_calls':[],'artifact_ids':[]};tool=None
    try:
        plan=await llm.complete_with_usage('请为 '+code+' 输出 JSON {"code":"'+code+'","action":"execute_registered_worker"}。只允许此岗位，禁止改表、外发、入账。',system='你是凤凰科技的受控派工规划员。严格输出要求的JSON，不提供其他指令。',tenant_slug=ctx.tenant_slug,json_output=True)
        parsed=json.loads(plan['content'])
        if parsed!={'code':code,'action':'execute_registered_worker'}:raise ValueError('Plan gate rejected')
        detail['model_calls'].append({k:v for k,v in plan.items() if k!='content'})
        update(wid,'executing',detail)
        async with httpx.AsyncClient(timeout=httpx.Timeout(210,connect=10)) as client:
            response=await client.post(os.environ['WORKER_BRIDGE_URL'].rstrip('/')+'/dispatch',
                headers={'Authorization':'Bearer '+os.environ['WORKER_BRIDGE_TOKEN']},json={'code':code,'request_id':row['request_id']})
            receipt=response.json()
            if response.status_code!=200:
                if receipt.get('status') in {'running','uncertain'}:
                    detail['bridge_state']=receipt['status']
                response.raise_for_status()
            tool=receipt
        if tool.get('status')!='completed' or tool.get('code')!=code or tool.get('request_id')!=row['request_id'] or not tool.get('outputs') or not tool.get('kernel_report'):
            raise RuntimeError('Invalid worker receipt')
        folder=Path(db.RUNS_DIR) / f'run-{runid}';folder.mkdir(parents=True,exist_ok=True)
        # Save the durable local receipt BEFORE asking the model to summarise it.
        (folder/'worker-tool-receipt.json').write_text(json.dumps(tool,ensure_ascii=False,indent=2))
        detail['tool_completed']=True;detail['output_count']=len(tool['outputs']);update(wid,'reporting',detail)
        evidence={'code':code,'kernel_status':'completed','input_count':len(tool['input_hashes']),
            'output_count':len(tool['outputs']),'output_sha256':[x['sha256'] for x in tool['outputs']]}
        report=await llm.complete_with_usage(json.dumps(evidence,ensure_ascii=False)+'\n请用中文写执行回执：岗位、输入/产物数量、核算程序完成、仍需人工复核。不得推断财务数值、客户业务已审批或系统已提交。',system='你是凤凰科技的执行复核员。只根据提供的程序证据写简短回执；这些是隔离验收输入，绝不当成生产验收。',tenant_slug=ctx.tenant_slug)
        detail['model_calls'].append({k:v for k,v in report.items() if k!='content'})
        a=c.execute('SELECT id FROM agent_def WHERE code=? AND owner_tenant_id=?',(code,ctx.tenant_id)).fetchone()
        if not a:raise RuntimeError('Agent registration changed')
        documents=[('worker-report.md','# '+code+' · 真实模型执行回执\n\nProvider: '+llm.PROVIDER+' / '+llm.MODEL+'\n\n'+report['content']),
                   ('worker-kernel.md',tool['kernel_report']),('worker-receipt.json',json.dumps({**detail,'tool':{k:v for k,v in tool.items() if k!='kernel_report'}},ensure_ascii=False,indent=2))]
        written=[]
        for name,content in documents:
            path=folder/name
            with path.open('x') as f:f.write(content)
            written.append((name,path,path.stat().st_size))
        finished=db.now_iso()
        with c:
            for name,path,size in written:
                cur=c.execute('INSERT INTO artifact (run_id,agent_def_id,tenant_id,type,filename,path,version,size,created_at) VALUES (?,?,?,?,?,?,1,?,?)',
                    (runid,a['id'],ctx.tenant_id,'doc',code+'_'+name,str(path),size,finished));detail['artifact_ids'].append(cur.lastrowid)
            tokens=sum(x['usage'].get('total_tokens',0) for x in detail['model_calls'])
            c.execute('INSERT INTO usage_log (tenant_id,kind,tokens_est,created_at) VALUES (?,?,?,?)',(ctx.tenant_id,'worker_model',tokens,finished))
            c.execute('INSERT INTO agent_audit_log (tenant_id,actor_id,action,agent_snapshot,created_at) VALUES (?,?,?,?,?)',
                (ctx.tenant_id,ctx.user_id,'worker_real_call',json.dumps({'code':code,'name':code+' 模型派工','provider':llm.PROVIDER,'model':llm.MODEL}),finished))
            c.execute("UPDATE pipeline_run SET status='done',finished_at=? WHERE id=?",(finished,runid))
            c.execute("UPDATE console_worker_run SET status='done',finished_at=?,detail_json=? WHERE id=?",(finished,json.dumps(detail,ensure_ascii=False),wid))
        try:publish_counts();detail['counts_sync']='published'
        except Exception:detail['counts_sync']='pending'
        update(wid,'done',detail)
    except Exception as exc:
        status='needs_review' if tool or detail.get('tool_completed') else 'error'
        # Requests may have reached the bridge before a disconnect: never auto-replay.
        if isinstance(exc,(httpx.TransportError,httpx.TimeoutException)) or detail.get('bridge_state') in {'running','uncertain'}:status='uncertain'
        message=type(exc).__name__
        if isinstance(exc,httpx.HTTPStatusError):message+=' HTTP '+str(exc.response.status_code)
        update(wid,status,detail,message)
        db.finish_pipeline_run(runid,'error')


def start(code,request_id,ctx):
    guard(ctx)
    if not configured():raise HTTPException(503,'Local worker bridge not configured')
    if os.getenv('HERMES_FAKE_LLM')=='1':raise HTTPException(409,'Real worker execution requires real model mode')
    if not isinstance(request_id,str):raise HTTPException(400,'Valid request_id required')
    try:request_id=str(uuid.UUID(request_id))
    except (ValueError,TypeError):raise HTTPException(400,'Valid request_id required')
    if code not in {v['code'] for v in skills_service.DSH_SKILL_AGENT_MAP.values()}:raise HTTPException(404,'Worker not found')
    c=db.get_conn();old=c.execute('SELECT * FROM console_worker_run WHERE tenant_id=? AND request_id=?',(ctx.tenant_id,request_id)).fetchone()
    if old:
        if old['code']!=code:raise HTTPException(409,'Request belongs to another worker')
        return public(old)
    if c.execute("SELECT 1 FROM console_worker_run WHERE status IN ('planning','executing','reporting')").fetchone():raise HTTPException(409,'Another worker is running')
    if not c.execute('SELECT 1 FROM agent_def WHERE code=? AND owner_tenant_id=?',(code,ctx.tenant_id)).fetchone():raise HTTPException(404,'Worker is not registered')
    project=c.execute('SELECT id FROM project WHERE tenant_id=? AND name=?',(ctx.tenant_id,'凤凰科技·五岗真实调用验收')).fetchone()
    pid=project['id'] if project else db.insert_project(tenant_id=ctx.tenant_id,name='凤凰科技·五岗真实调用验收',status='进行中',owner_id=ctx.user_id)
    runid=db.insert_pipeline_run(tenant_id=ctx.tenant_id,project_id=pid,idea_text=code+' · 真实模型 + 本机核算 · 隔离验收')
    with c:
        cur=c.execute('INSERT INTO console_worker_run (tenant_id,request_id,code,status,pipeline_run_id,started_at) VALUES (?,?,?,?,?,?)',(ctx.tenant_id,request_id,code,'planning',runid,db.now_iso()));wid=cur.lastrowid
    task=asyncio.create_task(execute(wid,ctx));TASKS.add(task);task.add_done_callback(TASKS.discard)
    return public(c.execute('SELECT * FROM console_worker_run WHERE id=?',(wid,)).fetchone())
