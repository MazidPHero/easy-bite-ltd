import uuid
from decimal import Decimal
from django.utils.translation import gettext_lazy as _
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .costing import default_data

ZERO = Decimal('0')
DEFAULT_COMPANY_NAME = 'Easy Bite Ltd'

class Company(models.Model):
    name = models.CharField(max_length=150, default=DEFAULT_COMPANY_NAME)
    phone = models.CharField(max_length=50, blank=True)
    address = models.TextField(blank=True)
    logo = models.ImageField(upload_to='company/', blank=True)
    start_date = models.DateField(default=timezone.localdate)
    setup_complete = models.BooleanField(default=False)
    def __str__(self): return self.name

class CostingSheet(models.Model):
    data = models.JSONField(default=default_data)
    revision = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)
    shipment_date = models.DateField(null=True, blank=True)
    supplier = models.CharField(max_length=150, blank=True, db_default="")
    reference = models.CharField(max_length=100, blank=True, db_default="")
    legacy = models.BooleanField(default=False, db_default=False)
    purchase = models.OneToOneField("Purchase", on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="costing_shipment")

    @property
    def number(self):
        return f"SH-{self.pk:04d}"


class Profile(models.Model):
    ADMIN = 'admin'
    FULL_ADMIN = 'admin_full'
    PENDING = 'pending'
    ROLES = [
        ('owner', 'Owner'),
        (ADMIN, 'Admin'),
        ('viewer', 'Viewer'),
        (FULL_ADMIN, _('পূর্ণ অনুমতিসহ Admin')),
    ]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=10, choices=[*ROLES, (PENDING, _('অনুমোদন বাকি'))], default='viewer')
    permissions = models.JSONField(default=dict, db_default={}, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

class Audit(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=80)
    object_type = models.CharField(max_length=50)
    object_id = models.CharField(max_length=80)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: ordering = ['-created_at']

class PeriodLock(models.Model):
    start = models.DateField()
    end = models.DateField()
    locked = models.BooleanField(default=True)
    reason = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    class Meta: constraints = [models.UniqueConstraint(fields=['start', 'end'], name='unique_period')]

class Account(models.Model):
    TYPES = [('asset', _('সম্পদ')), ('liability', _('দেনা')), ('equity', _('মূলধন')), ('income', _('আয়')), ('expense', _('খরচ'))]
    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=12, choices=TYPES)
    is_cash = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    class Meta: ordering = ['code']
    def __str__(self): return f'{self.code} · {self.name}'

class Journal(models.Model):
    date = models.DateField()
    memo = models.CharField(max_length=240)
    key = models.CharField(max_length=100, unique=True)
    source = models.CharField(max_length=40)
    source_id = models.CharField(max_length=60, blank=True)
    cashflow = models.CharField(max_length=12, choices=[('operating', 'Operating'), ('investing', 'Investing'), ('financing', 'Financing'), ('transfer', 'Transfer')], default='operating')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    reverses = models.OneToOneField('self', null=True, blank=True, on_delete=models.PROTECT, related_name='reversal')
    class Meta: ordering = ['-date', '-id']

class JournalLine(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name='lines')
    account = models.ForeignKey(Account, on_delete=models.PROTECT)
    debit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(debit__gte=0) & Q(credit__gte=0) & (Q(debit=0) | Q(credit=0)), name='valid_journal_amount')]

