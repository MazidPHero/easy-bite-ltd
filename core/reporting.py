import calendar
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import uuid
import zipfile
from functools import wraps
from datetime import date,timedelta
from decimal import Decimal
from django.conf import settings
from django.db import connection,transaction
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from openpyxl import Workbook
from openpyxl.chart import LineChart,Reference
from openpyxl.styles import Font,PatternFill,Alignment
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from .models import *
from .analytics import summary,balances,daily_chart,cashflow
from .services import require

def safe_cell(value):
    if value is None: return ''
    if isinstance(value,Decimal): return float(value)
    if isinstance(value,str):
        value=ILLEGAL_CHARACTERS_RE.sub('',value)
        if value.startswith(('=','+','-','@')): value="'"+value
    if isinstance(value,uuid.UUID): return str(value)
    if hasattr(value,'tzinfo') and value.tzinfo: return timezone.localtime(value).replace(tzinfo=None)
    return value

def sheet(wb,name,headers,rows,title):
    ws=wb.create_sheet(name)
    ws.append([title]);ws.merge_cells(start_row=1,start_column=1,end_row=1,end_column=max(len(headers),1))
    ws.append([]);ws.append(headers)
    for row in rows: ws.append([safe_cell(x) for x in row])
    ws.freeze_panes='A4'
    ws.auto_filter.ref=f'A3:{ws.cell(max(ws.max_row,3),max(len(headers),1)).coordinate}'
    ws.row_dimensions[1].height=30;ws.row_dimensions[3].height=26
    for c in ws[1]: c.font=Font(name='Nirmala UI',size=16,bold=True,color='146B4D')
    for c in ws[3]: c.fill=PatternFill('solid',fgColor='146B4D');c.font=Font(name='Nirmala UI',bold=True,color='FFFFFF')
    for row in ws.iter_rows(min_row=4):
        for cell in row:
            cell.font=Font(name='Nirmala UI',size=10)
            cell.alignment=Alignment(vertical='top')
            if isinstance(cell.value,float): cell.number_format='#,##0.00;[Red]-#,##0.00'
            if cell.row%2==0: cell.fill=PatternFill('solid',fgColor='F1F7F3')
    for col in ws.columns:
        letter=col[2].column_letter
        width=max(len(str(c.value or '')) for c in col[2:]) if len(col)>2 else 15
        ws.column_dimensions[letter].width=min(max(width+3,16),45)
    ws.sheet_view.showGridLines=False
    return ws

def report_snapshot(fn):
    @wraps(fn)
    def wrapped(*args,**kwargs):
        if connection.in_atomic_block:
            with connection.cursor() as cursor: cursor.execute('SELECT pg_advisory_xact_lock(8331041)')
            return fn(*args,**kwargs)
        with connection.cursor() as cursor: cursor.execute('SELECT pg_advisory_lock(8331041)')
        try:
            with transaction.atomic():
                with connection.cursor() as cursor: cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                return fn(*args,**kwargs)
        finally:
            with connection.cursor() as cursor: cursor.execute('SELECT pg_advisory_unlock(8331041)')
    return wrapped

