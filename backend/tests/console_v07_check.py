"""Console 0.7 regression: credential families, SSE, strict auth, synthetic seed.
No external model calls; HTTP uses httpx.MockTransport. Isolated data directory.
Run: python -m unittest backend.tests.console_v07_check -v
"""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

os.environ['HERMES_DATA_DIR'] = tempfile.mkdtemp(prefix='console-v07-')
os.environ['HERMES_FAKE_LLM'] = '1'
os.environ['HERMES_REQUIRE_AUTH'] = '0'
os.environ['HERMES_DEMO_FIVE'] = '1'
import httpx
from fastapi.testclient import TestClient
from backend import deepseek_client as llm, db, auth
from backend.app import app


class ModelCompatibility(unittest.TestCase):
    def test_legacy_keys(self):
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY':'global','DEEPSEEK_API_KEY__ORG':'scoped'}, clear=True):
            self.assertEqual(llm.resolve_api_key('org'),'scoped')
            self.assertEqual(llm.resolve_api_key('another'),'global')

    def test_generic_family_never_sends_legacy_key(self):
        env={'LLM_BASE_URL':'https://gateway.example/v1','LLM_API_KEY':'generic','DEEPSEEK_API_KEY__ORG':'legacy-scoped'}
        with patch.dict(os.environ,env,clear=True):
            self.assertEqual(llm.resolve_api_key('org'),'generic')
        env.pop('LLM_API_KEY')
        with patch.dict(os.environ,env,clear=True):
            with self.assertRaises(RuntimeError): llm.resolve_api_key('org')
        env['LLM_API_KEY__ORG']='new-scoped'
        with patch.dict(os.environ,env,clear=True): self.assertEqual(llm.resolve_api_key('org'),'new-scoped')

    def test_streaming_protocol(self):
        def handle(req):
            self.assertEqual(req.headers['authorization'],'Bearer test-only')
            self.assertEqual(req.url.path,'/v1/chat/completions')
            return httpx.Response(200,text='data: {"choices":[]}\n\ndata: {"choices":[{"delta":{"reasoning_content":"think"}}]}\n\ndata: {"choices":[{"delta":{"content":"answer"}}]}\n\ndata: [DONE]\n\n')
        real=httpx.AsyncClient
        async def collect(): return [x async for x in llm.stream_chat('hello',api_key='test-only')]
        with patch.object(llm,'BASE_URL','https://gateway.example/v1'), patch.object(llm.httpx,'AsyncClient',side_effect=lambda **kw:real(transport=httpx.MockTransport(handle),**kw)):
            self.assertEqual(asyncio.run(collect()),[('reasoning','think'),('content','answer')])

    def test_stream_error_fails(self):
        real=httpx.AsyncClient
        async def collect(): return [x async for x in llm.stream_chat('hello',api_key='test-only')]
        with patch.object(llm,'BASE_URL','https://gateway.example/v1'), patch.object(llm.httpx,'AsyncClient',side_effect=lambda **kw:real(transport=httpx.MockTransport(lambda req:httpx.Response(200,text='data: {"error":{"message":"quota"}}\n\n')),**kw)):
            with self.assertRaises(RuntimeError):asyncio.run(collect())


