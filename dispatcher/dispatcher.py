"""INT-205: safe local queue dispatcher. Python 3.10+, gh CLI.
No shell execution; no automatic activation of unverified agents.
"""
import argparse
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path

REPO = "jerryrobbins630-hub/usinsk-ai-editorial"
AGENTS = {"Qwen", "VS Code", "OpenClaude"}
MARK = "dispatcher-int205-v1"
def gh(*args):
    p = subprocess.run(["gh", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60, check=True)
    return p.stdout
def queue():
    return json.loads(gh("issue", "list", "-R", REPO, "--state", "open",
                         "--limit", "200", "--json", "number,title,body"))
def agent(issue):
    m = re.match(r"^INT-\d+\s*\|\s*(Qwen|VS Code|OpenClaude):", issue["title"])
    return m.group(1) if m else None
def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0)")
    return db
def claim(db, n):
    with db:
        cur = db.execute("INSERT OR IGNORE INTO jobs(id,state,attempts) VALUES (?, 'running', 1)", (n,))
    return cur.rowcount == 1
def state(db,n,s):
    with db:
        db.execute("UPDATE jobs SET state=? WHERE id=?", (s,n))
def poll(db, config, execute=False, fetch=queue):
    result = []
    for issue in fetch():
        a = agent(issue)
        if a is None: continue
        n = issue["number"]
        cmd = config.get(a)
        if not isinstance(cmd,list) or not cmd or not all(isinstance(x,str) and x for x in cmd):
            result.append((n,"blocked: adapter not configured"))
            continue
        if not execute:
            result.append((n,"dry-run"))
            continue
        # Intentionally require a dedicated reviewed wrapper, not arbitrary commands from issue.
        if not claim(db,n):
            result.append((n,"already claimed"))
            continue
        try:
            p = subprocess.run(cmd, input=json.dumps({"number":n,"title":issue["title"],"body":issue["body"]},ensure_ascii=False),
                               text=True, encoding="utf-8", errors="replace",
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=1800, check=False, shell=False)
            # Never upload raw stdout or errors, which could contain secrets.
            s = "adapter exited successfully; deliverable requires review" if p.returncode == 0 else "adapter failed"
            state(db,n,"report_pending_ok" if p.returncode == 0 else "report_pending_failed")
            result.append((n,s))
        except (OSError,subprocess.TimeoutExpired):
            state(db,n,"report_pending_failed")
            result.append((n,"adapter unavailable or timed out"))
    return result
def report(db):
    for n,s in db.execute("SELECT id,state FROM jobs WHERE state LIKE 'report_pending_%'").fetchall():
        # A unique marker prevents duplicate comments if network acknowledgment was lost.
        marker = f"<!-- {MARK}:{n}:{s} -->"
        comments = gh("issue","view",str(n),"-R",REPO,"--json","comments")
        if marker not in comments:
            msg = "Локальный адаптер завершился с кодом 0; результат требует отдельной приёмки." if s.endswith("_ok") else "Локальный адаптер завершился ошибкой; нужна диагностика."
            gh("issue","comment",str(n),"-R",REPO,"--body",marker+"\n"+msg)
        state(db,n,"reported_ok" if s.endswith("_ok") else "reported_failed")
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--config",type=Path,required=True)
    p.add_argument("--state",type=Path,required=True)
    p.add_argument("--execute",action="store_true")
    p.add_argument("--watch",action="store_true")
    args=p.parse_args()
    config=json.loads(args.config.read_text(encoding="utf-8"))
    db=connect(args.state)
    while True:
        try:
            print(poll(db,config,args.execute),flush=True)
            if args.execute: report(db)
        except (OSError, subprocess.SubprocessError, ValueError):
            print("Queue or report unavailable; retry on next poll",flush=True)
        if not args.watch: break
        time.sleep(900)
if __name__=="__main__": main()
