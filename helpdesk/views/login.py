from django.conf import settings
from django.contrib.auth import views as auth_views
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import resolve_url
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_http_methods


default_login_view = auth_views.LoginView.as_view(
    template_name='helpdesk/registration/login.html')


class LogoutView(auth_views.LogoutView):
    """LogoutView that also accepts GET requests.

    Django 5 restricted logout to POST (a direct GET to /logout/ returns
    405 with a blank page). Users commonly navigate to /logout/ directly,
    so accept GET again as a convenience while keeping POST working.
    """

    http_method_names = ['get', 'post', 'options']

    @method_decorator(require_http_methods(['GET', 'POST']))
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)


def login(request):
    login_url = settings.LOGIN_URL
    # Prevent redirect loop by checking that LOGIN_URL is not this view's name
    condition = (
        login_url
        and (
            login_url != resolve_url(request.resolver_match.view_name)
            and (login_url != request.resolver_match.view_name)
        )
    )
    if condition:
        if 'next' in request.GET:
            return_to = request.GET['next']
        else:
            return_to = resolve_url('helpdesk:home')
        return redirect_to_login(return_to, login_url)
    else:
        return default_login_view(request)
