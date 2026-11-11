"""Transactional accounting and inventory operations. All monetary arithmetic is Decimal."""
import uuid
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from django.utils.translation import gettext as _
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum, F
from django.utils import timezone
from .models import *
from .permissions import account_role as role

CENT = Decimal('.01')
QTY = Decimal('.001')
RATE = Decimal('.000001')

def decimal(value):
    try:
        result = Decimal(str(value or 0))
        if not result.is_finite(): raise ValueError()
        return result
    except (ValueError, InvalidOperation):
        raise ValidationError(_('সঠিক সংখ্যা লিখুন।'))

def money(value): return decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
def quantity(value): return decimal(value).quantize(QTY, rounding=ROUND_HALF_UP)
def require(condition, message):
    if not condition: raise ValidationError(message)

FULL_ACCESS_ROLES = ('owner', Profile.FULL_ADMIN)
WRITE_ROLES = (*FULL_ACCESS_ROLES, Profile.ADMIN)


def require_full_access(user):
    require(role(user) in FULL_ACCESS_ROLES, _('এই কাজের জন্য পূর্ণ অনুমতি প্রয়োজন।'))


def writer(user):
    require(role(user) in WRITE_ROLES, _('আপনার পরিবর্তন করার অনুমতি নেই।'))

def audit(user, action, obj, details=None):
    Audit.objects.create(actor=user, action=action, object_type=obj.__class__.__name__, object_id=str(obj.pk), details=details or {})

def open_date(date):
    if transaction.get_connection().in_atomic_block:
        with transaction.get_connection().cursor() as cursor: cursor.execute('SELECT pg_advisory_xact_lock_shared(8331099)')
    require(date <= timezone.localdate(), _('ভবিষ্যতের তারিখে চূড়ান্ত লেনদেন করা যাবে না।'))
    require(not PeriodLock.objects.filter(locked=True, start__lte=date, end__gte=date).exists(), _('এই সময়ের হিসাব বন্ধ। পূর্ণ অনুমতি থাকলে কারণ দিয়ে সময়টি খুলতে পারবেন।'))

def account(code): return Account.objects.get(code=str(code), active=True)

def request_lock(token):
    with transaction.get_connection().cursor() as cursor: cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))',[str(token)])


def next_product_sku():
    codes = Product.objects.filter(sku__iregex=r'^EB-[0-9]+$').values_list('sku', flat=True)
    serial = max((int(code[3:]) for code in codes if len(code) <= 15), default=0) + 1
    return f'EB-{serial:04d}'


@transaction.atomic
def save_product_form(user, form):
    request_lock('product-sku')
    if not form.is_valid():
        return None
    product = form.save(commit=False)
    new = product._state.adding
    if not product.sku:
        product.sku = next_product_sku()
    product.save()
    Inventory.objects.get_or_create(product=product)
    audit(user, 'add_product' if new else 'edit_product', product, {'fields': form.changed_data})
    return product

def allocate(total, weights):
    """Allocate cents deterministically; preserve the exact total."""
    total = money(total)
    weights = [decimal(w) for w in weights]
    require(total >= 0 and all(w >= 0 for w in weights), _('বরাদ্দের পরিমাণ সঠিক নয়।'))
    if not weights: return []
    denominator = sum(weights)
    require(denominator > 0 or total == 0, _('মূল্য ভাগ করতে আইটেমগুলোর স্বতন্ত্র বিক্রয়দর দিন।'))
    if not denominator: return [ZERO] * len(weights)
    # Largest remainder avoids negative final lines when many small amounts round up.
    exact = [total * w / denominator for w in weights]
    result = [x.quantize(CENT, rounding='ROUND_DOWN') for x in exact]
    remainder = int((total - sum(result)) / CENT)
    ranking = sorted(range(len(weights)), key=lambda i: (exact[i]-result[i], -i), reverse=True)
    for i in ranking[:remainder]: result[i] += CENT
    return result

def post(user, date, memo, key, rows, source='', source_id='', cashflow='operating', reverses=None):
    open_date(date)
    existing = Journal.objects.filter(key=key).first()
    if existing: return existing
    require(transaction.get_connection().in_atomic_block, 'Posting requires a transaction.')
    prepared = []
    for code, debit, credit in rows:
        debit, credit = money(debit), money(credit)
        require(debit >= 0 and credit >= 0 and not (debit and credit), _('অবৈধ হিসাব এন্ট্রি।'))
        if debit or credit: prepared.append((account(code), debit, credit))
    require(prepared and sum(x[1] for x in prepared) == sum(x[2] for x in prepared), _('ডেবিট এবং ক্রেডিট সমান হতে হবে।'))
    journal = Journal.objects.create(date=date, memo=memo[:240], key=key, source=source, source_id=str(source_id), cashflow=cashflow, created_by=user, reverses=reverses)
    JournalLine.objects.bulk_create([JournalLine(journal=journal, account=a, debit=d, credit=c) for a,d,c in prepared])
    return journal

def lock_products(ids):
    products = list(Product.objects.select_for_update().filter(id__in=sorted(set(ids))).order_by('id'))
    require(len(products) == len(set(ids)), _('একটি পণ্য পাওয়া যায়নি।'))
    for product in products: Inventory.objects.get_or_create(product=product)
    return {x.product_id: x for x in Inventory.objects.select_for_update().filter(product_id__in=ids).order_by('product_id')}

def stock_date(product,date):
    latest=StockMovement.objects.filter(product=product).order_by('-date').values_list('date',flat=True).first()
    require(not latest or date>=latest,_('{}: স্টকের লেনদেন তারিখের ক্রমে দিন। সর্বশেষ স্টক পরিবর্তন {}।').format(product.name, latest))

