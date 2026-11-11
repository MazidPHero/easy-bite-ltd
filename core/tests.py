import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import date,timedelta
from decimal import Decimal
from pathlib import Path
import tempfile
from threading import Barrier
from unittest.mock import patch
import uuid
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connections,connection
from django.db.models import Sum
from django.test import TestCase,TransactionTestCase,override_settings
from django.utils import timezone
from openpyxl import load_workbook
from .models import *
from . import services as s
from .analytics import summary,balances
from .reporting import export_report,due_periods,safe_cell

class Fixture:
    def prepare(self):
        call_command('seed',verbosity=0)
        self.user=User.objects.create_user('owner-test',password='A-strong-test-pass-2026',is_superuser=True,is_staff=True)
        Profile.objects.create(user=self.user,role='owner')
        c=Company.objects.first();c.setup_complete=True;c.save()
        self.day=timezone.localdate()
        self.cash=Account.objects.get(code='1000')
    def product(self,name='Sample',price='1250',qty='1',cost='800'):
        p=Product.objects.create(name=name,sku=uuid.uuid4().hex[:15],selling_price=Decimal(price),active=True)
        Inventory.objects.create(product=p)
        if Decimal(qty): s.opening_stock(self.user,p,qty,cost,self.day,token=uuid.uuid4())
        return p
    def order(self,p,price=None,qty='1',**kwargs):
        header={'date':self.day,'customer':'ডেমো কাস্টমার','phone':'TEST-ONLY','address':'পরীক্ষার ঠিকানা','courier_cost':Decimal('100'),'parcel_cost':Decimal('20'),'cod_fee':Decimal('10'),**kwargs}
        return s.create_order(self.user,header,[{'product':p,'quantity':Decimal(qty),'price':Decimal(price or p.selling_price),'discount':0}],[],uuid.uuid4())
    def deliver(self,o):
        for action in ['confirm','ship','deliver']: s.transition_order(self.user,o.pk,action,self.day)
        return Order.objects.get(pk=o.pk)
    def assert_balanced(self):
        for j in Journal.objects.all():
            a=j.lines.aggregate(d=Sum('debit'),c=Sum('credit'));self.assertEqual(a['d'],a['c'],j.key)
        b=balances(self.day);self.assertEqual(b['assets'],b['liabilities']+b['equity']+b['retained'])

