"""AgentDiff CLI provider: frozen model pool, genuine OpenCode tools."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

try:
    from .processes import process_group_options,terminate_tree
except ImportError:
    from processes import process_group_options,terminate_tree

MODELS={'opencode/glm-5.3-flash-free',
        'bigmodel/glm-5.3','bigmodel/glm-5.3-flash','commandcode/claude-haiku-4-5-20251001'}


def read_prompt(stream):
    # Router sends UTF-8 bytes, regardless of the host's Windows console locale.
    raw=stream.buffer.read() if hasattr(stream,'buffer') else stream.read()
    return raw.decode('utf-8') if isinstance(raw,bytes) else raw


def main():
    sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    sys.stderr.reconfigure(encoding='utf-8',errors='replace')
    model=sys.argv[1]
    if model not in MODELS:raise ValueError('Only frozen benchmark model IDs allowed')
    workspace=Path.cwd().resolve()
    if os.path.normcase(str(workspace))!=os.path.normcase(os.path.realpath(os.environ.get('AGENT_TREE_EXECUTION_WORKSPACE',''))):
        raise ValueError('Explicit AgentDiff workspace required')
    output=Path(os.environ['BENCH_OUTPUT'])/'cli';output.mkdir(exist_ok=True)
    ident=uuid.uuid4().hex
    log=output/(ident+'.jsonl');meta=output/(ident+'.meta.json')
    metadata={'model':model,'workspace':str(workspace),'started':time.time()}
    meta.write_text(json.dumps(metadata),encoding='utf-8')
    config={'$schema':'https://opencode.ai/config.json','autoupdate':False,'share':'disabled','snapshot':False,'plugin':[],
        'agent':{'title':{'disable':True},'summary':{'disable':True},'compaction':{'disable':True}},
        'model':model,'small_model':model,'enabled_providers':[model.split('/')[0]],
        'permission':{'*':'deny','read':'allow','glob':'allow','grep':'allow','edit':'allow','write':'allow','external_directory':'deny',
                      'bash':{'*':'deny','python *':'allow','pytest *':'allow','rg *':'allow'}},
        'provider':{
            'opencode':{'options':{'apiKey':'{env:OPENCODE_API_KEY}'},'models':{'glm-5.3-flash-free':{'limit':{'context':131072,'output':8192}}}},
            'bigmodel':{'npm':'@ai-sdk/openai-compatible','options':{'baseURL':'https://open.bigmodel.cn/api/paas/v4','apiKey':'{env:ZAI_API_KEY}'},
                'models':{m:{'limit':{'context':131072,'output':8192},'options':{'thinking':{'type':'enabled' if m=='glm-5.3' else 'disabled'},'reasoning_effort':'low'}} for m in ['glm-5.3','glm-5.3-flash']}},
            'commandcode':{'npm':'@ai-sdk/anthropic','options':{'baseURL':'https://api.commandcode.ai/provider/v1','apiKey':'{env:COMMANDCODE_API_KEY}'},
                'models':{'claude-haiku-4-5-20251001':{'limit':{'context':200000,'output':8192}}}}}}
    env={k:v for k,v in os.environ.items() if not any(x in k.upper() for x in ['API_KEY','TOKEN','SECRET','AGENTDIFF_CONFIG','AGENT_TREE_CONFIG','AGENTDIFF_DATA','AGENT_TREE_DATA','ZAI_'])}
    key={'opencode':'OPENCODE_API_KEY','bigmodel':'ZAI_API_KEY','commandcode':'COMMANDCODE_API_KEY'}[model.split('/')[0]]
    env[key]=os.environ[key]
    env.update(OPENCODE_CONFIG_CONTENT=json.dumps(config),OPENCODE_DISABLE_AUTOUPDATE='true',PYTHONIOENCODING='utf-8')
    prompt=('The caller approved this bounded benchmark. Implement the assigned task in the current workspace. '
            'Do not spawn agents, commit, push, install packages, use network, or read outside this workspace. '
            'Do not modify smoke.py. Write actual code, run offline checks, and report facts. '
            'This is Windows; use python directly, avoid bash heredocs.\n\n'+read_prompt(sys.stdin))
    metadata['prompt_sha256']=hashlib.sha256(prompt.encode()).hexdigest()
    session=None;reason=None;returncode=1;deadline=time.monotonic()+480
    if os.environ.get('BENCH_DEADLINE'):
        deadline=min(deadline,time.monotonic()+max(0,float(os.environ['BENCH_DEADLINE'])-time.time()))
    with log.open('w',encoding='utf-8') as trace,(output/(ident+'.stderr.txt')).open('w',encoding='utf-8') as errors:
        for segment in range(2):
            argv=[os.environ['OPENCODE_BIN'],'run','--pure','--format','json','-m',model,'--dir',str(workspace)]
            if session:argv+=['--session',session]
            if time.monotonic()>=deadline:returncode=124;rows=[];break
            proc=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=errors,text=True,encoding='utf-8',env=env,**process_group_options())
            metadata.update(native_pid=proc.pid,wrapper_pid=os.getpid())
            meta.write_text(json.dumps(metadata),encoding='utf-8')
            def pump():
                for line in proc.stdout:trace.write(line);trace.flush()
            reader=threading.Thread(target=pump,daemon=True);reader.start()
            proc.stdin.write(prompt);proc.stdin.close()
            try:returncode=proc.wait(timeout=max(1,deadline-time.monotonic()))
            except subprocess.TimeoutExpired:terminate_tree(proc);returncode=124
            reader.join(timeout=5)
            rows=[]
            for line in log.read_text(encoding='utf-8').splitlines():
                try:rows.append(json.loads(line))
                except ValueError:pass
            finishes=[r.get('part',{}) for r in rows if r.get('type')=='step_finish']
            reason=finishes[-1].get('reason') if finishes else None
            if returncode or reason not in ('length','tool-calls'):break
            session=next((r.get('sessionID') for r in reversed(rows) if r.get('sessionID')),None)
            if not session or segment==1 or time.monotonic()>deadline:returncode=65;break
            prompt='Continue the SAME assigned task and existing files after the output limit. Finish implementation and offline tests; do not restart investigation.'
    metadata.update(finished=time.time(),returncode=returncode,reason=reason,segments=segment+1)
    meta.write_text(json.dumps(metadata),encoding='utf-8')
    texts=[r.get('part',{}).get('text','') for r in rows if r.get('type')=='text']
    print(texts[-1] if texts else 'No final text; see native CLI trace.')
    print('NATIVE_CLI_TRACE='+log.name)
    if returncode or any(r.get('type')=='error' for r in rows):sys.exit(returncode or 1)


if __name__=='__main__':main()
