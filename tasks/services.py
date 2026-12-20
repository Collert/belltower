"""Things the web UI, the REST API and MCP all do the same way."""
from django.utils import timezone

from accounts.models import ApiKey

from .models import display_name


def actor_name(request):
    """Who to name in the activity feed: the app for a connected app's key, else the person."""
    auth = getattr(request, 'auth', None)
    return auth.app_name if isinstance(auth, ApiKey) else display_name(request.user)


def source_of(request):
    """'' when a person made it here, else the connected app's name."""
    auth = getattr(request, 'auth', None)
    return auth.app_name[:60] if isinstance(auth, ApiKey) else ''


def set_completed(task, completed, actor=''):
    if task.completed == completed:
        return task
    task.completed = completed
    task.save(update_fields=['completed'])
    if completed and task.parent_id is None:
        task.list.log(f'checked off "{task.title}"', actor)
    return task


def send_to_pager(task, actor=''):
    """Push a task to the pagers that follow where it is. Returns those pagers."""
    from pagers.models import Pager, PagerNotice

    pagers = [p for p in Pager.objects.all() if p.covers(task)]
    if pagers:
        # Forget that they already announced it, so each buzzes for it again.
        PagerNotice.objects.filter(task=task, pager__in=pagers, kind='new').delete()
        task.paged_at = timezone.now()
        task.save(update_fields=['paged_at'])
        task.list.log(f'sent "{task.title}" to {", ".join(p.name for p in pagers)}', actor)
    return pagers