def receive(user, product, qty, value, date, source, batch='', expiry=None):
    qty, value = quantity(qty), money(value)
    require(qty > 0 and value >= 0, _('পরিমাণ ধনাত্মক এবং কস্ট শূন্য বা বেশি হতে হবে।'))
    inv = lock_products([product.pk])[product.pk]
    stock_date(product,date)
    inv.quantity += qty
    inv.value += value
    inv.save()
    StockLot.objects.create(product=product, batch=batch or source, received=date, expiry=expiry, quantity=qty, remaining=qty, source=source)
    StockMovement.objects.create(date=date, product=product, location='warehouse', quantity=qty, value=value, source=source, actor=user)

def consume(user, product, qty, date, source, reserved=False):
    qty = quantity(qty)
    inv = lock_products([product.pk])[product.pk]
    stock_date(product,date)
    require(qty > 0 and (inv.reserved if reserved else inv.available) >= qty, _('{}: পর্যাপ্ত ব্যবহারযোগ্য স্টক নেই।').format(product.name))
    require(inv.average_cost is not None, _('{}: কস্ট অনির্ধারিত।').format(product.name))
    cost = inv.value if inv.quantity == qty else money(inv.value * qty / inv.quantity)
    inv.quantity -= qty
    inv.value -= cost
    if reserved: inv.reserved -= qty
    inv.save()
    left = qty
    lots = StockLot.objects.select_for_update().filter(product=product, remaining__gt=0).filter(Q(expiry__isnull=True)|Q(expiry__gte=date))
    for lot in lots:
        if not left: break
        take = min(left, lot.remaining)
        lot.remaining -= take
        lot.save(update_fields=['remaining'])
        left -= take
    require(left == 0, _('ব্যাচ ও স্টকের পরিমাণ মেলেনি।'))
    StockMovement.objects.create(date=date, product=product, location='warehouse', quantity=-qty, value=-cost, source=source, actor=user)
    return cost

@transaction.atomic
def opening_stock(user, product, qty, unit_cost, date, batch='', expiry=None, token=None):
    require_full_access(user)
    request_lock(token or uuid.uuid4())
    key = f'opening:{token or uuid.uuid4()}'
    if Journal.objects.filter(key=key).exists(): return
    require(decimal(unit_cost) > 0, _('শুরুর স্টকের প্রকৃত ইউনিট কস্ট দিন।'))
    cost = money(quantity(qty) * decimal(unit_cost))
    open_date(date)
    receive(user, product, qty, cost, date, key, batch, expiry)
    post(user, date, f'শুরুর স্টক · {product.name}', key, [('1200', cost, 0), ('3000', 0, cost)], 'opening')
    audit(user, 'opening_stock', product, {'quantity': str(qty), 'cost': str(cost)})

def use_budget(allocation, amount, date, source, description):
    if not allocation or not amount: return
    allocation = Allocation.objects.select_for_update().get(pk=allocation.pk)
    require(allocation.active, _('এই বাজেট বন্ধ।'))
    require(amount <= allocation.amount - allocation.used, _('বরাদ্দ বাজেটের অবশিষ্ট টাকার চেয়ে ব্যবহার বেশি।'))
    AllocationUsage.objects.get_or_create(source=source, defaults={'allocation': allocation, 'date': date, 'amount': amount, 'description': description[:200]})

@transaction.atomic
def create_purchase(user, header, lines, token, *, landed_values=None):
    writer(user)
    request_lock(token)
    existing = Purchase.objects.filter(token=token).first()
    if existing: return existing
    date = header['date']; open_date(date)
    require(lines, _('কমপক্ষে একটি পণ্য দিন।'))
    lock_products([x['product'].pk for x in lines])
    exchange = decimal(header.get('exchange_rate', 1))
    require(exchange > 0, _('বিনিময় হার শূন্যের বেশি হতে হবে।'))
    bases = []
    for line in lines:
        qty, rate = quantity(line['quantity']), decimal(line['rate'])
        require(qty > 0 and (rate > 0 if landed_values is None else rate >= 0),
                _('ক্রয়ের পরিমাণ ও দর যাচাই করুন।'))
        bases.append(money(qty * rate * exchange))
    extras = sum(money(header.get(x, 0)) for x in ['shipping','duty','transport'])
    require(extras >= 0, _('খরচ ঋণাত্মক হতে পারে না।'))
    if landed_values is None:
        landed_values = [base + share for base, share in zip(bases, allocate(extras, bases))]
    else:
        require(len(landed_values) == len(lines) and all(value >= 0 for value in landed_values),
                _('চালানের পণ্যভিত্তিক কস্ট যাচাই করুন।'))
    purchase = Purchase.objects.create(token=token, date=date, supplier=header['supplier'], reference=header.get('reference',''), currency=header.get('currency','BDT'), exchange_rate=exchange, shipping=money(header.get('shipping',0)), duty=money(header.get('duty',0)), transport=money(header.get('transport',0)), total=sum(landed_values), notes=header.get('notes',''), actor=user)
    for i, (line, value) in enumerate(zip(lines, landed_values)):
        batch = line.get('batch') or f'PUR-{purchase.pk}-{i+1}'
        PurchaseLine.objects.create(purchase=purchase, product=line['product'], quantity=quantity(line['quantity']), rate=line['rate'], allocated_cost=value, batch=batch, expiry=line.get('expiry'))
        receive(user, line['product'], line['quantity'], value, date, f'purchase:{purchase.pk}', batch, line.get('expiry'))
    post(user, date, f'ক্রয় · {purchase.supplier}', f'purchase:{purchase.pk}', [('1200',purchase.total,0),('2000',0,purchase.total)], 'purchase', purchase.pk)
    paid = money(header.get('paid', 0))
    if paid: pay_document(user, 'purchase', purchase.pk, paid, header['cash_account'], date, f'initial-{token}', header.get('funding'))
    audit(user, 'purchase', purchase)
    return purchase

