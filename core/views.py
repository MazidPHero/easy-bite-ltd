import calendar
from datetime import date,timedelta
from decimal import Decimal
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from django.utils.translation import gettext as _
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction, connection
from django.db.models import Q,F,Sum,Count,Prefetch,ProtectedError
from django.http import JsonResponse,FileResponse,HttpResponse,HttpResponseForbidden
from django.shortcuts import get_object_or_404,redirect,render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from .models import *
from . import services as svc
from . import forms, order_slips, permissions, team
from . import stock_tracking as warehouse
from .analytics import summary,balances,daily_chart,cashflow,account_totals
from .reporting import export_report,backup,validate_backup

def forbidden(request):
    return render(request, 'error.html', {'message': _('এই কাজের অনুমতি আপনার নেই।')}, status=403)


def access(write=False, owner=False, full=False, area=None, manage=False):
    def decorator(fn):
        @login_required
        @wraps(fn)
        def wrapped(request,*args,**kwargs):
            r = svc.role(request.user)
            if (r == Profile.PENDING or not request.user.is_active or (owner and r != 'owner')
                    or (full and r not in svc.FULL_ACCESS_ROLES) or (write and r not in svc.WRITE_ROLES)
                    or (manage and not permissions.can_manage_users(request.user))):
                return forbidden(request)
            if area and not permissions.allows(
                request.user, area, write=write or request.method not in {'GET', 'HEAD', 'OPTIONS'},
            ):
                return forbidden(request)
            return fn(request,*args,**kwargs)
        return wrapped
    return decorator

def fail(form,exc):
    form.add_error(None,' · '.join(exc.messages) if isinstance(exc,ValidationError) else str(exc))

def clean_rows(formset): return [x for x in formset.cleaned_data if x and not x.get('DELETE')]

def period(request,default='today'):
    today=timezone.localdate()
    fallback=today.replace(day=1) if default=='month' else today
    try:
        start=date.fromisoformat(request.GET.get('start',str(fallback)));end=date.fromisoformat(request.GET.get('end',str(today)))
        if start>end or (end-start).days>366: raise ValueError()
        return start,end
    except ValueError:
        messages.error(request,_('সর্বোচ্চ ৩৬৬ দিনের সঠিক সময়সীমা নির্বাচন করুন।'))
        return fallback,today

def setup(request):
    if User.objects.filter(is_superuser=True).exists(): return redirect('dashboard')
    if request.is_secure(): return HttpResponse(_('প্রথম Owner অ্যাকাউন্ট মূল PC-তে http://127.0.0.1:8000 খুলে তৈরি করুন।'),status=403,content_type='text/plain; charset=utf-8')
    form=forms.SetupForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            with connection.cursor() as cursor: cursor.execute('SELECT pg_advisory_xact_lock(8331000)')
            if User.objects.filter(is_superuser=True).exists(): return redirect('login')
            user=form.save(commit=False);user.is_staff=True;user.is_superuser=True;user.save();Profile.objects.create(user=user,role='owner')
            company=Company.objects.get(pk=1);company.name=form.cleaned_data['company_name'];company.start_date=form.cleaned_data['start_date'];company.setup_complete=True;company.save()
            svc.audit(user,'initial_setup',company)
        login(request,user);messages.success(request,_('Owner সেটআপ সম্পূর্ণ। প্রথমে পণ্যের দাম, শুরুর স্টক ও নগদ সেট করুন।'));return redirect('dashboard')
    return render(request,'setup.html',{'form':form})

