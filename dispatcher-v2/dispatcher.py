"""Local read-only editorial development dispatcher. Python 3.10+, stdlib only."""
import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import zipfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = 'jerryrobbins630-hub/usinsk-ai-editorial'
API = 'https://api.github.com/repos/' + REPO
LOCAL = 'http://127.0.0.1:11434'
ROOT = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'UsinskDispatcher'
CABINET = Path(r'C:\usinsk_ai_editorial_mvp')
MODELS = ('qwen3-8k:latest', 'qwen3:4b-instruct-2507-q4_K_M', 'qwen3:8b')
ROUTES = {1: 'Qwen', 2: 'VS Code', 3: 'OpenClaude'}
MARK = 'int205-local-v2'
MAX_REPORT_CHARS = 42000
SECRET_PATTERNS = (
    (re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----', re.S), '[REDACTED PRIVATE KEY]'),
    (re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{15,})\b'), '[REDACTED TOKEN]'),
    (re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b'), '[REDACTED AWS KEY]'),
    (re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b'), '[REDACTED JWT]'),
    (re.compile(r'(?i)\b(https?://[^/\s:@]+:)[^@\s/]+(@)'), r'\1[REDACTED]\2'),
    (re.compile(r'\bAIza[0-9A-Za-z_-]{30,}\b'), '[REDACTED API KEY]'),
    (re.compile(r'\bsk-(?:live|test)-[A-Za-z0-9]{12,}\b|\bsk-[A-Za-z0-9_-]{20,}\b'), '[REDACTED API KEY]'),
    (re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}'), 'Bearer [REDACTED]'),
    (re.compile(r'''(?im)(["']?\b(?:authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|token|client[_-]?secret|password|passwd|secret(?:[_-]?key)?|private[_-]?key|gh[_-]?token|aws_secret_access_key|cookie|session)\b["']?\s*[:=]\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)'''), r'\1[REDACTED]'),
)

def safe_report(value):
    if not isinstance(value, str):
        raise Blocked('REPORT_NOT_TEXT')
    text = value.replace('\x00', '')
    redactions = 0
    for pattern, replacement in SECRET_PATTERNS:
        text, count = pattern.subn(replacement, text)
        redactions += count
    # Prevent model/file content from forging the dispatcher's hidden idempotency marker.
    text = text.replace('<!--', '&lt;!--').replace('-->', '--&gt;').replace(MARK, '[dispatcher-marker]')
    truncated = len(text) > MAX_REPORT_CHARS
    if truncated:
        text = text[:MAX_REPORT_CHARS] + '\n\n[Отчёт сокращён до безопасного лимита передачи. Полная версия сохранена локально.]'
    return text, redactions, truncated

class Blocked(Exception): pass
class Retry(Exception): pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Blocked('HTTP_REDIRECT')

def request(url, data=None, token=None, timeout=20):
    headers = {'User-Agent':'UsinskDispatcher/2', 'Accept':'application/json'}
    if token:
        if not url.startswith(API + '/'):
            raise Blocked('UNAPPROVED_GITHUB_URL')
        headers['Authorization'] = 'Bearer ' + token
        headers['X-GitHub-Api-Version'] = '2022-11-28'
    elif not url.startswith(LOCAL + '/'):
        raise Blocked('UNAPPROVED_LOCAL_URL')
    body = None if data is None else json.dumps(data, ensure_ascii=False).encode('utf-8')
    if body is not None: headers['Content-Type'] = 'application/json'
    # No proxy for local Ollama; no redirects for either authenticated request.
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}) if token is None else urllib.request.ProxyHandler())
    try:
        with opener.open(urllib.request.Request(url, body, headers), timeout=timeout) as res:
            return json.loads(res.read(4_000_001))
    except urllib.error.HTTPError as e:
        if e.code in (401,403,404): raise Blocked('HTTP_' + str(e.code)) from None
        raise Retry('HTTP_' + str(e.code)) from None
    except (OSError, ValueError): raise Retry('NETWORK_OR_JSON') from None

