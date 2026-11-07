from django.utils import translation
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext as _
from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.shortcuts import redirect

class PrivateTransportCookiesMiddleware:
    """Allow loopback HTTP, with Secure cookies on the private HTTPS endpoint."""
    def __init__(self,get_response): self.get_response=get_response
    def __call__(self,request):
        response=self.get_response(request)
        if request.is_secure():
            for name in [settings.SESSION_COOKIE_NAME,settings.CSRF_COOKIE_NAME,settings.LANGUAGE_COOKIE_NAME]:
                if name in response.cookies: response.cookies[name]['secure']=True
        return response

class WorkspaceLanguageMiddleware:
    """Start in Bangla and remember the selected language in each browser."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        if language not in dict(settings.LANGUAGES):
            language = settings.LANGUAGE_CODE
        request.LANGUAGE_CODE = language
        with translation.override(language):
            response = self.get_response(request)
        response.headers.setdefault('Content-Language', language)
        patch_vary_headers(response, ('Cookie',))
        return response


class SetupMiddleware:
    def __init__(self,get_response): self.get_response=get_response
    def __call__(self,request):
        if request.path.startswith(('/static/','/health/','/restore-status/','/language/')): return self.get_response(request)
        if (settings.BASE_DIR/'data'/'maintenance.json').exists():
            return HttpResponse(_('ব্যাকআপ রিস্টোর চলছে। কিছুক্ষণ পর রিফ্রেশ করুন।'),status=503,content_type='text/plain; charset=utf-8')
        if request.path!='/setup/' and not get_user_model().objects.filter(is_superuser=True).exists(): return redirect('setup')
        return self.get_response(request)