class AccountingTests(Fixture,TestCase):
    def setUp(self): self.prepare()

    def test_required_profit_example_and_ads_once(self):
        p=self.product();o=self.deliver(self.order(p))
        self.assertEqual(o.contribution,Decimal('320'))
        expense=s.record_expense(self.user,{'date':self.day,'kind':'ads','description':'Campaign cost','amount':60,'fee':0,'paid':0},uuid.uuid4())
        self.assertEqual(summary(self.day,self.day)['net_profit'],Decimal('260'))
        s.pay_document(self.user,'expense',expense.pk,60,self.cash,self.day,uuid.uuid4())
        self.assertEqual(summary(self.day,self.day)['net_profit'],Decimal('260'))
        self.assert_balanced()

    def test_weighted_average_import_allocation_and_purchase_idempotency(self):
        p=self.product(price=300,qty=2,cost=100);q=self.product('Other',price=500,qty=0)
        token=uuid.uuid4();data={'date':self.day,'supplier':'Import test','exchange_rate':2,'shipping':30,'duty':0,'transport':0}
        lines=[{'product':p,'quantity':2,'rate':50},{'product':q,'quantity':1,'rate':100}]
        purchase=s.create_purchase(self.user,data,lines,token)
        self.assertEqual(purchase.total,Decimal('430'))
        self.assertEqual(list(purchase.items.values_list('allocated_cost',flat=True)),[Decimal('215'),Decimal('215')])
        self.assertEqual(Inventory.objects.get(product=p).average_cost,Decimal('103.750000'))
        self.assertEqual(s.create_purchase(self.user,data,lines,token).pk,purchase.pk)
        self.assertEqual(Inventory.objects.get(product=p).quantity,Decimal('4'))
        self.assert_balanced()

    def test_purchase_overpayment_rolls_back_stock_and_ledger(self):
        p=self.product(qty=0)
        before=Journal.objects.count()
        with self.assertRaises(ValidationError): s.create_purchase(self.user,{'date':self.day,'supplier':'X','exchange_rate':1,'paid':200,'cash_account':self.cash},[{'product':p,'quantity':1,'rate':100}],uuid.uuid4())
        self.assertEqual(Inventory.objects.get(product=p).quantity,0)
        self.assertEqual(Journal.objects.count(),before)
        self.assertFalse(Purchase.objects.exists())

    def test_production_yield_packaging_and_abnormal_loss(self):
        raw=self.product('Raw',qty=10,cost=10);raw.kind='raw';raw.unit='kg';raw.save()
        out=self.product('Output',qty=0,price=200)
        produced=s.produce(self.user,{'date':self.day,'product':out,'output_quantity':2,'dry_weight':200,'labor':20,'electricity':10,'other_cost':0,'abnormal_loss':10},[{'product':raw,'quantity':5}],uuid.uuid4())
        self.assertEqual(produced.total_cost,70)
        self.assertEqual(Inventory.objects.get(product=out).average_cost,35)
        self.assertEqual(Inventory.objects.get(product=raw).quantity,5)
        self.assertEqual(summary(self.day,self.day)['net_profit'],-10)
        self.assert_balanced()

    def test_cost_and_name_snapshots_survive_future_changes(self):
        p=self.product();o=self.deliver(self.order(p));p.name='Changed';p.selling_price=2000;p.save()
        s.create_purchase(self.user,{'date':self.day,'supplier':'New'},[{'product':p,'quantity':1,'rate':900}],uuid.uuid4())
        line=o.items.get();self.assertEqual(line.name,'Sample');self.assertEqual(line.cost,800);self.assertEqual(line.net,1250)

    def test_combo_gift_free_courier_extra_item_and_cent_allocation(self):
        p=self.product('Mango',price=300,qty=10,cost=100);q=self.product('Banana',price=200,qty=10,cost=50);gift=self.product('Gift',price=100,qty=10,cost=30)
        combo=Combo.objects.create(name='Combo',price=400,free_delivery=True,active=True)
        ComboItem.objects.create(combo=combo,product=p,quantity=1);ComboItem.objects.create(combo=combo,product=q,quantity=1);ComboItem.objects.create(combo=combo,product=gift,quantity=1,gift=True,gift_choice=True)
        o=s.create_order(self.user,{'date':self.day,'customer':'Test','phone':'TEST','address':'Test','delivery_charge':100,'discount':10,'courier_cost':80},[{'product':q,'quantity':1,'price':200}],[(combo.pk,1,gift.pk)],uuid.uuid4())
        self.assertEqual(o.delivery_charge,0);self.assertEqual(o.goods_total,590);self.assertEqual(o.items.count(),4)
        o=self.deliver(o)
        self.assertEqual(o.frozen_cost,230);self.assertEqual(o.contribution,280)
        self.assertEqual(sum(s.allocate(Decimal('.02'),[1,1,1,1])),Decimal('.02'))
        self.assertTrue(all(x>=0 for x in s.allocate(Decimal('.02'),[1,1,1,1])))
        self.assert_balanced()

    def test_reservation_cancel_and_duplicate_status(self):
        p=self.product();o=self.order(p)
        s.transition_order(self.user,o.pk,'confirm',self.day);s.transition_order(self.user,o.pk,'confirm',self.day)
        self.assertEqual(Inventory.objects.get(product=p).reserved,1)
        s.transition_order(self.user,o.pk,'cancel',self.day)
        self.assertEqual(Inventory.objects.get(product=p).available,1)
        self.assertEqual(Inventory.objects.get(product=p).value,800)

    def test_optimistic_version_blocks_stale_admin(self):
        o=self.order(self.product());s.transition_order(self.user,o.pk,'confirm',self.day,expected_version=1)
        with self.assertRaises(ValidationError): s.transition_order(self.user,o.pk,'ship',self.day,expected_version=1)
        self.assertEqual(Order.objects.get(pk=o.pk).state,'confirmed')

    def test_unknown_cost_and_insufficient_stock_are_not_profit(self):
        p=self.product(qty=0);o=self.order(p)
        self.assertIsNone(o.items.get().cost)
        with self.assertRaises(ValidationError): s.transition_order(self.user,o.pk,'confirm',self.day)
        self.assertEqual(Order.objects.get(pk=o.pk).state,'draft')

    def test_cod_net_payout_clears_gross_receivable_not_second_expense(self):
        o=self.deliver(self.order(self.product()));before=summary(self.day,self.day)['net_profit']
        token=uuid.uuid4();s.order_payment(self.user,o.pk,'settlement',1140,self.cash,self.day,token,110)
        s.order_payment(self.user,o.pk,'settlement',1140,self.cash,self.day,token,110)
        o.refresh_from_db();self.assertEqual(o.outstanding,0);self.assertEqual(o.payments.count(),1)
        self.assertEqual(summary(self.day,self.day)['net_profit'],before)
        self.assertEqual(balances(self.day)['receivables'],0)
        with self.assertRaises(ValidationError): s.pay_courier_bill(self.user,o.pk,1,self.cash,self.day,uuid.uuid4())
        self.assert_balanced()

    def test_advance_then_delivery_and_refund_resellable(self):
        p=self.product();o=self.order(p)
        s.order_payment(self.user,o.pk,'receipt',1250,self.cash,self.day,uuid.uuid4())
        o=self.deliver(o);line=o.items.get()
        s.return_order(self.user,o.pk,self.day,[{'line_id':line.pk,'quantity':1,'resellable':True}],'Return',0,0,uuid.uuid4())
        o.refresh_from_db();self.assertEqual(o.outstanding,-1250)
        s.order_payment(self.user,o.pk,'refund',1250,self.cash,self.day,uuid.uuid4())
        self.assertEqual(Inventory.objects.get(product=p).value,800)
        self.assertEqual(summary(self.day,self.day)['net_profit'],-130)
        self.assert_balanced()

    def test_damaged_return_counts_product_loss_once(self):
        p=self.product();o=self.deliver(self.order(p));line=o.items.get()
        s.return_order(self.user,o.pk,self.day,[{'line_id':line.pk,'quantity':1,'resellable':False}],'Damaged',0,0,uuid.uuid4())
        self.assertEqual(Inventory.objects.get(product=p).quantity,0)
        self.assertEqual(summary(self.day,self.day)['net_profit'],-930)
        self.assert_balanced()

    def test_partial_return_last_rounding_and_idempotency(self):
        p=self.product(price='10.01',qty=3,cost='3.333333');o=self.deliver(self.order(p,qty=3,courier_cost=0,parcel_cost=0,cod_fee=0));line=o.items.get()
        tokens=[]
        for i in range(3):
            token=uuid.uuid4();tokens.append(token)
            s.return_order(self.user,o.pk,self.day,[{'line_id':line.pk,'quantity':1,'resellable':True}],'Partial',0,0,token)
        self.assertEqual(sum(ReturnLine.objects.values_list('cost',flat=True)),Decimal('10.00'))
        self.assertEqual(sum(ReturnLine.objects.values_list('revenue',flat=True)),Decimal('30.03'))
        self.assertEqual(Order.objects.get(pk=o.pk).state,'returned');self.assert_balanced()

    def test_failed_delivery_stock_and_advance_refund(self):
        p=self.product();o=self.order(p)
        s.order_payment(self.user,o.pk,'receipt',100,self.cash,self.day,uuid.uuid4())
        s.transition_order(self.user,o.pk,'confirm',self.day);s.transition_order(self.user,o.pk,'ship',self.day)
        line=o.items.get();s.return_order(self.user,o.pk,self.day,[{'line_id':line.pk,'quantity':1,'resellable':True}],'Failed',0,50,uuid.uuid4())
        o.refresh_from_db();self.assertEqual(o.outstanding,-100)
        s.order_payment(self.user,o.pk,'refund',100,self.cash,self.day,uuid.uuid4())
        self.assertEqual(summary(self.day,self.day)['net_profit'],-170)
        self.assertEqual(o.contribution, Decimal('-170.00'))
        self.assertEqual(Inventory.objects.get(product=p).quantity,1);self.assert_balanced()

    def test_profit_budget_allocation_is_not_an_expense(self):
        allocation=Allocation.objects.create(name='Ads budget',date=self.day,category='ads',amount=100)
        self.assertEqual(summary(self.day,self.day)['net_profit'],0)
        e=s.record_expense(self.user,{'date':self.day,'kind':'ads','description':'Ads','amount':60,'paid':60,'cash_account':self.cash,'funding':allocation},uuid.uuid4())
        self.assertEqual(allocation.used,60);self.assertEqual(summary(self.day,self.day)['net_profit'],-60)
        with self.assertRaises(ValidationError): s.record_expense(self.user,{'date':self.day,'kind':'ads','description':'Ads too much','amount':50,'paid':50,'cash_account':self.cash,'funding':allocation},uuid.uuid4())
        self.assertEqual(Expense.objects.count(),1)

    def test_closed_period_blocks_post_and_preserves_stock(self):
        p=self.product(qty=0)
        PeriodLock.objects.create(start=self.day.replace(day=1),end=self.day,actor=self.user,reason='Close')
        with self.assertRaises(ValidationError): s.opening_stock(self.user,p,1,100,self.day)
        self.assertEqual(Inventory.objects.get(product=p).quantity,0)

    def test_cash_capital_withdrawal_equipment_not_operating_expense(self):
        for kind,amount in [('capital',1000),('equipment',200),('withdrawal',100)]: s.cash_transaction(self.user,kind,amount,self.cash,self.day,uuid.uuid4())
        self.assertEqual(summary(self.day,self.day)['net_profit'],0)
        self.assertEqual(balances(self.day)['cash'],700);self.assert_balanced()

    def test_ad_reversal_audit_and_payment_block(self):
        e=s.record_expense(self.user,{'date':self.day,'kind':'ads','description':'Wrong','amount':60},uuid.uuid4())
        s.reverse_expense(self.user,e.pk,self.day,'Wrong campaign')
        self.assertEqual(summary(self.day,self.day)['net_profit'],0)
        with self.assertRaises(ValidationError): s.pay_document(self.user,'expense',e.pk,60,self.cash,self.day,uuid.uuid4())
        self.assertTrue(Audit.objects.filter(action='reverse_expense').exists());self.assert_balanced()