class ConsoleIntegration(unittest.TestCase):
    def test_console_brand_and_runtime_compatibility(self):
        with TestClient(app) as c:
            health = c.get('/api/health').json()
            schema = c.get('/openapi.json').json()['info']
            self.assertEqual(health['product'], 'Harness Console')
            self.assertEqual(schema['title'], health['product'])
            self.assertEqual(schema['version'], health['version'])
            self.assertIn('Harness Console', c.get('/').text)
            self.assertIn('Harness Console', c.get('/console/').text)
            self.assertTrue(any(a['runtime'] == 'hermes' for a in c.get('/api/agents').json()['agents']))
            from backend.print_export import render_print_html
            self.assertIn('<title>Test · Harness Console</title>', render_print_html('Test', '<p>ok</p>'))

    def test_worker_examples_are_read_only_and_scoped(self):
        env = {'HERMES_DEMO_FIVE': '1', 'HERMES_FAKE_LLM': '1',
               'WORKER_BRIDGE_URL': '', 'WORKER_BRIDGE_TOKEN': ''}
        with patch.dict(os.environ, env), TestClient(app) as c, \
                patch('backend.worker_service.execute') as dispatch:
            conn = db.get_conn()
            tables = ('console_worker_run', 'pipeline_run', 'artifact', 'usage_log')

            def snapshot():
                return ([conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                         for table in tables], Path(db.DATA_DIR, 'dsh-five-counts.json').read_bytes())

            before = snapshot()
            frame = c.get('/api/workers/runs').json()
            self.assertTrue(frame['demo'])
            self.assertFalse(frame['configured'])
            self.assertEqual(frame, c.get('/api/workers/runs').json())
            self.assertEqual([r['code'] for r in frame['runs']],
                             ['DE-05', 'DE-04', 'DE-03', 'DE-02', 'DE-01'])
            for run in frame['runs']:
                self.assertTrue(run['demo'])
                detail = run['detail']
                self.assertEqual(detail['artifact_ids'], [])
                report, kernel, receipt = detail['demo_documents']
                self.assertIn('合成示例', report['content'])
                self.assertIn('合成示例', kernel['content'])
                doc = json.loads(receipt['content'])
                self.assertTrue(doc['demo'])
                self.assertEqual(doc['tool']['code'], run['code'])
                self.assertEqual(len(doc['tool']['outputs']), detail['output_count'])
                self.assertEqual(doc['model_calls'], detail['model_calls'])
            endpoint = '/api/workers/DE-01/run'
            request = {'request_id': str(uuid.uuid4())}
            self.assertEqual(c.post(endpoint, json=request).status_code, 503)
            other = auth.make_user_token(tenant_id=999, user_id=999, role='Admin', slug='other')
            self.assertEqual(c.get('/api/workers/runs', headers={'Authorization': 'Bearer '+other})
                             .json()['runs'], [])
            for override in [{'HERMES_DEMO_FIVE': '0'}, {'HERMES_FAKE_LLM': '0'},
                             {'WORKER_BRIDGE_URL': 'http://bridge.test', 'WORKER_BRIDGE_TOKEN': 'test'}]:
                with patch.dict(os.environ, override):
                    self.assertEqual(c.get('/api/workers/runs').json()['runs'], [])
                    if 'WORKER_BRIDGE_URL' in override:
                        self.assertEqual(c.post(endpoint, json=request).status_code, 409)
            dispatch.assert_not_called()
            self.assertEqual(snapshot(), before)

    def test_seed_org_and_unavailable_snapshot(self):
        with TestClient(app) as c:
            self.assertEqual(c.get('/api/auth/me').json()['tenant']['name'],'凤凰科技')
            cards=c.get('/api/agents').json()['agents']
            self.assertEqual(len([a for a in cards if a['runtime']=='deepseek-harness']),5)
            from backend.demo_five import seed_demo
            seed_demo()
            self.assertEqual(len(c.get('/api/agents').json()['agents']),len(cards))
            stats=c.get('/api/skills/stats').json()
            self.assertEqual(stats['dsh_counts_status'],'snapshot')
            self.assertEqual(stats['dsh_sources']['today']['live'],0)
            path=os.path.join(db.DATA_DIR,'dsh-five-counts.json')
            original=Path(path).read_text()
            try:
                for invalid in [None,'{broken']:
                    if invalid is None:os.unlink(path)
                    else:Path(path).write_text(invalid)
                    self.assertEqual(c.get('/api/skills/stats').json()['dsh_counts_status'],'unavailable')
            finally:Path(path).write_text(original)

    def test_strict_auth_blocks_guest_and_registration(self):
        with patch.dict(os.environ,{'HERMES_REQUIRE_AUTH':'1'}),TestClient(app) as c:
            self.assertEqual(c.get('/api/agents').status_code,401)
            self.assertEqual(c.get('/api/agents',headers={'Authorization':'Bearer invalid'}).status_code,401)
            self.assertEqual(c.post('/api/auth/register-tenant',json={}).status_code,401)
            ctx=auth._default_ctx()
            token=auth.make_user_token(tenant_id=ctx.tenant_id,user_id=ctx.user_id,role='Admin',slug=ctx.tenant_slug)
            self.assertEqual(c.get('/api/agents',headers={'Authorization':'Bearer '+token}).status_code,200)
            outsider=auth.make_user_token(tenant_id=999,user_id=999,role='Admin',slug='outsider')
            self.assertEqual(c.post('/api/auth/register-tenant',json={},headers={'Authorization':'Bearer '+outsider}).status_code,403)


if __name__=='__main__':unittest.main(verbosity=2)
