"""Initial isolated test host install on Huawei Cloud EulerOS Docker 18.09."""
import os, sys, subprocess as sp, time, pathlib, urllib.request, json, secrets, fcntl
from pathlib import Path

project = 'campusflow23-staging'
base=Path.cwd()
state=Path.home()/'.local/share'/project
prefix=project+'-'
modules=['d','m1','m2','m3']
images={'postgres':'postgres:16-alpine','gateway':'nginx:1.28-alpine','mailpit':'axllent/mailpit:v1.29'}
label='campusflow.staging.owner'
def run(*args, **kw):
    return sp.run(['docker',*args],check=True,**kw)

def start(name,opts,img,*cmd):
    container=prefix+name
    status=sp.run(['docker','inspect','--format','{{index .Config.Labels "campusflow.staging.owner"}}',container],capture_output=True,text=True)
    if status.returncode==0:
        if status.stdout.strip()!=project:raise RuntimeError('Name conflict: '+container)
        run('rm','-f',container)
    print('Starting',name,flush=True)
    run('run','-d','--name',container,'--network',project,'--network-alias',name,
        '--label',label+'='+project,'--restart','unless-stopped',*opts,img,*cmd)

def wait(args,seconds):
    for _ in range(seconds):
        if sp.run(['docker',*args],stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode==0:return
        time.sleep(1)
    run(*args)

def envfile(name,values):
    path=state/(name+'.env')
    path.write_text(''.join(k+'='+v+'\n' for k,v in values.items()))
    return ['--env-file',str(path)]

def main():
    if 'euler' not in Path('/etc/os-release').read_text().lower():raise RuntimeError('Unexpected OS')
    os.umask(0o077)
    state.mkdir(parents=True,exist_ok=True)
    lock=(state/'deploy.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    sys.path.insert(0,str(base/'scripts'))
    import deploy_test
    path=state/'test.env'
    deploy_test.credentials(path)
    config=dict(line.split('=',1) for line in path.read_text().splitlines())
    for name in ('python','postgres','mailpit','nginx'):
        run('load','-i',name+'.tar.gz')
    img='campusflow-test:'+Path('REVISION').read_text().strip()
    with (base/'Dockerfile.staging').open('w') as f:
        f.write("""FROM python:3.12-slim
WORKDIR /app
COPY wheels /wheels
RUN python -m pip install --no-index --no-deps --no-cache-dir /wheels/*.whl
COPY backend ./backend
COPY scripts ./scripts
COPY tests/fixtures ./tests/fixtures
COPY alembic.ini ./
CMD ["python","scripts/container_start.py"]
""")
    (base/'.dockerignore').write_text("*.tar.gz\n*.tar\n*.env\n__pycache__\n")
    run('build','-t',img,'-f','Dockerfile.staging','.')
    if sp.run(['docker','network','inspect',project],stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode:
        run('network','create','--label',label+'='+project,project)
    elif run('network','inspect','--format','{{index .Labels "campusflow.staging.owner"}}',project,capture_output=True,text=True).stdout.strip()!=project:
        raise RuntimeError('Network conflict')
    pg={k:v for k,v in config.items() if k.endswith('_PASSWORD')}
    pg['POSTGRES_USER']='campusflow_root'
    start('postgres',envfile('postgres',pg)+['-v',project+'_pgdata:/var/lib/postgresql/data','-v',str(base/'infra/postgres-init.sh')+':/docker-entrypoint-initdb.d/10-campusflow.sh:ro'],images['postgres'])
    start('mailpit',[],images['mailpit'])
    wait(['exec',prefix+'postgres','pg_isready','-h','127.0.0.1','-U','campusflow_root','-d','postgres'],60)
    for name in modules:
        env={k:v for k,v in config.items() if k.startswith('SERVICE_CREDENTIAL_')}
        env.update({key.upper()+'_BASE_URL':'http://'+key+':8000' for key in modules})
        env.update(APP_MODULE=name,APP_ENV='test',SMTP_HOST='mailpit',SMTP_PORT='1025',SMTP_FROM='campusflow@example.test')
        if name=='d':env['D_SESSION_SECRET']=config['D_SESSION_SECRET']
        env['DATABASE_URL']='postgresql+psycopg://campusflow_'+name+':'+config[name.upper()+'_DB_PASSWORD']+'@postgres:5432/campusflow_'+name
        start(name,envfile(name,env),img)
    probe="import httpx;[httpx.get('http://'+m+':8000/health',timeout=3).raise_for_status() for m in ('d','m1','m2','m3')]"
    wait(['exec',prefix+'d','python','-c',probe],50)
    for name in modules:run('exec',prefix+name,'python','scripts/manage_db.py','seed','--module',name)
    wait(['exec',prefix+'d','python','scripts/check_ready.py'],25)
    start('gateway',['-p','127.0.0.1:8080:80','-v',str(base/'frontend')+':/usr/share/nginx/html:ro','-v',str(base/'infra/nginx.conf')+':/etc/nginx/conf.d/default.conf:ro'],images['gateway'])
    for _ in range(15):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8080/',timeout=3) as r:
                if b'<html' in r.read(512).lower():break
        except OSError:pass
        time.sleep(1)
    else: raise RuntimeError('Gateway verification failed')
    (state/'last-successful-revision').write_text(img.split(':')[1]+'\n')
    print('Verified 4 services, PostgreSQL, Mailpit and web gateway.',flush=True)

if __name__=='__main__':main()
