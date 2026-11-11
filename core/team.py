"""Team settings, effective permissions, and account activity queries."""
from datetime import timedelta

from django import forms
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import Case, Count, IntegerField, Max, Q, Value, When
from django.utils import timezone

from . import permissions as access
from .models import Audit, Profile


UI = {
    "title": access.label("সেটিংস", "Settings"),
    "subtitle": access.label("ব্যবহারকারী, কাজের অনুমতি ও প্রতিষ্ঠানের তথ্য পরিচালনা করুন।", "Manage users, workspace permissions, and company details."),
    "people": access.label("ব্যবহারকারী ও অ্যাক্সেস", "People & access"),
    "activity": access.label("কার্যকলাপ", "Activity"),
    "workspace": access.label("প্রতিষ্ঠান ও সংযোগ", "Workspace"),
    "new": access.label("ব্যবহারকারী যোগ করুন", "Add user"),
    "access_title": access.label("অ্যাকাউন্টের অনুমতি", "Account permissions"),
    "active": access.label("চালু", "Active"),
    "pending": access.label("অনুমোদন বাকি", "Pending approval"),
    "inactive": access.label("বন্ধ", "Disabled"),
    "deleted": access.label("মুছে ফেলা", "Deleted"),
    "all": access.label("সব ব্যবহারকারী", "All users"),
    "search": access.label("নাম বা ইউজারনেম খুঁজুন", "Find by name or username"),
    "apply": access.label("দেখুন", "Apply"),
    "role": access.label("ভূমিকা", "Role"),
    "status": access.label("অবস্থা", "Status"),
    "last_login": access.label("সর্বশেষ লগইন", "Last sign-in"),
    "last_activity": access.label("সর্বশেষ রেকর্ড হওয়া কাজ", "Last recorded action"),
    "recent_count": access.label("৩০ দিনের কাজ", "Actions in 30 days"),
    "profile": access.label("অ্যাকাউন্ট দেখুন", "Review account"),
    "no_users": access.label("এই ফিল্টারে কোনো অ্যাকাউন্ট নেই।", "No accounts match these filters."),
    "back": access.label("ব্যবহারকারী তালিকা", "Back to people"),
    "save": access.label("অনুমতি সংরক্ষণ করুন", "Save permissions"),
    "saved": access.label("অ্যাকাউন্টের অনুমতি সংরক্ষণ হয়েছে।", "Account permissions saved."),
    "access_area": access.label("মডিউল", "Module"),
    "configured": access.label("নির্ধারিত অনুমতি", "Assigned access"),
    "effective": access.label("বর্তমান অনুমতি", "Effective access"),
    "section_help": access.label(
        "দেখা ও সম্পাদনায় মডিউলের সাধারণ কাজগুলো অন্তর্ভুক্ত। অ্যাকাউন্টের ভূমিকা অতিরিক্ত নিয়ন্ত্রণ ঠিক করে।",
        "View and edit covers standard module actions. The account role also controls advanced actions.",
    ),
    "combined_help": access.label(
        "ড্যাশবোর্ড ও সমন্বিত রিপোর্টে একাধিক মডিউলের তথ্য থাকে। প্রয়োজনীয় কোনো মডিউল বন্ধ থাকলে এগুলোর অ্যাক্সেসও বন্ধ হবে।",
        "The dashboard and combined reports include several modules. They are blocked when a required module is blocked.",
    ),
    "scope_help": access.label(
        "অনুমতি মডিউল অনুযায়ী দেওয়া হয়। কোনো মডিউলে সম্পর্কিত রেকর্ড ও অঙ্ক দেখা যেতে পারে।",
        "Permissions apply to modules. Pages can include related records and amounts.",
    ),
    "inherit": access.label("ভূমিকার ডিফল্ট", "Role default"),
    "role_limit": access.label("এই ভূমিকার জন্য এই অনুমতি দেওয়া যায় না।", "This role cannot have this access level."),
    "outside_scope": access.label("আপনার অনুমতির চেয়ে বেশি অ্যাক্সেস দেওয়া যাবে না।", "You can only grant access within your own permissions."),
    "delegate": access.label("ব্যবহারকারী পরিচালনার অনুমতি", "Manage user access"),
    "delegate_help": access.label(
        "পূর্ণ Admin নিজের অনুমতির আওতায় সাধারণ Admin ও Viewer-এর অ্যাকাউন্ট পরিচালনা করতে পারবেন। সেটিংসে সম্পাদনার অনুমতিও লাগবে।",
        "A Full Admin can manage Store Admin and Viewer accounts within their own access. Settings must also allow editing.",
    ),
    "delegate_yes": access.label("ব্যবহারকারী পরিচালনা করতে পারবেন", "Can manage user access"),
    "delegate_no": access.label("ব্যবহারকারী পরিচালনা করতে পারবেন না", "Cannot manage user access"),
    "advanced": access.label("অতিরিক্ত নিয়ন্ত্রণ", "Advanced controls"),
    "opening_stock": access.label("শুরুর স্টক", "Opening stock"),
    "ledger": access.label("শুরুর ব্যালেন্স, নগদ ও জার্নাল", "Opening balances, cash and journals"),
    "reverse_expense": access.label("খরচ সংশোধন", "Expense reversals"),
    "lock_period": access.label("মাস বন্ধ বা খুলুন", "Close or reopen periods"),
    "no_advanced": access.label("ভূমিকাভিত্তিক অতিরিক্ত নিয়ন্ত্রণ নেই।", "No advanced controls for this account."),
    "activity_of": access.label("এই অ্যাকাউন্টের সাম্প্রতিক কাজ", "Recent activity for this account"),
    "view_activity": access.label("কার্যকলাপ দেখুন", "View activity"),
    "activity_search": access.label("কাজ, রেকর্ড বা ব্যবহারকারী খুঁজুন", "Search actions, records or users"),
    "all_time": access.label("সব সময়", "All time"),
    "days_7": access.label("শেষ ৭ দিন", "Last 7 days"),
    "days_30": access.label("শেষ ৩০ দিন", "Last 30 days"),
    "when": access.label("সময়", "Time"),
    "who": access.label("ব্যবহারকারী", "User"),
    "action": access.label("কাজ", "Action"),
    "record": access.label("রেকর্ড", "Record"),
    "details": access.label("বিস্তারিত", "Details"),
    "none": access.label("এই ফিল্টারে কোনো কাজ রেকর্ড হয়নি।", "No activity matches these filters."),
    "previous": access.label("আগের পৃষ্ঠা", "Previous"),
    "next": access.label("পরের পৃষ্ঠা", "Next"),
    "network": access.label("ব্যক্তিগত সংযোগ", "Private connection"),
    "connection_url": access.label("Easy Bite খুলুন", "Open Easy Bite"),
    "never": access.label("এখনও নেই", "None yet"),
    "pause": access.label("অ্যাকাউন্ট বন্ধ করুন", "Disable account"),
    "resume": access.label("অ্যাকাউন্ট চালু করুন", "Activate account"),
    "activated": access.label("অ্যাকাউন্ট চালু হয়েছে।", "Account activated."),
    "disabled": access.label("অ্যাকাউন্ট বন্ধ হয়েছে।", "Account disabled."),
    "delete": access.label("অ্যাকাউন্ট মুছুন", "Delete account"),
    "delete_help": access.label(
        "এই অ্যাকাউন্টের লগইন স্থায়ীভাবে বন্ধ হবে। আগের কাজ ও হিসাবের ইতিহাস থাকবে এবং ইউজারনেমটি সংরক্ষিত থাকবে।",
        "This account will permanently lose sign-in access. Its activity and accounting history will be retained, and its username will stay reserved.",
    ),
    "confirm_username": access.label("নিশ্চিত করতে নিচের ইউজারনেমটি লিখুন।", "Enter the username shown below to confirm."),
    "wrong_username": access.label("ইউজারনেম মেলেনি। আবার লিখুন।", "The username did not match. Try again."),
    "deleted_message": access.label("অ্যাকাউন্ট মুছে ফেলা হয়েছে।", "Account deleted."),
    "cancel": access.label("বাতিল", "Cancel"),
    "audit_note": access.label("এখানে সংরক্ষণ, অনুমতি পরিবর্তন ও অন্যান্য রেকর্ড হওয়া কাজ দেখা যায়।", "Review saved changes, access updates and other recorded actions."),
}

