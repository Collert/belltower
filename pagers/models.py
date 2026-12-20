"""Pagers: small devices (e.g. ESP32 + screen + buzzer) that show and buzz for tasks.

Each pager follows one of three things, picked on its settings screen: a list, one section
of a list, or one person's tasks (in one project, or everywhere). The device asks
GET /api/pagers/<slug>/tasks (see pagers/api.py).
"""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from tasks.models import List, Project, Section, Task, display_name

# The jingle editor's grid: 8 rows (top to bottom), 16 steps.
NOTE_NAMES = ['C6', 'B5', 'A5', 'G5', 'F5', 'E5', 'D5', 'C5']
NOTE_FREQS = [1047, 988, 880, 784, 698, 659, 587, 523]
STEPS = 16


def _hash(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


class Jingle(models.Model):
    """A short single-voice tune. ``steps`` has one entry per sixteenth note: the row of
    the note that sounds there (0 = C6 … 7 = C5), or -1 for silence."""

    name = models.CharField(max_length=60)
    bpm = models.PositiveSmallIntegerField(default=132)
    steps = models.JSONField(default=list)
    # New pagers start with this one for new tasks (Settings › Pagers).
    is_default = models.BooleanField(default=False)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return self.name

    @classmethod
    def default(cls):
        return cls.objects.filter(is_default=True).first() or cls.objects.first()

    @property
    def step_ms(self):
        return round(60000 / self.bpm / 4)

    def clean_steps(self):
        steps = [s if isinstance(s, int) and 0 <= s < len(NOTE_FREQS) else -1 for s in (self.steps or [])][:STEPS]
        return steps + [-1] * (STEPS - len(steps))

    def notes(self):
        """[[frequency in Hz, length in ms], …] for passive buzzers; 0 Hz is a rest."""
        steps = self.clean_steps()
        last = max((i for i, s in enumerate(steps) if s >= 0), default=-1)
        out = []
        for s in steps[:last + 1]:
            freq = NOTE_FREQS[s] if s >= 0 else 0
            if out and freq == 0 and out[-1][0] == 0:
                out[-1][1] += self.step_ms
            else:
                out.append([freq, self.step_ms])
        return out

    def payload(self, buzzer='passive'):
        """What the device gets. Active buzzers have one fixed pitch, so only the rhythm
        is kept: positive = beep for that many ms, negative = stay silent."""
        notes = self.notes()
        if buzzer == 'active':
            return {'type': 'beeps', 'pattern': [ms if freq else -ms for freq, ms in notes]}
        return {'type': 'tones', 'notes': notes}

    def used_by(self):
        names = []
        for pager in Pager.objects.all():
            if self.pk in (pager.new_task_jingle_id, pager.overdue_jingle_id, pager.reminder_jingle_id):
                names.append(pager.name)
        return ', '.join(names) or 'Not used yet'


class Pager(models.Model):
    FOLLOWS = [('none', 'Nothing'), ('list', 'A list'), ('section', 'One section'), ('person', 'One person')]
    ORDERS = [('due', 'Due time, soonest first'), ('new', 'Newest first'), ('list', 'Same order as the list')]
    BUZZERS = [('passive', 'Passive (tones)'), ('active', 'Active (beeps)')]
    QUIET_MODES = [('silent', 'Completely silent'), ('overdue', 'Overdue tasks can still buzz')]

    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=80, unique=True)
    model = models.CharField(max_length=80, blank=True, default='ESP32 · 1.9 in screen')

    # What it follows
    follow = models.CharField(max_length=10, choices=FOLLOWS, default='none')
    follow_list = models.ForeignKey(List, null=True, blank=True, on_delete=models.SET_NULL, related_name='pagers')
    follow_section = models.ForeignKey(Section, null=True, blank=True, on_delete=models.SET_NULL, related_name='pagers')
    follow_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='pagers')
    # With follow=person: only their tasks in this project (empty = everywhere).
    follow_project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL, related_name='pagers')

    # On the screen
    order = models.CharField(max_length=10, choices=ORDERS, default='due')
    per_screen = models.PositiveSmallIntegerField(default=3)
    include_no_due = models.BooleanField(default=True)
    show_assignee = models.BooleanField(default=False)
    allow_check_off = models.BooleanField(default=False)

    # Sounds
    new_task_on = models.BooleanField(default=True)
    new_task_jingle = models.ForeignKey(Jingle, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    overdue_on = models.BooleanField(default=True)
    overdue_jingle = models.ForeignKey(Jingle, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    reminder_on = models.BooleanField(default=False)
    reminder_jingle = models.ForeignKey(Jingle, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    reminder_minutes = models.PositiveSmallIntegerField(default=15)
    quiet_on = models.BooleanField(default=False)
    quiet_mode = models.CharField(max_length=10, choices=QUIET_MODES, default='silent')

    # The device
    token_hash = models.CharField(max_length=64, blank=True, editable=False)
    check_in_seconds = models.PositiveSmallIntegerField(default=30)
    buzzer = models.CharField(max_length=10, choices=BUZZERS, default='passive')
    firmware = models.CharField(max_length=20, blank=True)
    battery = models.PositiveSmallIntegerField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    last_ack_title = models.CharField(max_length=200, blank=True)
    last_ack_at = models.DateTimeField(null=True, blank=True)
    test_buzz_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:70] or 'pager'
            if base.endswith('-pager') and len(base) > 6:
                base = base[:-6]
            slug, n = base, 1
            while Pager.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                n += 1
                slug = f'{base}-{n}'
            self.slug = slug
        super().save(*args, **kwargs)

    # --- the device ---

    def issue_token(self):
        """A new device key (shown once). Any earlier one stops working."""
        token = 'btp_' + secrets.token_urlsafe(32)
        self.token_hash = _hash(token)
        self.save(update_fields=['token_hash'])
        return token

    @classmethod
    def by_token(cls, token):
        return cls.objects.filter(token_hash=_hash(token)).first() if token.startswith('btp_') else None

    @property
    def is_online(self):
        if not self.last_seen_at:
            return False
        return timezone.now() - self.last_seen_at < timedelta(seconds=max(self.check_in_seconds * 3, 90))

    # --- what it follows ---

    @property
    def follows_text(self):
        if self.follow == 'list' and self.follow_list:
            lst = self.follow_list
            return f'{lst.project.name} › {lst.name}' if lst.project else lst.name
        if self.follow == 'section' and self.follow_section:
            lst = self.follow_section.list
            where = f'{lst.project.name} › {lst.name}' if lst.project else lst.name
            return f'{where} › {self.follow_section.name}'
        if self.follow == 'person' and self.follow_user:
            scope = self.follow_project.name if self.follow_project else 'everywhere'
            return f"{display_name(self.follow_user)}'s tasks · {scope}"
        return 'Not following anything'

    @property
    def follows_short(self):
        """For lists of pagers inside a project: "Follows Kitchen list"."""
        if self.follow == 'list' and self.follow_list:
            return f'Follows {self.follow_list.name} list'
        if self.follow == 'section' and self.follow_section:
            return f'Follows {self.follow_section.name} in {self.follow_section.list.name}'
        if self.follow == 'person' and self.follow_user:
            scope = 'in this project' if self.follow_project else 'everywhere'
            return f"Follows {display_name(self.follow_user).split()[0]}'s tasks {scope}"
        return 'Not following anything'

    @property
    def is_following(self):
        return self.follows_text != 'Not following anything'

    @property
    def screen_title(self):
        if self.follow == 'list' and self.follow_list:
            title = self.follow_list.name
        elif self.follow == 'section' and self.follow_section:
            title = self.follow_section.name
        elif self.follow == 'person' and self.follow_user:
            title = display_name(self.follow_user).split()[0]
        else:
            title = self.name
        return title.upper()[:14]

    def tasks(self):
        """Open tasks the pager shows, in screen order."""
        tasks = Task.objects.active().top_level().filter(
            models.Q(list__project__isnull=True) | models.Q(list__project__archived_at__isnull=True))
        if self.follow == 'list' and self.follow_list_id:
            tasks = tasks.filter(list_id=self.follow_list_id)
        elif self.follow == 'section' and self.follow_section_id:
            tasks = tasks.filter(section_id=self.follow_section_id)
        elif self.follow == 'person' and self.follow_user_id:
            tasks = tasks.filter(assignee_id=self.follow_user_id)
            if self.follow_project_id:
                tasks = tasks.filter(list__project_id=self.follow_project_id)
        else:
            return Task.objects.none()
        if not self.include_no_due:
            tasks = tasks.filter(due_at__isnull=False)
        if self.order == 'due':
            tasks = tasks.order_by(models.F('due_at').asc(nulls_last=True), 'position', 'id')
        elif self.order == 'new':
            tasks = tasks.order_by('-created_at', '-id')
        else:
            tasks = tasks.order_by(models.F('section__position').asc(nulls_first=True), 'position', 'created_at', 'id')
        return tasks.select_related('assignee', 'list', 'section')

    def covers(self, task):
        if task.list.is_archived:
            return False
        if self.follow == 'list':
            return self.follow_list_id == task.list_id
        if self.follow == 'section':
            return self.follow_section_id is not None and self.follow_section_id == task.section_id
        if self.follow == 'person':
            return self.follow_user_id is not None and self.follow_user_id == task.assignee_id and (
                self.follow_project_id is None or self.follow_project_id == task.list.project_id)
        return False

    def mark_seen(self):
        """Treat everything it follows now as already announced, so changing what a pager
        follows doesn't make it buzz for every task that was already there."""
        self.notices.all().delete()
        PagerNotice.objects.bulk_create(
            [PagerNotice(pager=self, task=t, kind='new') for t in self.tasks()], ignore_conflicts=True)

    # --- quiet hours ---

    def is_quiet(self, now=None):
        if not self.quiet_on:
            return False
        now = timezone.localtime(now or timezone.now())
        return any(p.covers(now) for p in self.quiet_periods.all())


class QuietPeriod(models.Model):
    DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

    pager = models.ForeignKey(Pager, on_delete=models.CASCADE, related_name='quiet_periods')
    name = models.CharField(max_length=60, default='Quiet hours')
    start = models.TimeField()
    end = models.TimeField()
    days = models.JSONField(default=list, help_text='Weekdays it starts on: 0 = Monday … 6 = Sunday')

    class Meta:
        ordering = ['id']

    def covers(self, local_now):
        day, t = local_now.weekday(), local_now.time()
        if self.start <= self.end:
            return day in self.days and self.start <= t < self.end
        # Runs past midnight: tonight's part, or the tail of last night's.
        return (day in self.days and t >= self.start) or ((day - 1) % 7 in self.days and t < self.end)

    @property
    def summary(self):
        if not self.days:
            return 'Pick the days this applies to.'
        fmt = lambda t: t.strftime('%I:%M %p').lstrip('0')  # noqa: E731
        long = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
        days = sorted(self.days)
        # Write a run of days as "Sunday to Thursday" (the week wraps around).
        text = ', '.join(long[d] for d in days)
        if len(days) > 2:
            for first in days:
                run = [(first + i) % 7 for i in range(len(days))]
                if sorted(run) == days:
                    text = f'{long[run[0]]} to {long[run[-1]]}'
                    break
        if len(days) == 7:
            text = 'every day'
        overnight = self.start > self.end
        return f'Quiet from {fmt(self.start)} until {fmt(self.end)}{" the next morning" if overnight else ""}, {text}{" nights" if overnight and len(days) < 7 else ""}.'


class PagerNotice(models.Model):
    """A sound the pager has already been told to play for a task, so it plays once."""

    KINDS = [('new', 'New task'), ('overdue', 'Overdue'), ('reminder', 'Reminder')]

    pager = models.ForeignKey(Pager, on_delete=models.CASCADE, related_name='notices')
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=10, choices=KINDS)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['pager', 'task', 'kind'], name='unique_pager_notice')]