class Product(models.Model):
    KINDS = [('finished', _('তৈরি পণ্য')), ('raw', _('কাঁচামাল')), ('packaging', _('প্যাকেজিং'))]
    sku = models.CharField(_('পণ্যের কোড'), max_length=40, unique=True)
    name = models.CharField(_('পণ্যের নাম'), max_length=150)
    kind = models.CharField(_('ধরন'), max_length=15, choices=KINDS, default='finished')
    unit = models.CharField(_('স্টকের একক'), max_length=8, choices=[('pack', _('প্যাক/পিস')), ('g', _('গ্রাম')), ('kg', _('কেজি'))], default='pack')
    pack_size = models.CharField(_('প্যাক সাইজ'), max_length=50, blank=True)
    selling_price = models.DecimalField(_('নির্ধারিত বিক্রয়দর'), max_digits=16, decimal_places=2, null=True, blank=True)
    photo = models.ImageField(_('ছবি'), upload_to='products/', blank=True)
    active = models.BooleanField(_('অর্ডারের জন্য চালু'), default=False)
    low_stock = models.DecimalField(_('কম স্টক সীমা'), max_digits=14, decimal_places=3, default=5)
    notes = models.TextField(_('নোট'), blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['name']
        constraints = [models.CheckConstraint(condition=Q(selling_price__isnull=True) | Q(selling_price__gte=0), name='positive_sale_price')]
    def __str__(self): return f'{self.name} · {self.pack_size or self.get_unit_display()} · {self.sku}'

class Inventory(models.Model):
    product = models.OneToOneField(Product, on_delete=models.PROTECT, related_name='inventory')
    quantity = models.DecimalField(max_digits=16, decimal_places=3, default=0)
    reserved = models.DecimalField(max_digits=16, decimal_places=3, default=0)
    value = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    @property
    def average_cost(self): return (self.value / self.quantity).quantize(Decimal('.000001')) if self.quantity else None
    @property
    def available(self): return self.quantity - self.reserved
    class Meta:
        constraints = [models.CheckConstraint(condition=Q(quantity__gte=0) & Q(reserved__gte=0) & Q(value__gte=0) & Q(reserved__lte=models.F('quantity')), name='valid_inventory')]

class StockLot(models.Model):
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='lots')
    batch = models.CharField(max_length=80)
    received = models.DateField()
    expiry = models.DateField(null=True, blank=True)
    quantity = models.DecimalField(max_digits=16, decimal_places=3)
    remaining = models.DecimalField(max_digits=16, decimal_places=3)
    source = models.CharField(max_length=100)
    class Meta: ordering = [models.F('expiry').asc(nulls_last=True), 'received', 'id']

class StockMovement(models.Model):
    date = models.DateField()
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    location = models.CharField(max_length=12, choices=[('warehouse', _('গুদাম')), ('transit', _('পথে'))])
    quantity = models.DecimalField(max_digits=16, decimal_places=3)
    value = models.DecimalField(max_digits=18, decimal_places=2)
    source = models.CharField(max_length=100)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    class Meta: ordering = ['-date', '-id']

class Combo(models.Model):
    name = models.CharField(_('কম্বোর নাম'), max_length=150)
    price = models.DecimalField(_('কম্বোর দাম'), max_digits=16, decimal_places=2)
    free_delivery = models.BooleanField(_('ফ্রি ডেলিভারি'), default=True)
    active = models.BooleanField(_('চালু'), default=False)
    starts = models.DateField(_('শুরুর তারিখ'), null=True, blank=True)
    ends = models.DateField(_('শেষ তারিখ'), null=True, blank=True)
    usage_limit = models.PositiveIntegerField(_('সর্বোচ্চ ব্যবহার (শূন্য = সীমাহীন)'), default=0)
    used = models.PositiveIntegerField(default=0)
    notes = models.TextField(_('নোট'), blank=True)
    def __str__(self): return self.name

class ComboItem(models.Model):
    combo = models.ForeignKey(Combo, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=1)
    gift = models.BooleanField(default=False)
    gift_choice = models.BooleanField(default=False)