def executable(name):
    p = shutil.which(name)
    if p: return p
    if os.name == 'nt':
        local = Path(os.environ.get('LOCALAPPDATA',''))
        candidates = {'ollama': [local/'Programs/Ollama/ollama.exe'],
                      'gh': [Path(os.environ.get('ProgramFiles','C:/Program Files'))/'GitHub CLI/gh.exe'],
                      'git': [Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Git/cmd/git.exe']}
        for c in candidates.get(name,[]):
            if c.is_file(): return str(c)
    return None

def auth():
    for k in ('GH_TOKEN','GITHUB_TOKEN'):
        if os.environ.get(k): return os.environ[k]
    gh = executable('gh')
    if gh:
        try:
            p = subprocess.run([gh,'auth','token','--hostname','github.com'],capture_output=True,text=True,timeout=15,check=True)
            if p.stdout.strip(): return p.stdout.strip()
        except (OSError,subprocess.SubprocessError): pass
    # Existing Git Credential Manager credentials only; never prompt or persist a token.
    git = executable('git')
    if git:
        try:
            p = subprocess.run([git,'credential','fill'],input='protocol=https\nhost=github.com\n\n',capture_output=True,text=True,timeout=15,check=True,env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'Never'})
            for line in p.stdout.splitlines():
                if line.startswith('password=') and line[9:]: return line[9:]
        except (OSError,subprocess.SubprocessError): pass
    raise Blocked('GITHUB_AUTH_REQUIRED')

class GitHub:
    def __init__(self,token): self.token=token
    def call(self,path,data=None): return request(API+path,data,self.token)
    def issues(self):
        out=[]
        for page in range(1,11):
            batch=self.call(f'/issues?state=open&per_page=100&page={page}')
            out.extend(x for x in batch if 'pull_request' not in x)
            if len(batch)<100: return out
        raise Blocked('QUEUE_TOO_LARGE')
    def post(self,n,marker,message):
        # Search all comments before posting. Avoid duplicates after lost acknowledgements.
        for page in range(1,21):
            comments=self.call(f'/issues/{n}/comments?per_page=100&page={page}')
            if any(marker in c.get('body','') for c in comments): return
            if len(comments)<100: break
        else: raise Blocked('COMMENTS_TOO_MANY')
        self.call(f'/issues/{n}/comments',{'body':marker+'\n'+message})

def route(issue):
    n=issue.get('number'); title=issue.get('title','')
    m=re.match(r'^INT-(\d+)\s*\|\s*(Qwen|VS Code|OpenClaude|OpenCode):',title)
    if not m: return None
    a=m[2]; a='OpenClaude' if a=='OpenCode' else a
    # Initial known tasks only. New tasks need a reviewed local adapter/scope.
    if ROUTES.get(n)==a and int(m[1])==200+n: return a
    labels={x.get('name') for x in issue.get('labels',[]) if isinstance(x,dict)}
    # Future read-only Qwen tasks require explicit coordinator approval.
    if a=='Qwen' and 'dispatch-ready' in labels: return a
    return None

def sha(data): return hashlib.sha256(data).hexdigest()
def connect(path):
    db=sqlite3.connect(path,timeout=10)
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE IF NOT EXISTS jobs (number INTEGER PRIMARY KEY, status TEXT, attempts INTEGER, next_at REAL, message TEXT)')
    return db

def save(db,n,status,attempts=0,next_at=0,message=''):
    with db: db.execute('INSERT OR REPLACE INTO jobs VALUES (?,?,?,?,?)',(n,status,attempts,next_at,message))

def inventory(path):
    # File names/counts only; no .env, database, configuration values, or secrets.
    if not path.is_dir(): raise Blocked('CABINET_NOT_FOUND')
    counts={}; total=0
    for base,dirs,files in os.walk(path,followlinks=False):
        dirs[:]=[d for d in dirs if not d.startswith('.') and d.lower() not in {'data','backup','backups','venv','node_modules','__pycache__','logs','secrets','archive'} and not (Path(base)/d).is_symlink()]
        for f in files:
            ext=Path(f).suffix.lower()
            if ext in {'.py','.html','.js','.css','.md','.json'}:
                total+=1; counts[ext]=counts.get(ext,0)+1
    return {'source_file_counts':counts,'total':total}

def diagnostic():
    facts=inventory(CABINET)
    facts['tools']={x: bool(executable(x)) for x in ('git','gh','code','qwen','opencode','openclaude','ollama')}
    with socket.socket() as s:
        s.settimeout(1); facts['cabinet_port_8765_listening']=s.connect_ex(('127.0.0.1',8765))==0
    try: facts['ollama_available']=bool(request(LOCAL+'/api/tags').get('models'))
    except (Blocked,Retry): facts['ollama_available']=False
    return 'PARTIAL', facts, 'Локальная диагностика Python (не агент VS Code). БД, маршруты и версии не проверены.'

def local_model():
    try: tags=request(LOCAL+'/api/tags').get('models',[])
    except Retry:
        exe=executable('ollama')
        if not exe: raise Blocked('OLLAMA_NOT_AVAILABLE') from None
        # Start an installed local server only; no installation, model downloads or cloud login.
        subprocess.Popen([exe,'serve'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            env={**os.environ,'OLLAMA_HOST':'127.0.0.1:11434','OLLAMA_NO_CLOUD':'1'},
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        for _ in range(10):
            time.sleep(2)
            try: tags=request(LOCAL+'/api/tags').get('models',[]); break
            except Retry: pass
        else: raise Retry('OLLAMA_START_NOT_READY')

    for name in MODELS:
        for m in tags:
            if m.get('name')!=name: continue
            if m.get('remote_host') or m.get('remote_model') or not m.get('size',0): continue
            info=request(LOCAL+'/api/show',{'model':name})
            if info.get('remote_host') or info.get('remote_model'): continue
            return name
    raise Blocked('LOCAL_QWEN_NOT_INSTALLED')

def archive_summary():
    names=('usinsk_033_Kimi_code_only.zip','PIL11_0.1.42_cumulative_candidate.zip')
    roots=(Path(__file__).parent,Path.home()/'Downloads',Path.home()/'Desktop',Path.home()/'Documents')
    results={}
    for name in names:
        f=next((p/name for p in roots if (p/name).is_file()),None)
        if f is None: continue
        try:
            with zipfile.ZipFile(f) as z:
                entries=[x for x in z.infolist() if not x.is_dir() and Path(x.filename).suffix.lower() in {'.py','.html','.js','.css'} and not any(t.lower() in {'data','backup','backups','secrets','venv','__pycache__'} for t in Path(x.filename).parts)]
                results[name]={'source_files':len(entries),'total_bytes':sum(x.file_size for x in entries)}
        except (OSError,zipfile.BadZipFile): continue
    return results

def qwen_probe(issue=None):
    model=local_model()
    if issue is None:
        token='USINSK_INT205_READY'
        r=request(LOCAL+'/api/generate',{'model':model,'prompt':'Return exactly this identifier, nothing else: '+token,'stream':False,'options':{'num_predict':48,'temperature':0}},timeout=300)
        if not r.get('done') or token not in r.get('response',''): raise Retry('QWEN_PROBE_NO_CONFIRMATION')
        return 'CONNECTED',{'model':model,'probe_confirmed':True},'Local smoke test'
    facts={'archive_summary':archive_summary()}
    try: facts['cabinet_inventory']=inventory(CABINET)
    except Blocked: facts['cabinet_inventory']='not found'
    # No file contents, credentials or commands. Qwen receives the actual queue entry.
    prompt=('Ты выполняешь ограниченный диагностический анализ. Используй только приведённые факты; не выдумывай файлы, функции, маршруты или результаты тестов. '
            'Если данных мало, явно скажи, что поручение выполнено частично. Не генерируй команды. Ответь по-русски.\n'
            +json.dumps({'task':str(issue.get('title',''))[:300], 'body':str(issue.get('body',''))[:3000],'facts':facts},ensure_ascii=False))
    r=request(LOCAL+'/api/generate',{'model':model,'prompt':prompt,'stream':False,'options':{'num_predict':400,'temperature':0,'num_ctx':8192}},timeout=300)
    answer=r.get('response','')
    if not r.get('done') or not isinstance(answer,str) or not answer.strip(): raise Retry('QWEN_EMPTY_RESULT')
    root=ROOT/'reports';root.mkdir(parents=True,exist_ok=True)
    raw=answer.encode('utf-8'); f=root/f"issue-{issue['number']}-Qwen.txt"
    tmp=f.with_suffix('.tmp');tmp.write_bytes(raw);tmp.replace(f)
    safe, redactions, truncated = safe_report(answer)
    facts.update({'model':model,'model_response_sha256':sha(raw),'response_bytes':len(raw),
                  'local_report':f.name,'report_chars':len(safe),
                  'report_redactions':redactions,'report_truncated':truncated,
                  'report_text':safe})
    note = 'Qwen через локальный Ollama получила поручение и сформировала ответ; текст отчёта возвращается в issue. Полная проверка кода и приёмка не выполнены.'
    if redactions: note += ' Возможные секреты замаскированы перед отправкой.'
    if truncated: note += ' Отчёт сокращён; полная версия остаётся локально.'
    return 'PARTIAL', facts, note

def opencode_evidence():
    # Existing INT-203 result can be returned, but the dispatcher does not launch OpenCode.
    candidates=(Path.home()/'Documents'/'Проект по умолчанию'/'INT-203.md', ROOT/'reports'/'INT-203.md')
    for f in candidates:
        if f.is_file() and not f.is_symlink() and f.stat().st_size<=2_000_000:
            raw=f.read_bytes()
            if not raw.strip(): continue
            try:
                report = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                raise Blocked('REPORT_NOT_UTF8') from None
            safe, redactions, truncated = safe_report(report)
            facts = {'report_sha256':sha(raw),'report_bytes':len(raw),'report_name':f.name,
                     'report_chars':len(safe),'report_redactions':redactions,
                     'report_truncated':truncated,'report_text':safe}
            note = 'Найден локальный отчёт INT-203; содержимое возвращается в issue после маскирования известных форматов секретов. Автоматический запуск OpenCode всё ещё не подтверждён.'
            if redactions: note += ' Возможные секреты замаскированы.'
            if truncated: note += ' Отчёт сокращён; полная версия остаётся локально.'
            return 'EVIDENCE_FOUND', facts, note
    raise Blocked('OPENCODE_FREE_ADAPTER_NOT_VERIFIED')

def execute(a, issue=None):
    if a=='Qwen': return qwen_probe(issue)
    if a=='VS Code': return diagnostic()
    return opencode_evidence()

def tick(db,api,runner=execute,clock=time.time):
    for issue in api.issues():
        a=route(issue)
        if a is None: continue
        n=issue['number']; row=db.execute('SELECT * FROM jobs WHERE number=?',(n,)).fetchone()
        if row and row['status']=='reported': continue
        if row and row['status']=='running':
            # Only idempotent read-only probes are retried; max 3 executions.
            save(db,n,'retry',row['attempts'],0,'INTERRUPTED'); row=db.execute('SELECT * FROM jobs WHERE number=?',(n,)).fetchone()
        if row and row['status']=='pending_report':
            attempts=row['attempts']; message=row['message']
        else:
            if row and row['next_at']>clock(): continue
            attempts=(row['attempts'] if row else 0)+1
            if attempts>3: continue
            save(db,n,'running',attempts)
            try:
                status,facts,note=runner(a,issue)
                facts = dict(facts)
                report_text = facts.pop('report_text', None)
                message=f'{status}: {note}\n\n'+json.dumps(facts,ensure_ascii=False,sort_keys=True)
                if report_text:
                    message += '\n\n---\n\n### Локальный отчёт\n\n' + report_text
            except (Blocked,Retry) as e:
                message='BLOCKED: '+str(e)
                if attempts<3 and str(e)!='OPENCODE_FREE_ADAPTER_NOT_VERIFIED':
                    save(db,n,'retry',attempts,clock()+900,message)
                    # Publish blockers once per attempt; no false completion.
                    api.post(n,f'<!-- {MARK}:{n}:attempt-{attempts} -->',message)
                    continue
            save(db,n,'pending_report',attempts,0,message)
        api.post(n,f'<!-- {MARK}:{n}:final -->',message)
        save(db,n,'reported',attempts,0,message)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--once',action='store_true'); ap.add_argument('--reset',action='store_true'); ap.add_argument('--scheduled',action='store_true'); args=ap.parse_args()
    ROOT.mkdir(parents=True,exist_ok=True)
    if args.scheduled:
        log=ROOT/'dispatcher.log'
        if log.exists() and log.stat().st_size>1_000_000: log.replace(ROOT/'dispatcher.previous.log')
        stream=log.open('a',encoding='utf-8'); sys.stdout=stream; sys.stderr=stream
    # Exclusive local socket prevents two active dispatchers, released after crash.
    with socket.socket() as lock:
        try:
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'): lock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            lock.bind(('127.0.0.1',18765)); lock.listen(1)
        except OSError: print('Dispatcher already running or port occupied'); return 2
        db=connect(ROOT/'state.sqlite3')
        if args.reset:
            with db: db.execute("DELETE FROM jobs WHERE status='reported' AND message LIKE 'BLOCKED:%'")
        while True:
            try:
                api=GitHub(auth()); tick(db,api)
                print(time.strftime('%Y-%m-%d %H:%M:%S'), 'queue checked',flush=True)
            except (Blocked,Retry) as e: print('BLOCKED:',str(e),flush=True)
            except Exception as e: print('ERROR:',type(e).__name__,flush=True)
            if args.once: break
            time.sleep(900)
        db.close()
    return 0
if __name__=='__main__': sys.exit(main())
