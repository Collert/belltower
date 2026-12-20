"""Project → Lists → Sections (optional) → Tasks.

- A Project groups every list for one event or job. A list can also stand on its own.
- Who can see a list, and which pager follows it, is decided per list.
- Sections are optional stages inside a list (planning lists use them; role lists stay flat).
- A Task has an assignee, a due time, notes, subtasks, comments, and where it came from.
"""
from datetime import timedelta

from django.conf import settings
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone


def is_organizer(user):
    """Admins and planners see and manage every project and list."""
    if not user.is_authenticated or not user.is_active:
        return False
    if user.is_staff or user.is_superuser:
        return True
    profile = getattr(user, 'profile', None)
    return bool(profile and profile.planner)


def display_name(user):
    return user.get_full_name() or user.get_username()


class Organization(models.Model):
    """The one row of organization-wide settings (Settings page)."""

    name = models.CharField(max_length=120, default='Bell Tower')
    time_zone = models.CharField(max_length=64, default=settings.TIME_ZONE)
    # Archiving
    archive_after_days = models.PositiveSmallIntegerField(default=2)
    archive_done_lists = models.BooleanField(default=True)
    archive_done_lists_days = models.PositiveSmallIntegerField(default=7)
    delete_archived = models.BooleanField(default=False)
    delete_archived_days = models.PositiveSmallIntegerField(default=90)
    # Defaults for new pagers
    pager_per_screen = models.PositiveSmallIntegerField(default=3)
    pager_buzz_new = models.BooleanField(default=True)
    pager_show_assignee = models.BooleanField(default=True)

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        return cls.objects.get_or_create(pk=1)[0]


class SectionTemplate(models.Model):
    """A set of section names offered when someone turns on sections for a new list."""

    name = models.CharField(max_length=80)
    sections = models.JSONField(default=list)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return self.name

    @property
    def label(self):
        return ' / '.join(self.sections)


class ProjectQuerySet(models.QuerySet):
    def visible_to(self, user):
        if is_organizer(user):
            return self
        return self.filter(lists__users=user, lists__archived_at__isnull=True).distinct()

    def active(self):
        return self.filter(archived_at__isnull=True)


class Project(models.Model):
    name = models.CharField(max_length=200)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    location = models.CharField(max_length=200, blank=True)
    # Shown where the dates would be for projects without any, e.g. "Every day", "Ongoing".
    schedule_note = models.CharField(max_length=80, blank=True)
    # Every task is un-checked overnight (daily checklists).
    resets_nightly = models.BooleanField(default=False)
    last_reset_on = models.DateField(null=True, blank=True, editable=False)
    # Where it came from: '' = made here, otherwise the app's name ("Town Hall").
    source = models.CharField(max_length=60, blank=True)
    source_label = models.CharField(max_length=120, blank=True, help_text='e.g. "Town Hall event #142"')
    source_url = models.URLField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    objects = ProjectQuerySet.as_manager()

    class Meta:
        ordering = ['archived_at', 'ends_on', 'name', 'id']

    def __str__(self):
        return self.name

    @property
    def is_archived(self):
        return self.archived_at is not None

    @property
    def archives_on(self):
        """The day it will archive itself, or None (no end date, daily checklists, already archived)."""
        if self.is_archived or self.resets_nightly or not (self.ends_on or self.starts_on):
            return None
        return (self.ends_on or self.starts_on) + timedelta(days=Organization.get().archive_after_days)

    def archive(self):
        now = timezone.now()
        self.archived_at = now
        self.save(update_fields=['archived_at'])
        self.lists.filter(archived_at__isnull=True).update(archived_at=now)

    def restore(self):
        was = self.archived_at
        self.archived_at = None
        # Restoring something that already ended shouldn't archive it again right away.
        fields = ['archived_at']
        if self.archives_on_passed():
            self.ends_on = timezone.localdate()
            fields.append('ends_on')
        self.save(update_fields=fields)
        if was:
            self.lists.filter(archived_at=was).update(archived_at=None)

    def archives_on_passed(self):
        day = self.ends_on or self.starts_on
        return bool(day and day + timedelta(days=Organization.get().archive_after_days) <= timezone.localdate())

    def log(self, text, actor='', task_list=None):
        return Activity.objects.create(project=self, list=task_list, actor=actor[:120], text=text[:300])


class ListQuerySet(models.QuerySet):
    def visible_to(self, user):
        return self if is_organizer(user) else self.filter(users=user)

    def active(self):
        return self.filter(archived_at__isnull=True)