def signup(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    form = forms.SignupForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        username = form.cleaned_data['username']
        duplicate = _('এই ইউজারনেমটি ইতিমধ্যে ব্যবহৃত হচ্ছে।')
        try:
            with transaction.atomic():
                svc.request_lock(f'signup:{username.casefold()}')
                if User.objects.filter(username__iexact=username).exists():
                    form.add_error('username', duplicate)
                else:
                    user = form.save(commit=False)
                    user.is_active = False
                    user.save()
                    Profile.objects.create(user=user, role=Profile.PENDING)
                    svc.audit(user, 'signup_requested', user)
        except IntegrityError:
            if not User.objects.filter(username__iexact=username).exists():
                raise
            form.add_error('username', duplicate)
        if not form.errors:
            messages.success(request, _('অ্যাকাউন্ট তৈরি হয়েছে। Owner অনুমোদন দিলে লগইন করতে পারবেন।'))
            return redirect('login')
    return render(request, 'signup.html', {'title': _('অ্যাকাউন্ট খুলুন'), 'form': form})


def health(request):
    try:
        with connection.cursor() as c: c.execute('SELECT 1');c.fetchone()
        return JsonResponse({'status':'ok','maintenance':(settings.BASE_DIR/'data/maintenance.json').exists()})
    except Exception: return JsonResponse({'status':'database_unavailable'},status=503)

@access()
def dashboard(request):
    levels = permissions.user_levels(request.user)
    if not levels["dashboard"]:
        if request.GET.get("format") == "json":
            return JsonResponse({"status": "forbidden"}, status=403)
        available = next((area for area, level in levels.items() if level), None)
        return redirect(available) if available else forbidden(request)
    start,end=period(request);chartstart=min(start,end-timedelta(days=13))
    today = timezone.localdate()
    presets = [
        ('today', _('আজ'), today),
        ('seven', _('৭ দিন'), today - timedelta(days=6)),
        ('fifteen', _('১৫ দিন'), today - timedelta(days=14)),
        ('month', _('এই মাস'), today.replace(day=1)),
    ]
    matching_presets = [key for key, _, preset_start in presets if (start, end) == (preset_start, today)]
    requested_preset = request.GET.get('preset')
    selected_preset = requested_preset if requested_preset in matching_presets else next(iter(matching_presets), None)
    stats=summary(start,end);balance=balances(end)
    low=warehouse.with_stock(Product.objects.filter(active=True), today).filter(available_to_sell__lte=F('low_stock'))[:5]
    expiry=StockLot.objects.filter(remaining__gt=0,expiry__lte=today+timedelta(days=30)).select_related('product')[:5]
    orders=Order.objects.prefetch_related('items','payments','returns__items')[:6]
    best=OrderLine.objects.filter(order__delivered_on__range=(start,end)).values('product_id','product__name','product__sku').annotate(sales=Sum('net'),units=Sum('quantity')).order_by('-sales')[:5]
    recentjobs=JobRun.objects.first()
    revision=Audit.objects.order_by('-id').values_list('id',flat=True).first() or 0
    context={'active':'dashboard','title':_('ব্যবসার আজকের চিত্র'),'subtitle':_('প্রতিটি অর্ডার থেকে পুরো ব্যবসার হিসাব—এক জায়গায়।'),'start':start,'end':end,'stats':stats,'balance':balance,'chart':daily_chart(chartstart,end),'low':low,'expiry':expiry,'recent_orders':orders,'best':best,'last_job':recentjobs,'last_backup':Backup.objects.first(),'today':today,'presets':presets,'selected_preset':selected_preset,'needs_setup':not Inventory.objects.filter(quantity__gt=0).exists()}
    context['revision']=revision
    if request.GET.get('format')=='json': return JsonResponse({'stats':{k:str(v) if isinstance(v,Decimal) else v for k,v in stats.items()},'chart':context['chart'],'revision':revision})
    return render(request,'dashboard.html',context)

def cell(value,kind='text',url=''): return {'value':value,'kind':kind,'url':url}
def listing(request,title,subtitle,active,columns,rows,actions=(),extra=None):
    context={'title':title,'subtitle':subtitle,'active':active,'columns':columns,'rows':rows,'actions':actions,'query':request.GET.get('q','')}
    if extra: context.update(extra)
    return render(request,'list.html',context)

@access(area="products")
def products(request):
    query=request.GET.get('q','')
    products=warehouse.with_stock(Product.objects.filter(Q(name__icontains=query)|Q(sku__icontains=query)), timezone.localdate())
    combos=Combo.objects.prefetch_related('items__product').all()
    return render(request,'products.html',{'title':_('পণ্য ও কম্বো'),'subtitle':_('নিজের ক্যাটালগ, প্যাক সাইজ ও অফার পরিচালনা করুন।'),'active':'products','products':products,'combos':combos,'query':query})

@access(write=True, area="products")
def product_form(request,pk=None):
    obj=get_object_or_404(Product,pk=pk) if pk else None
    form=forms.ProductForm(request.POST or None,request.FILES or None,instance=obj)
    if request.method=='POST' and svc.save_product_form(request.user, form):
        messages.success(request,_('পণ্য সংরক্ষিত হয়েছে।'));return redirect('products')
    return render(request,'form.html',{'title':_('পণ্য সম্পাদনা') if pk else _('নতুন পণ্য'),'active':'products','form':form,'back':reverse('products'),'description':_('কস্ট শুরুর স্টক, ক্রয় বা উৎপাদন থেকে আসবে। শুধু বিক্রয়দর পরিবর্তনে পুরোনো অর্ডার বদলাবে না।')})

@access(write=True, area="products")
@require_POST
def product_action(request,pk):
    obj=get_object_or_404(Product,pk=pk)
    with transaction.atomic():
        if request.POST.get('action')=='delete':
            used=StockMovement.objects.filter(product=obj).exists() or OrderLine.objects.filter(product=obj).exists() or ComboItem.objects.filter(product=obj).exists() or PurchaseLine.objects.filter(product=obj).exists() or ProductionInput.objects.filter(product=obj).exists() or Campaign.objects.filter(product=obj).exists()
            if used: messages.error(request,_('ব্যবহৃত পণ্য মুছতে পারবেন না। আর্কাইভ করুন।'))
            else:
                svc.audit(request.user,'delete_product',obj);Inventory.objects.filter(product=obj).delete()
                try: obj.delete();messages.success(request,_('অব্যবহৃত পণ্য মুছে ফেলা হয়েছে।'))
                except ProtectedError: messages.error(request,_('পণ্যটি অন্য রেকর্ডে ব্যবহৃত। আর্কাইভ করুন।'))
        else:
            obj.active=False;obj.save(update_fields=['active']);svc.audit(request.user,'archive_product',obj);messages.success(request,_('পণ্য আর্কাইভ হয়েছে।'))
    return redirect('products')

@access(write=True, area="products")
def combo_form(request,pk=None):
    obj=get_object_or_404(Combo,pk=pk) if pk else None
    initial=[{'product':i.product_id,'quantity':i.quantity,'gift':i.gift,'gift_choice':i.gift_choice} for i in obj.items.all()] if obj else []
    form=forms.ComboForm(request.POST or None,instance=obj)
    items=forms.ComboItems(request.POST or None,prefix='items',initial=initial)
    if request.method=='POST' and form.is_valid() and items.is_valid():
        rows=clean_rows(items)
        if not any(not x['gift'] for x in rows): form.add_error(None,_('অন্তত একটি চার্জযোগ্য পণ্য দিন।'))
        else:
            with transaction.atomic():
                if pk: svc.request_lock('combo:'+str(pk))
                obj=form.save();obj.items.all().delete()
                for row in rows: ComboItem.objects.create(combo=obj,**{k:v for k,v in row.items() if k!='DELETE'})
                svc.audit(request.user,'save_combo',obj)
            messages.success(request,_('কম্বো সংরক্ষিত হয়েছে।'));return redirect('products')
    return render(request,'form.html',{'title':_('কম্বো সম্পাদনা') if pk else _('নতুন কম্বো'),'active':'products','form':form,'formsets':[{'formset':items,'title':_('কম্বোর ভেতরের আইটেম'),'button':_('আইটেম যোগ করুন')}],'back':reverse('products'),'description':_('প্রতিটি পছন্দযোগ্য গিফটকে “ফ্রি গিফট” এবং “পছন্দযোগ্য গিফট” দুটোই চিহ্নিত করুন। অর্ডারে সেখান থেকে একটি বেছে নেওয়া যাবে।')})

@access(area="orders")
def orders(request):
    qs=Order.objects.prefetch_related('items','payments','returns__items')
    q=request.GET.get('q','');state=request.GET.get('state','')
    if q: qs=qs.filter(Q(number__icontains=q)|Q(customer__icontains=q)|Q(phone__icontains=q))
    if state: qs=qs.filter(state=state)
    page=Paginator(qs,30).get_page(request.GET.get('page'))
    ui = order_slips.UI
    rows=[[cell(o.number,url=reverse('order_detail',args=[o.pk])),cell(o.date),cell(o.customer),cell(order_slips.order_type(o.items.all())),cell(o.get_state_display(),'badge'),cell(o.total,'money'),cell(o.outstanding,'money'),cell(o.contribution,'money')] for o in page]
    return listing(request,ui['sales'],_('প্রতি অর্ডারে আইটেম, কুরিয়ার, পেমেন্ট ও প্রকৃত লাভ।'),'orders',[ui['order_no'],_('তারিখ'),_('কাস্টমার'),ui['type'],_('অবস্থা'),_('মোট'),_('বাকি / রিফান্ড'),_('অবদান')],rows,[(ui['new'],reverse('order_new'))],{'page':page,'states':Order.STATES,'selected_state':state})

@access(write=True, area="orders")
def order_new(request):
    form=forms.OrderForm(request.POST or None)
    items=forms.OrderItems(request.POST or None,prefix='items')
    combos=forms.OrderCombos(request.POST or None,prefix='combos')
    valid=[form.is_valid(),items.is_valid(),combos.is_valid()] if request.method=='POST' else []
    if valid and all(valid):
        try:
            order=svc.create_order(request.user,form.cleaned_data,clean_rows(items),[(x['combo'].pk,x['quantity'],x['gift'].pk if x.get('gift') else None) for x in clean_rows(combos)],form.cleaned_data['token'])
            messages.success(request,_('অর্ডার খসড়া হিসেবে সংরক্ষিত। কনফার্ম করলে স্টক রিজার্ভ হবে।'));return redirect('order_detail',pk=order.pk)
        except ValidationError as exc: fail(form,exc)
    catalogue = {}
    for product in warehouse.with_stock(Product.objects.filter(active=True, kind='finished'), timezone.localdate()):
        inventory = getattr(product, 'inventory', None)
        cost = inventory.average_cost if inventory else None
        catalogue[str(product.pk)] = {
            'price': str(product.selling_price) if product.selling_price is not None else '',
            'cost': str(cost) if cost is not None else None, 'stock': str(product.available_to_sell),
            'unit': product.get_unit_display(), 'unit_code': product.unit,
        }
    combo_catalogue = {}
    for combo in forms.available_order_combos().prefetch_related(
        Prefetch('items', queryset=ComboItem.objects.select_related('product').order_by('pk')),
    ):
        members = list(combo.items.all())
        paid = [item for item in members if not item.gift]
        choices = [item for item in members if item.gift_choice]
        combo_catalogue[str(combo.pk)] = {
            'price': str(combo.price), 'free_delivery': combo.free_delivery,
            'ready': bool(paid) and all(item.product.selling_price and item.product.selling_price > 0 for item in paid)
                and all(item.product.active for item in members if not item.gift_choice)
                and (not choices or any(item.product.active for item in choices)),
            'items': [
                {'id': str(item.product_id), 'name': item.product.name, 'pack_size': item.product.pack_size,
                 'quantity': str(item.quantity), 'unit': item.product.get_unit_display(),
                 'gift': item.gift, 'choice': item.gift_choice, 'active': item.product.active}
                for item in members
            ],
        }
    return render(request, 'sales_order_form.html', {
        'title': order_slips.UI['new'], 'active': 'orders', 'form': form,
        'items': items, 'combos': combos, 'catalogue': catalogue,
        'combo_catalogue': combo_catalogue,
        'ui': order_slips.UI,
    })

@access(area="orders")
def order_detail(request,pk):
    if request.GET.get('print')=='1':
        return order_slip(request, pk)
    obj=get_object_or_404(Order.objects.prefetch_related('items__product__inventory','payments__account','returns__items__line','combos'),pk=pk)
    gifts=sum((x.cost or ZERO for x in obj.items.all() if x.gift),ZERO)
    discounts=sum((x.discount for x in obj.items.all()),ZERO)
    courier_paid=JournalLine.objects.filter(journal__source='courier_payment',journal__source_id=str(obj.pk),account__code='2020').aggregate(v=Sum('debit'))['v'] or ZERO
    courier_due=obj.posted_courier_fees+sum((x.courier_cost for x in obj.returns.all()),ZERO)-obj.courier_withheld-courier_paid
    return_available = obj.state in {"shipped", "delivered", "partial_return"}
    transition_available = obj.state in {"draft", "confirmed", "shipped"}
    return render(request,'order.html',{'transition_available':transition_available,'return_available':return_available,'title':obj.number,'subtitle':obj.customer+' · '+obj.phone,'active':'orders','order':obj,'gift_cost':gifts,'discount_total':discounts,'subsidy':max((obj.courier_cost or ZERO)-obj.delivery_charge,ZERO),'courier_due':courier_due,'today':timezone.localdate(),'slip_ui':order_slips.UI,'order_kind':order_slips.order_type(obj.items.all()),'payment_method':order_slips.payment_method_label(obj)})


@require_safe
@access(area="orders")
@never_cache
def order_slip(request, pk):
    order = get_object_or_404(Order.objects.prefetch_related(
        Prefetch("items", queryset=OrderLine.objects.order_by("pk")),
        "combos__combo", "payments", "returns",
    ), pk=pk)
    return render(request, "invoice.html", {
        "order": order, "title": f"{order_slips.UI['slip']} · {order.number}",
        **order_slips.slip_details(order),
    })


@require_safe
@access(area="orders")
@never_cache
def order_qr(request, pk):
    import qrcode
    from qrcode.image.svg import SvgPathFillImage

    order = get_object_or_404(Order.objects.only("pk"), pk=pk)
    destination = order_slips.qr_destination(request, order, remote_status().get("url"))
    image = qrcode.make(destination, image_factory=SvgPathFillImage)
    return HttpResponse(image.to_string(), content_type="image/svg+xml")

@access(write=True, area="orders")
@require_POST
def order_transition(request,pk):
    try:
        svc.transition_order(request.user,pk,request.POST.get('action'),date.fromisoformat(request.POST.get('date',str(timezone.localdate()))),request.POST.get('version'),request.POST.get('tracking',''))
        messages.success(request,_('অর্ডারের অবস্থা হালনাগাদ হয়েছে।'))
    except (ValidationError,ValueError) as exc: messages.error(request,' · '.join(exc.messages) if isinstance(exc,ValidationError) else _('সঠিক তারিখ দিন।'))
    return redirect('order_detail',pk=pk)

@access(write=True, area="orders")
def order_payment(request,pk):
    obj=get_object_or_404(Order,pk=pk)
    form=forms.PaymentForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try:
            svc.order_payment(request.user,pk,d['kind'],d['amount'],d['cash_account'],d['date'],d['token'],d['withheld'],d['reference']);messages.success(request,_('পেমেন্ট সংরক্ষিত হয়েছে।'));return redirect('order_detail',pk=pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('জমা / রিফান্ড · {}').format(obj.number),'active':'orders','form':form,'back':reverse('order_detail',args=[pk]),'description':_('কুরিয়ার জমায় ব্যাংকে পাওয়া টাকা ও কেটে রাখা ফি আলাদা দিন। ফি নতুন খরচ হিসেবে দ্বিতীয়বার যোগ হবে না।')})