@transaction.atomic
def produce(user, header, inputs, token):
    writer(user)
    request_lock(token)
    existing = Production.objects.filter(token=token).first()
    if existing: return existing
    date = header['date']; open_date(date)
    product = header['product']; output = quantity(header['output_quantity'])
    require(output > 0 and inputs, _('উৎপাদন ও ব্যবহৃত উপকরণের পরিমাণ দিন।'))
    require(all(x['product'].pk != product.pk for x in inputs), _('একই পণ্য ইনপুট ও আউটপুট হতে পারে না।'))
    lock_products([product.pk] + [x['product'].pk for x in inputs])
    costs = [consume(user, x['product'], x['quantity'], date, f'production:{token}') for x in inputs]
    overhead = sum(money(header.get(x,0)) for x in ['labor','electricity','other_cost'])
    loss = money(header.get('abnormal_loss', 0))
    total = sum(costs) + overhead - loss
    require(loss >= 0 and total > 0, _('অস্বাভাবিক ক্ষতি মোট কস্টের চেয়ে কম হতে হবে।'))
    production = Production.objects.create(token=token, date=date, product=product, output_quantity=output, dry_weight=header.get('dry_weight'), labor=money(header.get('labor',0)), electricity=money(header.get('electricity',0)), other_cost=money(header.get('other_cost',0)), abnormal_loss=loss, total_cost=total, batch=header.get('batch') or f'MFG-{str(token)[:8]}', expiry=header.get('expiry'), notes=header.get('notes',''), actor=user)
    for line, cost in zip(inputs,costs): ProductionInput.objects.create(production=production, product=line['product'], quantity=quantity(line['quantity']), cost=cost)
    receive(user, product, output, total, date, f'production:{production.pk}', production.batch, production.expiry)
    post(user, date, f'উৎপাদন · {product.name}', f'production:{production.pk}', [('1200',total,0),('5050',loss,0),('1200',0,sum(costs)),('2030',0,overhead)], 'production', production.pk)
    paid = money(header.get('paid', 0))
    if paid: pay_document(user, 'production', production.pk, paid, header['cash_account'], date, f'initial-{token}', header.get('funding'))
    audit(user, 'production', production)
    return production

def combo_lines(combo, count, gift_id=None):
    require(combo.active and (not combo.starts or combo.starts <= timezone.localdate()) and (not combo.ends or combo.ends >= timezone.localdate()), _('কম্বোটি এখন চালু নেই।'))
    count = int(count)
    require(count > 0, _('কম্বোর পরিমাণ দিন।'))
    members = list(combo.items.select_related('product'))
    choices = [x for x in members if x.gift_choice]
    if choices:
        chosen = [x for x in choices if x.product_id == int(gift_id or 0)]
        require(len(chosen) == 1, _('কম্বোর জন্য একটি গিফট নির্বাচন করুন।'))
        members = [x for x in members if not x.gift_choice] + chosen
    paid = [x for x in members if not x.gift]
    require(paid, _('কম্বোতে চার্জযোগ্য পণ্য নেই।'))
    require(all(x.product.active for x in members), _('কম্বোর একটি পণ্য বন্ধ রয়েছে।'))
    require(all(x.product.selling_price and x.product.selling_price > 0 for x in paid), _('কম্বোর প্রতিটি চার্জযোগ্য পণ্যের স্বতন্ত্র বিক্রয়দর দিন।'))
    shares = allocate(combo.price * count, [x.product.selling_price*x.quantity*count for x in paid])
    rows=[]
    for member in members:
        qty=quantity(member.quantity*count)
        total=ZERO if member.gift else shares[paid.index(member)]
        rows.append({'product':member.product,'quantity':qty,'price':money(total/qty),'net':total,'gift':member.gift,'combo_name':combo.name})
    return rows

