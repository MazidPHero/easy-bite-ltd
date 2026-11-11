from django.utils.translation import gettext_lazy as _
from .costing import LABELS as COSTING_LABELS
from .models import DEFAULT_COMPANY_NAME, Company, Profile
from .services import FULL_ACCESS_ROLES, role
from .order_slips import UI as SALES_UI
from .permissions import user_levels
from django.conf import settings

NAV=[('dashboard',_('ড্যাশবোর্ড'),'Overview','dashboard'),('orders',SALES_UI['sales'],'Orders','orders'),('products',_('পণ্য ও কম্বো'),'Products & Combos','products'),('purchases',_('ক্রয় ও আমদানি'),'Purchase & Import','purchases'),('stock',_('উৎপাদন ও স্টক'),'Production & Stock','stock'),('ads','Ads Run Costing','Campaign spending','ads'),('expenses',_('অন্যান্য খরচ'),'Other Expenses','expenses'),('returns',_('রিটার্ন ও ড্যামেজ'),'Returns & Damage','returns'),('accounts',_('হিসাব'),'Accounts','accounts'),('profit',_('লাভের ব্যবহার'),'Profit Usage','profit'),('reports',_('রিপোর্ট ও ব্যাকআপ'),'Reports & Backups','reports'),('settings',_('সেটিংস'),'Settings','settings')]
def brand(request):
    current_role = role(request.user) if request.user.is_authenticated else None
    company = Company.objects.first()
    nav = NAV.copy()
    bangla, english = COSTING_LABELS['title']
    label = english if getattr(request, 'LANGUAGE_CODE', 'bn') == 'en' else bangla
    purchase_index = next(index for index, item in enumerate(nav) if item[0] == 'purchases')
    nav.insert(purchase_index + 1, ('costing', label, english, 'accounts'))
    levels = user_levels(request.user)
    return {
        'company': company,
        'company_name': company.name if company else DEFAULT_COMPANY_NAME,
        'nav': [item for item in nav if levels[item[0]]],
        'can_view': {key: level >= 1 for key, level in levels.items()},
        'can_edit': {key: level >= 2 for key, level in levels.items()},
        'user_role': current_role,
        'user_role_label': dict(Profile.ROLES).get(current_role),
        'has_full_access': current_role in FULL_ACCESS_ROLES,
        'demo_mode': settings.DEMO_MODE,
    }