@translation.override(settings.LANGUAGE_CODE)
@report_snapshot
def export_report(start,end,kind='custom',regenerate=False):
    require(start<=end,_('সঠিক সময়সীমা দিন।'))
    # Cross-process serialization plus a repeatable-read snapshot for matching sheets.
    existing=Report.objects.filter(kind=kind,start=start,end=end).order_by('-revision').first()
    if existing and not regenerate and (settings.REPORT_ROOT/existing.path).exists(): return existing
    revision=(existing.revision+1) if existing else 1
    company=Company.objects.first()
    title=f'{company.name if company else DEFAULT_COMPANY_NAME} | {start:%d %b %Y} – {end:%d %b %Y} | v{revision}'
    wb=Workbook();wb.remove(wb.active)
    s=summary(start,end);b=balances(end)
    final=PeriodLock.objects.filter(locked=True,start__lte=start,end__gte=end).exists()
    rows=[('অবস্থা','চূড়ান্ত' if final else 'প্রাথমিক'),('নেট বিক্রি (ডেলিভারিসহ)',s['sales']),('মোট খরচ',s['costs']),('Ads Run Costing',s['ads']),('বিক্রি ও গিফটের কস্ট',s['cogs']),('নিট লাভ',s['net_profit']),('অর্ডার সংখ্যা',s['order_count']),('ডেলিভার্ড',s['delivered']),('হাতে টাকা',b['cash']),('পাওনা',b['receivables']),('দেনা',b['payables']),('সঞ্চিত লাভ',b['retained'])]
    sheet(wb,'Summary',['বিবরণ','পরিমাণ'],rows,title)
    orders=list(Order.objects.filter(date__range=(start,end)).prefetch_related('items','payments','returns__items'))
    sheet(wb,'Orders',['অর্ডার','তারিখ','গ্রাহক','ফোন','অবস্থা','পণ্যের বিক্রি','ডেলিভারি চার্জ','মোট','কুরিয়ার খরচ','প্যাকেজিং','COD ফি','জমা','বাকি / রিফান্ড','অর্ডারের অবদান','কুরিয়ার খরচ সম্পূর্ণ'],[(o.number,o.date,o.customer,o.phone,o.get_state_display(),o.goods_total,o.delivery_charge,o.total,o.courier_cost,o.parcel_cost,o.cod_fee,o.collected,o.outstanding,o.contribution,o.courier_cost is not None) for o in orders],title)
    sheet(wb,'Order Items',['অর্ডার','কোড','পণ্য','প্যাক','পরিমাণ','বিক্রয়দর','ছাড়','নেট বিক্রি','কস্ট','আইটেম লাভ','গিফট','কম্বো'],[(o.number,x.sku,x.name,x.pack_size,x.quantity,x.unit_price,x.discount,x.net,x.cost,x.margin,x.gift,x.combo_name) for o in orders for x in o.items.all()],title)
    purchases=Purchase.objects.filter(date__range=(start,end)).select_related('costing_shipment').prefetch_related('items__product')
    purchase_rows = (
        (p.date, p.pk, p.supplier, p.currency, p.exchange_rate, line.product.name, line.quantity,
         line.rate, line.allocated_cost, line.batch, line.expiry, p.total, p.paid, line.product.sku,
         getattr(getattr(p, 'costing_shipment', None), 'number', ''))
        for p in purchases for line in p.items.all()
    )
    sheet(wb,'Purchases',['তারিখ','বিল','সরবরাহকারী','মুদ্রা','বিনিময় হার','পণ্য','পরিমাণ','দর','বরাদ্দসহ কস্ট','ব্যাচ','মেয়াদ','বিলের মোট','পরিশোধ','পণ্যের কোড','চালান'],purchase_rows,title)
    sheet(wb,'Production',['তারিখ','ব্যাচ','পণ্য','আউটপুট','শুকনো ওজন (গ্রাম)','শ্রম','বিদ্যুৎ','অন্য খরচ','অস্বাভাবিক ক্ষতি','আউটপুট কস্ট','পরিশোধ','পণ্যের কোড'],[(p.date,p.batch,p.product.name,p.output_quantity,p.dry_weight,p.labor,p.electricity,p.other_cost,p.abnormal_loss,p.total_cost,p.overhead_paid,p.product.sku) for p in Production.objects.filter(date__range=(start,end)).select_related('product')],title)
    moves=StockMovement.objects.filter(date__lte=end).values('product__sku','product__name','location').annotate(q=__import__('django.db.models',fromlist=['Sum']).Sum('quantity'),v=__import__('django.db.models',fromlist=['Sum']).Sum('value'))
    sheet(wb,'Stock',['কোড','পণ্য','অবস্থান','শেষ তারিখে পরিমাণ','শেষ তারিখে মূল্য'],[(r['product__sku'],r['product__name'],r['location'],r['q'],r['v']) for r in moves],title)
    retrows=[(r.date,r.order.number,r.reason,x.line.name,x.quantity,x.resellable,x.revenue,x.cost,r.delivery_refund,r.courier_cost) for r in Return.objects.filter(date__range=(start,end)).select_related('order').prefetch_related('items__line') for x in r.items.all()]
    retrows += [(d.date,'স্টক ড্যামেজ',d.reason,d.product.name,d.quantity,False,ZERO,d.cost,ZERO,ZERO) for d in Damage.objects.filter(date__range=(start,end)).select_related('product')]
    sheet(wb,'Returns Damage',['তারিখ','অর্ডার/ধরন','কারণ','পণ্য','পরিমাণ','বিক্রিযোগ্য','ফেরত মূল্য','কস্ট','ডেলিভারি রিফান্ড','ফেরত কুরিয়ার'],retrows,title)
    for expense_kind,name in [('ads','Ads Run Costing'),('other','Other Expenses')]:
        expenses=Expense.objects.filter(kind=expense_kind,date__range=(start,end)).select_related('campaign','account')
        sheet(wb,name,['তারিখ','বিবরণ','ক্যাম্পেইন','প্ল্যাটফর্ম','খাত','খরচ','ফি','মোট','পরিশোধ','বাকি','বিপরীত হয়েছে','নোট'],[(e.date,e.description,e.campaign.name if e.campaign else '',e.campaign.platform if e.campaign else '',e.account.name,e.amount,e.fee,e.total,e.paid,e.due,e.reversed,e.notes) for e in expenses],title)
        reversal_sheet=wb[name]
        for e in Expense.objects.filter(kind=expense_kind,reversed_on__range=(start,end)).select_related('campaign','account'):
            reversal_sheet.append([safe_cell(x) for x in [e.reversed_on,'বিপরীত: '+e.description,e.campaign.name if e.campaign else '',e.campaign.platform if e.campaign else '',e.account.name,-e.amount,-e.fee,-e.total,0,0,True,'বিপরীত এন্ট্রির তারিখ অনুযায়ী']])
    ledger=JournalLine.objects.filter(journal__date__range=(start,end)).select_related('journal','account').order_by('journal__date','journal_id','id')
    ledger_rows=[(x.journal.date,x.journal_id,x.journal.memo,x.account.code,x.account.name,x.debit,x.credit,x.journal.source) for x in ledger]
    sheet(wb,'Ledger',['তারিখ','জার্নাল','বিবরণ','খাত কোড','খাত','ডেবিট','ক্রেডিট','উৎস'],ledger_rows,title)
    sheet(wb,'Cash',['তারিখ','জার্নাল','বিবরণ','খাত কোড','মাধ্যম','জমা','খরচ','উৎস'],[r for r,x in zip(ledger_rows,ledger) if x.account.is_cash],title)
    sheet(wb,'Trial Balance',['কোড','খাত','ধরন','ডেবিট ব্যালেন্স','ক্রেডিট ব্যালেন্স'],[(r['account'].code,r['account'].name,r['account'].get_kind_display(),r['trial_debit'],r['trial_credit']) for r in b['rows']]+[('','মোট','',b['trial_debit'],b['trial_credit'])],title)
    sheet(wb,'Balance Sheet',['কোড','খাত','ধরন','ব্যালেন্স'],[(r['account'].code,r['account'].name,r['account'].get_kind_display(),r['balance']) for r in b['rows'] if r['account'].kind in ['asset','liability','equity']]+[('','সঞ্চিত লাভ','মূলধন',b['retained']),('','সম্পদ মোট','',b['assets']),('','দেনা + মূলধন + সঞ্চিত লাভ','',b['liabilities']+b['equity']+b['retained'])],title)
    sheet(wb,'Cash Flow',['ধরন','নগদ পরিবর্তন'],list(cashflow(start,end).items()),title)
    sheet(wb,'Profit Usage',['বরাদ্দ','উদ্দেশ্য','বরাদ্দের তারিখ','বরাদ্দ টাকা','ব্যবহারের তারিখ','ব্যবহৃত টাকা','উৎস','বিবরণ'],[(a.name,a.get_category_display(),a.date,a.amount,u.date,u.amount,u.source,u.description) for a in Allocation.objects.all().prefetch_related('usages') for u in a.usages.filter(date__range=(start,end))],title)
    budget_rows=[]
    for a in Allocation.objects.filter(date__lte=end).prefetch_related('usages'):
        used=sum((u.amount for u in a.usages.all() if u.date<=end),ZERO)
        period_used=sum((u.amount for u in a.usages.all() if start<=u.date<=end),ZERO)
        budget_rows.append((a.name,a.get_category_display(),a.date,a.amount,period_used,used,a.amount-used))
    sheet(wb,'Profit Budgets',['বরাদ্দ','উদ্দেশ্য','তারিখ','বাজেট','এই সময়ে ব্যবহার','শেষ তারিখ পর্যন্ত ব্যবহার','অবশিষ্ট'],budget_rows,title)
    chartdata=daily_chart(start,end)
    chartws=sheet(wb,'Daily Charts',['তারিখ','বিক্রি','নিট লাভ','Ads','অর্ডার'],zip(chartdata['labels'],chartdata['sales'],chartdata['profit'],chartdata['ads'],chartdata['orders']),title)
    chart=LineChart();chart.title='Daily sales and profit';chart.y_axis.title='BDT';chart.add_data(Reference(chartws,min_col=2,max_col=3,min_row=3,max_row=chartws.max_row),titles_from_data=True);chart.set_categories(Reference(chartws,min_col=1,min_row=4,max_row=chartws.max_row));chartws.add_chart(chart,'G3')
    name=f'EasyBite_{kind}_{start}_{end}_v{revision}.xlsx'
    settings.REPORT_ROOT.mkdir(exist_ok=True)
    tmp=settings.REPORT_ROOT/f'.{uuid.uuid4().hex}.xlsx'
    try: wb.save(tmp);tmp.replace(settings.REPORT_ROOT/name)
    finally: tmp.unlink(missing_ok=True)
    return Report.objects.create(kind=kind,start=start,end=end,revision=revision,path=name,final=final)

