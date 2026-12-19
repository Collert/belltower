"""Connected apps and Settings (and the "Your account" card that lives in Settings)."""
import secrets
import zoneinfo
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_POST
from rest_framework.authtoken.models import Token

from tasks.models import Organization, Project, SectionTemplate, display_name
from tasks.permissions import require_site_admin

from .models import APP_PERMISSIONS, ApiCall, ApiKey, Profile

User = get_user_model()

# The other Hamlet apps, shown on Connected apps whether or not they're connected yet.
KNOWN_APPS = [
    {'name': 'Town Hall', 'short': 'TH', 'color': '#27337A', 'ready': True,
     'about': 'Sends each event as a project with a planning list and one list per role, and keeps people in step.'},
    {'name': 'Pavilion', 'short': 'Pv', 'color': '#1A6B44', 'ready': True,
     'about': 'Sends daily opening and closing checklists, which start fresh each night.'},
    {'name': 'Switchboard', 'short': 'Sw', 'color': '#5B3FA8', 'ready': False,
     'about': 'Will turn messages that need a follow-up into tasks.'},
    {'name': 'Post Office', 'short': 'PO', 'color': '#0F6E7A', 'ready': False,
     'about': 'Will send reminder emails for tasks that are due.'},
]


def _secret_message(request, text, secret):
    messages.success(request, format_html('{} <code>{}</code>', text, secret), extra_tags='keep')


# ---------- Connected apps ----------

@login_required
def apps(request):
    require_site_admin(request.user, 'manage connected apps')
    keys = list(ApiKey.objects.select_related('user'))
    by_app = {}
    for key in keys:
        if key.host:  # issued through /connect/: "Town Hall (hall.example.org)"
            by_app.setdefault(key.app_name, []).append(key)
    cards = []
    for app in KNOWN_APPS + [{'name': name, 'short': name[:2], 'color': '#24242A', 'ready': True, 'about': ''}
                             for name in by_app if name not in {a['name'] for a in KNOWN_APPS}]:
        app_keys = by_app.get(app['name'], [])
        last = max((k.last_used_at for k in app_keys if k.last_used_at), default=None)
        cards.append({
            **app, 'keys': app_keys, 'connected': bool(app_keys), 'host': app_keys[0].host if app_keys else '',
            'last_used': last, 'projects': Project.objects.filter(source=app['name']).count(),
            'switches': [{'key': key, 'label': label, 'on': all(k.allows(key) for k in app_keys)} for key, label in APP_PERMISSIONS],
        })
    since = timezone.now() - timedelta(hours=24)
    return render(request, 'accounts/apps.html', {
        'cards': cards, 'keys': keys, 'calls': ApiCall.objects.filter(created_at__gte=since)[:40],
        'well_known': request.build_absolute_uri(reverse('well-known')),
    })


@login_required
@require_POST
def apps_action(request, action):
    require_site_admin(request.user, 'manage connected apps')
    post = request.POST
    if action == 'toggle':
        permission = post.get('permission')
        if permission not in dict(APP_PERMISSIONS):
            raise Http404
        for key in [k for k in ApiKey.objects.all() if k.host and k.app_name == post.get('app')]:
            denied = set(key.denied) - {permission}
            if not post.get('on'):
                denied.add(permission)
            key.denied = sorted(denied)
            key.save(update_fields=['denied'])
    elif action == 'disconnect':
        keys = [k for k in ApiKey.objects.all() if k.host and k.app_name == post.get('app')]
        for key in keys:
            key.delete()
        if keys:
            messages.success(request, f'{post.get("app")} is disconnected. Its key no longer works; what it already made stays.')
    elif action == 'revoke':
        key = get_object_or_404(ApiKey, pk=post.get('key') or 0)
        key.delete()
        messages.success(request, f'Revoked the key for {key.name}.')
    elif action == 'new-key':
        name = post.get('name', '').strip()[:200] or 'API key'
        owner = User.objects.filter(pk=post.get('user') or 0, is_active=True).first() or request.user
        _, secret = ApiKey.issue(owner, name)
        _secret_message(request, f'The key for “{name}”, shown only this once:', secret)
    else:
        raise Http404
    return redirect('apps')


# ---------- Settings ----------

def _number(post, name, default, low, high):
    value = post.get(name, '')
    return min(max(int(value), low), high) if value.isdigit() else default


@login_required
def settings_page(request):
    user = request.user
    admin = user.is_staff or user.is_superuser
    from pagers.models import Jingle
    context = {
        'token': Token.objects.filter(user=user).first(), 'my_keys': user.api_keys.all(),
        'mcp_url': request.build_absolute_uri(reverse('mcp')), 'has_password': user.has_usable_password(),
    }
    if admin:
        people = list(User.objects.filter(is_active=True).select_related('profile').order_by('first_name', 'last_name', 'username'))
        for person in people:
            person.role = Profile.role_of(person)
        context.update({
            'zones': sorted(zoneinfo.available_timezones()), 'templates': SectionTemplate.objects.all(),
            'jingles': Jingle.objects.all(), 'default_jingle': Jingle.default(), 'people': people, 'roles': Profile.ROLES,
            'per_screen_choices': range(1, 7),
        })
    return render(request, 'accounts/settings.html', context)


