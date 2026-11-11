from django.contrib.auth import views as auth
from django.urls import path
from django.views.i18n import set_language
from core import costing_views, views as v

urlpatterns=[
    path('costing/', costing_views.costing, name='costing'),
    path('costing/new/', costing_views.costing_new, name='costing_new'),
    path('costing/<int:pk>/', costing_views.costing_detail, name='costing_detail'),
    path('costing/<int:pk>/save/', costing_views.save_costing, name='costing_shipment_save'),
    path('costing/<int:pk>/report/<str:kind>/', costing_views.costing_report, name='costing_shipment_report'),
    path('costing/<int:pk>/receive/', costing_views.costing_receive, name='costing_receive'),
    path('costing/<int:pk>/products/new/', costing_views.costing_product_new, name='costing_product_new'),
    path('costing/save/', costing_views.save_costing, name='costing_save'),
    path('costing/report/<str:kind>/', costing_views.costing_report, name='costing_report'),
    path('health/',v.health,name='health'),path('setup/',v.setup,name='setup'),
    path('login/',auth.LoginView.as_view(template_name='login.html', redirect_authenticated_user=True),name='login'),
    path('signup/', v.signup, name='signup'),
    path('language/', set_language, name='set_language'),
    path('logout/',auth.LogoutView.as_view(),name='logout'),
    path('password/',auth.PasswordChangeView.as_view(template_name='form.html',success_url='/'),name='password_change'),
    path('',v.dashboard,name='dashboard'),path('products/',v.products,name='products'),path('products/new/',v.product_form,name='product_new'),path('products/<int:pk>/edit/',v.product_form,name='product_edit'),path('products/<int:pk>/action/',v.product_action,name='product_action'),
    path('combos/new/',v.combo_form,name='combo_new'),path('combos/<int:pk>/edit/',v.combo_form,name='combo_edit'),
    path('orders/',v.orders,name='orders'),path('orders/new/',v.order_new,name='order_new'),path('orders/<int:pk>/',v.order_detail,name='order_detail'),path('orders/<int:pk>/state/',v.order_transition,name='order_transition'),path('orders/<int:pk>/payment/',v.order_payment,name='order_payment'),path('orders/<int:pk>/courier/',v.courier_edit,name='courier_edit'),path('orders/<int:pk>/courier-pay/',v.courier_payment,name='courier_payment'),path('orders/<int:pk>/return/',v.order_return,name='order_return'),
    path('purchases/',v.purchases,name='purchases'),path('purchases/new/',v.purchase_new,name='purchase_new'),path('documents/<str:kind>/<int:pk>/',v.document_detail,name='document_detail'),path('documents/<str:kind>/<int:pk>/pay/',v.bill_pay,name='bill_pay'),
    path('stock/',v.stock,name='stock'),path('stock/opening/',v.opening,name='opening'),path('stock/production/',v.production_new,name='production_new'),
    path('stock/products/<int:pk>/', v.stock_product, name='stock_product'),
    path('ads/',v.expense_list,{'kind':'ads'},name='ads'),path('expenses/',v.expense_list,{'kind':'other'},name='expenses'),path('expenses/<str:kind>/new/',v.expense_new,name='expense_new'),path('expenses/<int:pk>/reverse/',v.expense_reverse,name='expense_reverse'),path('campaigns/new/',v.campaign_form,name='campaign_new'),path('campaigns/<int:pk>/edit/',v.campaign_form,name='campaign_edit'),
    path('returns/',v.returns,name='returns'),path('damage/new/',v.damage_new,name='damage_new'),path('accounts/',v.accounts,name='accounts'),path('accounts/cash/',v.cash_new,name='cash_new'),path('accounts/journal/',v.journal_new,name='journal_new'),
    path('profit/',v.profit,name='profit'),path('profit/new/',v.allocation_new,name='allocation_new'),
    path('reports/',v.reports,name='reports'),path('reports/<int:pk>/download/',v.report_download,name='report_download'),path('reports/<int:pk>/regenerate/',v.report_regenerate,name='report_regenerate'),path('backups/new/',v.backup_new,name='backup_new'),path('backups/<int:pk>/download/',v.backup_download,name='backup_download'),path('backups/<int:pk>/restore/',v.restore_backup,name='restore_backup'),path('restore-status/',v.restore_status,name='restore_status'),
    path('settings/',v.settings_view,name='settings'),path('settings/users/new/',v.user_new,name='user_new'),path('settings/users/<int:pk>/toggle/',v.user_toggle,name='user_toggle'),
    path('settings/users/<int:pk>/', v.user_permissions, name='user_permissions'),
    path('settings/users/<int:pk>/delete/', v.user_delete, name='user_delete'),
    path('settings/users/<int:pk>/approve/', v.user_approve, name='user_approve'),
    path('settings/users/<int:pk>/access/', v.user_access_level, name='user_access_level'),path('settings/period/',v.period_lock,name='period_lock'),path('media/<path:path>',v.media,name='media'),
    path('accounts/opening/',v.opening_balance_new,name='opening_balance_new'),path('accounts/opening/<int:pk>/settle/',v.opening_balance_settle,name='opening_balance_settle'),
]
