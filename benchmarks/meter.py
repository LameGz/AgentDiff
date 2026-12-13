"""Normalize API and native OpenCode usage without counting CLI facts twice."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


def normalize_api(usage):
    prompt=int(usage.get('prompt_tokens',usage.get('input_tokens',0)) or 0)
    completion=int(usage.get('completion_tokens',usage.get('output_tokens',0)) or 0)
    cached=int((usage.get('prompt_tokens_details') or {}).get('cached_tokens',0) or 0)
    reasoning=int((usage.get('completion_tokens_details') or {}).get('reasoning_tokens',0) or 0)
    # OpenAI completion_tokens already includes reasoning; never add it again.
    return {'input':prompt,'output':completion,'reasoning_detail':reasoning,
            'cache_read':cached,'total':prompt+completion}


def normalize_cli(tokens):
    tokens=tokens or {}
    cached=int((tokens.get('cache') or {}).get('read',0) or 0)
    written=int((tokens.get('cache') or {}).get('write',0) or 0)
    prompt=int(tokens.get('input',0) or 0)+cached+written
    output=int(tokens.get('output',0) or 0)+int(tokens.get('reasoning',0) or 0)
    return {'input':prompt,'output':output,'reasoning_detail':int(tokens.get('reasoning',0) or 0),
            'cache_read':cached,'total':prompt+output}


def summarize(rows):
    result={k:0 for k in ['input','output','total','cache_read','reasoning_detail']}
    for row in rows:
        counts=normalize_cli(row.get('usage')) if row['channel']=='cli' else normalize_api(row.get('usage') or {})
        for key in result:result[key]+=counts[key]
    result.update(calls=len(rows),jev_calls=sum(r['channel']=='jev' for r in rows),
                  usage_missing=sum(r.get('usage') is None for r in rows),
                  nonzero_reported_cost=sum(float(r.get('reported_cost') or 0) for r in rows))
    return result


class ApiMeter:
    """No credentials or generation text; preserve Jev inputs/probabilities."""
    def __init__(self,path,allowed):
        self.path=Path(path);self.allowed=set(allowed);self.lock=threading.Lock()

    def record(self,row):
        with self.lock:
            with self.path.open('a',encoding='utf-8') as fh:fh.write(json.dumps(row,ensure_ascii=False)+'\n')

    def install(self):
        original=urllib.request.urlopen
        meter=self
        class Response:
            def __init__(self,response,row):self.response,self.row=response,row;self.recorded=False
            def __enter__(self):self.response.__enter__();return self
            def __exit__(self,*args):return self.response.__exit__(*args)
            def __getattr__(self,name):return getattr(self.response,name)
            def read(self,*args,**kwargs):
                data=self.response.read(*args,**kwargs)
                if not self.recorded:
                    self.recorded=True
                    try:body=json.loads(data)
                    except (ValueError,TypeError):body={}
                    usage=body.get('usage')
                    decision={'answers':body.get('answers')} if self.row['channel']=='jev' else {}
                    meter.record({**self.row,'finished':time.time(),'status':self.response.status,
                                  'usage':usage,'reported_cost':(usage or {}).get('cost'),
                                  'finish_reason':(body.get('choices') or [{}])[0].get('finish_reason'),**decision})
                return data
        def open_(req,*args,**kwargs):
            url=getattr(req,'full_url',str(req))
            if not getattr(req,'data',None):return original(req,*args,**kwargs)
            payload=json.loads(req.data);model=payload.get('model')
            if (url,model) not in meter.allowed:
                raise RuntimeError('Endpoint/model outside frozen benchmark API profile: '+url+' '+str(model))
            row={'started':time.time(),'channel':'jev' if url.endswith('/systemone') else 'api','url':url,'model':model}
            if row['channel']=='jev':row.update(state=payload.get('state'),questions=payload.get('questions'))
            try:return Response(original(req,*args,**kwargs),row)
            except Exception as exc:
                meter.record({**row,'finished':time.time(),'status':getattr(exc,'code',None),'usage':None,'error_type':type(exc).__name__})
                raise
        urllib.request.urlopen=open_
