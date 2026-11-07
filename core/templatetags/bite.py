from django.utils.translation import gettext as _
from django import template
from decimal import Decimal
register=template.Library()

@register.filter
def taka(value):
    if value is None: return _('অনির্ধারিত')
    try: return f'৳ {Decimal(value):,.2f}'
    except Exception: return str(value)

@register.filter
def qty(value):
    try: return format(Decimal(value),'f').rstrip('0').rstrip('.') if '.' in str(value) else str(value)
    except Exception: return value

@register.filter
def getitem(value,key): return value.get(key)

@register.filter
def minus(a,b): return (a or 0)-(b or 0)

@register.filter
def absval(a): return abs(a or 0)