@access(write=True, area="orders")
def courier_payment(request,pk):
    form=forms.BillPaymentForm(request.POST or None)
    del form.fields['funding']
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.pay_courier_bill(request.user,pk,d['amount'],d['cash_account'],d['date'],d['token']);messages.success(request,_('কুরিয়ার বিল পরিশোধ হয়েছে।'));return redirect('order_detail',pk=pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('কুরিয়ার বিল পরিশোধ'),'active':'orders','form':form,'back':reverse('order_detail',args=[pk]),'description':_('আগে স্বীকৃত কুরিয়ার বিলের দেনা কমবে; নতুন খরচ হবে না।')})

@access(write=True, area="orders")
def courier_edit(request,pk):
    obj=get_object_or_404(Order,pk=pk)
    form=forms.CourierForm(request.POST or None,initial={'courier_cost':obj.courier_cost,'parcel_cost':obj.parcel_cost,'cod_fee':obj.cod_fee})
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.update_courier(request.user,pk,d['courier_cost'],d['parcel_cost'],d['cod_fee'],d['date'],d['reason']);messages.success(request,_('প্রকৃত খরচ হালনাগাদ হয়েছে।'));return redirect('order_detail',pk=pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('কুরিয়ার ও প্যাকেজিং খরচ'),'active':'orders','form':form,'back':reverse('order_detail',args=[pk])})

