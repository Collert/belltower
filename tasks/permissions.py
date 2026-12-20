"""Who may do what. Shared by the REST API, the web UI and MCP tools.

Across the organization (Settings › People):
- Admins (Django staff) do everything, including Settings, Connected apps and people.
- Planners see and manage every project, list and pager.
- Members see only the lists shared with them.

Inside a list:
- Members see its tasks, complete them, comment, and take a task on (or let go of one
  they hold).
- List admins (and all organizers) also rename/delete the list, manage members and
  sections, add/edit/delete tasks and assign tasks to any member.

A connected app acts as the person who approved it, minus whatever was switched off for
its key on the Connected apps page (``app_may``).

Every check raises NotAllowed, which the API turns into a 403 with the reason, the web
UI into a 403 page and MCP into a tool error.
"""
from django.core import exceptions as django_exceptions
from rest_framework import exceptions as drf_exceptions

from accounts.models import APP_PERMISSIONS, ApiKey

from .models import is_organizer

# Fields a member who isn't an admin may change on a task.
MEMBER_TASK_FIELDS = {'completed', 'assignee'}


class NotAllowed(drf_exceptions.PermissionDenied, django_exceptions.PermissionDenied):
    """A 403 both DRF and plain Django views understand."""

    def __init__(self, detail):
        super().__init__(detail)
        self.args = (detail,)  # DRF rebuilds Django PermissionDenied from args


def require_admin(user, task_list, action='do that'):
    if not task_list.is_admin(user):
        raise NotAllowed(f'Only admins of "{task_list.name}" can {action}.')


def require_organizer(user, action='do that'):
    if not is_organizer(user):
        raise NotAllowed(f'Only admins and planners can {action}.')


def require_site_admin(user, action='do that'):
    if not (user.is_staff or user.is_superuser):
        raise NotAllowed(f'Only admins can {action}.')


def app_may(request, permission):
    """Raise if the request was made with an app key that has ``permission`` switched off."""
    auth = getattr(request, 'auth', None)
    if isinstance(auth, ApiKey) and not auth.allows(permission):
        label = dict(APP_PERMISSIONS)[permission]
        raise NotAllowed(f'"{label}" is switched off for {auth.app_name} (Connected apps in Bell Tower).')


def check_task_update(user, task, changes):
    """``changes`` maps field names to their new values (only what's being set)."""
    if task.list.is_admin(user):
        return
    changed = {name for name, value in changes.items() if getattr(task, name) != value}
    if changed - MEMBER_TASK_FIELDS:
        raise NotAllowed(f'Only admins of "{task.list.name}" can edit tasks. Members can complete tasks and take them on.')
    if 'assignee' in changed:
        new = changes['assignee']
        if new is not None and new != user:
            raise NotAllowed('You can only assign tasks to yourself.')
        if task.assignee is not None and task.assignee != user:
            raise NotAllowed(f'This task is assigned to {task.assignee.get_username()}.')