ROLES = {
    "owner": "Owner",
    Profile.FULL_ADMIN: access.label("পূর্ণ Admin", "Full Admin"),
    Profile.ADMIN: access.label("স্টোর Admin", "Store Admin"),
    "viewer": "Viewer",
    Profile.PENDING: access.label("অনুমোদন বাকি", "Pending approval"),
}
ACTIONS = {
    "signup_requested": access.label("অ্যাকাউন্টের আবেদন", "Requested an account"),
    "approve_signup": access.label("অ্যাকাউন্ট অনুমোদন", "Approved an account"),
    "create_user": access.label("ব্যবহারকারী যোগ", "Added a user"),
    "toggle_user": access.label("অ্যাকাউন্টের অবস্থা পরিবর্তন", "Changed account status"),
    "delete_user": access.label("অ্যাকাউন্ট মুছে ফেলা", "Deleted an account"),
    "change_admin_access": access.label("Admin ভূমিকা পরিবর্তন", "Changed Admin role"),
    "update_user_permissions": access.label("অ্যাকাউন্টের অনুমতি বদল", "Updated account permissions"),
    "company_settings": access.label("প্রতিষ্ঠানের তথ্য পরিবর্তন", "Updated company details"),
    "save_costing": access.label("কস্টিং শিট সংরক্ষণ", "Saved product costing"),
    "add_product": access.label("পণ্য যোগ", "Added a product"),
    "edit_product": access.label("পণ্য সম্পাদনা", "Edited a product"),
    "save_combo": access.label("কম্বো সংরক্ষণ", "Saved a combo"),
    "opening_stock": access.label("শুরুর স্টক যোগ", "Added opening stock"),
    "return": access.label("রিটার্ন রেকর্ড", "Recorded a return"),
    "export": access.label("রিপোর্ট তৈরি", "Exported a report"),
}