class WebAndReportTests(Fixture,TestCase):
    def setUp(self): self.prepare();self.client.force_login(self.user)
    def test_every_main_screen_and_form_renders_in_both_languages(self):
        paths = ['/','/products/','/products/new/','/combos/new/','/orders/','/orders/new/','/purchases/','/purchases/new/','/stock/','/stock/opening/','/stock/production/','/ads/','/expenses/','/expenses/ads/new/','/expenses/other/new/','/campaigns/new/','/returns/','/damage/new/','/accounts/','/accounts/cash/','/accounts/journal/','/profit/','/profit/new/','/reports/','/settings/','/settings/users/new/','/settings/period/','/password/']
        for language in ('bn', 'en'):
            self.client.post('/language/', {'language': language, 'next': '/'})
            for path in paths:
                with self.subTest(language=language, path=path):
                    response = self.client.get(path)
                    self.assertContains(response, f'<html lang="{language}">')
                    self.assertEqual(response.headers['Content-Language'], language)

    def test_language_switch_preserves_query_session_and_financial_values(self):
        order = self.deliver(self.order(self.product()))
        dashboard = self.client.get('/', HTTP_ACCEPT_LANGUAGE='en-US')
        self.assertContains(dashboard, 'নিট লাভ')
        totals = self.client.get('/?format=json').json()['stats']

        target = f'/orders/{order.pk}/?print=1'
        response = self.client.post('/language/', {'language': 'en', 'next': target}, secure=True)
        self.assertRedirects(response, target, fetch_redirect_response=False)
        self.assertTrue(response.cookies['esay_language']['secure'])
        self.assertEqual(self.client.session['_auth_user_id'], str(self.user.pk))
        self.assertContains(self.client.get(target), 'Print / PDF')
        self.assertContains(self.client.get(target), 'Delivered')
        self.assertContains(self.client.get('/'), 'Net profit')
        self.assertContains(self.client.get('/orders/new/'), 'Customer name')
        self.assertEqual(self.client.get('/?format=json').json()['stats'], totals)

        response = self.client.post('/language/', {'language': 'bn', 'next': 'https://example.org/'})
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        self.assertFalse(response.cookies['esay_language']['secure'])
        self.assertContains(self.client.get(target), 'প্রিন্ট / PDF')

    def test_login_language_change_requires_csrf_and_keeps_next(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        login = '/login/?next=/ads/'
        response = client.get(login)
        self.assertContains(response, 'আপনার হিসাবে প্রবেশ করুন')
        data = {'language': 'en', 'next': login}
        self.assertEqual(client.post('/language/', data).status_code, 403)
        response = client.post('/language/', data, HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value)
        self.assertRedirects(response, login, fetch_redirect_response=False)
        self.assertContains(client.get(login), 'Sign in to your account')

    def test_detail_screens_and_return_form_render(self):
        o=self.deliver(self.order(self.product()))
        for path in [f'/orders/{o.pk}/',f'/orders/{o.pk}/payment/',f'/orders/{o.pk}/return/',f'/orders/{o.pk}/courier/',f'/orders/{o.pk}/courier-pay/']:
            self.assertEqual(self.client.get(path).status_code,200,path)
        e=s.record_expense(self.user,{'date':self.day,'kind':'ads','description':'Test','amount':60},uuid.uuid4())
        self.assertEqual(self.client.get(f'/documents/expense/{e.pk}/').status_code,200)
        invoice=self.client.get(f'/orders/{o.pk}/?print=1')
        self.assertEqual(invoice.status_code,200)
        self.assertNotContains(invoice,'unit_cost')
        self.assertNotContains(invoice,'অর্ডারের অবদান')
        self.assertContains(invoice,'প্রিন্ট / PDF')
    def test_viewer_cannot_write_or_download_sensitive_backup(self):
        u=User.objects.create_user('viewer');Profile.objects.create(user=u,role='viewer');self.client.force_login(u)
        self.assertEqual(self.client.get('/ads/').status_code,200)
        for path in ['/orders/new/','/expenses/ads/new/','/settings/','/accounts/cash/','/backups/new/']:
            self.assertEqual(self.client.post(path).status_code,403,path)
    def test_setup_only_once_and_post_only_logout(self):
        self.assertEqual(self.client.get('/setup/').status_code,302)
        self.assertEqual(self.client.get('/logout/').status_code,405)
    def test_no_get_mutation_and_protected_history(self):
        p=self.product();o=self.order(p)
        self.assertEqual(self.client.get(f'/orders/{o.pk}/state/?action=confirm').status_code,405)
        self.client.post(f'/products/{p.pk}/action/',{'action':'delete'})
        self.assertTrue(Product.objects.filter(pk=p.pk).exists());self.assertEqual(Order.objects.get(pk=o.pk).state,'draft')
    def test_dashboard_json_matches_journal(self):
        self.deliver(self.order(self.product()))
        data=self.client.get('/?format=json').json();self.assertEqual(Decimal(data['stats']['net_profit']),Decimal('320'))
    def test_excel_all_sheets_values_versions_and_injection(self):
        self.deliver(self.order(self.product()))
        with tempfile.TemporaryDirectory() as temp,override_settings(REPORT_ROOT=Path(temp)):
            r=export_report(self.day,self.day,'custom')
            wb=load_workbook(Path(temp)/r.path,data_only=True)
            self.assertTrue(r.path.startswith('EasyBite_'))
            self.assertTrue(wb['Summary']['A1'].value.startswith('Easy Bite Ltd |'))
            self.assertTrue({'Summary','Orders','Order Items','Ads Run Costing','Other Expenses','Trial Balance','Stock','Balance Sheet','Cash Flow','Profit Usage'}.issubset(wb.sheetnames))
            rows=dict(wb['Summary'].iter_rows(min_row=4,max_col=2,values_only=True));self.assertEqual(rows['নিট লাভ'],320)
            self.assertEqual(export_report(self.day,self.day,'custom').pk,r.pk)
            self.assertEqual(export_report(self.day,self.day,'custom',regenerate=True).revision,2)
        self.assertEqual(safe_cell('=HYPERLINK("x")'),'\'=HYPERLINK("x")')
    def test_calendar_half_month_leap_year_and_catchup(self):
        periods=list(due_periods(date(2024,2,1),date(2024,3,1)))
        self.assertIn(('half1',date(2024,2,1),date(2024,2,15)),periods)
        self.assertIn(('half2',date(2024,2,16),date(2024,2,29)),periods)
        self.assertIn(('monthly',date(2024,2,1),date(2024,2,29)),periods)
        self.assertEqual(len(periods),3)
        self.assertIn(('half1',date(2026,11,1),date(2026,11,15)),list(due_periods(date(2026,11,7),date(2026,11,16))))
    def test_csrf_required(self):
        from django.test import Client
        c=Client(enforce_csrf_checks=True);c.force_login(self.user)
        self.assertEqual(c.post('/expenses/ads/new/',{'amount':20}).status_code,403)
    def test_https_login_cookie_secure_and_loopback_http_supported(self):
        self.client.logout()
        r=self.client.post('/login/',{'username':'owner-test','password':'A-strong-test-pass-2026'},HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(r.status_code,302);self.assertTrue(r.cookies['sessionid']['secure'])
        self.client.logout()
        r=self.client.post('/login/',{'username':'owner-test','password':'A-strong-test-pass-2026'})
        self.assertEqual(r.status_code,302);self.assertFalse(r.cookies['sessionid']['secure'])
    def test_order_form_post_then_ads_form_post(self):
        p=self.product()
        data={'token':str(uuid.uuid4()),'date':str(self.day),'customer':'ফর্ম পরীক্ষা','phone':'TEST','address':'পরীক্ষার ঠিকানা','cod':'on','delivery_charge':'0','courier_cost':'100','parcel_cost':'20','cod_fee':'10','discount':'0','items-TOTAL_FORMS':'1','items-INITIAL_FORMS':'0','items-MIN_NUM_FORMS':'0','items-MAX_NUM_FORMS':'1000','items-0-product':str(p.pk),'items-0-quantity':'1','items-0-price':'1250','items-0-discount':'0','combos-TOTAL_FORMS':'0','combos-INITIAL_FORMS':'0','combos-MIN_NUM_FORMS':'0','combos-MAX_NUM_FORMS':'1000'}
        r=self.client.post('/orders/new/',data)
        self.assertEqual(r.status_code,302,r.context['form'].errors if r.status_code!=302 else '')
        self.assertEqual(Order.objects.get().total,1250)
        r=self.client.post('/expenses/ads/new/',{'token':str(uuid.uuid4()),'date':str(self.day),'description':'Ads form','amount':'60','fee':'0','paid':'60','cash_account':str(self.cash.pk)})
        self.assertEqual(r.status_code,302,r.context['form'].errors if r.status_code!=302 else '')
        self.assertEqual(Expense.objects.get().paid,60)
    def test_purchase_form_post_with_iso_date(self):
        p=self.product(qty=0)
        data={'token':str(uuid.uuid4()),'date':str(self.day),'supplier':'ফর্ম সরবরাহকারী','currency':'BDT','exchange_rate':'1','shipping':'10','duty':'0','transport':'0','paid':'0','items-TOTAL_FORMS':'1','items-INITIAL_FORMS':'0','items-MIN_NUM_FORMS':'0','items-MAX_NUM_FORMS':'1000','items-0-product':str(p.pk),'items-0-quantity':'2','items-0-rate':'100','items-0-batch':'TEST-BATCH'}
        r=self.client.post('/purchases/new/',data)
        self.assertEqual(r.status_code,302,r.context['form'].errors if r.status_code!=302 else '')
        self.assertEqual(Inventory.objects.get(product=p).value,210)

class ConcurrencyTests(Fixture,TransactionTestCase):
    reset_sequences=True
    def setUp(self): self.prepare()
    def test_two_admins_cannot_reserve_last_item(self):
        p=self.product();a=self.order(p);b=self.order(p);barrier=Barrier(2);uid=self.user.pk
        def reserve(pk):
            connections.close_all()
            try:
                user=User.objects.get(pk=uid);barrier.wait(timeout=10)
                try: s.transition_order(user,pk,'confirm',timezone.localdate());return 'ok'
                except ValidationError: return 'no-stock'
            finally: connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool: result=list(pool.map(reserve,[a.pk,b.pk]))
        self.assertCountEqual(result,['ok','no-stock']);self.assertEqual(Inventory.objects.get(product=p).reserved,1)

    def test_same_order_token_in_parallel_is_one_order(self):
        p=self.product();uid=self.user.pk;pid=p.pk;token=uuid.uuid4();barrier=Barrier(2);today=self.day
        def make(_):
            connections.close_all()
            try:
                user=User.objects.get(pk=uid);product=Product.objects.get(pk=pid);barrier.wait(timeout=10)
                obj=s.create_order(user,{'date':today,'customer':'Parallel','phone':'TEST','address':'Test'},[{'product':product,'quantity':1,'price':1250}],[],token)
                return obj.pk
            finally: connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool: ids=list(pool.map(make,[1,2]))
        self.assertEqual(ids[0],ids[1]);self.assertEqual(Order.objects.filter(token=token).count(),1)

class AdditionalFinancialTests(Fixture,TestCase):
    def setUp(self): self.prepare()
    def test_opening_receivable_and_payable_do_not_change_profit(self):
        ar=s.opening_balance(self.user,self.day,'Old customer',Account.objects.get(code='1100'),500,uuid.uuid4())
        ap=s.opening_balance(self.user,self.day,'Old supplier',Account.objects.get(code='2000'),200,uuid.uuid4())
        s.settle_opening(self.user,ar.pk,500,self.cash,self.day,uuid.uuid4());s.settle_opening(self.user,ap.pk,200,self.cash,self.day,uuid.uuid4())
        self.assertEqual(summary(self.day,self.day)['net_profit'],0)
        self.assertEqual(balances(self.day)['cash'],300);self.assert_balanced()
    def test_expired_batch_cannot_be_reserved(self):
        p=self.product(qty=0)
        s.opening_stock(self.user,p,1,100,self.day,expiry=self.day-timedelta(days=1),token=uuid.uuid4())
        o=self.order(p)
        with self.assertRaises(ValidationError): s.transition_order(self.user,o.pk,'confirm',self.day)
        self.assertEqual(Inventory.objects.get(product=p).reserved,0)
    def test_ad_reversal_in_a_later_period_matches_dashboard(self):
        yesterday=self.day-timedelta(days=1)
        e=s.record_expense(self.user,{'date':yesterday,'kind':'ads','description':'Earlier expense','amount':60,'fee':5},uuid.uuid4())
        s.reverse_expense(self.user,e.pk,self.day,'Correction')
        self.client.force_login(self.user)
        r=self.client.get('/ads/',{'start':str(self.day),'end':str(self.day)})
        self.assertEqual(r.context['totals']['total'],Decimal('-65'))
        self.assertEqual(r.context['totals']['fee'],Decimal('-5'))
        self.assertEqual(summary(yesterday,yesterday)['ads'],Decimal('65'))
    def test_additional_new_forms_render(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/accounts/opening/').status_code,200)
    def test_date_inputs_have_browser_compatible_iso_values(self):
        from .forms import OrderForm,ProductionForm,CompanyForm
        self.assertIn(f'value="{self.day.isoformat()}"',str(OrderForm()['date']))
        self.assertIn(f'value="{self.day.isoformat()}"',str(ProductionForm()['date']))
    def test_backdated_stock_change_cannot_rewrite_inventory_history(self):
        p=self.product()
        with self.assertRaises(ValidationError): s.opening_stock(self.user,p,1,100,self.day-timedelta(days=1),token=uuid.uuid4())
        self.assertEqual(Inventory.objects.get(product=p).quantity,1)

class BackupIntegrationTests(Fixture,TransactionTestCase):
    def setUp(self): self.prepare()
    def test_dump_zip_checksum_and_restore_into_isolated_database(self):
        import zipfile,subprocess,psycopg
        from psycopg import sql
        from .reporting import backup,validate_backup,pg_args,pg_environment
        from django.conf import settings
        self.deliver(self.order(self.product()))
        restore_name='esay_restore_test_'+uuid.uuid4().hex[:12]
        with tempfile.TemporaryDirectory() as temp:
            temp=Path(temp);media=temp/'media';media.mkdir();(media/'sample.txt').write_text('media integrity',encoding='utf-8')
            with override_settings(BACKUP_ROOT=temp/'backups',MEDIA_ROOT=media):
                record=backup('test');path=validate_backup(record)
                with zipfile.ZipFile(path) as z:
                    dump=temp/'database.dump';dump.write_bytes(z.read('database.dump'))
                    self.assertEqual(z.read('media/sample.txt'),b'media integrity')
                db=settings.DATABASES['default']
                with psycopg.connect(host=db['HOST'],port=db['PORT'],user=db['USER'],password=db['PASSWORD'],dbname='postgres',autocommit=True) as conn:
                    conn.execute(sql.SQL('CREATE DATABASE {} OWNER esay_app').format(sql.Identifier(restore_name)))
                    try:
                        subprocess.run([str(settings.BASE_DIR/'runtime/pgsql/bin/pg_restore.exe'),*pg_args(),'--no-owner','--no-privileges','--single-transaction','-d',restore_name,str(dump)],env=pg_environment(),check=True,capture_output=True,timeout=60)
                        with psycopg.connect(host=db['HOST'],port=db['PORT'],user=db['USER'],password=db['PASSWORD'],dbname=restore_name) as restored:
                            self.assertEqual(restored.execute('SELECT COUNT(*) FROM core_order').fetchone()[0],1)
                            debit,credit=restored.execute('SELECT SUM(debit),SUM(credit) FROM core_journalline').fetchone();self.assertEqual(debit,credit)
                    finally:
                        self.assertTrue(restore_name.startswith('esay_restore_test_'))
                        conn.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(restore_name)))
                path.write_bytes(path.read_bytes()+b'changed')
                with self.assertRaises(ValidationError): validate_backup(record)

class SchedulerTests(Fixture,TestCase):
    def setUp(self): self.prepare()
    def test_missed_half_month_reports_and_idempotent_scheduler(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from .reporting import run_due_jobs
        company=Company.objects.first();company.start_date=date(2024,2,1);company.save()
        def fake_backup(kind='manual',today=None): return Backup.objects.create(date=today or timezone.localdate(),kind=kind,path=uuid.uuid4().hex+'.zip',checksum='test')
        with tempfile.TemporaryDirectory() as temp,override_settings(REPORT_ROOT=Path(temp)),patch('core.reporting.backup',side_effect=fake_backup):
            before=datetime(2024,3,1,0,9,tzinfo=ZoneInfo('Asia/Dhaka'))
            run_due_jobs(before);self.assertEqual(Report.objects.count(),1)
            now=datetime(2024,3,1,0,10,tzinfo=ZoneInfo('Asia/Dhaka'))
            run_due_jobs(now);self.assertEqual(Report.objects.count(),3)
            run_due_jobs(now);self.assertEqual(Report.objects.count(),3)
            run_due_jobs(now.replace(minute=20));self.assertEqual(Backup.objects.count(),2)
            run_due_jobs(now.replace(minute=30));self.assertEqual(Backup.objects.count(),2)


class SignupTests(Fixture, TestCase):
    def setUp(self):
        self.prepare()
        self.signup_data = {
            'first_name': 'Store staff',
            'username': 'store-staff-test',
            'password1': 'Some-example-passphrase-52!',
            'password2': 'Some-example-passphrase-52!',
        }

    def test_signup_is_inactive_until_owner_approves_as_admin(self):
        response = self.client.post('/signup/', {**self.signup_data, 'role': 'owner', 'is_superuser': 'true'}, follow=True)
        self.assertContains(response, 'অ্যাকাউন্ট তৈরি হয়েছে। Owner অনুমোদন দিলে লগইন করতে পারবেন।')
        account = User.objects.get(username=self.signup_data['username'])
        self.assertFalse(account.is_active or account.is_superuser or account.is_staff)
        self.assertEqual(account.profile.role, Profile.PENDING)
        self.assertTrue(account.check_password(self.signup_data['password1']))
        self.assertFalse(self.client.login(username=account.username, password=self.signup_data['password1']))

        approval = f'/settings/users/{account.pk}/approve/'
        self.assertEqual(self.client.post(approval).status_code, 302)
        admin = User.objects.create_user('store-admin-test')
        Profile.objects.create(user=admin, role='admin')
        self.client.force_login(admin)
        self.assertEqual(self.client.post(approval).status_code, 403)

        self.client.force_login(self.user)
        self.assertContains(self.client.get('/settings/'), 'Admin হিসেবে অনুমোদন করুন')
        self.assertEqual(self.client.get(approval).status_code, 405)
        self.client.post(f'/settings/users/{account.pk}/toggle/')
        account.refresh_from_db()
        self.assertFalse(account.is_active)
        self.assertEqual(self.client.post(approval, {'role': 'owner'}).status_code, 302)
        self.client.post(approval)
        account.refresh_from_db()
        self.assertTrue(account.is_active)
        self.assertEqual(account.profile.role, 'admin')
        self.assertFalse(account.is_superuser or account.is_staff)
        self.assertEqual(Audit.objects.filter(action='approve_signup', actor=self.user, object_id=str(account.pk)).count(), 1)

        self.client.logout()
        response = self.client.post('/login/', {'username': account.username, 'password': self.signup_data['password1']})
        self.assertRedirects(response, '/')
        self.assertEqual(self.client.get('/orders/new/').status_code, 200)
        self.assertEqual(self.client.get('/expenses/ads/new/').status_code, 200)
        self.assertEqual(self.client.get('/settings/').status_code, 403)

    def test_signup_rejects_existing_usernames_and_weak_passwords(self):
        weak = {**self.signup_data, 'password1': '123', 'password2': '123'}
        self.assertEqual(self.client.post('/signup/', weak).status_code, 200)
        self.assertFalse(User.objects.filter(username=weak['username']).exists())
        self.assertEqual(self.client.post('/signup/', self.signup_data).status_code, 302)
        duplicate = {**self.signup_data, 'username': self.signup_data['username'].upper()}
        response = self.client.post('/signup/', duplicate)
        self.assertTrue(response.context['form'].errors['username'])
        self.assertEqual(User.objects.filter(username__iexact=duplicate['username']).count(), 1)

    def test_signup_pages_are_bilingual_and_require_csrf(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        self.assertContains(client.get('/login/'), 'অ্যাকাউন্ট খুলুন')
        self.assertContains(client.get('/signup/'), 'অ্যাকাউন্ট খুলুন')
        self.assertEqual(client.post('/signup/', self.signup_data).status_code, 403)
        self.assertFalse(User.objects.filter(username=self.signup_data['username']).exists())
        client.post('/language/', {'language': 'en', 'next': '/signup/'}, HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value)
        self.assertContains(client.get('/login/'), 'Sign up')
        self.assertContains(client.get('/signup/'), 'Create your own account.')
        self.assertContains(client.get('/signup/'), 'Confirm password')


class AdminAccessTests(Fixture, TestCase):
    def setUp(self):
        from django.test import Client
        self.prepare()
        self.admin = User.objects.create_user('store-admin-access-test')
        Profile.objects.create(user=self.admin, role=Profile.ADMIN)
        self.admin_client = Client()
        self.admin_client.force_login(self.admin)
        self.client.force_login(self.user)
        self.url = f'/settings/users/{self.admin.pk}/access/'

    def test_owner_can_grant_and_revoke_full_access_in_same_admin_session(self):
        self.assertContains(self.client.get(f'/settings/users/{self.admin.pk}/'), 'অ্যাকাউন্টের অনুমতি')
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(self.admin_client.get('/orders/new/').status_code, 200)
        self.assertEqual(self.admin_client.get('/settings/').status_code, 403)
        self.assertEqual(self.admin_client.post(self.url, {'level': 'full'}).status_code, 403)

        product = self.product(qty=0)
        with self.assertRaises(ValidationError):
            s.opening_stock(self.admin, product, 1, 50, self.day)
        self.assertRedirects(self.client.post(self.url, {'level': 'full'}), '/settings/')
        self.assertContains(self.client.get(f'/settings/users/{self.admin.pk}/'), 'পূর্ণ Admin')
        self.client.post(self.url, {'level': 'full'})
        self.assertEqual(Audit.objects.filter(action='change_admin_access').count(), 1)
        for path in ['/orders/new/', '/stock/opening/', '/accounts/cash/', '/accounts/journal/', '/accounts/opening/', '/settings/period/']:
            self.assertEqual(self.admin_client.get(path).status_code, 200, path)
        self.assertContains(self.admin_client.get('/settings/'), 'ব্যবহারকারী ও অ্যাক্সেস')
        response = self.admin_client.get('/settings/?tab=workspace')
        self.assertContains(response, 'প্রতিষ্ঠানের তথ্য')
        self.assertEqual(self.admin_client.post(self.url, {'level': 'standard'}).status_code, 403)
        self.assertEqual(self.admin_client.get('/settings/users/new/').status_code, 403)
        self.assertEqual(self.admin_client.post('/backups/new/').status_code, 403)
        self.assertEqual(self.admin_client.get('/backups/1/restore/').status_code, 403)

        fresh_admin = User.objects.get(pk=self.admin.pk)
        s.opening_stock(fresh_admin, product, 1, 50, self.day)
        self.assertEqual(Inventory.objects.get(product=product).quantity, 1)
        self.assertRedirects(self.client.post(self.url, {'level': 'standard'}), '/settings/')
        self.assertEqual(self.admin_client.get('/settings/').status_code, 403)
        self.assertEqual(self.admin_client.get('/orders/new/').status_code, 200)
        self.assertEqual(Audit.objects.filter(action='change_admin_access').count(), 2)

    def test_user_management_cannot_create_another_owner_or_grant_to_pending(self):
        data = {
            'username': 'added-store-admin', 'first_name': 'Store Admin', 'role': 'owner',
            'password1': 'An-example-passphrase-419!', 'password2': 'An-example-passphrase-419!',
        }
        self.assertRedirects(self.client.post('/settings/users/new/', data), '/settings/')
        new_user = User.objects.get(username=data['username'])
        self.assertFalse(new_user.is_superuser or new_user.is_staff)
        self.assertEqual(new_user.profile.role, Profile.ADMIN)

        pending = User.objects.create_user('pending-admin-access-test', is_active=False)
        Profile.objects.create(user=pending, role=Profile.PENDING)
        for target in [pending, self.user]:
            self.assertRedirects(self.client.post(f'/settings/users/{target.pk}/access/', {'level': 'full'}), '/settings/')
        self.assertEqual(Profile.objects.get(user=pending).role, Profile.PENDING)
        self.assertEqual(User.objects.filter(is_superuser=True).count(), 1)
        self.assertFalse(Audit.objects.filter(action='change_admin_access').exists())
