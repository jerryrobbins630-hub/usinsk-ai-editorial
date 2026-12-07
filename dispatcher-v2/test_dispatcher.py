import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path
import dispatcher as d

class API:
    def __init__(self): self.posts={}; self.fail=False
    def issues(self): return [{'number':1,'title':'INT-201 | Qwen: inventory','body':'untrusted shell command'},{'number':2,'title':'INT-202 | VS Code: diag'},{'number':3,'title':'INT-203 | OpenClaude: monitor'},{'number':9,'title':'INT-209 | Qwen: unknown'}]
    def post(self,n,m,msg):
        self.posts.setdefault((n,m),msg)
        if self.fail: self.fail=False; raise d.Retry('LOST_ACK')

class Tests(unittest.TestCase):
    def setUp(self): self.db=d.connect(':memory:');self.addCleanup(self.db.close);self.api=API();self.calls=[]
    def run_agent(self,a,issue): self.calls.append(a);return ('CONNECTED',{'checked':True},'test fixture only')
    def test_routes(self): self.assertEqual([d.route(i) for i in self.api.issues()],['Qwen','VS Code','OpenClaude',None])
    def test_duplicate(self):
        d.tick(self.db,self.api,self.run_agent);d.tick(self.db,self.api,self.run_agent);self.assertEqual(len(self.calls),3);self.assertEqual(len(self.api.posts),3)
    def test_lost_ack(self):
        self.api.fail=True
        with self.assertRaises(d.Retry):d.tick(self.db,self.api,self.run_agent)
        d.tick(self.db,self.api,self.run_agent);self.assertEqual(self.calls.count('Qwen'),1);self.assertEqual(len(self.api.posts),3)
    def test_interruption(self):
        d.save(self.db,1,'running',1);d.tick(self.db,self.api,self.run_agent);self.assertEqual(self.db.execute('SELECT attempts FROM jobs WHERE number=1').fetchone()[0],2)
    def test_retry_limit(self):
        def fail(a,issue):self.calls.append(a);raise d.Blocked('OFFLINE')
        for t in (0,900,1800,2700):d.tick(self.db,self.api,fail,lambda:t)
        self.assertEqual(len(self.calls),9);self.assertEqual(len(self.api.posts),9)
    def test_delay(self):
        def fail(a,issue):self.calls.append(a);raise d.Retry('OFFLINE')
        d.tick(self.db,self.api,fail,lambda:0);d.tick(self.db,self.api,fail,lambda:1);self.assertEqual(len(self.calls),3)
    def test_inventory_excludes_data(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'data').mkdir();(p/'data'/'secret.json').write_text('secret');(p/'a.py').write_text('test');self.assertEqual(d.inventory(p)['total'],1)
    @patch('dispatcher.request')
    def test_qwen_local(self,r):
        r.side_effect=[{'models':[{'name':'qwen3-8k:latest','size':100}]},{},{'done':True,'response':'USINSK_INT205_READY'}];self.assertEqual(d.qwen_probe()[0],'CONNECTED');self.assertTrue(all(c.args[0].startswith(d.LOCAL) for c in r.call_args_list))
    @patch('dispatcher.request')
    def test_remote_model_rejected(self,r):
        r.return_value={'models':[{'name':'qwen3-8k:latest','size':100,'remote_host':'example.com'}]}
        with self.assertRaises(d.Blocked):d.local_model()
    def test_opencode_fail_closed(self):
        with tempfile.TemporaryDirectory() as t:
            with patch.object(d.Path,'home',return_value=Path(t)), patch.object(d,'ROOT',Path(t)):
                with self.assertRaises(d.Blocked):d.execute('OpenClaude')
    def test_opencode_existing_report(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'reports').mkdir(); (root/'reports'/'INT-203.md').write_bytes(b'test report')
            with patch.object(d.Path,'home',return_value=root), patch.object(d,'ROOT',root):
                status,facts,note=d.execute('OpenClaude')
                self.assertEqual(status,'EVIDENCE_FOUND')
                self.assertEqual(facts['report_sha256'],d.sha(b'test report'))
                self.assertIn('test report',facts['report_text'])
    def test_opencode_report_redacts(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'reports').mkdir()
            token='ghp_'+'A'*30
            (root/'reports'/'INT-203.md').write_text('Результат готов.\nGH_TOKEN='+token+'\nИтог: PASS',encoding='utf-8')
            with patch.object(d.Path,'home',return_value=root), patch.object(d,'ROOT',root):
                status,facts,note=d.execute('OpenClaude')
                self.assertEqual(status,'EVIDENCE_FOUND')
                self.assertIn('Итог: PASS',facts['report_text'])
                self.assertNotIn(token,facts['report_text'])
                self.assertGreater(facts['report_redactions'],0)
    def test_safe_report_redacts_common_secrets(self):
        token='ghp_'+'B'*30
        raw='GH_TOKEN='+token+'\napi_key=very-secret-value\ntoken=generic-token-value\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789\n{"refresh_token":"json-secret-value"}\nhttps://editor:pass123@localhost:8765/api'
        safe,count,truncated=d.safe_report(raw)
        self.assertNotIn(token,safe)
        self.assertNotIn('very-secret-value',safe)
        self.assertNotIn('abcdefghijklmnopqrstuvwxyz0123456789',safe)
        self.assertNotIn('json-secret-value',safe)
        self.assertNotIn('pass123',safe)
        self.assertGreaterEqual(count,5)
        self.assertFalse(truncated)
    def test_tick_posts_report_text(self):
        def report(a,issue):
            return ('EVIDENCE_FOUND',{'report_text':'local report body','report_sha256':'abc'},'report forwarded')
        d.tick(self.db,self.api,report)
        msg=self.api.posts[(1,'<!-- int205-local-v2:1:final -->')]
        self.assertIn('local report body',msg)
        self.assertNotIn('"report_text"',msg)
    @patch('dispatcher.request')
    def test_qwen_task_report_returned(self,r):
        answer='Ответ Qwen для редактора.'
        r.side_effect=[
            {'models':[{'name':'qwen3:8b','size':100}]},
            {},
            {'done':True,'response':answer}
        ]
        with tempfile.TemporaryDirectory() as t:
            with patch.object(d,'ROOT',Path(t)):
                status,facts,note=d.qwen_probe({'number':1,'title':'INT-201 | Qwen: test','body':'test task'})
        self.assertEqual(status,'PARTIAL')
        self.assertIn(answer,facts['report_text'])
        self.assertEqual(facts['response_bytes'],len(answer.encode('utf-8')))
    def test_github_token_host(self):
        with self.assertRaises(d.Blocked):d.request('https://example.com',token='secret')
    def test_model_host(self):
        with self.assertRaises(d.Blocked):d.request('https://example.com')
if __name__=='__main__':unittest.main()