@transaction.atomic
def create_order(user, header, lines, combos, token):
    writer(user)
    request_lock(token)
    existing = Order.objects.filter(token=token).first()
    if existing: return existing
    for combo_id in sorted({int(x[0]) for x in combos}): request_lock('combo:'+str(combo_id))
    open_date(header['date'])
    snapshots=[]; combo_records=[]; free=False
    for combo_id, count, gift in combos:
        combo=Combo.objects.select_for_update().get(pk=combo_id)
        snapshots.extend({**line, 'combo_index': len(combo_records)} for line in combo_lines(combo,count,gift))
        combo_records.append((combo,int(count)))
        free=free or combo.free_delivery
    for row in lines:
        p = row['product']
        entered_qty = decimal(row['quantity'])
        require(p.unit != 'pack' or entered_qty == entered_qty.to_integral_value(),
                _('প্যাক বা পিসের পরিমাণ পূর্ণ সংখ্যায় দিন।'))
        qty=quantity(entered_qty); price=money(row.get('price',p.selling_price)); discount=money(row.get('discount',0)); gift=bool(row.get('gift'))
        require(p.active, _('{}: পণ্যটি চালু করুন।').format(p.name))
        require(qty>0 and price>=0 and discount>=0 and discount<=money(qty*price), _('আইটেমের পরিমাণ, দাম বা ডিসকাউন্ট সঠিক নয়।'))
        if not gift and (p.selling_price is None or price!=p.selling_price): require(header.get('override_reason'), _('বিক্রয়দর পরিবর্তনের কারণ লিখুন।'))
        snapshots.append({'product':p,'quantity':qty,'price':ZERO if gift else price,'net':ZERO if gift else money(qty*price)-discount,'gift':gift,'discount':discount})
    require(snapshots, _('অর্ডারে অন্তত একটি আইটেম যোগ করুন।'))
    discount=money(header.get('discount',0)); eligible=[x for x in snapshots if not x['gift']]
    require(0<=discount<=sum((x['net'] for x in eligible),ZERO), _('অর্ডার ডিসকাউন্ট বিক্রয়মূল্যের চেয়ে বেশি।'))
    discounts=allocate(discount,[x['net'] for x in eligible])
    for item, share in zip(eligible, discounts): item['net']-=share;item['discount']=item.get('discount',ZERO)+share
    delivery=money(header.get('delivery_charge',0))
    if free and not header.get('delivery_override'): delivery=ZERO
    if free and delivery: require(header.get('override_reason'), _('ফ্রি ডেলিভারি পরিবর্তনের কারণ লিখুন।'))
    method = header.get('payment_method') or ''
    require(not method or method in Order.PaymentMethod.values, _('সঠিক পেমেন্টের মাধ্যম নির্বাচন করুন।'))
    cod = method == Order.PaymentMethod.COD if method else header.get('cod', True)
    received = money(header.get('received_amount'))
    wallet_codes = {Order.PaymentMethod.BKASH: '1010', Order.PaymentMethod.NAGAD: '1020'}
    wallet = None
    if received:
        require(method in wallet_codes and received > ZERO, _('সঠিক পেমেন্টের মাধ্যম ও পরিমাণ দিন।'))
        wallet = Account.objects.filter(code=wallet_codes[method], active=True, is_cash=True).first()
        require(wallet is not None, _('এই পেমেন্টের হিসাবটি চালু নেই।'))
    number=f'EB-{header["date"]:%y%m%d}-{uuid.uuid4().hex[:6].upper()}'
    order = Order.objects.create(
        token=token, number=number, date=header['date'], customer=header['customer'],
        phone=header['phone'], address=header['address'], courier=header.get('courier', ''),
        cod=cod, payment_method=method, delivery_charge=delivery, courier_cost=header.get('courier_cost'),
        parcel_cost=money(header.get('parcel_cost', 0)), cod_fee=money(header.get('cod_fee', 0)),
        discount=discount, override_reason=header.get('override_reason', ''),
        delivery_override=header.get('delivery_override', False), notes=header.get('notes', ''), actor=user,
    )
    entries = [OrderCombo.objects.create(order=order, combo=combo, quantity=count)
               for combo, count in combo_records]
    for row in snapshots:
        p=row['product']
        entry = entries[row['combo_index']] if 'combo_index' in row else None
        OrderLine.objects.create(order=order,product=p,name=p.name,sku=p.sku,pack_size=p.pack_size,quantity=row['quantity'],unit_price=row['price'],discount=row.get('discount',0),net=row['net'],gift=row['gift'],combo_name=row.get('combo_name',''),order_combo=entry)
    audit(user,'create_order',order)
    if wallet is not None:
        order_payment(
            user, order.pk, 'receipt', received, wallet, order.date,
            uuid.uuid5(order.token, 'initial-order-payment'), reference=header.get('payment_reference', ''),
        )
    return order

def receivable_code(order): return '1110' if order.cod else '1100'

def order_fees(user, order, date):
    courier=(order.courier_cost or ZERO)+order.cod_fee
    total=courier+order.parcel_cost
    dc=courier-order.posted_courier_fees
    dp=order.parcel_cost-(order.posted_fees-order.posted_courier_fees)
    paid=JournalLine.objects.filter(journal__source='courier_payment',journal__source_id=str(order.pk),account__code='2020').aggregate(v=Sum('debit'))['v'] or ZERO
    return_fees=sum((x.courier_cost for x in order.returns.all()),ZERO)
    require(courier+return_fees>=order.courier_withheld+paid,_('প্রকৃত কুরিয়ার খরচ ইতিমধ্যে পরিশোধ/কেটে রাখা টাকার চেয়ে কম হতে পারে না।'))
    rows=[]
    # Track courier and COD separately in the first posting; later changes share courier expense.
    if order.posted_fees==0 and order.posted_courier_fees==0:
        rows=[('5020',order.courier_cost or ZERO,0),('5040',order.cod_fee,0),('5030',order.parcel_cost,0),('2020',0,courier),('2030',0,order.parcel_cost)]
    else:
        for code,liability,delta in [('5020','2020',dc),('5030','2030',dp)]:
            if delta>=0: rows += [(code,delta,0),(liability,0,delta)]
            else: rows += [(liability,-delta,0),(code,0,-delta)]
    if any(decimal(x[1]) or decimal(x[2]) for x in rows): post(user,date,f'অর্ডার খরচ · {order.number}',f'orderfees:{order.pk}:{uuid.uuid4()}',rows,'order_fees',order.pk)
    order.posted_fees=total;order.posted_courier_fees=courier
    order.save(update_fields=['posted_fees','posted_courier_fees'])

