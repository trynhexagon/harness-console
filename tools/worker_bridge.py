"""Loopback-only bridge to an installed five-role calculation engine.
Explicit private configuration; no scheduler, arbitrary command, or customer data bundled.
Run with --workspace /isolated/workspace --config /private/runtime.env --state /private/receipts.
"""
import shutil
import argparse, hashlib, hmac, json, os, subprocess, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--workspace',required=True);ap.add_argument('--config',required=True);ap.add_argument('--state',required=True);ap.add_argument('--port',type=int,default=18766)
    a=ap.parse_args();ws=Path(a.workspace).resolve();state=Path(a.state).resolve();state.mkdir(parents=True,exist_ok=True)
    cfg=dict(l.strip().split('=',1) for l in Path(a.config).read_text().splitlines() if '=' in l and not l.startswith('#'))
    token=cfg['WORKER_BRIDGE_TOKEN'];lock=threading.Lock();engine=ws/'engine/billing_5employees_engine.py'
    def save(p,doc):
        tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(doc,ensure_ascii=False));tmp.replace(p)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,status,doc):
            raw=json.dumps(doc,ensure_ascii=False).encode()
            try:
                self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            except OSError:pass  # Transport loss must never overwrite the execution receipt.
        def do_POST(self):
            if self.path!='/dispatch' or not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+token):return self.reply(403,{'error':'forbidden'})
            try:
                size=int(self.headers.get('Content-Length','0'));assert 0<size<4096
                doc=json.loads(self.rfile.read(size));code=doc['code'];request_id=str(uuid.UUID(doc['request_id']));assert code in ['DE-01','DE-02','DE-03','DE-04','DE-05']
            except Exception:return self.reply(400,{'error':'invalid_request'})
            if not lock.acquire(blocking=False):return self.reply(409,{'error':'bridge_busy'})
            p=state/(request_id+'.json')
            try:
                if p.exists():
                    old=json.loads(p.read_text())
                    if old.get('code')!=code:return self.reply(409,{'error':'request_conflict'})
                    return self.reply(200 if old['status']=='completed' else 409,old)
                save(p,{'code':code,'request_id':request_id,'status':'running'})
                started=time.monotonic();source_emp=next(ws.glob(code.replace('-','')+'_*'))
                job=state/(request_id+'.workspace');job.mkdir(exist_ok=False)
                emp=job/source_emp.name;inp=emp/'input_待处理表'
                if any(x.is_symlink() for x in (source_emp/'input_待处理表').rglob('*')):raise RuntimeError('unsafe_input')
                shutil.copytree(source_emp/'input_待处理表',inp)
                inputs=[hashlib.sha256(x.read_bytes()).hexdigest() for x in sorted(inp.glob('*.xlsx'))];assert len(inputs)==2
                env={**os.environ,'DSH_SKIP_CONSOLE_TELEMETRY':'1'}
                proc=subprocess.run([sys.executable,'-B',str(engine),'emp'+code[-2:],'--workspace',str(job),'--state-path',str(job/'.dsh/digital_employees_state.json'),'--out-root',str(job/'outputs')],capture_output=True,text=True,timeout=180,env=env)
                if proc.returncode:raise RuntimeError('kernel_failed')
                summary=json.loads(proc.stdout)
                if not isinstance(summary,dict) or summary.get('emp_dir')!=emp.name or not summary.get('outputs') or not summary.get('brief_report_path'):
                    raise RuntimeError('invalid_kernel_result')
                paths=[Path(x).resolve() for x in summary['outputs']]
                if len(set(paths))!=len(paths):raise RuntimeError('duplicate_output')
                outputs=[]
                for x in paths:
                    if not x.is_relative_to(emp.resolve()) or not x.is_file() or x.is_symlink() or inp in x.parents:
                        raise RuntimeError('unsafe_output')
                    outputs.append({'name':x.name,'sha256':hashlib.sha256(x.read_bytes()).hexdigest(),'bytes':x.stat().st_size})
                report_path=Path(summary['brief_report_path']).resolve()
                if report_path not in paths:raise RuntimeError('missing_current_report')
                report=report_path.read_text()
                if not report.startswith('# '+code):raise RuntimeError('wrong_report')
                after=[hashlib.sha256(x.read_bytes()).hexdigest() for x in sorted(inp.glob('*.xlsx'))]
                if after!=inputs:raise RuntimeError('input_changed')
                result={'status':'completed','code':code,'request_id':request_id,'engine_sha256':hashlib.sha256(engine.read_bytes()).hexdigest(),'input_hashes':inputs,'outputs':outputs,'kernel_report':report,'duration_s':round(time.monotonic()-started,2)}
                save(p,result);return self.reply(200,result)
            except Exception as exc:
                result={'status':'uncertain','code':code,'request_id':request_id,'error':type(exc).__name__};save(p,result);return self.reply(502,result)
            finally:lock.release()
    ThreadingHTTPServer(('127.0.0.1',a.port),Handler).serve_forever()


if __name__=='__main__':main()