def pg_environment(): return {**os.environ,'PGPASSWORD':settings.DATABASES['default']['PASSWORD']}

def pg_args():
    db=settings.DATABASES['default'];return ['-h',db['HOST'],'-p',str(db['PORT']),'-U',db['USER']]

def backup(kind='manual',today=None):
    today=today or timezone.localdate()
    settings.BACKUP_ROOT.mkdir(exist_ok=True)
    name=f'EasyBite_{kind}_{today}_{uuid.uuid4().hex[:8]}.zip'
    target=settings.BACKUP_ROOT/name
    with tempfile.TemporaryDirectory(prefix='backup-',dir=settings.BASE_DIR/'data') as temp:
        temp=Path(temp);dump=temp/'database.dump'
        cmd=[str(settings.BASE_DIR/'runtime/pgsql/bin/pg_dump.exe'),*pg_args(),'-Fc','--no-owner','--no-privileges','-f',str(dump),settings.DATABASES['default']['NAME']]
        subprocess.run(
            cmd, env=pg_environment(), check=True, capture_output=True, timeout=300,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        company=Company.objects.first()
        manifest={'format':1,'company':company.name if company else DEFAULT_COMPANY_NAME,'date':str(today),'kind':kind,'database_sha256':hashlib.sha256(dump.read_bytes()).hexdigest(),'media':{}}
        with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED) as z:
            z.write(dump,'database.dump')
            for file in settings.MEDIA_ROOT.rglob('*'):
                if file.is_file() and not file.is_symlink():
                    relative=file.relative_to(settings.MEDIA_ROOT).as_posix();manifest['media'][relative]=hashlib.sha256(file.read_bytes()).hexdigest();z.write(file,'media/'+relative)
            z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False))
    record=Backup.objects.create(date=today,kind=kind,path=name,checksum=hashlib.sha256(target.read_bytes()).hexdigest())
    return record

