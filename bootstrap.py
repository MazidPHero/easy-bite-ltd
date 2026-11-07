"""Initialize this project's private PostgreSQL cluster; never changes other databases."""
import json
import os
from pathlib import Path
import secrets
import subprocess
from dotenv import dotenv_values

BASE=Path(__file__).resolve().parent
BIN=BASE/'runtime'/'pgsql'/'bin'
DATA=BASE/'data'/'postgres'
ENV=BASE/'.env'
for name in ['logs','reports','backups','media','data','static/vendor']:
    (BASE/name).mkdir(parents=True,exist_ok=True)
if not ENV.exists():
    ENV.write_text('\n'.join([
        f'DJANGO_SECRET_KEY={secrets.token_urlsafe(60)}',
        f'PGPASSWORD={secrets.token_urlsafe(36)}',
        f'PGADMINPASSWORD={secrets.token_urlsafe(36)}',
        'PGDATABASE=esaybite','PGUSER=esay_app','PGPORT=54329',
        'ALLOWED_HOSTS=localhost,127.0.0.1,testserver',
        'CSRF_TRUSTED_ORIGINS=',
    ])+'\n',encoding='utf-8')
config=dotenv_values(ENV)
admin_env={**os.environ,'PGPASSWORD':config['PGADMINPASSWORD']}
if not (DATA/'PG_VERSION').exists():
    pw=BASE/'data'/'.init-password'
    pw.write_text(config['PGADMINPASSWORD'],encoding='utf-8')
    try:
        subprocess.run([str(BIN/'initdb.exe'),'-D',str(DATA),'-U','esay_admin','--pwfile='+str(pw),'--auth=scram-sha-256','--encoding=UTF8','--locale=C'],check=True,stdout=subprocess.DEVNULL)
    finally: pw.unlink(missing_ok=True)
    with (DATA/'postgresql.conf').open('a',encoding='utf-8') as f:
        f.write("\nlisten_addresses = '127.0.0.1'\nport = 54329\nmax_connections = 60\ntimezone = 'Asia/Dhaka'\n")
status=subprocess.run([str(BIN/'pg_ctl.exe'),'-D',str(DATA),'status'],capture_output=True)
if status.returncode:
    subprocess.run([str(BIN/'pg_ctl.exe'),'-D',str(DATA),'-l',str(BASE/'logs'/'postgres.log'),'-w','start'],check=True,stdout=subprocess.DEVNULL)
import psycopg
from psycopg import sql
with psycopg.connect(host='127.0.0.1',port=54329,user='esay_admin',password=config['PGADMINPASSWORD'],dbname='postgres',autocommit=True) as conn:
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='esay_app'").fetchone():
        conn.execute(sql.SQL('CREATE ROLE esay_app LOGIN CREATEDB PASSWORD {}').format(sql.Literal(config['PGPASSWORD'])))
    if not conn.execute("SELECT 1 FROM pg_database WHERE datname='esaybite'").fetchone():
        conn.execute('CREATE DATABASE esaybite OWNER esay_app')
print('Private PostgreSQL ready on 127.0.0.1:54329. Project data stays on E:.')
