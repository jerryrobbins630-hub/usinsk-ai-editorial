"""One-click Windows install. Same-user task; no admin, no dependencies."""
import os
import shutil
import subprocess
import sys
from pathlib import Path
import dispatcher

TASK='UsinskDispatcher_INT205'

def main():
    if os.name!='nt': print('Windows only');return 2
    src=Path(__file__).resolve().parent
    print('Checking package...',flush=True)
    p=subprocess.run([sys.executable,'-m','unittest','discover','-s',str(src),'-p','test_*.py','-v'],cwd=src)
    if p.returncode: return p.returncode
    root=dispatcher.ROOT;root.mkdir(parents=True,exist_ok=True)
    for name in ('dispatcher.py','README.txt'):
        target=root/name; tmp=target.with_suffix('.new');shutil.copyfile(src/name,tmp);tmp.replace(target)
    action=subprocess.list2cmdline([sys.executable,str(root/'dispatcher.py'),'--once','--scheduled'])
    result=subprocess.run(['schtasks.exe','/Create','/TN',TASK,'/TR',action,'/SC','MINUTE','/MO','15','/IT','/F'],capture_output=True,text=True,errors='replace')
    if result.returncode:
        print('Task Scheduler installation failed. Starting foreground dispatcher instead. Leave this window open.',flush=True)
        return subprocess.call([sys.executable,str(root/'dispatcher.py')])
    print('Task installed: '+TASK,flush=True)
    print('First queue check is running. Future checks every 15 minutes while logged in.',flush=True)
    # Immediate check uses the same user's existing GitHub credentials.
    result=subprocess.call([sys.executable,str(root/'dispatcher.py'),'--once'])
    print('Log directory: '+str(root),flush=True)
    return result
if __name__=='__main__':sys.exit(main())
