"""Scripted /v1/messages so the real Claude Code CLI can be exercised without a model."""
import json,sys,itertools
from http.server import *
from socketserver import ThreadingTCPServer
FINAL='''Il biglietto già validato ora viene rifiutato con **409**.

- `validate_ticket` solleva `TicketAlreadyValidated`
- la view risponde 409

```commit
fix(validations): prevent double ticket validation
CHANGE: Return 409 when the ticket has already been validated.
```'''
ids=itertools.count(1)
def script(b):
    ms=b['messages']; tools={t['name'] for t in b.get('tools',[])}
    text=json.dumps(ms[0]); cwd=None
    if not tools: return [{'type':'text','text':'ok'}]
    if 'SUBTASK' in text and 'Impedisci la doppia' not in text: return [{'type':'text','text':'Il secondo passaggio viene accettato: manca il controllo.'}]
    if 'independent reviewer' in json.dumps(b): return [{'type':'text','text':'Ecco.\n```review\n[{"path":"validations/services.py","line":10,"body":"Controllo e append non sono atomici: due richieste insieme passano entrambe. Serve un lock sulla riga."}]\n```'}]
    n=sum(1 for m in ms if m['role']=='assistant')
    import re
    cwd=re.search(r'(/tmp/[^\s"\\<`/]+/(?:data/)?worktrees/[^\s"\\<`]+)',json.dumps(b)).group(1).rstrip('.')
    agent='Agent' if 'Agent' in tools else 'Task'
    U=lambda name,**i:{'type':'tool_use','id':f'toolu_{next(ids):04}','name':name,'input':i}
    S=cwd+'/validations/services.py';V=cwd+'/validations/views.py'
    steps=[
     [{'type':'text','text':'Parto riproducendo il problema, poi correggo.'},U(agent,description='Riproduce la doppia validazione',prompt='SUBTASK riproduci',subagent_type='tester',run_in_background=False)],
     [U('Bash',command='make deploy-staging',description='Deploy the branch to staging')],
     [U('Read',file_path=S),U('Read',file_path=V)],
     [U('Edit',file_path=S,old_string='def validate_ticket',new_string='class TicketAlreadyValidated(Exception):\n    """Raised when a ticket has already been validated."""\n\n\ndef validate_ticket'),
      U('Edit',file_path=S,old_string='    ticket.validations.append',new_string='    if ticket.validations:\n        raise TicketAlreadyValidated(ticket.code)\n    ticket.validations.append'),
      U('Edit',file_path=V,old_string='import validate_ticket',new_string='import TicketAlreadyValidated, validate_ticket'),
      U('Edit',file_path=V,old_string='        count = validate_ticket(TICKETS[code], "VAL-07")\n',new_string='        try:\n            count = validate_ticket(TICKETS[code], "VAL-07")\n        except TicketAlreadyValidated:\n            return JsonResponse({"code": "already_validated"}, status=409)\n')],
     [{'type':'text','text':FINAL}]]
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
ThreadingTCPServer(('127.0.0.1',1298),H).serve_forever()
