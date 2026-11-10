import hashlib,json,os,sys,tempfile,zipfile,subprocess,shutil,traceback
from pathlib import Path
from datetime import datetime

BASE=Path(__file__).resolve().parent
os.environ.setdefault('DJANGO_SETTINGS_MODULE','esay.settings')
import django
django.setup()
from django.conf import settings
from django.db import connections
from core.models import Backup,Audit
from core.reporting import validate_backup,pg_args,pg_environment

status=BASE/'data/restore-status.json'
def write_status(state,message):
    temp=status.with_suffix('.tmp');temp.write_text(json.dumps({'status':state,'message':message},ensure_ascii=False),encoding='utf-8');temp.replace(status)

def within(path,root):
    resolved=Path(path).resolve()
    if not resolved.is_relative_to(Path(root).resolve()): raise ValueError('Path outside intended project directory')
    return resolved

try:
    path=within(sys.argv[1],settings.BACKUP_ROOT);checksum=sys.argv[2];username=sys.argv[3]
    record=Backup(path=path.name,checksum=checksum);validate_backup(record)
    write_status('running','ডেটাবেস ও ছবি ফিরিয়ে আনা হচ্ছে…')
    with tempfile.TemporaryDirectory(prefix='restore-',dir=BASE/'data') as directory:
        temporary=within(directory,BASE/'data')
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                target=within(temporary/info.filename,temporary)
                if info.is_dir(): target.mkdir(parents=True,exist_ok=True)
                else:
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with archive.open(info) as source,target.open('wb') as destination: shutil.copyfileobj(source,destination)
        connections.close_all()
        subprocess.run([str(BASE/'runtime/pgsql/bin/pg_restore.exe'),*pg_args(),'--clean','--if-exists','--no-owner','--no-privileges','--single-transaction','-d',settings.DATABASES['default']['NAME'],str(temporary/'database.dump')],env=pg_environment(),check=True,capture_output=True,timeout=600,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        old_media=within(BASE/'data'/('media-before-restore-'+datetime.now().strftime('%Y%m%d%H%M%S')),BASE/'data')
        media=within(settings.MEDIA_ROOT,BASE)
        if media.exists(): media.replace(old_media)
        staged=within(temporary/'media',temporary)
        if staged.exists(): staged.replace(media)
        else: media.mkdir()
        from django.contrib.auth.models import User
        actor=User.objects.filter(username=username).first() or User.objects.filter(is_superuser=True).first()
        if actor: Audit.objects.create(actor=actor,action='restore_complete',object_type='Backup',object_id=path.name,details={'checksum':checksum})
    write_status('success','রিস্টোর সম্পূর্ণ হয়েছে। প্রয়োজন হলে ব্যাকআপের Owner অ্যাকাউন্ট দিয়ে আবার লগইন করুন।')
except Exception:
    traceback.print_exc();write_status('failed','রিস্টোর সম্পূর্ণ হয়নি। logs/restore.log দেখুন। আগের নিরাপত্তা ব্যাকআপ সংরক্ষিত আছে।')
finally:
    (BASE/'data/maintenance.json').unlink(missing_ok=True)