@access(write=True, area="returns")
def order_return(request,pk):
    if not permissions.allows(request.user, "orders"):
        return forbidden(request)
    obj=get_object_or_404(Order,pk=pk)
    lines=list(obj.items.filter(returned_quantity__lt=F('quantity')))
    initial=[{'line_id':x.pk,'quantity':x.returnable if obj.state=='shipped' else 0,'resellable':False} for x in lines]
    form=forms.ReturnForm(request.POST or None);items=forms.ReturnItems(request.POST or None,prefix='returns',initial=initial)
    valid=[form.is_valid(),items.is_valid()] if request.method=='POST' else []
    if valid and all(valid):
        d=form.cleaned_data
        try:
            svc.return_order(request.user,pk,d['date'],[x for x in items.cleaned_data if x.get('quantity',0)>0],d['reason'],d['delivery_refund'],d['courier_cost'],d['token']);messages.success(request,_('ফেরত গ্রহণ হয়েছে। প্রযোজ্য হলে পেমেন্ট স্ক্রিন থেকে রিফান্ড দিন।'));return redirect('order_detail',pk=pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'return_form.html',{'title':_('ফেরত গ্রহণ · {}').format(obj.number),'active':'returns','form':form,'items':list(zip(lines,items)),'formset':items,'back':reverse('order_detail',args=[pk]),'failed_delivery':obj.state=='shipped'})

@access(area="purchases")
def purchases(request):
    qs=Purchase.objects.order_by('-date','-id')
    q=request.GET.get('q','')
    if q: qs=qs.filter(Q(supplier__icontains=q)|Q(reference__icontains=q))
    page=Paginator(qs,30).get_page(request.GET.get('page'))
    rows=[[cell(f'PUR-{p.pk}',url=reverse('document_detail',args=['purchase',p.pk])),cell(p.date),cell(p.supplier),cell(p.currency),cell(p.total,'money'),cell(p.paid,'money'),cell(p.due,'money')] for p in page]
    return listing(request,_('ক্রয় ও আমদানি'),_('প্রকৃত landed cost, সরবরাহকারী ও বাকি বিল।'),'purchases',[_('বিল'),_('তারিখ'),_('সরবরাহকারী'),_('মুদ্রা'),_('মোট কস্ট'),_('পরিশোধ'),_('বাকি')],rows,[(_('নতুন ক্রয়'),reverse('purchase_new'))],{'page':page})

@access(write=True, area="purchases")
def purchase_new(request):
    form=forms.PurchaseForm(request.POST or None);items=forms.PurchaseItems(request.POST or None,prefix='items')
    valid=[form.is_valid(),items.is_valid()] if request.method=='POST' else []
    if valid and all(valid):
        try:
            obj=svc.create_purchase(request.user,form.cleaned_data,clean_rows(items),form.cleaned_data['token']);messages.success(request,_('ক্রয়, স্টক এবং হিসাব একসঙ্গে সংরক্ষিত হয়েছে।'));return redirect('document_detail',kind='purchase',pk=obj.pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('নতুন ক্রয় / আমদানি'),'active':'purchases','form':form,'formsets':[{'formset':items,'title':_('চালানের পণ্য / উপকরণ'),'button':_('আইটেম যোগ করুন')}],'back':reverse('purchases'),'description':_('বিদেশি ইনভয়েসের দর সেই মুদ্রায় দিন। শিপিং, আমদানি খরচ ও পরিবহন BDT-তে দিন। এগুলো ক্রয়মূল্যের অনুপাতে আইটেমে ভাগ হবে।')})

@access(area="stock")
def stock(request):
    today = timezone.localdate()
    query = request.GET.get("q", "").strip()[:150]
    search = Q(name__icontains=query) | Q(sku__icontains=query)
    products = warehouse.with_stock(Product.objects.filter(search).order_by("name", "sku"), today, transit=True)
    page = Paginator(products, 30).get_page(request.GET.get("page"))
    lots = list(StockLot.objects.filter(remaining__gt=0, product__in=Product.objects.filter(search))
                .select_related("product")[:50])
    productions = Production.objects.select_related("product").order_by("-date", "-id")[:15]
    return render(request, "stock.html", {
        "title": _("উৎপাদন ও স্টক"), "subtitle": _("কাঁচামাল থেকে তৈরি প্যাক—পরিমাণ ও প্রকৃত মূল্য।"),
        "active": "stock", "products": page, "page": page, "lots": lots, "productions": productions,
        "today": today, "query": query, "ui": warehouse.UI, "sources": warehouse.source_records(request.user, lots),
    })


@access(area="stock")
def stock_product(request, pk):
    today = timezone.localdate()
    product = get_object_or_404(warehouse.with_stock(Product.objects.all(), today, transit=True), pk=pk)
    lots = Paginator(product.lots.order_by("-received", "-id"), 25).get_page(request.GET.get("batches"))
    movements = Paginator(StockMovement.objects.filter(product=product), 30).get_page(request.GET.get("movements"))
    return render(request, "stock_product.html", {
        "active": "stock", "title": product.name, "subtitle": product.sku, "products": [product],
        "lots": lots, "movements": movements, "today": today, "ui": warehouse.UI,
        "sources": warehouse.source_records(request.user, [*lots, *movements]),
    })

@access(full=True, write=True, area="stock")
def opening(request):
    form=forms.OpeningForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.opening_stock(request.user,d['product'],d['quantity'],d['unit_cost'],d['date'],d['batch'],d['expiry'],d['token']);messages.success(request,_('শুরুর স্টক ও সমপরিমাণ মূলধন যোগ হয়েছে।'));return redirect('stock')
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('শুরুর স্টক'),'active':'stock','form':form,'back':reverse('stock'),'description':_('শুধু আগে থেকে হাতে থাকা স্টক দিন। নতুন কেনাকাটা Purchase & Import-এ দিন।')})

