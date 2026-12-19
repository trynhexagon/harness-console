"""Console 0.7 regression: credential families, SSE, strict auth, synthetic seed.
No external model calls; HTTP uses httpx.MockTransport. Isolated data directory.
Run: python -m unittest backend.tests.console_v07_check -v
"""
import asyncio
import os
from pathlib import Path
import tempfile
import unittest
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