def validate_backup(record):
    path=(settings.BACKUP_ROOT/record.path).resolve()
    require(path.is_relative_to(settings.BACKUP_ROOT.resolve()) and path.is_file(),_('ব্যাকআপ ফাইল পাওয়া যায়নি।'))
    require(hashlib.sha256(path.read_bytes()).hexdigest()==record.checksum,_('ব্যাকআপের checksum মেলেনি।'))
    with zipfile.ZipFile(path) as z:
        require(z.testzip() is None,_('ব্যাকআপ ক্ষতিগ্রস্ত।'))
        for info in z.infolist(): require(not Path(info.filename).is_absolute() and '..' not in Path(info.filename).parts and ':' not in info.filename and '\\' not in info.filename,_('অবৈধ ব্যাকআপের পথ।'))
        manifest=json.loads(z.read('manifest.json'))
        require(manifest.get('format')==1,_('অসমর্থিত ব্যাকআপ ফরম্যাট।'))
        require(hashlib.sha256(z.read('database.dump')).hexdigest()==manifest['database_sha256'],_('ডেটাবেস checksum মেলেনি।'))
        for file,digest in manifest['media'].items(): require(hashlib.sha256(z.read('media/'+file)).hexdigest()==digest,_('ছবির checksum মেলেনি।'))
    return path

