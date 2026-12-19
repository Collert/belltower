from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from accounts.models import Profile

from .models import Organization, Project, SectionTemplate, Task, is_organizer, visible_lists

RAIL_ITEMS = 7

# url names → which rail group they belong to
GROUPS = {
    'my-tasks': 'tasks', 'projects': 'projects', 'project-detail': 'projects', 'list-detail': 'projects',
    'task-detail': 'projects', 'pagers': 'pagers', 'pager-detail': 'pagers', 'jingles': 'pagers',
    'apps': 'apps', 'settings': 'settings',
}


def shell(request):
    """Everything the rail, the phone tab bar and the "New list" dialog need on every page."""
    org = Organization.get()
    context = {'org': org, 'version': settings.VERSION}
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return context
    match = request.resolver_match
    url_name = match.url_name if match else ''
    organizer = is_organizer(user)
    lists = visible_lists(user)
    projects = list(Project.objects.visible_to(user).active())
    own_lists = list(lists.filter(project__isnull=True))
    entries = [{'name': p.name, 'url': f'/projects/{p.pk}/', 'key': f'p{p.pk}'} for p in projects] + \
              [{'name': lst.name, 'url': f'/lists/{lst.pk}/', 'key': f'l{lst.pk}'} for lst in own_lists]
    now = timezone.now()
    end_of_today = timezone.localtime(now).replace(hour=23, minute=59, second=59)
    from pagers.models import Pager
    context.update({
        'role': Profile.role_of(user),
        'role_label': dict(Profile.ROLES)[Profile.role_of(user)],
        'is_organizer': organizer,
        'is_site_admin': user.is_staff or user.is_superuser,
        'nav_group': GROUPS.get(url_name, ''),
        'nav_name': url_name,
        'rail_entries': entries[:RAIL_ITEMS],
        'rail_total': len(entries),
        'rail_badge': Task.objects.filter(assignee=user, completed=False, list__in=lists, due_at__lte=end_of_today).count(),
        'pager_count': Pager.objects.count() if organizer else 0,
        'now': now,
        'dialog_projects': projects if organizer else [],
        'section_templates': SectionTemplate.objects.all(),
        'dialog_people': get_user_model().objects.filter(is_active=True).exclude(pk=user.pk).order_by('first_name', 'last_name', 'username') if organizer else [],
    })
    return context
