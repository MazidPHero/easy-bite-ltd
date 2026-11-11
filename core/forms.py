import uuid
from django.utils.translation import gettext_lazy as _
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.db.models import Q
from django.forms import formset_factory
from django.utils import timezone
from .models import *
from .permissions import label

class DateInput(forms.DateInput):
    input_type='date'
    def __init__(self,attrs=None,format=None): super().__init__(attrs=attrs,format=format or '%Y-%m-%d')

class Styled:
    def style(self):
        for field in self.fields.values():
            field.widget.attrs.setdefault('class','input')
            if isinstance(field, forms.DecimalField) and isinstance(field.widget, forms.NumberInput):
                field.widget.attrs.setdefault('step', '0.01')

class BaseForm(Styled,forms.Form):
    def __init__(self,*args,**kwargs): super().__init__(*args,**kwargs);self.style()

class ModelForm(Styled,forms.ModelForm):
    def __init__(self,*args,**kwargs): super().__init__(*args,**kwargs);self.style()

class SetupForm(Styled,UserCreationForm):
    company_name=forms.CharField(label=_('প্রতিষ্ঠানের নাম'),initial=DEFAULT_COMPANY_NAME,max_length=150)
    start_date=forms.DateField(label=_('হিসাব শুরুর তারিখ'),initial=timezone.localdate,widget=DateInput)
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['username'].label=_('Owner ইউজারনেম');self.fields['username'].initial='owner'
        self.fields['password1'].label=_('পাসওয়ার্ড');self.fields['password2'].label=_('পাসওয়ার্ড আবার লিখুন');self.style()
    class Meta: model=User;fields=['company_name','start_date','username','password1','password2']

class DatedForm(BaseForm):
    token=forms.UUIDField(widget=forms.HiddenInput,initial=uuid.uuid4)
    date=forms.DateField(label=_('তারিখ'),initial=timezone.localdate,widget=DateInput)

def cash_field(label=_('পেমেন্টের মাধ্যম')):
    return forms.ModelChoiceField(label=label,queryset=Account.objects.filter(is_cash=True,active=True),required=False,empty_label=_('মাধ্যম নির্বাচন করুন'))

