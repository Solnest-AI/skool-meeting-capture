"""Solnest classroom releases. Python standard library. Run from an extracted release."""
from __future__ import annotations
import argparse, contextlib, hashlib, io, json, os, re, shlex, shutil, stat, subprocess, sys, tempfile, urllib.request, zipfile
from pathlib import Path as P
ROOT=P(__file__).resolve().parent
REPO='Solnest-AI/skool-meeting-capture'
TOOL='meeting-capture'
FAMILY='ai'
META='member-release.json'
SV='.solnest-release'
BASE='https://github.com/'+REPO
VERSION_PATTERN=r'v?([0-9]+)\.([0-9]+)\.([0-9]+)'
def need(ok,reason):
    if not ok:raise ValueError(reason)
def version(v):
    m=re.fullmatch(VERSION_PATTERN,v)
    need(m,'Invalid version.')
    return tuple(map(int,m.groups()))
def sha(data):return hashlib.sha256(data).hexdigest()
def safe(key):
    parts=key.split('/')
    blocked={'.git','.cursor','.venv','.cache','venv','node_modules','__pycache__',SV,
             'state','workspace','logs','handoff','output','reports','tokens','private','backups',
             'branding.json','proforma.json','connections.path','settings.json','cleaner_flags.json','turno_exempt.json',
             'token.json','tokens.json','credentials.json','secrets.json','my-instructions.md','settings.local.json','session.txt'}
    need(isinstance(key,str) and len(key)<500 and not re.search(r'[\\:\x00-\x1f]',key),'Unsafe file name.')
    for part in parts:
        k=part.casefold()
        need(part not in ('','.','..') and part==part.strip() and not part.endswith('.'),'Unsafe path.')
        need(k not in blocked and not k.endswith(('.pem','.key','.db','.sqlite3','.sqlite','.p12','.log')) and (not k.startswith('.env') or k in ('.env.example','.env.template')),'Protected file: '+key)
    return key
def target(root,k):
    safe(k)
    p=root
    for piece in k.split('/'):
        p=p/piece
        need(not p.is_symlink() and not getattr(p,'is_junction',lambda:False)(),'Linked file preserved: '+k)
    need(p.resolve().is_relative_to(root.resolve()),'Outside installation.')
    return p
def write(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data)
        if p.suffix=='.sh':os.chmod(name,0o700)
        os.replace(name,p)
    finally:P(name).unlink(missing_ok=True)
def destination():
    if FAMILY=='ai':return P.home()/'solnest'/'ai-employees'/TOOL
    if FAMILY=='email':
        # Keep the runtime path used by existing schedules. VERSION identifies the release.
        return P(os.getenv('MAIL_AGENT_HOME') or P.home()/'.solnest/email-agent').expanduser()/'releases/1.0.0'
    return P.home()/'solnest'/'str-tools'/TOOL
def manifest(raw):
    m=json.loads(raw)
    for field in ('files','backupFiles'):
        if isinstance(m.get(field),list):
            pairs=m[field];m[field]={row['path']:row['digest'] for row in pairs}
            need(len(pairs)==len(m[field]),'Duplicate manifest file.')
    need(m['repo']==REPO and m['slug']==TOOL and isinstance(m['files'],dict),'Wrong project.')
    version(m['version'])
    names=set()
    for k,v in m['files'].items():
        safe(k)
        need(k.casefold() not in names and k!=META and re.fullmatch('[a-f0-9]{64}',v),'Invalid manifest.')
        names.add(k.casefold())
    return m
def bundle(data,tag=None):
    m=manifest(data[META])
    need(set(data)==set(m['files'])|{META} and all(sha(data[k])==v for k,v in m['files'].items()),'Release is incomplete or altered.')
    need(m['version']==data['VERSION'].decode().strip() and (not tag or tag=='v'+m['version']),'Tag mismatch.')
    need('classroom.py' in data and 'scripts/solnest_autoupdate.py' in data,'Missing installer.')
    return data
def local():
    raw=(ROOT/META).read_bytes()
    return bundle({META:raw,**{k:target(ROOT,k).read_bytes() for k in manifest(raw)['files']}})
def latest():
    req=urllib.request.Request(BASE+'/releases/latest',method='HEAD',headers={'User-Agent':'Solnest classroom'})
    with urllib.request.urlopen(req,timeout=20) as resp:final=resp.geturl()
    need(final.startswith(BASE+'/releases/tag/v'),'No published release found.')
    tag=final.rsplit('/',1)[-1]
    version(tag)
    return tag
