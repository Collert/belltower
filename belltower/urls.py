"""Every URL of Bell Tower: the web pages, the REST API, the pager device API and MCP."""
from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from rest_framework.authtoken.views import obtain_auth_token

from accounts import connect, provisioning, views as account_views
from pagers import api as pager_api
from mcp.views import McpView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('accounts.urls')),
    path('api/auth/token/', obtain_auth_token, name='api-token'),
    # Connecting apps such as Town Hall (see accounts/connect.py).
    path('.well-known/belltower', connect.well_known, name='well-known'),
    path('connect/authorize/', connect.authorize, name='connect-authorize'),
    path('connect/token/', connect.token, name='connect-token'),
    path('api/connect/revoke/', connect.revoke, name='connect-revoke'),
    # Accounts for a connected app's people (see accounts/provisioning.py). Before the
    # router so users/link/ isn't read as a username.
    path('api/me/', provisioning.me, name='api-me'),
    path('api/users/link/', provisioning.link_user, name='api-link-user'),
    path('api/users/<str:username>/login-link/', provisioning.login_link, name='api-login-link'),
    path('connect/login/<str:token>/', provisioning.use_login_link, name='login-link'),
    # What pagers (the devices) talk to (see pagers/api.py). Before the REST router.
    re_path(r'^api/pagers/pair/?$', pager_api.pair_start, name='pager-pair-start'),
    re_path(r'^api/pagers/pair/claim/?$', pager_api.pair_claim, name='pager-pair-claim'),
    re_path(r'^api/pagers/(?P<slug>[-\w]+)/tasks/?$', pager_api.tasks, name='pager-tasks'),
    re_path(r'^api/pagers/(?P<slug>[-\w]+)/ack/?$', pager_api.ack, name='pager-ack'),
    path('api/', include('tasks.api_urls')),
    path('api-auth/', include('rest_framework.urls')),
    # No trailing slash: MCP clients POST to the exact URL they're given.
    path('mcp', McpView.as_view(), name='mcp'),
    path('pagers/', include('pagers.urls')),
    path('apps/', account_views.apps, name='apps'),
    path('apps/<slug:action>/', account_views.apps_action, name='apps-action'),
    path('settings/', account_views.settings_page, name='settings'),
    path('settings/<slug:action>/', account_views.settings_action, name='settings-action'),
    path('', include('tasks.urls')),
]

if settings.OIDC_ENABLED:
    urlpatterns.append(path('oidc/', include('mozilla_django_oidc.urls')))
