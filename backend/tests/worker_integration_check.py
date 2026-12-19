"""Isolated regression for real-worker orchestration. Model and bridge mocked, never billed."""
import asyncio,json,os,tempfile,time,uuid,unittest
from unittest.mock import patch,AsyncMock
os.environ.update(HERMES_DATA_DIR=tempfile.mkdtemp(prefix='worker-check-'),HERMES_FAKE_LLM='0',HERMES_DEMO_FIVE='1',HERMES_REQUIRE_AUTH='0',WORKER_BRIDGE_URL='http://bridge.test',WORKER_BRIDGE_TOKEN='test-only')
import httpx
from fastapi.testclient import TestClient
from backend.app import app
from backend import auth,db,worker_service as w

class WorkerTests(unittest.TestCase):
 def test_orchestration_and_recovery(self):
  calls=[];posts=[];mode=['ok']
  async def model(prompt,**kw):
   if kw.get('json_output'):
    code=next(x for x in ['DE-01','DE-02','DE-03','DE-04','DE-05'] if x in prompt)
    content=json.dumps({'code':code,'action':'execute_registered_worker'})
   else:
    if mode[0]=='report_error':raise RuntimeError('report_failed')
    content='Completed kernel; human review required.'
   calls.append(content);return {'content':content,'response_id':'test-'+str(len(calls)),'model':'test','usage':{'total_tokens':2}}
  class Client:
   def __init__(self,**kw):pass
   async def __aenter__(self):return self
   async def __aexit__(self,*a):pass
   async def post(self,url,json,**kw):
    posts.append(json)
    receipt={'status':'completed','code':json['code'],'request_id':json['request_id'],'kernel_report':'# Current kernel report','input_hashes':['a','b'],'outputs':[{'name':'result.xlsx','sha256':'a'*64,'bytes':100}]}
    if mode[0]=='uncertain':receipt={'status':'uncertain','request_id':json['request_id']}
    return httpx.Response(502 if mode[0]=='uncertain' else 200,json=receipt,request=httpx.Request('POST',url))
  def wait(c,rid):
   for _ in range(150):
    item=next(x for x in c.get('/api/workers/runs').json()['runs'] if x['request_id']==rid)
    if item['status'] not in w.ACTIVE:return item
    time.sleep(.02)
   self.fail('timeout')
  with patch.object(w.llm,'complete_with_usage',side_effect=model),patch.object(w.httpx,'AsyncClient',Client),TestClient(app) as c:
   self.assertEqual(c.post('/api/workers/DE-01/run',json={'request_id':123}).status_code,400)
   self.assertEqual(c.post('/api/workers/DE-01/run',json=[]).status_code,400)
   rid=str(uuid.uuid4());resp=c.post('/api/workers/DE-01/run',json={'request_id':rid});self.assertEqual(resp.status_code,202)
   done=wait(c,rid);self.assertEqual(done['status'],'done');self.assertEqual(done['detail']['counts_sync'],'published');self.assertEqual(len(calls),2);self.assertEqual(len(posts),1)
   self.assertGreaterEqual(c.get('/api/monitor').json()['usage']['runs'],1)
   c.post('/api/workers/DE-01/run',json={'request_id':rid});self.assertEqual(len(posts),1)
   self.assertEqual(c.post('/api/workers/DE-02/run',json={'request_id':rid}).status_code,409)
   before=c.get('/api/skills/stats').json()['dsh_sources'];w.publish_counts();self.assertEqual(c.get('/api/skills/stats').json()['dsh_sources'],before)
   viewer=auth.make_user_token(tenant_id=1,user_id=1,role='Viewer',slug='fenghuang-tech')
   self.assertEqual(c.post('/api/workers/DE-01/run',json={'request_id':str(uuid.uuid4())},headers={'Authorization':'Bearer '+viewer}).status_code,403)
   other=auth.make_user_token(tenant_id=999,user_id=999,role='Admin',slug='other')
   self.assertEqual(c.get('/api/workers/runs',headers={'Authorization':'Bearer '+other}).json()['runs'],[])
   self.assertEqual(c.post('/api/workers/DE-01/run',json={'request_id':str(uuid.uuid4())},headers={'Authorization':'Bearer '+other}).status_code,403)
   mode[0]='uncertain';rid2=str(uuid.uuid4());c.post('/api/workers/DE-02/run',json={'request_id':rid2});uncertain=wait(c,rid2);self.assertEqual(uncertain['status'],'uncertain')
   self.assertEqual(c.get('/api/skills/stats').json()['dsh_sources'],before)
   mode[0]='report_error';rid3=str(uuid.uuid4());c.post('/api/workers/DE-03/run',json={'request_id':rid3});review=wait(c,rid3);self.assertEqual(review['status'],'needs_review');self.assertTrue(review['detail']['tool_completed'])
   self.assertEqual(c.get('/api/skills/stats').json()['dsh_sources'],before)
   conn=db.get_conn();runid=db.insert_pipeline_run(tenant_id=1,project_id=None,idea_text='interrupted')
   with conn:conn.execute("INSERT INTO console_worker_run (tenant_id,request_id,code,status,pipeline_run_id) VALUES (1,?,'DE-04','executing',?)",(str(uuid.uuid4()),runid))
   w.init();self.assertEqual(db.get_pipeline_run(runid)['status'],'error')

if __name__=='__main__':unittest.main(verbosity=2)
