"""Replay the AI-NovelFlow audio task error-binding check from a local Git clone.

The fixture follows ComfyUI's March 2, 2026 event shape. It includes two
[event, data] entries in a completed error status. The extracted code executes
only the relevant error branch. SQLite runs entirely in memory.

Upstream execution event source:
https://github.com/Comfy-Org/ComfyUI/blob/0bfb936ab46377d1d5faf8c46ff19d0c6f91a04e/execution.py
Upstream persistence of status events:
https://github.com/Comfy-Org/ComfyUI/blob/1080bd442a7509d29bfe0b29cac9222de406c994/main.py
"""
import argparse
import ast
import sqlite3
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('clone', help='Local AI-NovelFlow checkout or bare clone')
repo = parser.parse_args().clone
path='backend/app/services/comfyui/client.py'
old='9929bef0a9acb12fbddcc34ba6bbac021066bded'
fix='197000bd5438f846f3228108803a685178c0de0d'
def read(rev,path):
    return subprocess.check_output(('git','-C',repo,'-c','gc.auto=0','show',f'{rev}:{path}')).decode('utf-8')
def method(rev):
    module=ast.parse(read(rev,path))
    fn=next(n for n in ast.walk(module) if isinstance(n,ast.AsyncFunctionDef) and n.name=='wait_for_audio_result')
    condition=next(n for n in ast.walk(fn) if isinstance(n,ast.If) and isinstance(n.test,ast.Compare) and '"error"' in ast.unparse(n.test).replace("'",'"'))
    code=ast.parse('def parse_status(status):\n'+''.join('    '+line+'\n' for line in ast.unparse(condition).splitlines()))
    ns={}
    exec(compile(code,f'{rev}:{path}','exec'),ns)
    return ns['parse_status']
real_shape={'status_str':'error','completed':False,'messages':[['execution_start',{'prompt_id':'fixture','timestamp':0}],['execution_error',{'prompt_id':'fixture','exception_message':'Test failure'}]]}
origin=method(old)(real_shape)
fix_parent=method(fix+'^1')(real_shape)
corrected=method(fix)(real_shape)
assert origin==fix_parent
assert not origin['success'] and isinstance(origin['message'],dict)
assert not corrected['success'] and isinstance(corrected['message'],str)
assert 'task.error_message = result.get("message"' in read(old,'backend/app/services/shot_audio_service.py')
assert 'error_message = Column(Text' in read(old,'backend/app/models/task.py')
assert 'sqlite:///./novelflow.db' in read(old,'backend/app/core/config.py')
with sqlite3.connect(':memory:') as conn:
    conn.execute('create table tasks(error_message text)')
    try:
        conn.execute('insert into tasks values (?)',(origin['message'],))
    except sqlite3.ProgrammingError as e:
        print('Anchor database bind:',e)
    else:
        raise AssertionError('Expected a dict-to-text bind failure')
    conn.execute('insert into tasks values (?)',(corrected['message'],))
    msg,=conn.execute('select error_message from tasks').fetchone()
    assert msg==corrected['message']
    print('Fix stores the normalized message as TEXT.')

