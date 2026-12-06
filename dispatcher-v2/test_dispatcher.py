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
    def test_github_token_host(self):
        with self.assertRaises(d.Blocked):d.request('https://example.com',token='secret')
    def test_model_host(self):
        with self.assertRaises(d.Blocked):d.request('https://example.com')
if __name__=='__main__':unittest.main()
