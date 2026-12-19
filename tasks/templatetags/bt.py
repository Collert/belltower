"""Small building blocks the templates share: icons, avatars, due labels."""
from datetime import timedelta

from django import template
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from tasks.models import display_name

register = template.Library()

# 24×24 outline icons (stroke = currentColor).
ICONS = {
    'check-circle': '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
    'chevron-down': '<path d="M6 9l6 6 6-6"/>',
    'chevron-left': '<path d="M15 6l-6 6 6 6"/>',
    'chevron-right': '<path d="M9 6l6 6-6 6"/>',
    'folder': '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    'pager': '<rect x="5" y="3" width="14" height="18" rx="3"/><rect x="8" y="6" width="8" height="5" rx="1.2"/><path d="M9 15.5h6"/>',
    'plug': '<path d="M9 7V3.5M15 7V3.5M6.5 7h11v4a5.5 5.5 0 0 1-11 0z"/><path d="M12 16.5v4"/>',
    'sliders': '<path d="M4 7h9M17 7h3M4 12h3M11 12h9M4 17h11M19 17h1"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="17" r="2"/>',
    'sign-out': '<path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4"/><path d="M10 8l-4 4 4 4M6 12h10"/>',
    'subtasks': '<polyline points="4,6 4,18 10,18"/><polyline points="4,10 10,10"/><rect x="12" y="7" width="8" height="6" rx="1.5"/><rect x="12" y="15" width="8" height="6" rx="1.5"/>',
    'calendar': '<rect x="4" y="5" width="16" height="15" rx="2.5"/><path d="M4 10h16M9 3v4M15 3v4"/>',
    'link': '<path d="M10 14a4 4 0 0 0 5.6 0l3-3a4 4 0 0 0-5.6-5.6l-1 1M14 10a4 4 0 0 0-5.6 0l-3 3a4 4 0 0 0 5.6 5.6l1-1"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'archive': '<rect x="3.5" y="4.5" width="17" height="5" rx="1.5"/><path d="M5 9.5v8a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-8M10 13.5h4"/>',
    'close': '<path d="M6 6l12 12M18 6L6 18"/>',
    'more': '<circle cx="6" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="18" cy="12" r="1.3"/>',
    'list': '<path d="M10 6.5h10M10 12h10M10 17.5h10"/><circle cx="5" cy="6.5" r="1.2"/><circle cx="5" cy="12" r="1.2"/><circle cx="5" cy="17.5" r="1.2"/>',
    'search': '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4-4"/>',
    'bolt': '<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>',
    'key': '<circle cx="8" cy="14" r="4"/><path d="M11 11l8-8M16 6l2 2"/>',
    'grip': '<circle cx="9" cy="7" r="1"/><circle cx="15" cy="7" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="17" r="1"/><circle cx="15" cy="17" r="1"/>',
    'play': '<path d="M7 4.5v15l13-7.5z" fill="currentColor" stroke="none"/>',
    'stop': '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" stroke="none"/>',
}

LOGO = (
    '<svg width="{0}" height="{0}" viewBox="0 0 120 120" aria-hidden="true"><rect width="120" height="120" rx="26" fill="#F26B1D"/>'
    '<g fill="#24242A"><polygon points="28,46 60,16 92,46"/>'
    '<path fill-rule="evenodd" d="M34 46 H86 V96 H34 Z M46 88 V64 A14 14 0 0 1 74 64 V88 Z"/>'
    '<path d="M52 78 Q52 63 60 63 Q68 63 68 78 L71 81 H49 Z"/><circle cx="60" cy="85" r="2.5"/>'
    '<rect x="26" y="94" width="68" height="9" rx="2"/></g></svg>'
)

CHECK_OPEN = '<svg width="26" height="26" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="#FFFFFF" stroke="#9C9AA2" stroke-width="2"/></svg>'
CHECK_DONE = (
    '<svg width="26" height="26" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="11" fill="#F26B1D"/>'
    '<polyline points="7,12.5 10.5,16 17,9" fill="none" stroke="#24242A" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


@register.simple_tag
def icon(name, size=18, stroke=2):
    return format_html(
        '<svg width="{0}" height="{0}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="{1}" '
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{2}</svg>',
        size, stroke, mark_safe(ICONS[name]))


@register.simple_tag
def logo(size=44):
    return mark_safe(LOGO.format(int(size)))


@register.simple_tag
def checkmark(done):
    return mark_safe(CHECK_DONE if done else CHECK_OPEN)


@register.filter
def initials(user):
    if user is None:
        return ''
    name = user if isinstance(user, str) else display_name(user)
    parts = name.replace('.', ' ').replace('_', ' ').split()
    if not parts:
        return '?'
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else '')).upper()


