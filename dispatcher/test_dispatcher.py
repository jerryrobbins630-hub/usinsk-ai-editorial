import unittest
from unittest.mock import patch
import subprocess
import dispatcher as d

def issue(n=1,title="INT-201 | Qwen: inventory"):
    return {"number":n,"title":title,"body":"test only"}

class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.db=d.connect(":memory:")
        self.addCleanup(self.db.close)
        self.config={"Qwen":["reviewed-wrapper"]}
    def poll(self,execute=True,items=None):
        return d.poll(self.db,self.config,execute,lambda:items or [issue()])
    def test_route(self):
        self.assertEqual(d.agent(issue()),"Qwen")
        self.assertEqual(d.agent(issue(title="INT-202 | VS Code: test")),"VS Code")
        self.assertIsNone(d.agent(issue(title="INT-204 | ChatGPT: test")))
    @patch("dispatcher.subprocess.run")
    def test_dry_run(self,run):
        self.assertEqual(self.poll(False),[(1,"dry-run")])
        run.assert_not_called()
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)
    @patch("dispatcher.subprocess.run")
    def test_unconfigured(self,run):
        self.config={}
        self.assertEqual(self.poll(),[(1,"blocked: adapter not configured")])
        run.assert_not_called()
    @patch("dispatcher.subprocess.run")
    def test_no_duplicate(self,run):
        run.return_value.returncode=0
        self.poll()
        self.assertEqual(self.poll(),[(1,"already claimed")])
        self.assertEqual(run.call_count,1)
        self.assertFalse(run.call_args.kwargs["shell"])
    @patch("dispatcher.subprocess.run")
    def test_failure(self,run):
        run.return_value.returncode=1
        self.poll()
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0],"report_pending_failed")
    @patch("dispatcher.subprocess.run",side_effect=subprocess.TimeoutExpired("wrapper",1))
    def test_timeout(self,run):
        self.poll()
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0],"report_pending_failed")
    @patch("dispatcher.gh")
    def test_report_recovery(self,gh):
        d.claim(self.db,1)
        d.state(self.db,1,"report_pending_ok")
        gh.side_effect=['{}',OSError("network")]
        with self.assertRaises(OSError): d.report(self.db)
        gh.side_effect=None
        gh.return_value="<!-- dispatcher-int205-v1:1:report_pending_ok -->"
        d.report(self.db)
        self.assertEqual(self.db.execute("SELECT state FROM jobs").fetchone()[0],"reported_ok")
if __name__=="__main__": unittest.main()
