"""Scripted model for plans, Spec Kit and the tools of Banco."""
import json,sys,itertools
from http.server import *
from socketserver import ThreadingTCPServer
ids=itertools.count(1)
def script(b):
    ms=b['messages']; tools=[t['name'] for t in b.get('tools',[])]
    if not tools: return [{'type':'text','text':'ok'}]
    n=sum(1 for m in ms if m['role']=='assistant')
    plan='wants a plan' in json.dumps([m for m in ms if m['role']=='user' and 'tool_result' not in json.dumps(m)][-1])
    U=lambda name,**i:{'type':'tool_use','id':f'toolu_{next(ids):04}','name':name,'input':i}
    import re
    text=json.dumps(ms); cwd=re.search(r'(/tmp/bh/worktrees/[^\s"\\<`]+)',json.dumps(b)); cwd=cwd.group(1).rstrip('.') if cwd else ''
    last=[m for m in ms if m['role']=='user' and 'tool_result' not in json.dumps(m)][-1]; n=len([m for m in ms[ms.index(last):] if m['role']=='assistant'])
    if '/speckit-specify' in json.dumps(last):
        steps=[[U('Write',file_path=cwd+'/specs/001-rimborsi/spec.md',content='# Specifica: rimborsi\n\nIl cliente chiede il rimborso di un biglietto non usato.\n'),U('Write',file_path=cwd+'/.specify/feature.json',content='{"feature_directory": "specs/001-rimborsi"}')],[{'type':'text','text':'Specifica pronta.'}]]
        return steps[n] if n<len(steps) else [{'type':'text','text':'Fatto.'}]
    steps=[[U('mcp__banco__save_plan',markdown='# Piano: rimborsi\n\n## Obiettivo\n\nRimborsare i biglietti **non usati**.\n\n1. Nuovo servizio in `validations/services.py`\n2. Endpoint `POST /refunds/`\n\n```mermaid\nflowchart LR\n A[Richiesta] --> B{Usato?} -->|no| C[Rimborso]\n```\n')],[{'type':'text','text':'Piano salvato'}]] if plan else [[U('mcp__banco__record_command',command='echo prova',title='Prova')],[U('mcp__banco__http_request',method='GET',url='http://localhost:1299/v1/models',title='GET')],[{'type':'text','text':'finito'}]]
    return steps[n] if n<len(steps) else [{'type':'text','text':'Fatto.'}]
class H(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def js(self,d,c=200):
        p=json.dumps(d).encode();self.send_response(c);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(p)));self.end_headers();self.wfile.write(p)
    def do_HEAD(self): self.send_response(200);self.send_header('Content-Length','0');self.end_headers()
    def do_GET(self): self.js({'data':[{'id':'qwen3-coder-30b'},{'id':'devstral-small'}]})
    def do_POST(self):
        b=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        print(self.path,self.headers.get('Authorization'),self.headers.get('x-api-key'),b.get('model'),len(b['messages']),file=sys.stderr,flush=True)
        if 'count_tokens' in self.path: return self.js({'input_tokens':100})
        try: c=script(b)
        except Exception as e: print('ERR',repr(e),file=sys.stderr,flush=True); c=[{'type':'text','text':repr(e)}]
        stop='tool_use' if any(x['type']=='tool_use' for x in c) else 'end_turn'
        m={'id':f'msg_{next(ids)}','type':'message','role':'assistant','model':b['model'],'content':[],'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':10,'output_tokens':1}}
        if not b.get('stream'): return self.js(m|{'content':c,'stop_reason':stop})
        ev=[('message_start',{'message':m})]
        for i,x in enumerate(c):
            if x['type']=='text': ev+=[('content_block_start',{'index':i,'content_block':{'type':'text','text':''}}),('content_block_delta',{'index':i,'delta':{'type':'text_delta','text':x['text']}})]
            else: ev+=[('content_block_start',{'index':i,'content_block':x|{'input':{}}}),('content_block_delta',{'index':i,'delta':{'type':'input_json_delta','partial_json':json.dumps(x['input'])}})]
            ev.append(('content_block_stop',{'index':i}))
        ev+=[('message_delta',{'delta':{'stop_reason':stop,'stop_sequence':None},'usage':{'output_tokens':5}}),('message_stop',{})]
        p=''.join(f'event: {n}\ndata: {json.dumps({"type":n}|d)}\n\n' for n,d in ev).encode()
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(p)));self.end_headers();self.wfile.write(p)
    def log_message(s,*a):pass
ThreadingTCPServer.allow_reuse_address=True
ThreadingTCPServer(('127.0.0.1',1299),H).serve_forever()