@access(write=True, area="stock")
def production_new(request):
    form=forms.ProductionForm(request.POST or None);items=forms.ProductionInputs(request.POST or None,prefix='inputs')
    valid=[form.is_valid(),items.is_valid()] if request.method=='POST' else []
    if valid and all(valid):
        try: obj=svc.produce(request.user,form.cleaned_data,clean_rows(items),form.cleaned_data['token']);messages.success(request,_('উৎপাদনের কস্ট ও স্টক সংরক্ষিত হয়েছে।'));return redirect('document_detail',kind='production',pk=obj.pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('শুকানো / রিপ্যাক / উৎপাদন'),'active':'stock','form':form,'formsets':[{'formset':items,'title':_('প্রকৃত ব্যবহৃত উপকরণ ও প্যাকেট'),'button':_('উপকরণ যোগ করুন')}],'back':reverse('stock'),'description':_('পরিমাণ প্রতিটি পণ্যের নিজস্ব স্টক এককে দিন। যেমন কাঁচামাল kg হলে kg, আউটপুট pack হলে প্যাক সংখ্যা। স্বাভাবিক শুকানোর ওজন হ্রাস আলাদা ড্যামেজ নয়।')})

def document_area(kind, pk):
    if kind == "expense":
        return "ads" if get_object_or_404(Expense, pk=pk).kind == "ads" else "expenses"
    return {"purchase": "purchases", "production": "stock"}.get(kind)


@access()
def document_detail(request,kind,pk):
    model={'purchase':Purchase,'production':Production,'expense':Expense}.get(kind)
    if not model: return HttpResponse(status=404)
    obj=get_object_or_404(model,pk=pk)
    area = ("ads" if obj.kind == "ads" else "expenses") if kind == "expense" else document_area(kind, pk)
    if not permissions.allows(request.user, area):
        return forbidden(request)
    due=obj.labor+obj.electricity+obj.other_cost-obj.overhead_paid if kind=='production' else obj.due
    sources=['ads','other','expense_payment'] if kind=='expense' else [kind,kind+'_payment']
    return render(request,'document.html',{'title':f'{kind.upper()} #{pk}','active':'purchases' if kind=='purchase' else ('stock' if kind=='production' else ('ads' if obj.kind=='ads' else 'expenses')),'doc':obj,'doc_due':due,'kind':kind,'entries':Journal.objects.filter(source_id=str(pk),source__in=sources).prefetch_related('lines__account')})

@access(write=True)
def bill_pay(request,kind,pk):
    area = document_area(kind, pk)
    if not area:
        return HttpResponse(status=404)
    if not permissions.allows(request.user, area, write=True):
        return forbidden(request)
    form=forms.BillPaymentForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.pay_document(request.user,kind,pk,d['amount'],d['cash_account'],d['date'],d['token'],d['funding']);messages.success(request,_('বিলের বাকি টাকা পরিশোধ হয়েছে।'));return redirect('document_detail',kind=kind,pk=pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('বিল পরিশোধ'),'active':'accounts','form':form,'back':reverse('document_detail',args=[kind,pk]),'description':_('বিল আগেই খরচ/স্টক হিসেবে স্বীকৃত হয়েছে। এই পেমেন্ট শুধু দেনা কমাবে।')})

@access()
def expense_list(request,kind='other'):
    if not permissions.allows(request.user, "ads" if kind == "ads" else "expenses"):
        return forbidden(request)
    start,end=period(request,'month');q=request.GET.get('q','')
    period_expenses = Expense.objects.filter(kind=kind, date__range=(start, end))
    entries = period_expenses.select_related('campaign', 'account').order_by('-date', '-id')
    if q:
        entries = entries.filter(description__icontains=q)
    page = Paginator(entries, 30).get_page(request.GET.get('page'))

    totals = period_expenses.aggregate(fee=Sum('fee'), paid=Sum('paid'))
    reversed_fee = Expense.objects.filter(kind=kind, reversed_on__range=(start, end)).aggregate(fee=Sum('fee'))['fee']
    fee = (totals['fee'] or ZERO) - (reversed_fee or ZERO)
    ledger_totals = account_totals(start, end)
    codes = ['5100'] if kind == 'ads' else ['5110', '5120', '5130', '5190', '5200']
    total = sum((debit - credit for debit, credit in (ledger_totals.get(code, (ZERO, ZERO)) for code in codes)), ZERO)
    amounts = {
        'total': total,
        'amount': total - fee,
        'fee': fee,
        'paid': totals['paid'] or ZERO,
        'due': sum((expense.due for expense in period_expenses), ZERO),
    }
    campaign_rows=[]
    if kind=='ads':
        for c in Campaign.objects.prefetch_related('expenses'):
            total=sum((x.total for x in c.expenses.all() if not x.reversed),ZERO);campaign_rows.append({'campaign':c,'spent':total,'remaining':c.budget-total})
    ads_chart = daily_chart(start, end) if kind == "ads" else {}
    chart = {key: ads_chart[key] for key in ("labels", "ads") if key in ads_chart}
    return render(request,'expenses.html',{'title':'Ads Run Costing' if kind=='ads' else _('অন্যান্য খরচ'),'subtitle':_('ক্যাম্পেইনের বাজেট, প্রকৃত খরচ ও পেমেন্ট—স্বতন্ত্র হিসাব।') if kind=='ads' else _('রিচার্জ, প্রশাসনিক বিদ্যুৎ, পরিবহন ও ব্যবসার অন্যান্য খরচ।'),'active':'ads' if kind=='ads' else 'expenses','kind':kind,'expenses':page,'totals':amounts,'campaign_rows':campaign_rows,'start':start,'end':end,'chart':chart,'query':q})

@access(write=True)
def expense_new(request,kind):
    if kind not in ['ads','other']: return HttpResponse(status=404)
    if not permissions.allows(request.user, "ads" if kind == "ads" else "expenses", write=True):
        return forbidden(request)
    form=forms.ExpenseForm(request.POST or None,kind=kind)
    if request.method=='POST' and form.is_valid():
        try: obj=svc.record_expense(request.user,{**form.cleaned_data,'kind':kind},form.cleaned_data['token']);messages.success(request,_('খরচ একবার হিসাব হয়েছে। বাকি পেমেন্ট পরে দিতে পারবেন।'));return redirect('document_detail',kind='expense',pk=obj.pk)
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('নতুন Ads খরচ') if kind=='ads' else _('নতুন পরিচালন খরচ'),'active':'ads' if kind=='ads' else 'expenses','form':form,'back':reverse('ads' if kind=='ads' else 'expenses')})

@access(write=True, area="ads")
def campaign_form(request,pk=None):
    obj=get_object_or_404(Campaign,pk=pk) if pk else None
    form=forms.CampaignForm(request.POST or None,instance=obj)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic(): obj=form.save();svc.audit(request.user,'campaign',obj)
        return redirect('ads')
    return render(request,'form.html',{'title':_('Ads ক্যাম্পেইন'),'active':'ads','form':form,'back':reverse('ads')})

