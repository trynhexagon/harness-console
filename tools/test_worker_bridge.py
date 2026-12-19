"""No-billing black-box bridge tests: stale artifacts, idempotency, disconnected replies."""
import json,os,socket,subprocess,sys,tempfile,time,unittest,urllib.request,urllib.error,uuid
from pathlib import Path

class BridgeTests(unittest.TestCase):
 def test_fresh_output_and_disconnect(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td);ws=root/'ws';emp=ws/'DE01_test';(emp/'input_待处理表').mkdir(parents=True)
   for name in ['a.xlsx','b.xlsx']:(emp/'input_待处理表'/name).write_bytes(b'fixture')
   (emp/'stale.md').write_text('# DE-01 stale report');(ws/'engine').mkdir()
   engine=ws/'engine/billing_5employees_engine.py';engine.write_text('print("{}")')
   cfg=root/'runtime.env';cfg.write_text('WORKER_BRIDGE_TOKEN=test-only\n');state=root/'state'
   sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
   process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('worker_bridge.py')),'--workspace',str(ws),'--config',str(cfg),'--state',str(state),'--port',str(port)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   try:
    for _ in range(100):
     try:
      s=socket.create_connection(('127.0.0.1',port),timeout=.1);s.close();break
     except OSError:time.sleep(.02)
    def post(rid):
     req=urllib.request.Request(f'http://127.0.0.1:{port}/dispatch',data=json.dumps({'code':'DE-01','request_id':rid}).encode(),headers={'Authorization':'Bearer test-only','Content-Type':'application/json'})
     try:
      with urllib.request.urlopen(req,timeout=5) as r:return r.status,json.load(r)
     except urllib.error.HTTPError as e:return e.code,json.load(e)
    rid=str(uuid.uuid4());status,doc=post(rid);self.assertEqual(status,502);self.assertEqual(doc['status'],'uncertain')
    engine.write_text('''import sys,json\nfrom pathlib import Path\nw=Path(sys.argv[sys.argv.index('--workspace')+1]);emp=w/'DE01_test';report=emp/'report.md';report.write_text('# DE-01 current report')\nprint(json.dumps({'emp_dir':emp.name,'outputs':[str(report)],'brief_report_path':str(report)}))\n''')
    rid2=str(uuid.uuid4());status,doc=post(rid2);self.assertEqual(status,200);self.assertEqual(doc['outputs'][0]['name'],'report.md')
    status,again=post(rid2);self.assertEqual(doc,again)
    rid3=str(uuid.uuid4());data=json.dumps({'code':'DE-01','request_id':rid3}).encode();s=socket.create_connection(('127.0.0.1',port));s.sendall((f'POST /dispatch HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer test-only\r\nContent-Length: {len(data)}\r\n\r\n').encode()+data);s.close()
    for _ in range(100):
     p=state/(rid3+'.json')
     if p.exists() and json.loads(p.read_text()).get('status')=='completed':break
     time.sleep(.02)
    time.sleep(.1);self.assertEqual(json.loads(p.read_text())['status'],'completed')
   finally:process.terminate();process.wait(timeout=5)

if __name__=='__main__':unittest.main(verbosity=2)