@login_required
@require_POST
def settings_action(request, action):
    user, post = request.user, request.POST
    # Things anyone does to their own account.
    if action == 'token':
        Token.objects.filter(user=user).delete()
        Token.objects.create(user=user)
        messages.success(request, 'You have a new personal token. The old one no longer works.')
        return redirect(reverse('settings') + '#you')
    if action == 'password':
        if user.has_usable_password() and not user.check_password(post.get('current', '')):
            messages.error(request, "That isn't your current password.")
        else:
            try:
                validate_password(post.get('new', ''), user)
            except ValidationError as error:
                messages.error(request, ' '.join(error.messages))
            else:
                user.set_password(post['new'])
                user.save()
                update_session_auth_hash(request, user)
                messages.success(request, 'Your password is changed.')
        return redirect(reverse('settings') + '#you')
    if action == 'revoke-key':
        get_object_or_404(user.api_keys, pk=post.get('key') or 0).delete()
        return redirect(reverse('settings') + '#you')

    require_site_admin(user, 'change settings')
    org = Organization.get()
    if action == 'save':
        org.name = post.get('name', '').strip()[:120] or org.name
        if post.get('time_zone') in zoneinfo.available_timezones():
            org.time_zone = post['time_zone']
        org.archive_after_days = _number(post, 'archive_after_days', org.archive_after_days, 0, 60)
        org.archive_done_lists = bool(post.get('archive_done_lists'))
        org.delete_archived = bool(post.get('delete_archived'))
        org.delete_archived_days = _number(post, 'delete_archived_days', org.delete_archived_days, 7, 3650)
        org.pager_per_screen = _number(post, 'pager_per_screen', org.pager_per_screen, 1, 6)
        org.pager_buzz_new = bool(post.get('pager_buzz_new'))
        org.pager_show_assignee = bool(post.get('pager_show_assignee'))
        org.save()
        from pagers.models import Jingle
        if post.get('default_jingle', '').isdigit():
            Jingle.objects.update(is_default=False)
            Jingle.objects.filter(pk=post['default_jingle']).update(is_default=True)
        for template in SectionTemplate.objects.all():
            text = post.get(f'template-{template.pk}')
            if text is None:
                continue
            names = [part.strip()[:120] for part in text.replace(',', '/').split('/') if part.strip()]
            if names:
                template.sections, template.name = names, ' / '.join(names)[:80]
                template.save()
            else:
                template.delete()
        new = [part.strip()[:120] for part in post.get('template-new', '').replace(',', '/').split('/') if part.strip()]
        if new:
            SectionTemplate.objects.create(name=' / '.join(new)[:80], sections=new, position=SectionTemplate.objects.count())
        messages.success(request, 'Settings saved.')
    elif action == 'invite':
        email = post.get('email', '').strip()
        name = post.get('full_name', '').strip().split()
        if '@' not in email:
            messages.error(request, 'Give an email address.')
        elif User.objects.filter(email__iexact=email).exists():
            messages.error(request, 'Someone with that email already has an account.')
        else:
            from .provisioning import _available_username
            password = secrets.token_urlsafe(9)
            person = User.objects.create_user(
                _available_username(email), email=email, password=password,
                first_name=name[0][:150] if name else '', last_name=' '.join(name[1:])[:150])
            Profile.set_role(person, post.get('role') if post.get('role') in dict(Profile.ROLES) else 'member')
            _secret_message(request, f'{display_name(person)} can sign in with {email} and this temporary password, shown only this once:', password)
    elif action == 'role':
        person = get_object_or_404(User, pk=post.get('user') or 0)
        role = post.get('role')
        if role not in dict(Profile.ROLES):
            raise Http404
        if person == user and role != 'admin':
            messages.error(request, "You can't remove your own admin role. Ask another admin.")
        else:
            Profile.set_role(person, role)
    elif action == 'reset-password':
        person = get_object_or_404(User, pk=post.get('user') or 0)
        password = secrets.token_urlsafe(9)
        person.set_password(password)
        person.save()
        _secret_message(request, f'Temporary password for {display_name(person)}, shown only this once:', password)
    elif action == 'remove-person':
        person = get_object_or_404(User, pk=post.get('user') or 0)
        if person == user:
            messages.error(request, "You can't remove yourself.")
        else:
            person.is_active = False
            person.save(update_fields=['is_active'])
            messages.success(request, f'{display_name(person)} can no longer sign in. Their tasks and comments stay.')
    else:
        raise Http404
    return redirect('settings')