def prune_backups():
    for kind,count in [('daily',30),('monthly',12)]:
        for record in list(Backup.objects.filter(kind=kind).order_by('-created_at'))[count:]:
            path=(settings.BACKUP_ROOT/record.path).resolve()
            if path.is_relative_to(settings.BACKUP_ROOT.resolve()): path.unlink(missing_ok=True)
            record.delete()

def due_periods(start,today):
    month=start.replace(day=1)
    while month<=today:
        last=month.replace(day=calendar.monthrange(month.year,month.month)[1]);nextmonth=last+timedelta(days=1)
        if today>=month.replace(day=16) and month.replace(day=15)>=start: yield ('half1',month,month.replace(day=15))
        if today>=nextmonth:
            if last>=max(start,month.replace(day=16)): yield ('half2',month.replace(day=16),last)
            yield ('monthly',month,last)
        month=nextmonth

def run_due_jobs(now=None):
    now=now or timezone.localtime();company=Company.objects.first()
    if not company or not company.setup_complete: return
    # A session-level advisory lock spans reports and backups and prevents parallel schedulers.
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(8331042)');acquired=cursor.fetchone()[0]
    if not acquired: return
    try:
        today=now.date()
        effective=today if (now.hour,now.minute)>=(0,10) else today-timedelta(days=1)
        for kind,start,end in due_periods(company.start_date,effective):
            if not Report.objects.filter(kind=kind,start=start,end=end).exists():
                export_report(start,end,kind);JobRun.objects.create(name=f'report:{kind}:{start}:{end}',status='success')
        if (now.hour,now.minute)>=(0,20) and not Backup.objects.filter(date=today,kind='daily').exists():
            backup('daily',today);JobRun.objects.create(name=f'backup:{today}',status='success')
        if today.day==1 and (now.hour,now.minute)>=(0,20) and not Backup.objects.filter(date=today,kind='monthly').exists(): backup('monthly',today)
        prune_backups()
    except Exception as exc:
        logging.exception('Scheduled report/backup failed')
        JobRun.objects.create(name='scheduled-jobs',status='failed',message=str(exc)[:2000])
        raise
    finally:
        with connection.cursor() as cursor: cursor.execute('SELECT pg_advisory_unlock(8331042)')
