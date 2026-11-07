"""Finish private-network configuration after the user signs in to Tailscale."""
import csv,json,os,re,subprocess,time,webbrowser,traceback,tempfile
from pathlib import Path
from dotenv import dotenv_values,set_key
BASE=Path(__file__).resolve().parent
CLI=Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Tailscale/tailscale.exe'
STATUS=BASE/'data/remote-status.json'
FLAGS=getattr(subprocess,'CREATE_NO_WINDOW',0)

def status(message,url=''):
    temp=STATUS.with_suffix('.tmp');temp.write_text(json.dumps({'status':message,'url':url},ensure_ascii=False),encoding='utf-8');temp.replace(STATUS)

def command(*args,timeout=20):
    return subprocess.run([str(CLI),*args],capture_output=True,text=True,timeout=timeout,creationflags=FLAGS)

def windows_user_sid():
    identity=subprocess.run(
        ['whoami.exe','/user','/fo','csv','/nh'],capture_output=True,
        text=True,creationflags=FLAGS,check=True,
    )
    _,sid=next(csv.reader(identity.stdout.splitlines()))
    if not re.fullmatch(r'S-\d+(?:-\d+)+',sid):
        raise RuntimeError('Could not identify the current Windows user SID')
    return sid

def configure_https():
    with tempfile.NamedTemporaryFile(prefix='tailscale-serve-',dir=BASE/'logs',delete=False) as temporary:
        output_path=Path(temporary.name)
    try:
        with output_path.open('wb') as output, subprocess.Popen(
            [str(CLI),'serve','--bg','--https=443','http://127.0.0.1:8000'],
            stdout=output,stderr=subprocess.STDOUT,creationflags=FLAGS,
        ) as process:
            deadline=time.monotonic()+600
            opened=set()
            while True:
                result=process.poll()
                message=output_path.read_text(encoding='utf-8',errors='replace')
                for url in re.findall(r'https://login\.tailscale\.com/[^\s]+',message):
                    if url not in opened:
                        status('Tailscale-এ HTTPS অনুমোদন বাকি')
                        webbrowser.open(url)
                        opened.add(url)
                if result is not None:
                    if result:
                        status('Tailscale HTTPS সেটআপ অসম্পূর্ণ। Setup-Remote আবার চালান।')
                        detail=re.sub(r'https://\S+','[link]',message).strip()
                        raise RuntimeError(f'Tailscale Serve exited with {result}: {detail}')
                    return
                if time.monotonic()>=deadline:
                    process.terminate()
                    status('Tailscale HTTPS সেটআপের অপেক্ষার সময় শেষ। Setup-Remote আবার চালান।')
                    raise TimeoutError('Tailscale Serve did not complete within 10 minutes')
                time.sleep(1)
    finally:
        output_path.unlink(missing_ok=True)

try:
    if not CLI.exists(): status('Tailscale ইনস্টল বাকি');raise RuntimeError('Tailscale not installed')
    result=command('status','--json');data=json.loads(result.stdout or '{}')
    if data.get('BackendState')!='Running':
        status('Tailscale লগইন বাকি')
        out=(BASE/'logs/tailscale-login.log').open('w',encoding='utf-8')
        login=subprocess.Popen([str(CLI),'up','--timeout=10m'],stdout=out,stderr=subprocess.STDOUT,creationflags=FLAGS)
        opened=set()
        for attempt in range(600):
            result=command('status','--json');data=json.loads(result.stdout or '{}')
            if data.get('BackendState')=='Running': break
            text=(BASE/'logs/tailscale-login.log').read_text(encoding='utf-8',errors='replace')
            for url in re.findall(r'https://login\.tailscale\.com/[^\s]+',text):
                if url not in opened: webbrowser.open(url);opened.add(url)
            time.sleep(1)
        out.close()
    if data.get('BackendState')!='Running': status('লগইন সম্পন্ন হয়নি। Setup-Remote আবার চালান।');raise RuntimeError('User sign-in is required')
    hostname=data.get('Self',{}).get('DNSName','').rstrip('.')
    if not hostname: raise RuntimeError('Tailscale DNS name unavailable')
    status('Tailscale HTTPS সেটআপ চলছে')
    configure_https()
    user_sid=windows_user_sid()
    env_path=BASE/'.env'
    env=dotenv_values(env_path)
    hosts=[x for x in env.get('ALLOWED_HOSTS','localhost,127.0.0.1').split(',') if x]
    origin='https://'+hostname
    if hostname not in hosts: hosts.append(hostname)
    origins=[x for x in env.get('CSRF_TRUSTED_ORIGINS','').split(',') if x]
    if origin not in origins: origins.append(origin)
    set_key(env_path,'ALLOWED_HOSTS',','.join(hosts))
    set_key(env_path,'CSRF_TRUSTED_ORIGINS',','.join(origins))
    subprocess.run(
        ['icacls.exe',str(env_path),'/inheritance:r','/grant:r',
         f'*{user_sid}:(F)','*S-1-5-18:(F)','*S-1-5-32-544:(F)'],
        capture_output=True,creationflags=FLAGS,check=True,
    )
    with env_path.open('rb'):
        pass
    try: (BASE/'logs/tailscale-login.log').unlink(missing_ok=True)
    except OSError: pass
    # Restart only this project's web process so it reads the exact private hostname.
    status('Easy Bite সার্ভার পুনরায় চালু হচ্ছে')
    try:
        subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(BASE/'Stop-EsayBite.ps1'),'-ServerOnly'],capture_output=True,creationflags=FLAGS,check=True)
        subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(BASE/'Start-EsayBite.ps1'),'-NoBrowser'],capture_output=True,creationflags=FLAGS,check=True)
    except subprocess.CalledProcessError:
        status('Easy Bite সার্ভার চালু হয়নি। Start.bat চালিয়ে দেখুন।')
        raise
    status('সংযুক্ত',origin)
    webbrowser.open(origin)
except Exception:
    with (BASE/'logs/remote-setup.log').open('a',encoding='utf-8') as log: traceback.print_exc(file=log)