class List(models.Model):
    """A shared to-do list. Members (`users`) see its tasks, complete them and take them
    on; admins (a subset of members, plus the organization's admins and planners) also add,
    edit and delete tasks, assign them to any member, and manage the list and its members."""

    KINDS = [('list', 'List'), ('planning', 'Planning'), ('role', 'Role list')]

    name = models.CharField(max_length=200)
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.CASCADE, related_name='lists')
    kind = models.CharField(max_length=10, choices=KINDS, default='list')
    position = models.PositiveIntegerField(default=0)
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='lists', blank=True)
    admins = models.ManyToManyField(
        settings.AUTH_USER_MODEL, related_name='administered_lists', blank=True,
        help_text='Members who can add, edit and assign tasks. Always also members.',
    )
    source = models.CharField(max_length=60, blank=True)
    source_label = models.CharField(max_length=120, blank=True, help_text='e.g. "Town Hall role: Kitchen"')
    source_url = models.URLField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    last_activity_at = models.DateTimeField(default=timezone.now)
    archived_at = models.DateTimeField(null=True, blank=True)
    # Never archived automatically (apps use this for long-lived lists).
    persistent = models.BooleanField(default=False)

    objects = ListQuerySet.as_manager()

    class Meta:
        ordering = ['position', 'name', 'id']

    def __str__(self):
        return self.name

    @property
    def is_archived(self):
        return self.archived_at is not None

    def is_admin(self, user):
        return is_organizer(user) or self.admins.filter(pk=user.pk).exists()

    def is_member(self, user):
        return is_organizer(user) or self.users.filter(pk=user.pk).exists()

    def add_member(self, user, admin=False):
        """Add ``user`` (or change their role). ``admin=None`` keeps an existing member's role."""
        self.users.add(user)
        if admin:
            self.admins.add(user)
        elif admin is False:
            self.admins.remove(user)

    def remove_member(self, user):
        self.admins.remove(user)
        self.users.remove(user)
        self.tasks.filter(assignee=user).update(assignee=None)

    def add_sections(self, names):
        start = self.sections.count()
        return [Section.objects.create(list=self, name=name[:120], position=start + i) for i, name in enumerate(names) if name.strip()]

    @transaction.atomic
    def merge(self, other, name=None):
        """Fold ``other`` into this list: its tasks, sections, members and admins move here,
        the name becomes "This & Other" (unless ``name`` is given), and ``other`` is deleted."""
        if other.pk == self.pk:
            raise ValueError('A list cannot be merged into itself.')
        offset = self.sections.count()
        for section in other.sections.all():
            section.list, section.position = self, section.position + offset
            section.save(update_fields=['list', 'position'])
        other.tasks.update(list=self)
        self.users.add(*other.users.all())
        self.admins.add(*other.admins.all())
        self.name = (name or f'{self.name} & {other.name}')[:200]
        self.persistent = self.persistent or other.persistent
        self.last_activity_at = timezone.now()
        self.save()
        other.delete()
        return self

    def log(self, text, actor=''):
        return Activity.objects.create(project=self.project, list=self, actor=actor[:120], text=text[:300])


class Section(models.Model):
    list = models.ForeignKey(List, on_delete=models.CASCADE, related_name='sections')
    name = models.CharField(max_length=120)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']

    def __str__(self):
        return self.name


class TaskQuerySet(models.QuerySet):
    def visible_to(self, user):
        return self if is_organizer(user) else self.filter(list__users=user)

    def active(self):
        """Tasks that still need doing, in lists that aren't archived."""
        return self.filter(completed=False, list__archived_at__isnull=True)

    def top_level(self):
        return self.filter(parent__isnull=True)

    def overdue(self, now=None):
        return self.filter(completed=False, due_at__lt=now or timezone.now())


class Task(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, help_text='Notes')
    completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    due_at = models.DateTimeField(null=True, blank=True)
    # Due on a day rather than at a time: due_at is then the end of that day.
    all_day = models.BooleanField(default=False)
    list = models.ForeignKey('List', on_delete=models.CASCADE, related_name='tasks')
    section = models.ForeignKey(Section, on_delete=models.SET_NULL, null=True, blank=True, related_name='tasks')
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='subtasks')
    position = models.PositiveIntegerField(default=0)
    tag = models.CharField(max_length=60, blank=True)
    # Who's doing it. Admins assign anyone in the list; members can only take a task
    # themselves (or let go of one they hold).
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_tasks',
    )
    # Where it came from: '' = made here (by created_by), otherwise the app's name.
    source = models.CharField(max_length=60, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Set when someone pushes the task to a pager, or a pager first shows it.
    paged_at = models.DateTimeField(null=True, blank=True)

    objects = TaskQuerySet.as_manager()

    class Meta:
        ordering = ['position', 'created_at', 'id']

    def __str__(self):
        return self.title

    @property
    def is_overdue(self):
        return not self.completed and self.due_at is not None and self.due_at <= timezone.now()

    @property
    def came_from(self):
        if self.source:
            return self.source
        return f'Made here by {display_name(self.created_by)}' if self.created_by else 'Made here'

    def descendants(self):
        """Subtasks at every depth."""
        found, level = [], list(self.subtasks.all())
        while level:
            found.extend(level)
            level = list(Task.objects.filter(parent__in=level))
        return found

    @transaction.atomic
    def move_to(self, task_list):
        """Move this task and its subtasks to another list. A subtask moved on its own
        leaves its parent behind; assignees who aren't members there are unassigned, and
        the task leaves its section."""
        old_list_id = self.list_id
        if task_list.pk == old_list_id:
            return self
        family = Task.objects.filter(pk__in=[self.pk, *(t.pk for t in self.descendants())])
        family.update(list=task_list, section=None)
        family.exclude(assignee__in=task_list.users.all()).update(assignee=None)
        if self.parent_id:
            Task.objects.filter(pk=self.pk).update(parent=None)
        List.objects.filter(pk__in=[old_list_id, task_list.pk]).update(last_activity_at=timezone.now())
        self.refresh_from_db()
        return self

    def save(self, *args, **kwargs):
        if self.completed and self.completed_at is None:
            self.completed_at = timezone.now()
        elif not self.completed:
            self.completed_at = None
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and 'completed' in update_fields:
            kwargs['update_fields'] = {*update_fields, 'completed_at'}
        super().save(*args, **kwargs)


class Comment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='comments')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']


class Activity(models.Model):
    """One line of a project's (or a standalone list's) activity feed: "<actor> <text>"."""

    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.CASCADE, related_name='activity')
    list = models.ForeignKey(List, null=True, blank=True, on_delete=models.CASCADE, related_name='activity')
    actor = models.CharField(max_length=120, blank=True)
    text = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        verbose_name_plural = 'activity'


def visible_lists(user):
    """Active lists the user can see, in active projects (or on their own)."""
    return List.objects.visible_to(user).active().filter(Q(project__isnull=True) | Q(project__archived_at__isnull=True))