@access(full=True)
@require_POST
def expense_reverse(request,pk):
    if not permissions.allows(request.user, document_area("expense", pk), write=True):
        return forbidden(request)
    try: svc.reverse_expense(request.user,pk,timezone.localdate(),request.POST.get('reason',''));messages.success(request,_('বিপরীত এন্ট্রি দেওয়া হয়েছে।'))
    except ValidationError as exc: messages.error(request,' · '.join(exc.messages))
    return redirect('document_detail',kind='expense',pk=pk)

@access(area="returns")
def returns(request):
    records=Return.objects.select_related('order').order_by('-date','-id')[:50]
    damages=Damage.objects.select_related('product').order_by('-date','-id')[:50]
    return render(request,'returns.html',{'title':_('রিটার্ন ও ড্যামেজ'),'subtitle':_('ফেরতের কারণ, রিফান্ড ও প্রকৃত ক্ষতি।'),'active':'returns','returns':records,'damages':damages})

@access(write=True, area="returns")
def damage_new(request):
    form=forms.DamageForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.record_damage(request.user,d['product'],d['quantity'],d['date'],d['reason'],d['token']);messages.success(request,_('ড্যামেজ ও ক্ষতির হিসাব সংরক্ষিত হয়েছে।'));return redirect('returns')
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('স্টকের নষ্ট পণ্য'),'active':'returns','form':form,'back':reverse('returns')})

@access(area="accounts")
def accounts(request):
    start,end=period(request,'month');b=balances(end)
    qs=JournalLine.objects.filter(journal__date__range=(start,end)).select_related('journal','account').order_by('-journal__date','-journal_id','id')
    code=request.GET.get('account','')
    if code: qs=qs.filter(account__code=code)
    page=Paginator(qs,50).get_page(request.GET.get('page'))
    return render(request,'accounts.html',{'title':_('হিসাব ও আর্থিক বিবরণী'),'subtitle':_('সমান ডেবিট-ক্রেডিট, যাচাইযোগ্য লেজার ও নগদ প্রবাহ।'),'active':'accounts','balance':b,'stats':summary(start,end),'flow':cashflow(start,end),'lines':page,'start':start,'end':end,'selected_account':code,'account_list':Account.objects.all(),'opening_balances':OpeningBalance.objects.select_related('account').order_by('-date','-id')})

@access(full=True, write=True, area="accounts")
def cash_new(request):
    form=forms.CashForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.cash_transaction(request.user,d['kind'],d['amount'],d['cash_account'],d['date'],d['token'],d['other'],d['description'],d['funding']);messages.success(request,_('টাকার লেনদেন সংরক্ষিত হয়েছে।'));return redirect('accounts')
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('মূলধন / উত্তোলন / স্থানান্তর / যন্ত্র'),'active':'accounts','form':form,'back':reverse('accounts'),'description':_('মূলধন ও উত্তোলন লাভ-ক্ষতি নয়। যন্ত্র ক্রয় সম্পদ হিসেবে থাকবে।')})

@access(full=True, write=True, area="accounts")
def journal_new(request):
    form=forms.JournalForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.manual_journal(request.user,d['date'],d['memo'],d['debit_account'],d['credit_account'],d['amount'],d['token']);messages.success(request,_('সংশোধনী জার্নাল সংরক্ষিত হয়েছে।'));return redirect('accounts')
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('সংশোধনী জার্নাল'),'active':'accounts','form':form,'back':reverse('accounts'),'description':_('স্টক, পাওনা ও বাকি বিল সংশ্লিষ্ট ফর্ম দিয়েই পরিবর্তন হবে। এই ফর্ম অন্য খাতের প্রয়োজনীয় সংশোধনের জন্য।')})

@access(area="profit")
def profit(request):
    allocations=Allocation.objects.prefetch_related('usages').order_by('-date','-id')
    b=balances(timezone.localdate());allocated=sum((x.amount for x in allocations if x.active),ZERO);used=sum((x.used for x in allocations),ZERO)
    return render(request,'profit.html',{'title':_('লাভের ব্যবহার'),'subtitle':_('অর্জিত লাভ, হাতে টাকা, বরাদ্দ ও বাস্তব ব্যবহার আলাদা রাখুন।'),'active':'profit','allocations':allocations,'balance':b,'allocated':allocated,'used':used,'remaining':allocated-used,'usages':AllocationUsage.objects.select_related('allocation').order_by('-date','-id')[:30]})

@access(write=True, area="profit")
def allocation_new(request):
    form=forms.AllocationForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic(): obj=form.save();svc.audit(request.user,'allocation',obj)
        messages.success(request,_('বাজেট বরাদ্দ হয়েছে। এতে লাভ বা নগদ কমেনি।'));return redirect('profit')
    return render(request,'form.html',{'title':_('লাভ থেকে বাজেট বরাদ্দ'),'active':'profit','form':form,'back':reverse('profit'),'description':_('ক্রয়, Ads বা অন্য বিল পরিশোধে এই বরাদ্দ নির্বাচন করলে বাস্তব ব্যবহার এখানে যুক্ত হবে।')})

@access(area="reports")
def reports(request):
    form=forms.DateRangeForm(request.POST or None,initial={'start':timezone.localdate().replace(day=1),'end':timezone.localdate()})
    if request.method=='POST':
        if svc.role(request.user)=='viewer': return HttpResponseForbidden()
        if form.is_valid():
            try:
                svc.require((form.cleaned_data['end']-form.cleaned_data['start']).days<=366,_('একবারে সর্বোচ্চ ৩৬৬ দিনের রিপোর্ট নিন।'))
                obj=export_report(form.cleaned_data['start'],form.cleaned_data['end'],'custom',regenerate=True);svc.audit(request.user,'export',obj);return redirect('report_download',pk=obj.pk)
            except ValidationError as exc: fail(form,exc)
    return render(request,'reports.html',{'title':_('রিপোর্ট ও ব্যাকআপ'),'subtitle':_('১৫ দিনের ও মাসিক Excel, সম্পূর্ণ ব্যাকআপ এবং কাজের অবস্থা।'),'active':'reports','form':form,'reports':Report.objects.all()[:30],'backups':Backup.objects.all()[:20],'jobs':JobRun.objects.all()[:15],'restore_status':read_restore_status()})

@access(area="reports")
def report_download(request,pk):
    obj=get_object_or_404(Report,pk=pk);path=(settings.REPORT_ROOT/obj.path).resolve()
    if not path.is_relative_to(settings.REPORT_ROOT.resolve()) or not path.is_file(): return HttpResponse(_('ফাইল পাওয়া যায়নি।'),status=404)
    return FileResponse(path.open('rb'),as_attachment=True,filename=path.name)