def unpack(blob,tag):
    data={};top=set()
    with zipfile.ZipFile(io.BytesIO(blob)) as arc:
        need(sum(i.file_size for i in arc.infolist())<=64000000,'Release exceeds size limit.')
        for i in arc.infolist():
            pieces=i.filename.split('/',1)
            need(len(pieces)==2 and pieces[0] not in ('','.','..') and not stat.S_ISLNK(i.external_attr>>16),'Invalid archive entry.')
            top.add(pieces[0])
            if i.is_dir():continue
            name=safe(pieces[1])
            need(name not in data,'Duplicate file.')
            data[name]=arc.read(i)
    need(len(top)==1,'Mixed archive.')
    return bundle(data,tag)
def fetch(tag):
    version(tag)
    with urllib.request.urlopen(BASE+'/archive/refs/tags/'+tag+'.zip',timeout=60) as r:
        blob=r.read(32000001)
    need(len(blob)<=32000000,'Archive too large.')
    return unpack(blob,tag)
def control(d):
    f=d/SV
    need(not f.is_symlink() and f.resolve().parent==d.resolve(),'Update folder is linked.')
    f.mkdir(mode=0o700,exist_ok=True)
    return f
@contextlib.contextmanager
def locked(d):
    f=control(d)/'updating'
    try:f.mkdir()
    except FileExistsError:raise ValueError('Update already active or interrupted. Inspect the backup before retrying.')
    try:yield
    finally:f.rmdir()
def execute(d,*args):
    subprocess.run([str(v) for v in args],cwd=d,check=True,timeout=720)
def validate(d):
    for k in manifest((d/META).read_bytes())['files']:
        if k.endswith('.py'):compile((d/k).read_bytes(),k,'exec')
def prepare(d,first=False,choice=None):
    validate(d)
    py=sys.executable
    if FAMILY=='ai':
        execute(d,py,'-B','install.py')
    elif FAMILY=='email':
        execute(d,py,'-B','setup.py')
    elif TOOL=='str-connections':
        providers=json.loads((d/'providers.json').read_bytes())
        if choice:need(choice in providers,'Select one listed provider.')
        for n in providers:
            if first and n==choice:execute(d,py,'-B','connect.py','init',n)
            if (first and n==choice) or (not first and (d/'mcp-servers'/n/'.registration').is_file()):
                execute(d,py,'-B','connect.py','prepare',n)
    elif TOOL=='listing-tools':
        active=control(d)/'selected.json'
        prev=json.loads(active.read_bytes()) if active.exists() else []
        for c in ([choice or 'architect'] if first else prev):
            need(c in ('architect','vip','optimizer'),'Choose architect, vip or optimizer.')
            if c=='vip' and not first:
                execute(d/'solnest-vip-listing-audit/scripts',shutil.which('npm') or 'npm','ci','--ignore-scripts','--no-audit','--no-fund')
            else:execute(d,py,'-B','setup_member.py',c)
            write(active,json.dumps(sorted(set(prev+[c]))).encode())
    elif first or (d/'requirements.lock').exists():
        if first:execute(d,py,'-B','setup_member.py')
        else:
            python=d/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
            execute(d,shutil.which('uv') or 'uv','pip','install','--python',python,'-r','requirements.lock')
def replace(d,files,old,keep=True):
    # Only replace unchanged distribution files. Never adopt untracked local edits.
    changed={};previous={}
    for k in sorted(set(old)|set(files)):
        path=target(d,k);current=path.read_bytes() if path.exists() else None;desired=files.get(k)
        if current==desired:continue
        if current is not None:
            need(old.get(k)==sha(current),'Local changes preserved. Review '+k)
        elif k in old and k not in files:continue
        changed[k]=desired;previous[k]=current
    if not changed:return False
    area=control(d)
    archive=area/'pending.zip'
    need(not archive.exists(),'Interrupted update. Check pending.zip before retrying.')
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        z.writestr('restore.json',json.dumps({k:sha(v) if v is not None else None for k,v in changed.items()}))
        for k,v in previous.items():
            if v is not None:z.writestr('original/'+k,v)
    done=[]
    try:
        for k,v in changed.items():
            path=target(d,k)
            need((path.read_bytes() if path.exists() else None)==previous[k],'Concurrent change: '+k)
            if v is None:path.unlink()
            else:write(path,v)
            done.append(k)
    except BaseException:
        for k in reversed(done):
            path=target(d,k)
            if previous[k] is None:path.unlink(missing_ok=True)
            else:write(path,previous[k])
        archive.unlink()
        raise
    if keep:os.replace(archive,area/'previous.zip')
    else:archive.unlink()
    return True