@transaction.atomic
def transition_order(user, order_id, action, date, expected_version=None, tracking=''):
    writer(user);open_date(date)
    order=Order.objects.select_for_update().get(pk=order_id)
    if expected_version is not None: require(order.version==int(expected_version),_('অন্য অ্যাডমিন অর্ডার পরিবর্তন করেছেন। পাতা রিফ্রেশ করুন।'))
    for combo_id in sorted(order.combos.values_list('combo_id',flat=True)): request_lock('combo:'+str(combo_id))
    lines=list(order.items.select_related('product').order_by('product_id','id'))
    totals=defaultdict(lambda:ZERO)
    for line in lines: totals[line.product_id]+=line.quantity
    balances=lock_products(list(totals))
    if action=='confirm':
        if order.state=='confirmed': return order
        require(order.state=='draft',_('শুধু খসড়া অর্ডার কনফার্ম করা যাবে।'))
        for pid,qty in totals.items():
            inv=balances[pid]
            require(inv.available>=qty,_('{}: পর্যাপ্ত স্টক নেই।').format(inv.product.name))
            usable=StockLot.objects.filter(product_id=pid,remaining__gt=0).filter(Q(expiry__isnull=True)|Q(expiry__gte=date)).aggregate(q=Sum('remaining'))['q'] or ZERO
            require(usable-inv.reserved>=qty,_('{}: মেয়াদ থাকা পর্যাপ্ত স্টক নেই।').format(inv.product.name))
            require(inv.average_cost is not None and inv.value>0,_('{}: প্রকৃত কস্টসহ স্টক দিন।').format(inv.product.name))
            inv.reserved+=qty;inv.save()
        for record in order.combos.select_related('combo').order_by('combo_id'):
            combo=Combo.objects.select_for_update().get(pk=record.combo_id)
            require(combo.active and (not combo.ends or combo.ends>=date) and (not combo.starts or combo.starts<=date),_('কম্বোর মেয়াদ শেষ বা বন্ধ।'))
            require(not combo.usage_limit or combo.used+record.quantity<=combo.usage_limit,_('কম্বোর ব্যবহারসীমা শেষ।'))
            combo.used+=record.quantity;combo.save(update_fields=['used']);record.counted=True;record.save()
        order.state='confirmed'
    elif action=='ship':
        if order.state=='shipped': return order
        require(order.state=='confirmed',_('আগে অর্ডার কনফার্ম করুন।'))
        total=ZERO
        for line in lines:
            line.cost=consume(user,line.product,line.quantity,date,f'order:{order.pk}',reserved=True)
            line.unit_cost=(line.cost/line.quantity).quantize(RATE);line.save(update_fields=['cost','unit_cost'])
            StockMovement.objects.create(date=date,product=line.product,location='transit',quantity=line.quantity,value=line.cost,source=f'order:{order.pk}',actor=user)
            total+=line.cost
        post(user,date,f'পথে পণ্য · {order.number}',f'ship:{order.pk}',[('1210',total,0),('1200',0,total)],'shipment',order.pk)
        order.state='shipped';order.shipped_on=date;order.tracking=tracking
    elif action=='deliver':
        if order.state=='delivered': return order
        require(order.state=='shipped',_('আগে অর্ডার পাঠানো হিসেবে দিন।'))
        require(date>=order.shipped_on,_('ডেলিভারির তারিখ পাঠানোর তারিখের আগে হতে পারে না।'))
        paid=money(order.collected);require(0<=paid<=order.total,_('জমা টাকা অর্ডারের মোটের সঙ্গে মেলেনি।'))
        rows=[('2010',paid,0),(receivable_code(order),order.total-paid,0),('4000',0,order.goods_total),('4010',0,order.delivery_charge)]
        if order.total: post(user,date,f'বিক্রি · {order.number}',f'deliver:{order.pk}',rows,'sale',order.pk)
        cogs=sum((x.cost for x in lines if not x.gift),ZERO);gifts=sum((x.cost for x in lines if x.gift),ZERO)
        post(user,date,f'বিক্রির কস্ট · {order.number}',f'cogs:{order.pk}',[('5000',cogs,0),('5010',gifts,0),('1210',0,cogs+gifts)],'cogs',order.pk)
        for line in lines: StockMovement.objects.create(date=date,product=line.product,location='transit',quantity=-line.quantity,value=-line.cost,source=f'deliver:{order.pk}',actor=user)
        order.state='delivered';order.delivered_on=date
        order_fees(user,order,date)
    elif action=='cancel':
        if order.state=='cancelled': return order
        require(order.state in ['draft','confirmed'],_('পাঠানো অর্ডারের জন্য ফেরত গ্রহণ ব্যবহার করুন।'))
        if order.state=='confirmed':
            for pid,qty in totals.items():
                inv=balances[pid];inv.reserved-=qty;inv.save()
            for record in order.combos.filter(counted=True):
                combo=Combo.objects.select_for_update().get(pk=record.combo_id);combo.used-=record.quantity;combo.save(update_fields=['used']);record.counted=False;record.save()
        order.state='cancelled'
    else: raise ValidationError(_('অজানা অবস্থা।'))
    order.version+=1;order.save()
    audit(user,f'order_{action}',order,{'date':str(date)})
    return order

@transaction.atomic
def update_courier(user, order_id, courier_cost, parcel_cost, cod_fee, date, reason):
    writer(user);open_date(date)
    order=Order.objects.select_for_update().get(pk=order_id)
    require(reason,_('খরচ পরিবর্তনের কারণ লিখুন।'))
    require(all(decimal(x)>=0 for x in [courier_cost,parcel_cost,cod_fee]),_('খরচ ঋণাত্মক হতে পারে না।'))
    order.courier_cost=money(courier_cost);order.parcel_cost=money(parcel_cost);order.cod_fee=money(cod_fee)
    order.version+=1;order.save()
    if order.state in ['delivered','partial_return','returned']: order_fees(user,order,date)
    audit(user,'courier_cost',order,{'reason':reason})

