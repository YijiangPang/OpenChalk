"""Check the recorded case studies. No network requests or model calls."""
import subprocess, sys, json, pathlib, os
base=pathlib.Path(__file__).parent.resolve()

def verify(path):
    env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1',PYTHONHASHSEED='101')
    out=subprocess.check_output([sys.executable,'probe.py'],cwd=path,env=env)
    expected=json.loads((path/'results.json').read_text(encoding='utf8'))
    if expected!=json.loads(out):
        raise ValueError('Recorded JSON differs for '+path.name)
    if path.name=='07_reader':
        subprocess.run([sys.executable,'reader_screens.py','--check'],cwd=path,check=True,env=env)
    print('Pass',path.name,flush=True)

if __name__=='__main__':
    dirs=sorted(base.glob('[0-9][0-9]_*'))
    for d in dirs: verify(d)
    print('Verified',len(dirs),'case studies.')
