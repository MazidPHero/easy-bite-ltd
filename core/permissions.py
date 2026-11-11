"""Account permissions for the business pages and their write actions."""
from django.utils.functional import lazy
from django.utils.translation import get_language

from .models import Profile


def localized(bangla, english):
    return english if get_language() == "en" else bangla


label = lazy(localized, str)
AREAS = {
    "dashboard": label("ড্যাশবোর্ড", "Dashboard"),
    "orders": label("অর্ডার ও কুরিয়ার", "Orders & courier"),
    "products": label("পণ্য ও কম্বো", "Products & combos"),
    "purchases": label("ক্রয় ও আমদানি", "Purchases & imports"),
    "costing": label("পণ্য কস্টিং", "Product costing"),
    "stock": label("উৎপাদন ও স্টক", "Production & stock"),
    "ads": label("বিজ্ঞাপনের খরচ", "Advertising costs"),
    "expenses": label("অন্যান্য খরচ", "Other expenses"),
    "returns": label("রিটার্ন ও ড্যামেজ", "Returns & damage"),
    "accounts": label("হিসাব ও পেমেন্ট", "Accounting & payments"),
    "profit": label("লাভের ব্যবহার", "Profit allocation"),
    "reports": label("সমন্বিত রিপোর্ট", "Combined reports"),
    "settings": label("প্রতিষ্ঠান ও সেটিংস", "Company & settings"),
}
LEVEL_NAMES = {
    0: label("প্রবেশ বন্ধ", "Blocked"),
    1: label("শুধু দেখা", "View only"),
    2: label("দেখা ও সম্পাদনা", "View and edit"),
}
# Combined reports include records from other business pages. The dashboard
# likewise shows financial figures, recent orders and inventory.
COMBINED_AREAS = {
    "orders", "products", "purchases", "stock", "ads", "expenses",
    "returns", "accounts", "profit",
}


def account_role(user):
    if user.is_superuser:
        return "owner"
    profile = getattr(user, "profile", None)
    role = profile.role if profile else "viewer"
    return role if role in {Profile.FULL_ADMIN, Profile.ADMIN, Profile.PENDING, "viewer"} else "viewer"


def account_deleted(user):
    profile = getattr(user, "profile", None)
    return profile is not None and profile.deleted_at is not None


def maximum(role, area):
    if role not in {"owner", Profile.FULL_ADMIN, Profile.ADMIN, "viewer"}:
        return 0
    if area == "settings" and role not in {"owner", Profile.FULL_ADMIN}:
        return 0
    if role == "viewer" or area == "dashboard":
        return 1
    return 2


def permission_levels(role, overrides):
    levels = {}
    for area in AREAS:
        limit = maximum(role, area)
        configured = overrides.get(area, limit)
        levels[area] = min(limit, configured) if type(configured) is int and 0 <= configured <= 2 else limit
    if role != "owner" and any(not levels[area] for area in COMBINED_AREAS):
        levels["dashboard"] = levels["reports"] = 0
    return levels


def user_levels(user, *, include_inactive=False):
    if not user.is_authenticated or (not user.is_active and not include_inactive) or account_deleted(user):
        return dict.fromkeys(AREAS, 0)
    role = account_role(user)
    if role == "owner":
        return permission_levels(role, {})
    profile = getattr(user, "profile", None)
    return permission_levels(role, profile.permissions if profile else {})


def allows(user, area, *, write=False):
    return user_levels(user).get(area, 0) >= (2 if write else 1)


def can_manage_users(user):
    if not user.is_authenticated or not user.is_active:
        return False
    role = account_role(user)
    return role == "owner" or (
        role == Profile.FULL_ADMIN
        and allows(user, "settings", write=True)
        and user.profile.permissions.get("manage_users") is True
    )


def within_access(actor, levels):
    ceiling = user_levels(actor)
    return all(level <= ceiling[area] for area, level in levels.items())


def can_manage_target(actor, target):
    if not can_manage_users(actor) or actor.pk == target.pk or target.is_superuser or account_deleted(target):
        return False
    if account_role(actor) == "owner":
        return True
    return account_role(target) in {Profile.ADMIN, "viewer", Profile.PENDING} and within_access(
        actor, user_levels(target, include_inactive=True),
    )


def starting_permissions(actor):
    if account_role(actor) == "owner":
        return {}
    return {
        area: level for area, level in user_levels(actor).items()
        if level < maximum(Profile.ADMIN, area)
    }
