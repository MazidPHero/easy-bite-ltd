from datetime import timedelta
from decimal import Decimal
from django.db.models import Sum, F, DecimalField, ExpressionWrapper
from .models import Account, JournalLine, Order, Inventory, StockLot

ZERO=Decimal('0')

def account_totals(start=None,end=None):
    qs=JournalLine.objects.all()
    if start: qs=qs.filter(journal__date__gte=start)
    if end: qs=qs.filter(journal__date__lte=end)
    rows=qs.values('account__code').annotate(d=Sum('debit'),c=Sum('credit'))
    return {x['account__code']:(x['d'] or ZERO,x['c'] or ZERO) for x in rows}

def summary(start,end):
    totals=account_totals(start,end)
    accounts=list(Account.objects.all())
    def net(code):
        d,c=totals.get(code,(ZERO,ZERO));return c-d
    income=sum((net(a.code) for a in accounts if a.kind=='income'),ZERO)
    expenses=sum((-net(a.code) for a in accounts if a.kind=='expense'),ZERO)
    ads=-net('5100')
    cogs=-net('5000')-net('5010')
    cash=sum((d-c for code,(d,c) in totals.items() if code in {a.code for a in accounts if a.is_cash}),ZERO)
    counts=Order.objects.filter(date__range=(start,end)).values('state').annotate(n=__import__('django.db.models',fromlist=['Count']).Count('id'))
    states={x['state']:x['n'] for x in counts}
    return {'sales':income,'costs':expenses,'ads':ads,'cogs':cogs,'net_profit':income-expenses,'cash_change':cash,'order_count':sum(states.values()),'delivered':Order.objects.filter(delivered_on__range=(start,end)).count(),'pending':sum(states.get(x,0) for x in ['draft','confirmed','shipped']),'returned':states.get('returned',0)+states.get('partial_return',0),'cancelled':states.get('cancelled',0),'states':states}

def balances(end):
    totals=account_totals(end=end)
    rows=[]
    for a in Account.objects.all():
        d,c=totals.get(a.code,(ZERO,ZERO));raw=d-c
        rows.append({'account':a,'debit':d,'credit':c,'raw':raw,'balance':raw if a.kind in ['asset','expense'] else -raw,'trial_debit':max(raw,ZERO),'trial_credit':max(-raw,ZERO)})
    income=sum((r['balance'] for r in rows if r['account'].kind=='income'),ZERO)
    expense=sum((r['balance'] for r in rows if r['account'].kind=='expense'),ZERO)
    return {'rows':rows,'assets':sum((r['balance'] for r in rows if r['account'].kind=='asset'),ZERO),'liabilities':sum((r['balance'] for r in rows if r['account'].kind=='liability'),ZERO),'equity':sum((r['balance'] for r in rows if r['account'].kind=='equity'),ZERO),'retained':income-expense,'cash':sum((r['balance'] for r in rows if r['account'].is_cash),ZERO),'receivables':sum((r['balance'] for r in rows if r['account'].code in ['1100','1110']),ZERO),'payables':sum((r['balance'] for r in rows if r['account'].code in ['2000','2020','2030','2040']),ZERO),'trial_debit':sum((r['trial_debit'] for r in rows),ZERO),'trial_credit':sum((r['trial_credit'] for r in rows),ZERO)}

def daily_chart(start,end):
    qs=JournalLine.objects.filter(journal__date__range=(start,end))
    rows=qs.values('journal__date','account__kind','account__code').annotate(d=Sum('debit'),c=Sum('credit'))
    by_day={}
    for r in rows:
        day=by_day.setdefault(r['journal__date'],{'sales':ZERO,'costs':ZERO,'ads':ZERO})
        if r['account__kind']=='income': day['sales']+=r['c']-r['d']
        if r['account__kind']=='expense': day['costs']+=r['d']-r['c']
        if r['account__code']=='5100': day['ads']+=r['d']-r['c']
    order_rows=Order.objects.filter(date__range=(start,end)).values('date').annotate(n=__import__('django.db.models',fromlist=['Count']).Count('id'))
    counts={x['date']:x['n'] for x in order_rows}
    data={'labels':[],'sales':[],'profit':[],'ads':[],'orders':[]}
    date=start
    while date<=end:
        day=by_day.get(date,{'sales':ZERO,'costs':ZERO,'ads':ZERO})
        data['labels'].append(date.strftime('%d %b'));data['sales'].append(float(day['sales']));data['profit'].append(float(day['sales']-day['costs']));data['ads'].append(float(day['ads']));data['orders'].append(counts.get(date,0));date+=timedelta(days=1)
    return data

def cashflow(start,end):
    rows=JournalLine.objects.filter(account__is_cash=True,journal__date__range=(start,end)).values('journal__cashflow').annotate(d=Sum('debit'),c=Sum('credit'))
    return {r['journal__cashflow']:r['d']-r['c'] for r in rows}