class Purchase(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    date = models.DateField()
    supplier = models.CharField(max_length=150)
    reference = models.CharField(max_length=100, blank=True)
    currency = models.CharField(max_length=8, default='BDT')
    exchange_rate = models.DecimalField(max_digits=14, decimal_places=6, default=1)
    shipping = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    duty = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    transport = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    paid = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    notes = models.TextField(blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    @property
    def due(self): return self.total - self.paid

class PurchaseLine(models.Model):
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=16, decimal_places=3)
    rate = models.DecimalField(max_digits=16, decimal_places=6)
    allocated_cost = models.DecimalField(max_digits=18, decimal_places=2)
    batch = models.CharField(max_length=80)
    expiry = models.DateField(null=True, blank=True)

class Production(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    date = models.DateField()
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    output_quantity = models.DecimalField(max_digits=16, decimal_places=3)
    dry_weight = models.DecimalField(max_digits=16, decimal_places=3, null=True, blank=True)
    labor = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    electricity = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    other_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    abnormal_loss = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    total_cost = models.DecimalField(max_digits=18, decimal_places=2)
    overhead_paid = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    batch = models.CharField(max_length=80)
    expiry = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

class ProductionInput(models.Model):
    production = models.ForeignKey(Production, on_delete=models.PROTECT, related_name='inputs')
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=16, decimal_places=3)
    cost = models.DecimalField(max_digits=18, decimal_places=2)

class Order(models.Model):
    class PaymentMethod(models.TextChoices):
        COD = 'cod', 'Cash on delivery (COD)'
        BKASH = 'bkash', 'bKash'
        NAGAD = 'nagad', 'Nagad'

    STATES = [('draft', _('খসড়া')), ('confirmed', _('কনফার্ম')), ('shipped', _('পাঠানো')), ('delivered', _('ডেলিভার্ড')), ('partial_return', _('আংশিক ফেরত')), ('returned', _('ফেরত')), ('cancelled', _('বাতিল'))]
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    number = models.CharField(max_length=40, unique=True)
    date = models.DateField(default=timezone.localdate)
    customer = models.CharField(max_length=150)
    phone = models.CharField(max_length=40)
    address = models.TextField()
    state = models.CharField(max_length=20, choices=STATES, default='draft')
    courier = models.CharField(max_length=100, blank=True)
    tracking = models.CharField(max_length=100, blank=True)
    cod = models.BooleanField(default=True)
    payment_method = models.CharField(max_length=8, choices=PaymentMethod.choices, blank=True, db_default='')
    delivery_charge = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    courier_cost = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    parcel_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    cod_fee = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    override_reason = models.TextField(blank=True)
    delivery_override = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    delivered_on = models.DateField(null=True, blank=True)
    shipped_on = models.DateField(null=True, blank=True)
    posted_fees = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    posted_courier_fees = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    courier_withheld = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    version = models.PositiveIntegerField(default=1)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: ordering = ['-date', '-id']
    @property
    def goods_total(self): return sum((x.net for x in self.items.all()), ZERO)
    @property
    def total(self): return self.goods_total + self.delivery_charge
    @property
    def returned_revenue(self): return sum((x.credit for x in self.returns.all()), ZERO)
    @property
    def collected(self):
        return sum((x.amount + x.withheld if x.kind == 'settlement' else (-x.amount if x.kind == 'refund' else x.amount) for x in self.payments.all()), ZERO)
    @property
    def outstanding(self):
        if self.state=='cancelled' or (self.state=='returned' and not self.delivered_on): return -self.collected
        return self.total - self.returned_revenue - self.collected
    @property
    def frozen_cost(self): return sum((x.cost or ZERO for x in self.items.all()), ZERO)
    @property
    def contribution(self):
        if self.state not in ['delivered', 'partial_return', 'returned']: return None
        restored = sum((x.cost for r in self.returns.all() for x in r.items.all() if x.resellable), ZERO)
        extra = sum((r.courier_cost for r in self.returns.all()), ZERO)
        revenue = self.total - self.returned_revenue if self.delivered_on else ZERO
        return revenue - self.frozen_cost + restored - (self.courier_cost or ZERO) - self.parcel_cost - self.cod_fee - extra
    def __str__(self): return self.number

class OrderCombo(models.Model):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='combos')
    combo = models.ForeignKey(Combo, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField(default=1)
    counted = models.BooleanField(default=False)

class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='items')
    order_combo = models.ForeignKey(OrderCombo, on_delete=models.PROTECT, null=True, blank=True)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    name = models.CharField(max_length=200)
    sku = models.CharField(max_length=40)
    pack_size = models.CharField(max_length=50, blank=True)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    unit_price = models.DecimalField(max_digits=16, decimal_places=2)
    discount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    net = models.DecimalField(max_digits=18, decimal_places=2)
    cost = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    unit_cost = models.DecimalField(max_digits=16, decimal_places=6, null=True, blank=True)
    gift = models.BooleanField(default=False)
    combo_name = models.CharField(max_length=150, blank=True)
    returned_quantity = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    @property
    def margin(self): return self.net - self.cost if self.cost is not None else None
    @property
    def returnable(self): return self.quantity - self.returned_quantity