@transaction.atomic
def order_payment(user, order_id, kind, amount, cash_account, date, token, withheld=0, reference=''):
    writer(user);open_date(date)
    request_lock(token)
    existing=OrderPayment.objects.filter(token=token).first()
    if existing: return existing
    order=Order.objects.select_for_update().get(pk=order_id)
    require(cash_account.is_cash,_('টাকা জমার মাধ্যম নির্বাচন করুন।'))
    amount=money(amount);withheld=money(withheld)
    require(amount>=0 and withheld>=0 and amount+withheld>0,_('সঠিক টাকার পরিমাণ দিন।'))
    posted=order.state in ['delivered','partial_return','returned'] and order.delivered_on is not None
    if kind=='refund':
        require(not withheld,_('রিফান্ডে কুরিয়ার ফি থাকবে না।'))
        if order.state=='cancelled' or (order.state=='returned' and not order.delivered_on):
            due=order.collected; liability='2010'
        else:
            require(posted,_('রিফান্ডের আগে বাতিল বা ফেরত গ্রহণ করুন।'))
            due=max(-order.outstanding,ZERO);liability='2040'
        require(amount<=due,_('ফেরত দেওয়ার বাকি টাকার চেয়ে বেশি।'))
        rows=[(liability,amount,0),(cash_account.code,0,amount)]
    else:
        require(order.state!='cancelled',_('বাতিল অর্ডারে টাকা জমা দেওয়া যাবে না।'))
        require(amount+withheld<=max(order.outstanding,ZERO),_('অর্ডারের বাকি টাকার চেয়ে বেশি জমা হচ্ছে।'))
        if kind=='settlement':
            require(posted and order.cod,_('কুরিয়ারের জমা শুধু ডেলিভার্ড COD অর্ডারে হবে।'))
            previous=JournalLine.objects.filter(journal__source='courier_payment',journal__source_id=str(order.pk),account__code='2020').aggregate(v=Sum('debit'))['v'] or ZERO
            return_fees=sum((x.courier_cost for x in order.returns.all()),ZERO)
            require(withheld<=order.posted_courier_fees+return_fees-order.courier_withheld-previous,_('কেটে রাখা ফি অর্ডারের অপরিশোধিত কুরিয়ার খরচের চেয়ে বেশি।'))
            rows=[(cash_account.code,amount,0),('2020',withheld,0),('1110',0,amount+withheld)]
            order.courier_withheld+=withheld;order.save(update_fields=['courier_withheld'])
        else:
            require(kind=='receipt' and withheld==0,_('সঠিক পেমেন্টের ধরন দিন।'))
            rows=[(cash_account.code,amount,0),((receivable_code(order) if posted else '2010'),0,amount)]
    payment=OrderPayment.objects.create(token=token,order=order,date=date,kind=kind,account=cash_account,amount=amount,withheld=withheld,reference=reference,actor=user)
    post(user,date,f'পেমেন্ট · {order.number}',f'payment:{token}',rows,'order_payment',order.pk)
    audit(user,'order_payment',payment)
    return payment

@transaction.atomic
def return_order(user, order_id, date, rows, reason, delivery_refund, courier_cost, token):
    writer(user);open_date(date)
    request_lock(token)
    existing=Return.objects.filter(token=token).first()
    if existing: return existing
    order=Order.objects.select_for_update().get(pk=order_id)
    failed=order.state=='shipped'
    require(order.state in ['shipped','delivered','partial_return'],_('এই অর্ডারে ফেরত গ্রহণ করা যাবে না।'))
    require(date >= (order.delivered_on or order.shipped_on),_('ফেরতের তারিখ অর্ডার পাঠানোর/ডেলিভারির আগে হতে পারে না।'))
    require(reason and rows,_('কারণ ও ফেরত পণ্য দিন।'))
    lock_products(list(order.items.values_list('product_id',flat=True)))
    original_due=max(order.outstanding,ZERO)
    delivery_refund=money(delivery_refund);courier_cost=money(courier_cost)
    require(delivery_refund>=0 and courier_cost>=0,_('টাকার পরিমাণ ঋণাত্মক হতে পারে না।'))
    require(delivery_refund+sum((x.delivery_refund for x in order.returns.all()),ZERO)<=order.delivery_charge,_('ডেলিভারি চার্জের চেয়ে বেশি রিফান্ড।'))
    record=Return.objects.create(token=token,order=order,date=date,reason=reason,failed_delivery=failed,delivery_refund=ZERO if failed else delivery_refund,courier_cost=courier_cost,actor=user)
    journals=[];credit=ZERO;seen=set()
    for row in rows:
        line=OrderLine.objects.select_for_update().get(pk=row['line_id'],order=order)
        require(line.pk not in seen,_('একই ফেরত আইটেম দুবার দেওয়া হয়েছে।'));seen.add(line.pk)
        qty=quantity(row['quantity']);require(0<qty<=line.returnable,_('ফেরতের পরিমাণ বিক্রি হওয়া অবশিষ্ট পণ্যের চেয়ে বেশি।'))
        previous=list(ReturnLine.objects.filter(line=line))
        last=qty==line.returnable
        cost=line.cost-sum((x.cost for x in previous),ZERO) if last else money(line.cost*qty/line.quantity)
        revenue=ZERO if failed else (line.net-sum((x.revenue for x in previous),ZERO) if last else money(line.net*qty/line.quantity))
        resellable=bool(row.get('resellable'))
        ReturnLine.objects.create(record=record,line=line,quantity=qty,resellable=resellable,revenue=revenue,cost=cost)
        if resellable: receive(user,line.product,qty,cost,date,f'return:{record.pk}',f'RET-{order.number}')
        original_cost='1210' if failed else ('5010' if line.gift else '5000')
        journals += [('1200' if resellable else '5050',cost,0),(original_cost,0,cost)]
        if failed: StockMovement.objects.create(date=date,product=line.product,location='transit',quantity=-qty,value=-cost,source=f'return:{record.pk}',actor=user)
        line.returned_quantity+=qty;line.save(update_fields=['returned_quantity'])
        credit+=revenue
    if failed: require(all(x.returnable==0 for x in order.items.all()),_('ডেলিভারি ব্যর্থ হলে পাঠানো সব পণ্য একসঙ্গে ফেরত গ্রহণ করুন।'))
    credit+=record.delivery_refund
    record.credit=credit;record.save(update_fields=['credit'])
    if credit:
        clear=min(credit,original_due)
        journals += [('4050',credit,0),(receivable_code(order),0,clear),('2040',0,credit-clear)]
    if courier_cost: journals += [('5020',courier_cost,0),('2020',0,courier_cost)]
    if journals: post(user,date,f'ফেরত · {order.number}',f'return:{token}',journals,'return',record.pk)
    if failed:
        # COD collection fee is not incurred on a failed delivery.
        order.cod_fee=ZERO
        order_fees(user,order,date)
    order.state='returned' if all(x.returnable==0 for x in order.items.all()) else 'partial_return'
    order.version+=1;order.save()
    audit(user,'return',record)
    return record

