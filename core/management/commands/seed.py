from datetime import date
from django.core.management.base import BaseCommand
from django.db import transaction
from core.models import *

ACCOUNTS=[('1000','Cash','asset',True),('1010','bKash','asset',True),('1020','Nagad','asset',True),('1030','Bank','asset',True),('1100','গ্রাহকের পাওনা','asset',False),('1110','কুরিয়ারের কাছে পাওনা','asset',False),('1200','গুদামের স্টক','asset',False),('1210','পথে থাকা পণ্য','asset',False),('1300','যন্ত্র ও স্থায়ী সম্পদ','asset',False),('2000','সরবরাহকারীর দেনা','liability',False),('2010','গ্রাহকের অগ্রিম','liability',False),('2020','কুরিয়ার বিল বাকি','liability',False),('2030','পরিচালন/উৎপাদন বিল বাকি','liability',False),('2040','গ্রাহককে রিফান্ড বাকি','liability',False),('3000','মালিকের মূলধন','equity',False),('3010','মালিকের উত্তোলন','equity',False),('3020','শুরুর সঞ্চিত লাভ','equity',False),('4000','পণ্যের বিক্রি','income',False),('4010','গ্রাহকের ডেলিভারি চার্জ','income',False),('4050','বিক্রয় ফেরত ও চার্জ রিফান্ড','income',False),('4060','বিনিময় হারের লাভ','income',False),('5000','বিক্রি হওয়া পণ্যের কস্ট','expense',False),('5010','গিফটের কস্ট','expense',False),('5020','কুরিয়ার ও রিটার্ন খরচ','expense',False),('5030','বাইরের প্যাকেজিং খরচ','expense',False),('5040','COD ফি','expense',False),('5050','ড্যামেজ/অস্বাভাবিক ক্ষতি','expense',False),('5100','Ads Run Costing','expense',False),('5110','ফোন রিচার্জ','expense',False),('5120','প্রশাসনিক বিদ্যুৎ','expense',False),('5130','অন্যান্য পরিবহন','expense',False),('5190','অন্যান্য পরিচালন খরচ','expense',False),('5200','বিনিময় হারের ক্ষতি','expense',False)]

class Command(BaseCommand):
    help='Idempotently seed account structure and unverified Facebook product references; no financial sample data.'
    @transaction.atomic
    def handle(self,*args,**kwargs):
        for code,name,kind,cash in ACCOUNTS: Account.objects.get_or_create(code=code,defaults={'name':name,'kind':kind,'is_cash':cash})
        Company.objects.get_or_create(pk=1)
        products={}
        for sku,name,pack in [('EB-MANGO-100','শুকনো আম','১০০ গ্রাম'),('EB-BANANA-100','নাট-কলা','১০০ গ্রাম'),('EB-DRAGON-100','ড্রাগন ফল','১০০ গ্রাম'),('EB-MALTA-50','মালটা','৫০ গ্রাম'),('EB-STRAWBERRY-25','স্ট্রবেরি চিপস','২৫ গ্রাম'),('EB-OKRA-30','অক্রা / ভেন্ডি চিপস','৩০ গ্রাম'),('EB-MIXFRUIT','Mix Fruit','প্যাক সাইজ নিশ্চিত করুন'),('EB-MIXVEG','Mix Vegetable','প্যাক সাইজ নিশ্চিত করুন')]:
            p,_=Product.objects.get_or_create(sku=sku,defaults={'name':name,'pack_size':pack,'active':False,'notes':'Facebook থেকে পাওয়া রেফারেন্স। বর্তমান প্যাক সাইজ ও বিক্রয়দর নিশ্চিত করুন। প্রকৃত কস্টসহ স্টক দেওয়ার পর চালু করুন।'})
            Inventory.objects.get_or_create(product=p);products[sku]=p
        for name,price,free,notes in [('পুরোনো ফল + গিফট কম্বো',1120,False,'২০–২১ অক্টোবরের পুরোনো অফার; প্রথম ১০ জন। বর্তমান অফার নয়। https://www.facebook.com/reel/1686854223010138/'),('পুরোনো চার প্যাক ফ্রি ডেলিভারি কম্বো',1250,True,'পুরোনো Facebook পোস্টারের রেফারেন্স; বর্তমান অফার নয়। https://www.facebook.com/photo/?fbid=122137359909360889')]:
            combo,created=Combo.objects.get_or_create(name=name,defaults={'price':price,'free_delivery':free,'active':False,'ends':date(2026,10,24),'notes':notes,'usage_limit':10 if price==1120 else 0})
            if created:
                if price==1120:
                    for sku in ['EB-MANGO-100','EB-BANANA-100','EB-DRAGON-100','EB-MALTA-50']: ComboItem.objects.create(combo=combo,product=products[sku],quantity=1)
                    for sku in ['EB-STRAWBERRY-25','EB-OKRA-30']: ComboItem.objects.create(combo=combo,product=products[sku],quantity=1,gift=True,gift_choice=True)
                else:
                    for sku in ['EB-STRAWBERRY-25','EB-OKRA-30','EB-MIXFRUIT','EB-MIXVEG']: ComboItem.objects.create(combo=combo,product=products[sku],quantity=1)
        self.stdout.write('Accounts and archived references ready; financial balances remain zero.')