class PermissionForm(forms.Form):
    def __init__(self, actor, member, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        self.member = member
        self.is_owner = access.account_role(actor) == "owner"
        self.role = access.account_role(member)
        profile = getattr(member, "profile", None)
        configured = profile.permissions if profile else {}
        if self.is_owner:
            self.fields["role"] = forms.ChoiceField(
                label=UI["role"], initial=self.role,
                choices=[(role, ROLES[role]) for role in ("viewer", Profile.ADMIN, Profile.FULL_ADMIN)],
            )
            self.fields["manage_users"] = forms.BooleanField(
                label=UI["delegate"], help_text=UI["delegate_help"],
                required=False, initial=configured.get("manage_users") is True,
            )
        choices = [("inherit", UI["inherit"]), *[(str(level), name) for level, name in access.LEVEL_NAMES.items()]]
        for area, name in access.AREAS.items():
            self.fields[area] = forms.ChoiceField(
                label=name, choices=choices, initial=str(configured.get(area, "inherit")),
                widget=forms.Select(attrs={"class": "input"}),
            )

    def clean(self):
        data = super().clean()
        role = data.get("role", self.role)
        overrides = {}
        for area in access.AREAS:
            choice = data.get(area)
            if choice in {None, "inherit"}:
                continue
            level = int(choice)
            if level > access.maximum(role, area):
                self.add_error(area, UI["role_limit"])
            else:
                overrides[area] = level
        if self.is_owner and role == Profile.FULL_ADMIN and data.get("manage_users"):
            if access.permission_levels(role, overrides)["settings"] != 2:
                self.add_error("manage_users", UI["role_limit"])
            else:
                overrides["manage_users"] = True
        if not self.is_owner and not access.within_access(self.actor, access.permission_levels(role, overrides)):
            self.add_error(None, UI["outside_scope"])
        data["assigned_role"] = role
        data["permissions"] = overrides
        return data


def member_status(member):
    if access.account_deleted(member):
        return "deleted"
    if access.account_role(member) == Profile.PENDING:
        return "pending"
    return "active" if member.is_active else "inactive"


def member_summary(member):
    status = member_status(member)
    return {
        "user": member,
        "role": ROLES[access.account_role(member)],
        "status": status,
        "status_name": UI[status],
    }


def people_context(request):
    current = User.objects.filter(profile__deleted_at__isnull=True)
    counts = current.aggregate(
        total=Count("pk"), active=Count("pk", filter=Q(is_active=True)),
        pending=Count("pk", filter=Q(profile__role=Profile.PENDING)),
        inactive=Count("pk", filter=Q(is_active=False) & ~Q(profile__role=Profile.PENDING)),
    )
    status = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()[:100]
    users = current
    if status == "deleted":
        users = User.objects.filter(profile__deleted_at__isnull=False)
    elif status == "pending":
        users = users.filter(profile__role=Profile.PENDING)
    elif status == "active":
        users = users.filter(is_active=True)
    elif status == "inactive":
        users = users.filter(is_active=False).exclude(profile__role=Profile.PENDING)
    if q:
        users = users.filter(Q(username__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    cutoff = timezone.now() - timedelta(days=30)
    users = users.select_related("profile").annotate(
        recent_actions=Count("audit", filter=Q(audit__created_at__gte=cutoff)),
        last_action=Max("audit__created_at"),
        needs_approval=Case(When(profile__role=Profile.PENDING, then=Value(0)), default=Value(1), output_field=IntegerField()),
    ).order_by("needs_approval", "-is_superuser", "username")
    page = Paginator(users, 20).get_page(request.GET.get("page"))
    members = [
        {**member_summary(member), "manageable": access.can_manage_target(request.user, member)}
        for member in page
    ]
    return {
        "counts": counts, "members": members, "page": page, "status": status, "q": q,
        "status_options": [("", UI["all"])] + [(value, UI[value]) for value in ("active", "pending", "inactive", "deleted")],
    }


def activity_rows(events):
    return [
        {"event": event, "action": ACTIONS.get(event.action, event.action.replace("_", " ").capitalize())}
        for event in events
    ]


def activity_context(request):
    events = Audit.objects.select_related("actor").order_by("-created_at", "-id")
    actors = User.objects.order_by("username")
    q = request.GET.get("q", "").strip()[:100]
    actor_id = request.GET.get("actor", "")
    days = request.GET.get("days", "30")
    if actor_id.isascii() and actor_id.isdecimal() and len(actor_id) <= 18:
        events = events.filter(Q(actor_id=int(actor_id)) | Q(object_type="User", object_id=actor_id))
    if days in {"7", "30"}:
        events = events.filter(created_at__gte=timezone.now() - timedelta(days=int(days)))
    if q:
        events = events.filter(
            Q(action__icontains=q) | Q(object_type__icontains=q) | Q(object_id=q)
            | Q(actor__username__icontains=q) | Q(actor__first_name__icontains=q)
        )
    page = Paginator(events, 25).get_page(request.GET.get("page"))
    return {
        "events": activity_rows(page), "page": page, "actors": actors,
        "actor_id": actor_id, "q": q, "days": days,
        "day_options": [("", UI["all_time"]), ("7", UI["days_7"]), ("30", UI["days_30"])],
    }


def detail_context(member, form):
    effective = access.user_levels(member)
    role = access.account_role(member)
    advanced = []
    if member.is_active and role in {"owner", Profile.FULL_ADMIN}:
        if effective["stock"] == 2:
            advanced.append(UI["opening_stock"])
        if effective["accounts"] == 2:
            advanced.append(UI["ledger"])
        if max(effective["expenses"], effective["ads"]) == 2:
            advanced.append(UI["reverse_expense"])
        if effective["settings"] == 2:
            advanced.append(UI["lock_period"])
    events = Audit.objects.filter(Q(actor=member) | Q(object_type="User", object_id=str(member.pk)))
    recent = activity_rows(events.select_related("actor").order_by("-created_at", "-id")[:10])
    return {
        "member": member_summary(member),
        "rows": [
            {"name": name, "level": level, "level_name": access.LEVEL_NAMES[level], "field": form[area] if form else None}
            for area, name in access.AREAS.items() for level in [effective[area]]
        ],
        "advanced": advanced, "events": recent,
        "delegated": access.can_manage_users(member),
    }


def query_without_page(request):
    values = request.GET.copy()
    values.pop("page", None)
    values.pop("tab", None)
    return values.urlencode()
