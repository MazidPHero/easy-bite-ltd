import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

BASE=Path(__file__).resolve().parent
os.chdir(BASE)
log=RotatingFileHandler(BASE/'logs/server.log',maxBytes=2000000,backupCount=5,encoding='utf-8')
logging.basicConfig(level=logging.INFO,handlers=[log],format='%(asctime)s %(levelname)s %(message)s')
lock=(BASE/'data/server.lock').open('a+b')
import msvcrt
try:
    lock.seek(0);lock.write(b'1');lock.flush();lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
except OSError: sys.exit(0)
(BASE/'data/server.pid').write_text(str(os.getpid()),encoding='ascii')
try:
    subprocess.run([sys.executable,str(BASE/'bootstrap.py')],cwd=BASE,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','esay.settings')
    from esay.wsgi import application
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.db import close_old_connections
    from core.reporting import run_due_jobs
    def scheduler():
        while True:
            try:
                close_old_connections()
                if not (BASE/'data/maintenance.json').exists(): run_due_jobs()
            except Exception: logging.exception('Scheduled job failed; retrying in 60 seconds')
            finally: close_old_connections()
            time.sleep(60)
    threading.Thread(target=scheduler,name='EsayBiteReports',daemon=True).start()
    from waitress import serve
    logging.info('Easy Bite ready: http://127.0.0.1:8000')
    serve(StaticFilesHandler(application),host='127.0.0.1',port=8000,threads=8,trusted_proxy='127.0.0.1',trusted_proxy_headers={'x-forwarded-proto','x-forwarded-host'},clear_untrusted_proxy_headers=True,ident='Easy Bite')
except Exception: logging.exception('Server stopped unexpectedly');raise
finally: (BASE/'data/server.pid').unlink(missing_ok=True)