@register.filter
def person(user):
    return display_name(user) if user else ''


@register.filter
def first_name(user):
    return display_name(user).split()[0] if user else ''


@register.simple_tag
def avatar(user, size=32, label=''):
    """The dark initials disc. ``label`` overrides the tooltip (e.g. "Assigned to …")."""
    if user is None:
        return ''
    name = display_name(user)
    return format_html(
        '<span class="bt-av" role="img" aria-label="{0}" title="{0}" style="--s:{1}px">{2}</span>',
        label or name, size, initials(user))


def _time(dt):
    return dt.strftime('%I:%M %p').lstrip('0')


def _day(d, today):
    return d.strftime('%b %-d') if d.year == today.year else d.strftime('%b %-d, %Y')


def due_text(task, now=None):
    """"Today 7:00 AM", "Sat 9:30 AM", "Sep 11": short enough for a task row."""
    if not task.due_at:
        return ''
    now = timezone.localtime(now or timezone.now())
    due = timezone.localtime(task.due_at)
    today, day = now.date(), due.date()
    if task.all_day:
        return 'Today' if day == today else 'Tomorrow' if day == today + timedelta(days=1) else _day(day, today)
    if day == today:
        return f'Today {_time(due)}'
    if today < day <= today + timedelta(days=6):
        return f'{due.strftime("%a")} {_time(due)}'
    return f'{_day(day, today)}, {_time(due)}'


register.filter('due_text', due_text)


@register.simple_tag
def due(task, long=False):
    """The due label of a task row: a red "Overdue · Sep 3" pill, or plain text."""
    if not task.due_at:
        return ''
    local = timezone.localtime(task.due_at)
    today = timezone.localdate()
    if task.is_overdue:
        when = _time(local) if (local.date() == today and not task.all_day) else (
            local.strftime('%a, %b %-d') if long else _day(local.date(), today))
        return format_html('<span class="bt-overdue">Overdue · {}</span>', when)
    text = (local.strftime('%a, %b %-d') + ('' if task.all_day else f', {_time(local)}')) if long else due_text(task)
    return format_html('<span class="bt-due">{}</span>', text)


@register.filter
def ago(dt):
    """"2h ago", "Yesterday", "Aug 22"."""
    if not dt:
        return 'Never'
    now = timezone.now()
    seconds = (now - dt).total_seconds()
    if seconds < 90:
        return 'Just now'
    if seconds < 3600:
        return f'{int(seconds // 60)} min ago'
    local, today = timezone.localtime(dt), timezone.localdate()
    if seconds < 6 * 3600 or local.date() == today:
        return f'{int(seconds // 3600)}h ago'
    if local.date() == today - timedelta(days=1):
        return 'Yesterday'
    if seconds < 6 * 86400:
        return local.strftime('%a, %b %-d')
    return _day(local.date(), today)


@register.filter
def since(dt):
    """For "Offline since …": the time if it was today, else the day."""
    if not dt:
        return ''
    local, today = timezone.localtime(dt), timezone.localdate()
    return _time(local) if local.date() == today else local.strftime('%a, %b %-d')


@register.filter
def clock(dt):
    return _time(timezone.localtime(dt)) if dt else ''


@register.filter
def day(d):
    """A date as "Sat, Sep 12"."""
    return d.strftime('%a, %b %-d') if d else ''


@register.filter
def short_day(d):
    return _day(d, timezone.localdate()) if d else ''


@register.filter
def date_range(project):
    """"Sat, Sep 12", "Nov 2–30", or the project's schedule note."""
    start, end = project.starts_on, project.ends_on
    if start and end and start != end:
        if start.month == end.month and start.year == end.year:
            return f'{start.strftime("%b %-d")}–{end.day}'
        return f'{start.strftime("%b %-d")} – {end.strftime("%b %-d")}'
    only = start or end
    return only.strftime('%a, %b %-d') if only else project.schedule_note


@register.filter
def pct(done, total):
    return round(done * 100 / total) if total else 0


@register.filter
def plural(n, word):
    """{{ 3|plural:"list" }} → "3 lists"; {{ 2|plural:"person,people" }} → "2 people"."""
    one, _, many = word.partition(',')
    return f'{n} {one if n == 1 else (many or one + "s")}'


@register.filter
def get(mapping, key):
    return mapping.get(key)