@access(write=True, area="reports")
@require_POST
def report_regenerate(request,pk):
    obj=get_object_or_404(Report,pk=pk)
    new=export_report(obj.start,obj.end,obj.kind,regenerate=True);svc.audit(request.user,'regenerate_report',new);return redirect('report_download',pk=new.pk)

@access(owner=True)
@require_POST
def backup_new(request):
    try: obj=backup();svc.audit(request.user,'backup',obj);messages.success(request,_('ডেটাবেস ও ছবির পূর্ণ ব্যাকআপ তৈরি হয়েছে।'))
    except Exception:
        __import__('logging').exception('Manual backup failed');messages.error(request,_('ব্যাকআপ ব্যর্থ হয়েছে। লগ ও PostgreSQL-এর অবস্থা দেখুন।'))
    return redirect('reports')

@access(owner=True)
def backup_download(request,pk):
    obj=get_object_or_404(Backup,pk=pk)
    try: path=validate_backup(obj)
    except ValidationError as exc: return HttpResponse(' · '.join(exc.messages),status=400)
    return FileResponse(path.open('rb'),as_attachment=True,filename=path.name)

def read_restore_status():
    path=settings.BASE_DIR/'data/restore-status.json'
    try: result=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return None
    if result.get('message'): result['message']=_(result['message'])
    return result

@access(owner=True)
def restore_backup(request,pk):
    obj=get_object_or_404(Backup,pk=pk)
    if request.method=='POST':
        if request.POST.get('confirmation')!='RESTORE': messages.error(request,_('নিশ্চিত করতে RESTORE লিখুন।'))
        else:
            try:
                path=validate_backup(obj)
                svc.require(not (settings.BASE_DIR/'data/maintenance.json').exists(),_('আরেকটি রিস্টোর চলছে।'))
                # A safety backup is kept before any restore starts.
                safety=backup('before_restore');svc.audit(request.user,'restore_requested',obj,{'safety_backup':safety.path})
                marker=settings.BASE_DIR/'data/maintenance.json'
                try:
                    with marker.open('x',encoding='utf-8') as handle: handle.write(json.dumps({'started':str(timezone.now())}))
                except FileExistsError: raise ValidationError(_('আরেকটি রিস্টোর চলছে।'))
                log=(settings.BASE_DIR/'logs/restore.log').open('ab')
                flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
                try: subprocess.Popen([sys.executable,str(settings.BASE_DIR/'restore_backup.py'),str(path),obj.checksum,request.user.username],cwd=settings.BASE_DIR,stdout=log,stderr=log,creationflags=flags,close_fds=True)
                except Exception:
                    marker.unlink(missing_ok=True);log.close()
                    raise ValidationError(_('রিস্টোর প্রক্রিয়া শুরু হয়নি। আগের হিসাব অপরিবর্তিত আছে।'))
                log.close();return render(request,'restore_wait.html')
            except ValidationError as exc: messages.error(request,' · '.join(exc.messages))
    return render(request,'restore_confirm.html',{'title':_('পূর্ণ ব্যাকআপ রিস্টোর'),'active':'reports','backup':obj})

def restore_status(request):
    # This non-sensitive endpoint remains available while the database is being restored.
    result=read_restore_status() or {'status':'starting'}
    return JsonResponse({'status':result.get('status'),'message':result.get('message','')})

@access(full=True, area="settings")
def settings_view(request):
    tab = "workspace" if request.method == "POST" else request.GET.get("tab", "people")
    if tab not in {"people", "activity", "workspace"}:
        tab = "people"
    context = {
        "title": team.UI["title"], "subtitle": team.UI["subtitle"], "active": "settings", "tab": tab,
        "ui": team.UI, "can_manage_team": permissions.can_manage_users(request.user),
        "query_string": team.query_without_page(request),
    }
    if tab == "people":
        context.update(team.people_context(request))
    elif tab == "activity":
        context.update(team.activity_context(request))
    else:
        company = Company.objects.get(pk=1)
        form = forms.CompanyForm(request.POST or None, request.FILES or None, instance=company)
        if request.method == "POST" and form.is_valid():
            with transaction.atomic():
                obj = form.save()
                svc.audit(request.user, "company_settings", obj, {"fields": form.changed_data})
            messages.success(request, _("প্রতিষ্ঠানের সেটিংস সংরক্ষিত হয়েছে।"))
            return redirect(reverse("settings") + "?tab=workspace")
        context.update(form=form, locks=PeriodLock.objects.order_by("-start"), remote_status=remote_status())
    return render(request, "settings.html", context)

def remote_status():
    path=settings.BASE_DIR/'data/remote-status.json'
    try: result=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return {'status':_('সেটআপ বাকি'),'url':''}
    if result.get('status'): result['status']=_(result['status'])
    return result

@access(manage=True)
def user_new(request):
    form=forms.UserForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            user = form.save()
            Profile.objects.create(
                user=user, role=Profile.ADMIN, permissions=permissions.starting_permissions(request.user),
            )
            svc.audit(request.user, 'create_user', user, {'role': Profile.ADMIN})
        messages.success(request,_('নতুন ব্যবহারকারী তৈরি হয়েছে।'));return redirect('settings')
    return render(request,'form.html',{'title':_('নতুন ব্যবহারকারী'),'active':'settings','form':form,'back':reverse('settings')})

@access(manage=True)
@require_POST
@transaction.atomic
def user_approve(request, pk):
    user = get_object_or_404(User.objects.select_for_update(), pk=pk)
    if not permissions.can_manage_target(request.user, user):
        return forbidden(request)
    profile = Profile.objects.filter(user=user, role=Profile.PENDING).first()
    if profile is None or user.is_active or user.is_superuser:
        messages.error(request, _('এই অ্যাকাউন্টের অনুমোদন বাকি নেই।'))
    else:
        profile.role = Profile.ADMIN
        profile.permissions = permissions.starting_permissions(request.user)
        profile.save(update_fields=["role", "permissions"])
        user.is_active = True
        user.save(update_fields=['is_active'])
        svc.audit(request.user, 'approve_signup', user, {'role': profile.role})
        messages.success(request, _('স্টোর Admin অ্যাকাউন্ট অনুমোদিত হয়েছে।'))
    return redirect('settings')


@access(owner=True)
@require_POST
@transaction.atomic
def user_access_level(request, pk):
    levels = {'standard': Profile.ADMIN, 'full': Profile.FULL_ADMIN}
    requested_role = levels.get(request.POST.get('level'))
    user = get_object_or_404(User.objects.select_for_update(), pk=pk)
    profile = Profile.objects.filter(user=user, role__in=levels.values(), deleted_at__isnull=True).first()
    if requested_role is None or user.is_superuser or profile is None:
        messages.error(request, _('শুধু অনুমোদিত Admin-এর অনুমতি বদলানো যাবে।'))
    elif profile.role != requested_role:
        previous_role = profile.role
        profile.role = requested_role
        if requested_role != Profile.FULL_ADMIN:
            profile.permissions.pop("manage_users", None)
        profile.save(update_fields=["role", "permissions"])
        svc.audit(request.user, 'change_admin_access', user, {'before': previous_role, 'after': requested_role})
        messages.success(request, _('Admin-এর অনুমতি হালনাগাদ হয়েছে।'))
    return redirect('settings')


