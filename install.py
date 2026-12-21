"""Stable local copy, separate private environment. Installs code only."""
import os, sys, json, hashlib, shutil, subprocess, venv
from pathlib import Path as P
NAME='meeting-capture'
def main():
    if sys.version_info[:2] != (3,14): raise SystemExit('Use Python 3.14 for this release.')
    os.umask(0o077)
    source=P(__file__).resolve().parent
    dest=P.home()/'solnest'/'ai-employees'/NAME
    manifest={row['file']:row['digest'] for row in json.loads((source/'files.json').read_text(encoding='utf8'))}
    dest.mkdir(mode=0o700, parents=True,exist_ok=True)
    for k,digest in manifest.items():
        rel=P(k)
        if rel.is_absolute() or '..' in rel.parts: raise ValueError('Unexpected path')
        src=source/rel;target=dest/rel
        if src.is_symlink() or hashlib.sha256(src.read_bytes()).hexdigest()!=digest:raise SystemExit('File changed: '+k)
        if not target.resolve().is_relative_to(dest.resolve()):raise SystemExit('Unexpected destination')
        if target.exists() and target.read_bytes()!=src.read_bytes():raise SystemExit('Existing version preserved. Check the difference in '+k)
    for k in manifest:
        out=dest/k
        out.parent.mkdir(parents=True,exist_ok=True)
        if not out.exists():shutil.copyfile(source/k,out)
        if k.endswith('.sh'):out.chmod(0o700)
    env=dest/'.venv'
    py=env/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not py.exists():venv.create(env,with_pip=True)
    subprocess.run([str(py),'-m','pip','install','--disable-pip-version-check','--no-input','-r','requirements.lock'],cwd=dest,check=True)
    bindir=dest/'bin';bindir.mkdir(exist_ok=True)
    (bindir/'python.txt').write_text(str(py),encoding='utf8')
    launcher=bindir/'py'
    relative = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    launcher.write_bytes(('#!/bin/sh\nexec "$(dirname "$0")/../.venv/' + relative + '" "$@"\n').encode('utf-8'))
    launcher.chmod(0o700)
    subprocess.run([str(py),'-B','-m','compileall','-q','-x',r'(\.venv|__pycache__|[\\/]state[\\/])',str(dest)],check=True)
    (dest/'workspace').mkdir(exist_ok=True)
    print('Working folder:',dest)
    print('Python:',py)
    print('Installed. Sign-in and schedules have not been changed.')
if __name__=='__main__':main()