def undo(d):
    archive=control(d)/'previous.zip'
    with zipfile.ZipFile(archive) as z:
        hashes=json.loads(z.read('restore.json'))
        prev={}
        for k,v in hashes.items():
            p=target(d,k)
            need((sha(p.read_bytes()) if p.exists() else None)==v,'Changed since update: '+k)
            if 'original/'+k in z.namelist():prev[k]=z.read('original/'+k)
    replace(d,prev,hashes,keep=False)
    archive.unlink()
def install(d,files,choice=None):
    d.mkdir(parents=True,exist_ok=True,mode=0o700)
    with locked(d):
        adopt=manifest(files[META]).get('backupFiles',{})
        if (d/META).exists():
            raw=(d/META).read_bytes()
            current=manifest(raw)
            need(version(current['version'])<=version(manifest(files[META])['version']),'Newer version installed.')
            old={**current['files'],META:sha(raw)}
        else:
            old={k:h for k,h in adopt.items() if k in files}
        changed=replace(d,files,old)
        try:prepare(d,True,choice)
        except BaseException:
            if changed and META in old:undo(d)
            raise
        register(d)
    print('Installed:',d)
def register(d):
    need(shutil.which('bash') or os.name=='nt','Install Bash to enable the Claude Code hook.')
    prefs=P(os.environ.get('SOLNEST_CLAUDE_SETTINGS') or P.home()/'.claude/settings.json')
    store=P(os.environ.get('SOLNEST_HOME') or P.home()/'.solnest')
    for file in [prefs,store/'tools.json']:
        if file.is_file():need(isinstance(json.loads(file.read_bytes()),dict),'Unexpected preferences format.')
    cmd=shlex.quote(sys.executable.replace('\\','/'))+' -B classroom.py update'
    execute(d,sys.executable,'-B','scripts/solnest_autoupdate.py','register','--name','skool-'+TOOL,'--folder',d,'--update',cmd)
    settings=json.loads(prefs.read_bytes())
    need(any('solnest-autoupdate' in h.get('command','') for g in settings['hooks']['SessionStart'] for h in g.get('hooks',[])),'Start hook not confirmed.')
    need(json.loads((store/'tools.json').read_bytes())['skool-'+TOOL]['folder']==str(d.resolve()),'Updater registration not verified.')
def update(d,files):
    with locked(d):
        raw=(d/META).read_bytes()
        old=manifest(raw)
        new=manifest(bundle(files)[META])
        need(version(new['version'])>version(old['version']),'Release must be newer.')
        replace(d,files,{**old['files'],META:sha(raw)})
        try:execute(d,sys.executable,'-B','classroom.py','refresh')
        except BaseException:
            undo(d)
            execute(d,sys.executable,'-B','classroom.py','refresh')
            raise ValueError('Setup failed. Previous code restored.')
def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser()
    ap.add_argument('action',choices=['install','check','update','undo','refresh','stop-updates','status'])
    ap.add_argument('--only')
    ap.add_argument('--adopt',type=P)
    a=ap.parse_args()
    if a.action=='install':
        d=destination()
        if a.adopt:
            need(FAMILY=='str' and a.adopt.is_dir() and (a.adopt/'START HERE.md').is_file(),'Identify an existing STR backup installation.')
            d=a.adopt
        install(d.resolve(),local(),a.only);return
    if a.action=='refresh':prepare(ROOT);return
    if a.action=='undo':
        with locked(ROOT):
            undo(ROOT);execute(ROOT,sys.executable,'-B','classroom.py','refresh')
        print('Previous version restored.');return
    if a.action in ('stop-updates','status'):
        execute(ROOT,sys.executable,'-B','scripts/solnest_autoupdate.py',*(['status'] if a.action=='status' else ['remove','--name','skool-'+TOOL]));return
    tag=latest()
    installed=manifest((ROOT/META).read_bytes())['version']
    print('Installed',installed,'Latest',tag)
    if a.action=='update' and version(tag)>version(installed):update(ROOT,fetch(tag))
if __name__=='__main__':
    try:main()
    except Exception as e:
        print('Setup or update stopped:',str(e) if isinstance(e,ValueError) else type(e).__name__,file=sys.stderr)
        sys.exit(1)