class ProductForm(ModelForm):
    class Meta:
        model=Product;fields=['sku','name','kind','unit','pack_size','selling_price','photo','low_stock','active','notes']
        widgets = {
            'selling_price': forms.TextInput(attrs={'inputmode': 'decimal', 'placeholder': '230.25'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance._state.adding:
            self.fields['sku'].required = False
            self.fields['sku'].widget.attrs['placeholder'] = 'EB-0001'

    def clean_sku(self):
        sku = self.cleaned_data['sku'].strip()
        if sku == self.instance.sku or not sku:
            return sku
        sku = sku.upper()
        if Product.objects.filter(sku__iexact=sku).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_('এই পণ্য কোডটি ইতিমধ্যে ব্যবহার হয়েছে।'))
        return sku

    def clean(self):
        data=super().clean()
        if data.get('active') and data.get('kind', self.instance.kind)=='finished' and data.get('selling_price') is None: self.add_error('selling_price',_('পণ্য চালু করতে বিক্রয়দর দিন।'))
        if (data.get('low_stock') or 0)<0: self.add_error('low_stock',_('শূন্য বা বেশি দিন।'))
        photo=data.get('photo')
        if photo and hasattr(photo,'size') and photo.size>5*1024*1024: self.add_error('photo',_('ছবির সর্বোচ্চ আকার ৫ MB।'))
        return data

class ShipmentProductForm(ProductForm):
    class Meta(ProductForm.Meta):
        fields = ['sku', 'name', 'pack_size', 'selling_price', 'photo', 'active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['pack_size'].required = True

class ComboForm(ModelForm):
    class Meta:
        model=Combo;fields=['name','price','free_delivery','starts','ends','usage_limit','active','notes'];widgets={'starts':DateInput(),'ends':DateInput()}
    def clean(self):
        data=super().clean()
        if data.get('price',0)<=0: self.add_error('price',_('কম্বোর দাম শূন্যের বেশি দিন।'))
        if data.get('starts') and data.get('ends') and data['starts']>data['ends']: self.add_error('ends',_('শেষ তারিখ শুরুর তারিখের পরে হতে হবে।'))
        return data

class ComboItemForm(BaseForm):
    product=forms.ModelChoiceField(label=_('পণ্য'),queryset=Product.objects.all())
    quantity=forms.DecimalField(label=_('পরিমাণ'),max_digits=14,decimal_places=3,min_value=Decimal('.001'),initial=1,widget=forms.NumberInput(attrs={'step':'.001'}))
    gift=forms.BooleanField(label=_('ফ্রি গিফট'),required=False)
    gift_choice=forms.BooleanField(label=_('পছন্দযোগ্য গিফট'),required=False)
    def clean(self):
        d=super().clean()
        if d.get('gift_choice') and not d.get('gift'): self.add_error('gift_choice',_('পছন্দযোগ্য আইটেমটিকে গিফটও চিহ্নিত করুন।'))
        return d

class PurchaseForm(DatedForm):
    supplier=forms.CharField(label=_('সরবরাহকারী'),max_length=150)
    reference=forms.CharField(label=_('ইনভয়েস/রেফারেন্স'),required=False)
    currency=forms.CharField(label=_('ক্রয়ের মুদ্রা'),initial='BDT',max_length=8)
    exchange_rate=forms.DecimalField(label=_('১ মুদ্রা = কত BDT'),initial=1,min_value=Decimal('.000001'),decimal_places=6,max_digits=14)
    shipping=forms.DecimalField(label=_('শিপিং (৳)'),initial=0,min_value=0)
    duty=forms.DecimalField(label=_('আমদানি/অন্যান্য সরাসরি খরচ (৳)'),initial=0,min_value=0)
    transport=forms.DecimalField(label=_('দেশীয় পরিবহন (৳)'),initial=0,min_value=0)
    paid=forms.DecimalField(label=_('এখন পরিশোধ (৳)'),initial=0,min_value=0)
    cash_account=cash_field()
    funding=forms.ModelChoiceField(label=_('লাভের বরাদ্দ থেকে ব্যবহার'),queryset=Allocation.objects.filter(active=True),required=False)
    notes=forms.CharField(label=_('নোট'),widget=forms.Textarea(attrs={'rows':2}),required=False)
    def clean(self):
        d=super().clean()
        if d.get('paid') and not d.get('cash_account'): self.add_error('cash_account',_('মাধ্যম নির্বাচন করুন।'))
        return d

class PurchaseLineForm(BaseForm):
    product=forms.ModelChoiceField(label=_('পণ্য/উপকরণ'),queryset=Product.objects.all())
    quantity=forms.DecimalField(label=_('পরিমাণ (পণ্যের এককে)'),min_value=Decimal('.001'),decimal_places=3,max_digits=16,widget=forms.NumberInput(attrs={'step':'.001'}))
    rate=forms.DecimalField(label=_('ইউনিট ক্রয়দর (ক্রয়ের মুদ্রা)'),min_value=Decimal('.000001'),decimal_places=6,max_digits=16)
    batch=forms.CharField(label=_('ব্যাচ'),required=False,max_length=80)
    expiry=forms.DateField(label=_('মেয়াদ শেষ'),required=False,widget=DateInput)

class ProductionForm(DatedForm):
    product=forms.ModelChoiceField(label=_('তৈরি হওয়া পণ্য'),queryset=Product.objects.exclude(kind='packaging'))
    output_quantity=forms.DecimalField(label=_('তৈরি পরিমাণ (পণ্যের স্টক এককে)'),min_value=Decimal('.001'),decimal_places=3,max_digits=16)
    dry_weight=forms.DecimalField(label=_('শুকানোর পর মোট ওজন (গ্রাম)'),min_value=0,decimal_places=3,max_digits=16,required=False)
    labor=forms.DecimalField(label=_('শ্রম (৳)'),min_value=0,initial=0)
    electricity=forms.DecimalField(label=_('উৎপাদনের বিদ্যুৎ (৳)'),min_value=0,initial=0)
    other_cost=forms.DecimalField(label=_('অন্য উৎপাদন খরচ (৳)'),min_value=0,initial=0)
    abnormal_loss=forms.DecimalField(label=_('অস্বাভাবিক ক্ষতির কস্ট (৳)'),min_value=0,initial=0)
    batch=forms.CharField(label=_('আউটপুট ব্যাচ'),max_length=80,required=False)
    expiry=forms.DateField(label=_('মেয়াদ শেষ'),required=False,widget=DateInput)
    paid=forms.DecimalField(label=_('উৎপাদন খরচ এখন পরিশোধ (৳)'),min_value=0,initial=0)
    cash_account=cash_field()
    funding=forms.ModelChoiceField(label=_('লাভের বরাদ্দ'),queryset=Allocation.objects.filter(active=True),required=False)
    notes=forms.CharField(label=_('নোট'),required=False,widget=forms.Textarea(attrs={'rows':2}))
    def clean(self):
        d=super().clean()
        if d.get('paid') and not d.get('cash_account'): self.add_error('cash_account',_('মাধ্যম নির্বাচন করুন।'))
        return d

class InputForm(BaseForm):
    product=forms.ModelChoiceField(label=_('ব্যবহৃত উপকরণ/প্যাকেট'),queryset=Product.objects.all())
    quantity=forms.DecimalField(label=_('ব্যবহৃত পরিমাণ (উপকরণের এককে)'),min_value=Decimal('.001'),decimal_places=3,max_digits=16)

class OrderForm(DatedForm):
    customer=forms.CharField(label=_('কাস্টমারের নাম'),max_length=150)
    phone = forms.CharField(label=_('ফোন'), max_length=40, widget=forms.TextInput(attrs={'type': 'tel', 'autocomplete': 'tel'}))
    address=forms.CharField(label=_('ডেলিভারি ঠিকানা'),widget=forms.Textarea(attrs={'rows':2}))
    courier=forms.CharField(label=_('কুরিয়ারের নাম'),max_length=100,required=False)
    cod=forms.BooleanField(label=_('কুরিয়ার টাকা সংগ্রহ করবে (COD)'),required=False,initial=True)
    payment_method = forms.ChoiceField(
        label=label('পেমেন্টের মাধ্যম', 'Payment method'), required=False, initial=Order.PaymentMethod.COD,
        choices=[
            (Order.PaymentMethod.COD, label('ক্যাশ অন ডেলিভারি (COD)', 'Cash on delivery (COD)')),
            (Order.PaymentMethod.BKASH, 'bKash'),
            (Order.PaymentMethod.NAGAD, 'Nagad'),
        ],
    )
    received_amount = forms.DecimalField(
        label=label('ইতিমধ্যে পাওয়া টাকা (৳)', 'Amount already received (৳)'),
        min_value=0, max_digits=14, decimal_places=2, required=False,
        widget=forms.NumberInput(attrs={'inputmode': 'decimal', 'placeholder': '0.00'}),
    )
    payment_reference = forms.CharField(
        label=label('ট্রানজেকশন আইডি (ঐচ্ছিক)', 'Transaction ID (optional)'),
        max_length=150, required=False,
    )
    delivery_charge=forms.DecimalField(label=_('কাস্টমারের ডেলিভারি চার্জ (৳)'),initial=0,min_value=0)
    courier_cost=forms.DecimalField(label=_('আপনার প্রকৃত কুরিয়ার খরচ (খালি = অসম্পূর্ণ)'),required=False,min_value=0)
    parcel_cost=forms.DecimalField(label=_('বাইরের অতিরিক্ত প্যাকেজিং (৳)'),initial=0,min_value=0)
    cod_fee=forms.DecimalField(label=_('COD ফি (৳)'),initial=0,min_value=0)
    discount=forms.DecimalField(label=_('অর্ডারের অতিরিক্ত ডিসকাউন্ট (৳)'),initial=0,min_value=0)
    delivery_override=forms.BooleanField(label=_('কম্বোর ফ্রি ডেলিভারি পরিবর্তন করব'),required=False)
    override_reason=forms.CharField(label=_('দাম/ফ্রি ডেলিভারি পরিবর্তনের কারণ'),required=False)
    notes=forms.CharField(label=_('নোট'),required=False,widget=forms.Textarea(attrs={'rows':2}))

    def clean(self):
        data = super().clean()
        method = data.get('payment_method')
        if method:
            data['cod'] = method == Order.PaymentMethod.COD
        if data.get('received_amount') and method not in {Order.PaymentMethod.BKASH, Order.PaymentMethod.NAGAD}:
            self.add_error('received_amount', label('পাওয়া টাকা লিখতে bKash বা Nagad বেছে নিন।', 'Choose bKash or Nagad to record money received.'))
        if data.get('payment_reference') and not data.get('received_amount'):
            self.add_error('received_amount', label('ট্রানজেকশনের পরিমাণ লিখুন।', 'Enter the amount received for this transaction.'))
        return data

class OrderItemForm(BaseForm):
    product=forms.ModelChoiceField(label=_('পণ্য'),queryset=Product.objects.filter(active=True,kind='finished'))
    quantity=forms.DecimalField(label=_('পরিমাণ'),initial=1,min_value=Decimal('.001'),decimal_places=3,max_digits=14)
    price = forms.DecimalField(
        label=_('ইউনিট বিক্রয়দর (৳)'), min_value=0, decimal_places=2, max_digits=16, required=False,
        widget=forms.TextInput(attrs={'inputmode': 'decimal'}),
    )
    discount=forms.DecimalField(label=_('এই আইটেমে মোট ছাড় (৳)'),initial=0,min_value=0)
    gift=forms.BooleanField(label=_('ফ্রি গিফট'),required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['product'].empty_label = label('পণ্য বেছে নিন', 'Select a product')
        self.fields['quantity'].widget.attrs.update({'min': '1', 'step': '1', 'inputmode': 'numeric'})

    def clean(self):
        data = super().clean()
        product = data.get('product')
        quantity = data.get('quantity')
        if product and product.unit == 'pack' and quantity is not None and quantity != quantity.to_integral_value():
            self.add_error('quantity', label('প্যাক বা পিসের পরিমাণ পূর্ণ সংখ্যায় দিন।', 'Enter a whole number of packs or pieces.'))
        if data.get('gift'):
            data['price'] = ZERO
        elif product and data.get('price') is None:
            price = product.selling_price
            if price is None:
                self.add_error('price', label('পণ্যের বিক্রয়দর লিখুন।', 'Enter a selling price for this product.'))
            else:
                data['price'] = price
        return data

def available_order_combos():
    today = timezone.localdate()
    return Combo.objects.filter(active=True).filter(
        Q(starts__isnull=True) | Q(starts__lte=today),
        Q(ends__isnull=True) | Q(ends__gte=today),
    ).order_by('name', 'pk')


class OrderComboForm(BaseForm):
    combo=forms.ModelChoiceField(label=_('কম্বো'),queryset=Combo.objects.none())
    quantity=forms.IntegerField(label=_('কম্বো সংখ্যা'),initial=1,min_value=1)
    gift=forms.ModelChoiceField(label=_('পছন্দের গিফট (প্রযোজ্য হলে)'),queryset=Product.objects.none(),required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['combo'].queryset = available_order_combos()
        self.fields['combo'].empty_label = label('কম্বো বেছে নিন', 'Select a combo')
        self.fields['gift'].empty_label = label('গিফট বেছে নিন', 'Select a gift')
        combo_id = str(self.data.get(self.add_prefix('combo'), ''))
        if combo_id.isascii() and combo_id.isdecimal() and len(combo_id) <= 19:
            gift_ids = ComboItem.objects.filter(combo_id=combo_id, gift_choice=True).values('product_id')
            self.fields['gift'].queryset = Product.objects.filter(active=True, pk__in=gift_ids)

    def clean(self):
        data = super().clean()
        combo = data.get('combo')
        if combo and 'gift' in data and not data['gift'] and combo.items.filter(gift_choice=True).exists():
            self.add_error('gift', label('এই কম্বোর জন্য একটি গিফট বেছে নিন।', 'Choose a gift for this combo.'))
        return data

class OpeningForm(DatedForm):
    product=forms.ModelChoiceField(label=_('পণ্য/উপকরণ'),queryset=Product.objects.all())
    quantity=forms.DecimalField(label=_('শুরুর পরিমাণ (পণ্যের এককে)'),min_value=Decimal('.001'),decimal_places=3,max_digits=16)
    unit_cost=forms.DecimalField(label=_('প্রকৃত ইউনিট কস্ট (৳)'),min_value=Decimal('.000001'),decimal_places=6,max_digits=16)
    batch=forms.CharField(label=_('ব্যাচ'),required=False,max_length=80)
    expiry=forms.DateField(label=_('মেয়াদ শেষ'),required=False,widget=DateInput)

class CampaignForm(ModelForm):
    class Meta: model=Campaign;fields=['name','platform','product','combo','budget','active']
    def clean_budget(self):
        v=self.cleaned_data['budget']
        if v<0: raise forms.ValidationError(_('বাজেট শূন্য বা বেশি দিন।'))
        return v

class ExpenseForm(DatedForm):
    campaign=forms.ModelChoiceField(label=_('ক্যাম্পেইন'),queryset=Campaign.objects.all(),required=False)
    account=forms.ModelChoiceField(label=_('খরচের খাত'),queryset=Account.objects.filter(code__in=['5110','5120','5130','5190','5200']),required=False)
    description=forms.CharField(label=_('বিবরণ'),max_length=200)
    amount=forms.DecimalField(label=_('খরচ (৳)'),min_value=Decimal('.01'),decimal_places=2,max_digits=16)
    fee=forms.DecimalField(label=_('অতিরিক্ত ফি (৳)'),initial=0,min_value=0)
    paid=forms.DecimalField(label=_('এখন পরিশোধ (৳)'),initial=0,min_value=0)
    cash_account=cash_field()
    funding=forms.ModelChoiceField(label=_('লাভের বরাদ্দ'),queryset=Allocation.objects.filter(active=True),required=False)
    notes=forms.CharField(label=_('নোট'),required=False,widget=forms.Textarea(attrs={'rows':2}))
    def __init__(self,*args,kind='other',**kwargs):
        self.kind=kind;super().__init__(*args,**kwargs)
        if kind=='ads': del self.fields['account']
        else: del self.fields['campaign'];self.fields['account'].required=True
    def clean(self):
        d=super().clean()
        if d.get('paid') and not d.get('cash_account'): self.add_error('cash_account',_('পেমেন্টের মাধ্যম নির্বাচন করুন।'))
        return d

class PaymentForm(DatedForm):
    kind=forms.ChoiceField(label=_('পেমেন্টের ধরন'),choices=OrderPayment._meta.get_field('kind').choices)
    amount=forms.DecimalField(label=_('টাকা জমা/রিফান্ড (৳)'),min_value=0)
    withheld=forms.DecimalField(label=_('জমা থেকে কুরিয়ার কেটে রেখেছে (৳)'),min_value=0,initial=0)
    cash_account=cash_field()
    reference=forms.CharField(label=_('রেফারেন্স'),required=False)
    def __init__(self,*args,**kwargs): super().__init__(*args,**kwargs);self.fields['cash_account'].required=True

class BillPaymentForm(DatedForm):
    amount=forms.DecimalField(label=_('এখন পরিশোধ (৳)'),min_value=Decimal('.01'))
    cash_account=cash_field()
    funding=forms.ModelChoiceField(label=_('লাভের বরাদ্দ'),queryset=Allocation.objects.filter(active=True),required=False)
    def __init__(self,*args,**kwargs): super().__init__(*args,**kwargs);self.fields['cash_account'].required=True

class ReturnForm(DatedForm):
    reason=forms.CharField(label=_('ফেরতের কারণ'),widget=forms.Textarea(attrs={'rows':2}))
    delivery_refund=forms.DecimalField(label=_('ডেলিভারি চার্জ ফেরত (৳)'),initial=0,min_value=0)
    courier_cost=forms.DecimalField(label=_('অতিরিক্ত রিটার্ন কুরিয়ার (৳)'),initial=0,min_value=0)

class ReturnItemForm(BaseForm):
    line_id=forms.IntegerField(widget=forms.HiddenInput)
    quantity=forms.DecimalField(label=_('ফেরতের পরিমাণ'),min_value=0,decimal_places=3,max_digits=14,initial=0)
    resellable=forms.BooleanField(label=_('পরীক্ষা করে পুনরায় বিক্রিযোগ্য'),required=False,initial=True)

class DamageForm(DatedForm):
    product=forms.ModelChoiceField(label=_('পণ্য/উপকরণ'),queryset=Product.objects.all())
    quantity=forms.DecimalField(label=_('নষ্ট পরিমাণ'),min_value=Decimal('.001'),decimal_places=3,max_digits=14)
    reason=forms.CharField(label=_('কারণ'),widget=forms.Textarea(attrs={'rows':2}))

class AllocationForm(ModelForm):
    class Meta: model=Allocation;fields=['name','date','category','amount','notes'];widgets={'date':DateInput()}
    def clean_amount(self):
        v=self.cleaned_data['amount']
        if v<=0: raise forms.ValidationError(_('শূন্যের বেশি দিন।'))
        return v

class CashForm(DatedForm):
    kind=forms.ChoiceField(label=_('লেনদেনের ধরন'),choices=[('capital',_('মূলধন/শুরুর টাকা জমা')),('withdrawal',_('মালিকের উত্তোলন')),('transfer',_('নিজের মাধ্যমের মধ্যে স্থানান্তর')),('equipment',_('যন্ত্র/স্থায়ী সম্পদ ক্রয়'))])
    amount=forms.DecimalField(label=_('পরিমাণ (৳)'),min_value=Decimal('.01'))
    cash_account=cash_field(_('টাকার মাধ্যম (স্থানান্তরে উৎস)'))
    other=forms.ModelChoiceField(label=_('স্থানান্তরের গন্তব্য'),queryset=Account.objects.filter(is_cash=True),required=False)
    description=forms.CharField(label=_('বিবরণ/কারণ'),max_length=200)
    funding=forms.ModelChoiceField(label=_('লাভের বরাদ্দ'),queryset=Allocation.objects.filter(active=True),required=False)
    def __init__(self,*args,**kwargs): super().__init__(*args,**kwargs);self.fields['cash_account'].required=True

class JournalForm(DatedForm):
    memo=forms.CharField(label=_('সংশোধনের কারণ'),max_length=200)
    debit_account=forms.ModelChoiceField(label=_('ডেবিট খাত'),queryset=Account.objects.exclude(code__in=['1100','1110','1200','1210','2000','2010','2020','2030','2040']))
    credit_account=forms.ModelChoiceField(label=_('ক্রেডিট খাত'),queryset=Account.objects.exclude(code__in=['1100','1110','1200','1210','2000','2010','2020','2030','2040']))
    amount=forms.DecimalField(label=_('পরিমাণ (৳)'),min_value=Decimal('.01'))

class CourierForm(DatedForm):
    courier_cost=forms.DecimalField(label=_('প্রকৃত কুরিয়ার খরচ'),min_value=0)
    parcel_cost=forms.DecimalField(label=_('বাইরের প্যাকেজিং খরচ'),min_value=0)
    cod_fee=forms.DecimalField(label=_('COD ফি'),min_value=0)
    reason=forms.CharField(label=_('পরিবর্তনের কারণ'))

class CompanyForm(ModelForm):
    class Meta: model=Company;fields=['name','phone','address','logo','start_date'];labels={'name':_('প্রতিষ্ঠানের নাম'),'phone':_('ফোন'),'address':_('ঠিকানা'),'logo':_('লোগো'),'start_date':_('হিসাব শুরুর তারিখ')};widgets={'start_date':DateInput(),'address':forms.Textarea(attrs={'rows':2})}

class UserForm(Styled,UserCreationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()

    class Meta(UserCreationForm.Meta):
        fields = ['username', 'first_name', 'password1', 'password2']

class SignupForm(Styled, UserCreationForm):
    first_name = forms.CharField(label=_('নাম'), max_length=150, widget=forms.TextInput(attrs={'autocomplete': 'name'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = _('ইউজারনেম')
        self.fields['password1'].label = _('পাসওয়ার্ড')
        self.fields['password2'].label = _('পাসওয়ার্ড আবার লিখুন')
        self.style()

    class Meta(UserCreationForm.Meta):
        fields = ['first_name', 'username', 'password1', 'password2']


class PeriodForm(BaseForm):
    month=forms.DateField(label=_('যে মাসের হিসাব বন্ধ/খুলবেন (মাসের যেকোনো তারিখ)'),widget=DateInput)
    action=forms.ChoiceField(label=_('কাজ'),choices=[('lock',_('মাস বন্ধ করুন')),('unlock',_('কারণ দিয়ে আবার খুলুন'))])
    reason=forms.CharField(label=_('কারণ'),widget=forms.Textarea(attrs={'rows':2}))

class DateRangeForm(BaseForm):
    start=forms.DateField(label=_('শুরু'),widget=DateInput)
    end=forms.DateField(label=_('শেষ'),widget=DateInput)
    def clean(self):
        d=super().clean()
        if d.get('start') and d.get('end') and d['start']>d['end']: self.add_error('end',_('শেষ তারিখ শুরুর পরে দিন।'))
        return d

class OpeningBalanceForm(DatedForm):
    name=forms.CharField(label=_('গ্রাহক / সরবরাহকারী / বিবরণ'),max_length=160)
    account=forms.ModelChoiceField(label=_('শুরুর পাওনা / দেনা / সম্পদের খাত'),queryset=Account.objects.filter(code__in=['1100','1110','1300','2000','2010','2020','2030','2040','3020']))
    amount=forms.DecimalField(label=_('পরিমাণ (৳)'),min_value=Decimal('.01'),max_digits=16,decimal_places=2)

OrderItems=formset_factory(OrderItemForm,extra=1,can_delete=True)
OrderCombos=formset_factory(OrderComboForm,extra=0,can_delete=True)
PurchaseItems=formset_factory(PurchaseLineForm,extra=1,can_delete=True)
ProductionInputs=formset_factory(InputForm,extra=1,can_delete=True)
ComboItems=formset_factory(ComboItemForm,extra=1,can_delete=True)
ReturnItems=formset_factory(ReturnItemForm,extra=0)