@transaction.atomic
def record_damage(user, product, qty, date, reason, token):
    writer(user);open_date(date)
    request_lock(token)
    existing=Damage.objects.filter(token=token).first()
    if existing: return existing
    require(reason,_('ক্ষতির কারণ লিখুন।'))
    cost=consume(user,product,qty,date,f'damage:{token}')
    record=Damage.objects.create(token=token,date=date,product=product,quantity=quantity(qty),cost=cost,reason=reason,actor=user)
    post(user,date,f'নষ্ট পণ্য · {product.name}',f'damage:{token}',[('5050',cost,0),('1200',0,cost)],'damage',record.pk)
    audit(user,'damage',record)
    return record

@transaction.atomic
def record_expense(user, data, token):
    writer(user);open_date(data['date'])
    request_lock(token)
    existing=Expense.objects.filter(token=token).first()
    if existing: return existing
    amount=money(data['amount']);fee=money(data.get('fee',0));paid=money(data.get('paid',0))
    require(amount>0 and fee>=0 and 0<=paid<=amount+fee,_('খরচ ও পরিশোধের পরিমাণ সঠিক নয়।'))
    kind=data['kind'];expense_account=account('5100') if kind=='ads' else data['account']
    require(kind=='ads' or (expense_account.kind=='expense' and expense_account.code in ['5110','5120','5130','5190','5200']),_('সঠিক খরচের খাত দিন।'))
    record=Expense.objects.create(token=token,date=data['date'],kind=kind,campaign=data.get('campaign') if kind=='ads' else None,account=expense_account,description=data['description'],amount=amount,fee=fee,funding=data.get('funding'),notes=data.get('notes',''),actor=user)
    post(user,record.date,record.description,f'expense:{record.pk}',[(expense_account.code,record.total,0),('2030',0,record.total)],kind,record.pk)
    if paid: pay_document(user,'expense',record.pk,paid,data['cash_account'],record.date,f'initial-{token}',record.funding)
    audit(user,'expense',record)
    return record

@transaction.atomic
def pay_document(user, kind, pk, amount, cash_account, date, token, funding=None):
    writer(user);open_date(date)
    request_lock(token)
    key=f'docpay:{token}'
    if Journal.objects.filter(key=key).exists(): return
    require(cash_account.is_cash,_('পেমেন্টের মাধ্যম দিন।'))
    model={'purchase':Purchase,'expense':Expense,'production':Production}.get(kind)
    require(model,_('অজানা বিল।'))
    obj=model.objects.select_for_update().get(pk=pk)
    if kind=='production':
        due=obj.labor+obj.electricity+obj.other_cost-obj.overhead_paid;liability='2030'
    else:
        due=obj.due;liability='2000' if kind=='purchase' else '2030'
    amount=money(amount);require(0<amount<=due,_('বিলের বাকি টাকার চেয়ে বেশি পরিশোধ।'))
    post(user,date,f'বিল পরিশোধ · {kind} #{pk}',key,[(liability,amount,0),(cash_account.code,0,amount)],f'{kind}_payment',pk)
    if kind=='production': obj.overhead_paid+=amount;obj.save(update_fields=['overhead_paid'])
    else: obj.paid+=amount;obj.save(update_fields=['paid'])
    use_budget(funding,amount,date,key,f'{kind} #{pk}')
    audit(user,'bill_payment',obj,{'amount':str(amount),'account':cash_account.code})

@transaction.atomic
def reverse_expense(user, pk, date, reason):
    require_full_access(user);open_date(date)
    obj=Expense.objects.select_for_update().get(pk=pk)
    require(date>=obj.date,_('সংশোধনের তারিখ মূল খরচের তারিখের আগে হতে পারে না।'))
    require(not obj.reversed and obj.paid==0,_('শুধু অপরিশোধিত খরচ বিপরীত করা যাবে। পরিশোধিত খরচে পৃথক সংশোধনী জার্নাল প্রয়োজন।'))
    require(reason,_('সংশোধনের কারণ লিখুন।'))
    original=Journal.objects.get(key=f'expense:{obj.pk}')
    post(user,date,f'সংশোধন · {reason}',f'reverse-expense:{pk}',[(x.account.code,x.credit,x.debit) for x in original.lines.select_related('account')],obj.kind,pk,reverses=original)
    obj.reversed=True;obj.reversed_on=date;obj.save(update_fields=['reversed','reversed_on']);audit(user,'reverse_expense',obj,{'reason':reason})