@access(manage=True)
@require_POST
@transaction.atomic
def user_toggle(request, pk):
    state = request.POST.get("state")
    if state not in {None, "active", "inactive"}:
        return HttpResponse(status=400)
    user = get_object_or_404(User.objects.select_for_update(), pk=pk)
    if not permissions.can_manage_target(request.user, user):
        return forbidden(request)
    if permissions.account_role(user) == Profile.PENDING:
        messages.error(request, _('এই অ্যাকাউন্টটি আগে Admin হিসেবে অনুমোদন করুন।'))
    else:
        # Older pages submit without a state. New forms request an explicit transition.
        active = not user.is_active if state is None else state == "active"
        if user.is_active != active:
            user.is_active = active
            user.save(update_fields=["is_active"])
            svc.audit(request.user, "toggle_user", user, {"active": active})
            messages.success(request, team.UI["activated" if active else "disabled"])
    if state is not None:
        return redirect("user_permissions", pk=pk)
    return redirect('settings')


@access(owner=True)
@require_http_methods(["GET", "HEAD", "POST"])
@transaction.atomic
def user_delete(request, pk):
    users = User.objects.select_for_update() if request.method == "POST" else User.objects.all()
    member = get_object_or_404(users, pk=pk)
    if not permissions.can_manage_target(request.user, member):
        return forbidden(request)

    confirmation_error = False
    if request.method == "POST":
        if request.POST.get("username") == member.username:
            profile, _ = Profile.objects.get_or_create(user=member)
            profile.deleted_at = timezone.now()
            profile.save(update_fields=["deleted_at"])
            member.is_active = False
            member.set_unusable_password()
            member.save(update_fields=["is_active", "password"])
            svc.audit(request.user, "delete_user", member, {"username": member.username})
            messages.success(request, team.UI["deleted_message"])
            return redirect("settings")
        confirmation_error = True
    return render(request, "user_delete.html", {
        "title": team.UI["delete"], "active": "settings", "ui": team.UI,
        "member": team.member_summary(member), "confirmation_error": confirmation_error,
    })


@access(full=True, area="settings")
@transaction.atomic
def user_permissions(request, pk):
    members = User.objects.select_related("profile")
    if request.method == "POST":
        members = members.select_for_update(of=("self",))
    member = get_object_or_404(members, pk=pk)
    manageable = permissions.can_manage_target(request.user, member)
    editable = manageable and permissions.account_role(member) != Profile.PENDING
    if request.method == "POST" and not editable:
        return forbidden(request)

    form = team.PermissionForm(request.user, member, request.POST or None) if editable else None
    if request.method == "POST" and form.is_valid():
        profile, _ = Profile.objects.get_or_create(user=member)
        before = {"role": profile.role, "permissions": profile.permissions}
        profile.role = form.cleaned_data["assigned_role"]
        profile.permissions = form.cleaned_data["permissions"]
        after = {"role": profile.role, "permissions": profile.permissions}
        if before != after:
            profile.save(update_fields=["role", "permissions"])
            svc.audit(request.user, "update_user_permissions", member, {"before": before, "after": after})
        messages.success(request, team.UI["saved"])
        return redirect("user_permissions", pk=pk)
    return render(request, "user_permissions.html", {
        "title": team.UI["access_title"], "subtitle": member.get_full_name() or member.username,
        "active": "settings", "ui": team.UI, "form": form, "manageable": manageable,
        "can_delete": manageable and request.user.is_superuser,
        **team.detail_context(member, form),
    })


@access(full=True, write=True, area="settings")
def period_lock(request):
    form=forms.PeriodForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data;start=d['month'].replace(day=1);end=start.replace(day=calendar.monthrange(start.year,start.month)[1])
        try:
            svc.require(end<timezone.localdate() or d['action']=='unlock',_('চলতি বা ভবিষ্যতের মাস এখনই বন্ধ করা যাবে না।'))
            with transaction.atomic():
                with connection.cursor() as cursor: cursor.execute('SELECT pg_advisory_xact_lock(8331099)')
                obj,created=PeriodLock.objects.update_or_create(start=start,end=end,defaults={'locked':d['action']=='lock','reason':d['reason'],'actor':request.user});svc.audit(request.user,'period_'+d['action'],obj,{'reason':d['reason']})
            if d['action']=='lock': export_report(start,end,'monthly',regenerate=True)
            messages.success(request,_('মাসের হিসাবের অবস্থা সংরক্ষিত হয়েছে।'));return redirect('settings')
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('মাসের হিসাব বন্ধ / খুলুন'),'active':'settings','form':form,'back':reverse('settings')})

@access()
def media(request,path):
    target=(settings.MEDIA_ROOT/path).resolve()
    if not target.is_relative_to(settings.MEDIA_ROOT.resolve()) or not target.is_file(): return HttpResponse(status=404)
    return FileResponse(target.open('rb'))

@access(full=True, write=True, area="accounts")
def opening_balance_new(request):
    form=forms.OpeningBalanceForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.opening_balance(request.user,d['date'],d['name'],d['account'],d['amount'],d['token']);messages.success(request,_('শুরুর ব্যালেন্স যোগ হয়েছে; চলতি লাভ পরিবর্তন হয়নি।'));return redirect('accounts')
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('শুরুর পাওনা, দেনা ও অন্য সম্পদ'),'active':'accounts','form':form,'back':reverse('accounts'),'description':_('হিসাব শুরুর আগে থেকে থাকা অঙ্ক দিন। স্টক আলাদা “শুরুর স্টক”-এ এবং নগদ “টাকার লেনদেন”-এ দিন।')})

@access(write=True, area="accounts")
def opening_balance_settle(request,pk):
    obj=get_object_or_404(OpeningBalance,pk=pk)
    form=forms.BillPaymentForm(request.POST or None);del form.fields['funding']
    if request.method=='POST' and form.is_valid():
        d=form.cleaned_data
        try: svc.settle_opening(request.user,pk,d['amount'],d['cash_account'],d['date'],d['token']);messages.success(request,_('শুরুর পাওনা/দেনার সমন্বয় হয়েছে।'));return redirect('accounts')
        except ValidationError as exc: fail(form,exc)
    return render(request,'form.html',{'title':_('শুরুর পাওনা জমা / দেনা পরিশোধ'),'active':'accounts','form':form,'back':reverse('accounts'),'description':_('{} · {} · বাকি ৳{}').format(obj.name, obj.account.name, obj.due)})
