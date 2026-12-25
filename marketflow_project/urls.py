from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path, reverse_lazy
from core_app.account_forms import UniqueEmailPasswordResetForm
from core_app import views as core_views, pwa, security_views
from core_app.payments.webhook import mock_payment_webhook
from core_app.payments import finance_views
from core_app.intelligence.watch_views import watches
from core_app.intelligence.workspaces import center
from core_app.communications import phone_views, webhook, notification_views, support_views, lumi

urlpatterns = [
    path('accounts/market-intelligence/', center, name='price_center'),
    path('accounts/market-watch/', watches, name='price_watches'),
    path('adminops/market-intelligence/', include('core_app.intelligence.urls')),
    path('manifest.webmanifest', pwa.manifest, name='pwa_manifest'),
    path('sw.js', pwa.worker, name='pwa_worker'),
    path('pwa/offline/', pwa.offline, name='pwa_offline'),
    path('pwa/icon/<int:size>.png', pwa.icon, name='pwa_icon'),
    path('admin/', admin.site.urls),
    path('', core_views.home, name='home'),
    path('adminops/finance/', finance_views.command, name='finance_command'),
    path('accounts/financial-statements/', finance_views.statements, name='financial_statements'),
    path('payments/mock/webhook/', mock_payment_webhook, name='mock_payment_webhook'),
    path('communications/mock/webhook/<str:provider>/', webhook.mock_webhook, name='mock_communication_webhook'),
    path('accounts/login/', core_views.login_view, name='login'),
    path('accounts/phone/login/', phone_views.phone_login, name='phone_login'),
    path('accounts/phone/register/', phone_views.phone_register, name='phone_register'),
    path('accounts/phone/recovery/', phone_views.phone_recover, name='phone_recover'),
    path('accounts/phone/', phone_views.phone_account, name='phone_account'),
    path('accounts/register/', core_views.register_view, name='register'),
    path('accounts/logout/', core_views.logout_view, name='logout'),
    path('communications/mock/lumi/inbound/', lumi.mock_inbound, name='mock_lumi_inbound'),
    path('accounts/support/', support_views.center, name='support_center'),
    path('accounts/support/<uuid:case_id>/', support_views.detail, name='support_case'),
    path('adminops/communications/', support_views.command, name='communication_command'),
    path('accounts/notifications/', notification_views.preferences, name='communication_preferences'),
    path('accounts/profile/', core_views.profile_view, name='profile'),
    path('accounts/workspace/', core_views.switch_workspace, name='switch_workspace'),
    path('accounts/email/verify/', security_views.request_verification, name='email_verify'),
    path('accounts/email/link/<str:token>/', security_views.challenge_link, name='email_challenge_link'),
    path('accounts/email/confirm/', security_views.challenge_confirm, name='email_challenge_confirm'),
    path('accounts/security/signout-all/', security_views.signout_everywhere, name='signout_everywhere'),
    path('accounts/password-reset/',  security_views.SecurePasswordResetView.as_view(
        form_class=UniqueEmailPasswordResetForm,
        template_name='core_app/password_reset_form.html',
        email_template_name='core_app/password_reset_email.txt',
        subject_template_name='core_app/password_reset_subject.txt',
        success_url=reverse_lazy('password_reset_done')), name='password_reset'),
    path('accounts/password-reset/sent/', auth_views.PasswordResetDoneView.as_view(
        template_name='core_app/password_reset_done.html'), name='password_reset_done'),
    path('accounts/password-reset/confirm/<uidb64>/<token>/', security_views.SecurePasswordResetConfirmView.as_view(
        template_name='core_app/password_reset_confirm.html',
        success_url=reverse_lazy('password_reset_complete')), name='password_reset_confirm'),
    path('accounts/password-reset/complete/', auth_views.PasswordResetCompleteView.as_view(
        template_name='core_app/password_reset_complete.html'), name='password_reset_complete'),
    path('', include('core_app.urls')),
    path('buyers/', include('buyers_app.urls')),
    path('sellers/', include('sellers_app.urls')),
    path('drivers/', include('drivers_app.urls')),
    path('qa/', include('qa_app.urls')),
    path('adminops/', include('adminops_app.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