class OrderPayment(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='payments')
    date = models.DateField()
    kind = models.CharField(max_length=12, choices=[('receipt', _('জমা/অগ্রিম')), ('settlement', _('কুরিয়ার জমা')), ('refund', _('রিফান্ড'))])
    account = models.ForeignKey(Account, on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    withheld = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    reference = models.CharField(max_length=150, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

class Return(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='returns')
    date = models.DateField()
    reason = models.TextField()
    failed_delivery = models.BooleanField(default=False)
    delivery_refund = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    courier_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

class ReturnLine(models.Model):
    record = models.ForeignKey(Return, on_delete=models.PROTECT, related_name='items')
    line = models.ForeignKey(OrderLine, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    resellable = models.BooleanField(default=True)
    revenue = models.DecimalField(max_digits=16, decimal_places=2)
    cost = models.DecimalField(max_digits=16, decimal_places=2)

class Damage(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    date = models.DateField()
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    cost = models.DecimalField(max_digits=16, decimal_places=2)
    reason = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

class Campaign(models.Model):
    name = models.CharField(_('ক্যাম্পেইনের নাম'), max_length=150)
    platform = models.CharField(_('প্ল্যাটফর্ম'), max_length=60, default='Facebook')
    product = models.ForeignKey(Product, verbose_name=_('সংশ্লিষ্ট পণ্য'), null=True, blank=True, on_delete=models.PROTECT)
    combo = models.ForeignKey(Combo, verbose_name=_('সংশ্লিষ্ট কম্বো'), null=True, blank=True, on_delete=models.PROTECT)
    budget = models.DecimalField(_('বাজেট'), max_digits=16, decimal_places=2, default=0)
    active = models.BooleanField(_('চালু'), default=True)
    def __str__(self): return self.name

class Expense(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    date = models.DateField()
    kind = models.CharField(max_length=10, choices=[('ads', 'Ads Run Costing'), ('other', _('অন্যান্য খরচ'))])
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.PROTECT, related_name='expenses')
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='expenses')
    description = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    fee = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    paid = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    funding = models.ForeignKey('Allocation', null=True, blank=True, on_delete=models.PROTECT, related_name='expenses')
    notes = models.TextField(blank=True)
    reversed = models.BooleanField(default=False)
    reversed_on = models.DateField(null=True,blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    @property
    def total(self): return self.amount + self.fee
    @property
    def due(self): return self.total - self.paid if not self.reversed else ZERO

class Allocation(models.Model):
    name = models.CharField(_('বরাদ্দের নাম'), max_length=150)
    date = models.DateField(_('তারিখ'), default=timezone.localdate)
    category = models.CharField(_('উদ্দেশ্য'), max_length=20, choices=[('ads', 'Ads'), ('stock', _('স্টক')), ('equipment', _('যন্ত্র')), ('other', _('অন্যান্য'))])
    amount = models.DecimalField(_('বরাদ্দ'), max_digits=16, decimal_places=2)
    notes = models.TextField(_('নোট'), blank=True)
    active = models.BooleanField(default=True)
    def __str__(self): return self.name
    @property
    def used(self): return sum((x.amount for x in self.usages.all()), ZERO)

class AllocationUsage(models.Model):
    allocation = models.ForeignKey(Allocation, on_delete=models.PROTECT, related_name='usages')
    date = models.DateField()
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    source = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=200)

class Report(models.Model):
    kind = models.CharField(max_length=16)
    start = models.DateField()
    end = models.DateField()
    revision = models.PositiveIntegerField()
    path = models.CharField(max_length=240)
    final = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['kind', 'start', 'end', 'revision'], name='report_revision')]

class Backup(models.Model):
    date = models.DateField()
    kind = models.CharField(max_length=10, default='daily')
    path = models.CharField(max_length=240)
    checksum = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: ordering = ['-created_at']

class JobRun(models.Model):
    name = models.CharField(max_length=120)
    status = models.CharField(max_length=12)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: ordering = ['-created_at']

class OpeningBalance(models.Model):
    token=models.UUIDField(default=uuid.uuid4,unique=True)
    date=models.DateField()
    name=models.CharField(max_length=160)
    account=models.ForeignKey(Account,on_delete=models.PROTECT)
    amount=models.DecimalField(max_digits=16,decimal_places=2)
    settled=models.DecimalField(max_digits=16,decimal_places=2,default=0)
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    @property
    def due(self): return self.amount-self.settled