class PairingRequest(models.Model):
    """A pager waiting to be paired. The device asks for a code and shows it; someone
    types the code on the Pagers page; the device then collects its key (pagers/api.py)."""

    LIFETIME = timedelta(minutes=10)

    code = models.CharField(max_length=6, unique=True)
    secret_hash = models.CharField(max_length=64, unique=True)
    model = models.CharField(max_length=80, blank=True)
    buzzer = models.CharField(max_length=10, default='passive')
    firmware = models.CharField(max_length=20, blank=True)
    pager = models.ForeignKey(Pager, null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def start(cls, model='', buzzer='passive', firmware=''):
        cls.objects.filter(created_at__lt=timezone.now() - cls.LIFETIME).delete()
        secret = secrets.token_urlsafe(32)
        while True:
            code = f'{secrets.randbelow(1000000):06d}'
            if not cls.objects.filter(code=code).exists():
                break
        request = cls.objects.create(
            code=code, secret_hash=_hash(secret), model=model[:80],
            buzzer=buzzer if buzzer in ('passive', 'active') else 'passive', firmware=firmware[:20])
        return request, secret

    @classmethod
    def waiting(cls, code):
        return cls.objects.filter(code=code, pager__isnull=True, created_at__gte=timezone.now() - cls.LIFETIME).first()

    @classmethod
    def by_secret(cls, secret):
        return cls.objects.select_related('pager').filter(secret_hash=_hash(secret)).first()