@transaction.atomic
def cash_transaction(user, kind, amount, cash_account, date, token, other=None, description='', funding=None):
    require_full_access(user);open_date(date)
    request_lock(token)
    require(cash_account.is_cash,_('নগদ/ব্যাংক মাধ্যম নির্বাচন করুন।'))
    amount=money(amount);require(amount>0,_('টাকার পরিমাণ শূন্যের বেশি দিন।'))
    flow='financing'
    if kind=='capital': rows=[(cash_account.code,amount,0),('3000',0,amount)]
    elif kind=='withdrawal': rows=[('3010',amount,0),(cash_account.code,0,amount)]
    elif kind=='equipment': rows=[('1300',amount,0),(cash_account.code,0,amount)];flow='investing'
    elif kind=='transfer':
        require(other and other.is_cash and other!=cash_account,_('ভিন্ন নগদ/ব্যাংক মাধ্যম নির্বাচন করুন।'))
        rows=[(other.code,amount,0),(cash_account.code,0,amount)];flow='transfer'
    elif kind=='pay_courier':
        require(other and other.code in ['2020','2030'],_('দেনার খাত দিন।'))
        if other.code=='2020': require(False,_('কুরিয়ার পেমেন্ট অর্ডারের পেমেন্ট স্ক্রিনে করুন, যাতে অর্ডারের ফি মেলে।'))
        rows=[(other.code,amount,0),(cash_account.code,0,amount)];flow='operating'
    else: raise ValidationError(_('সঠিক লেনদেনের ধরন দিন।'))
    key=f'cash:{token}'
    if Journal.objects.filter(key=key).exists(): return Journal.objects.get(key=key)
    journal=post(user,date,description or kind,key,rows,'cash',cashflow=flow)
    if kind in ['equipment','withdrawal']: use_budget(funding,amount,date,key,description or kind)
    audit(user,'cash',journal)
    return journal

@transaction.atomic
def pay_courier_bill(user, order_id, amount, cash_account, date, token):
    writer(user);open_date(date)
    request_lock(token)
    key=f'courierpay:{token}'
    if Journal.objects.filter(key=key).exists(): return
    order=Order.objects.select_for_update().get(pk=order_id)
    previous=JournalLine.objects.filter(journal__source='courier_payment',journal__source_id=str(order.pk),account__code='2020').aggregate(v=Sum('debit'))['v'] or ZERO
    return_fees=sum((x.courier_cost for x in order.returns.all()),ZERO)
    due=order.posted_courier_fees+return_fees-order.courier_withheld-previous
    amount=money(amount);require(cash_account.is_cash and 0<amount<=due,_('সঠিক কুরিয়ার পেমেন্টের পরিমাণ দিন।'))
    post(user,date,f'কুরিয়ার বিল · {order.number}',key,[('2020',amount,0),(cash_account.code,0,amount)],'courier_payment',order.pk)
    audit(user,'courier_payment',order,{'amount':str(amount)})

@transaction.atomic
def manual_journal(user,date,memo,debit_account,credit_account,amount,token):
    require_full_access(user);open_date(date)
    request_lock(token)
    controlled={'1100','1110','1200','1210','2000','2010','2020','2030','2040'}
    require(debit_account!=credit_account and debit_account.code not in controlled and credit_account.code not in controlled,_('পাওনা, স্টক ও বিলের নিয়ন্ত্রিত খাত সংশ্লিষ্ট ফর্ম থেকেই পরিবর্তন করুন।'))
    require(memo and money(amount)>0,_('কারণ এবং টাকার পরিমাণ দিন।'))
    journal=post(user,date,memo,f'manual:{token}',[(debit_account.code,amount,0),(credit_account.code,0,amount)],'adjustment')
    audit(user,'manual_journal',journal)
    return journal

@transaction.atomic
def opening_balance(user,date,name,selected_account,amount,token):
    require_full_access(user);open_date(date);request_lock(token)
    existing=OpeningBalance.objects.filter(token=token).first()
    if existing: return existing
    require(selected_account.code in ['1100','1110','1300','2000','2010','2020','2030','2040','3020'],_('এই খাতের শুরুর ব্যালেন্স এখানে দেওয়া যাবে না।'))
    amount=money(amount);require(amount>0 and name,_('নাম ও সঠিক পরিমাণ দিন।'))
    obj=OpeningBalance.objects.create(token=token,date=date,name=name,account=selected_account,amount=amount,actor=user)
    rows=[(selected_account.code,amount,0),('3000',0,amount)] if selected_account.kind=='asset' else [('3000',amount,0),(selected_account.code,0,amount)]
    post(user,date,f'শুরুর ব্যালেন্স · {name}',f'opening-balance:{token}',rows,'opening_balance',obj.pk,cashflow='financing')
    audit(user,'opening_balance',obj)
    return obj

@transaction.atomic
def settle_opening(user,pk,amount,cash_account,date,token):
    writer(user);open_date(date);request_lock(token)
    key=f'opening-settle:{token}'
    if Journal.objects.filter(key=key).exists(): return
    obj=OpeningBalance.objects.select_for_update().select_related('account').get(pk=pk)
    require(obj.account.code in ['1100','1110','2000','2010','2020','2030','2040'],_('এই শুরুর ব্যালেন্সে জমা/পরিশোধ করা যাবে না।'))
    amount=money(amount);require(cash_account.is_cash and 0<amount<=obj.due,_('সঠিক মাধ্যম ও বাকি টাকার মধ্যে পরিমাণ দিন।'))
    rows=[(cash_account.code,amount,0),(obj.account.code,0,amount)] if obj.account.kind=='asset' else [(obj.account.code,amount,0),(cash_account.code,0,amount)]
    post(user,date,f'শুরুর পাওনা/দেনা সমন্বয় · {obj.name}',key,rows,'opening_settlement',obj.pk)
    obj.settled+=amount;obj.save(update_fields=['settled']);audit(user,'settle_opening',obj,{'amount':str(amount)})
