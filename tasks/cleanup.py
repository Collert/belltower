"""Housekeeping, run by `manage.py runscheduler`: finished things tidy themselves away.

Nothing is deleted unless Settings › Archiving says so; archived projects and lists can be
restored from the Projects page.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .models import List, Organization, Project, Task


@transaction.atomic
def run_cleanup(now=None):
    """Returns how many of each thing was archived, reset or deleted."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    org = Organization.get()
    done = {'archived_projects': 0, 'archived_lists': 0, 'reset_projects': 0, 'deleted_projects': 0, 'deleted_calls': 0}

    # Projects archive themselves a few days after they end.
    for project in Project.objects.active().filter(resets_nightly=False):
        last_day = project.ends_on or project.starts_on
        if last_day and last_day + timedelta(days=org.archive_after_days) <= today:
            project.archive()
            project.log('archived itself', 'Bell Tower')
            done['archived_projects'] += 1

    # Lists on their own archive once every task has been done for a while.
    if org.archive_done_lists:
        cutoff = now - timedelta(days=org.archive_done_lists_days)
        lists = List.objects.active().filter(project__isnull=True, persistent=False, tasks__isnull=False).distinct()
        for task_list in lists.exclude(tasks__completed=False).annotate(last_done=Max('tasks__completed_at')):
            if task_list.last_done and task_list.last_done <= cutoff:
                List.objects.filter(pk=task_list.pk).update(archived_at=now)
                done['archived_lists'] += 1

    # Daily checklists start fresh each morning.
    for project in Project.objects.active().filter(resets_nightly=True).exclude(last_reset_on=today):
        if project.last_reset_on is not None:
            for task in Task.objects.filter(list__project=project, completed=True):
                task.completed = False
                task.save(update_fields=['completed'])
            Task.objects.filter(list__project=project).update(paged_at=None)
            done['reset_projects'] += 1
        Project.objects.filter(pk=project.pk).update(last_reset_on=today)

    if org.delete_archived:
        old = Project.objects.filter(archived_at__lte=now - timedelta(days=org.delete_archived_days))
        done['deleted_projects'] = old.count()
        old.delete()

    from accounts.models import ApiCall
    done['deleted_calls'], _ = ApiCall.objects.filter(created_at__lt=now - timedelta(days=7)).delete()
    return done
