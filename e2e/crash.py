import subprocess,time,json,os,signal
from urllib.request import *
from http.cookiejar import CookieJar
o=build_opener(HTTPCookieProcessor(CookieJar())); tok=''
def call(p,m='GET',b=None):
    global tok
    r=Request('http://localhost:8799/api/'+p,method=m,data=json.dumps(b).encode() if b is not None else None,headers={'Content-Type':'application/json','X-CSRFToken':tok})
    d=o.open(r).read(); return json.loads(d) if d else None
tok=call('auth/')['csrf']; tok=call('auth/','POST',{'username':'dev','password':'correct-horse-9'})['csrf']
pr=call('projects/','POST',{'path':'/tmp/banco-e2e/ticketing-api'}); pv=call('providers/','POST',{'name':'L','kind':'anthropic_compatible','base_url':'http://localhost:1298','model':'q'})
t=call('tasks/','POST',{'project':pr['id'],'provider':pv['id'],'prompt':'Impedisci la doppia validazione','team':['tester']})['id']
def wait(f):
    for _ in range(300):
        d=call(f'tasks/{t}/')
        if f(d): return d
        time.sleep(.1)
    raise SystemExit(('timeout',d['status'],d['error'],d['messages']))
wait(lambda d:d['approvals'])
print('waiting for approval, killing server')
# The machine may run another Banco, or have the server of an interrupted trial: this one is the one with an agent, and only its agents count.
found=lambda *what: subprocess.run(['pgrep',*what],capture_output=True,text=True).stdout.split()
pid,agents=next(((int(server),mine) for server in found('-f','daphne -b 127.0.0.1 -p 8799') if (mine:=found('-P',server,'-f','_bundled/claude'))),(0,[]))
alive=lambda: [a for a in agents if subprocess.run(['ps','-p',a],capture_output=True).returncode==0]
assert agents,'the agent of this server was not found'
os.kill(pid,9); start=time.time()
while alive() and time.time()-start<20: time.sleep(.2)
if alive(): raise SystemExit('FAIL an agent outlives its server')
print(f'the agent ended {time.time()-start:.1f} s after its server')
env=dict(os.environ,HOME='/tmp/banco-e2e-home',BANCO_HOME='/tmp/bh',BANCO_PORT='8799'); subprocess.Popen(['./banco'],cwd=__import__('pathlib').Path(__file__).parent.parent,env=env,stdout=open('/tmp/banco-e2e.log','w'),stderr=subprocess.STDOUT)
for _ in range(60):
    try: call('auth/'); break
    except Exception: time.sleep(.5)
d=wait(lambda d:d['status']=='idle' or d['approvals']); print(d['status'],[ (m['role'],m['text'][:70]) for m in d['messages']][-6:],d['approvals'])
