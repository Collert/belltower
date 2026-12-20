"""The Pagers pages: the pagers, one pager's settings, and the jingle editor."""
import json
from datetime import datetime

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from tasks.models import List, Organization, Project, Section, display_name
from tasks.permissions import require_organizer

from .models import NOTE_FREQS, NOTE_NAMES, STEPS, Jingle, Pager, PairingRequest, QuietPeriod

User = get_user_model()


def _new_pager(name, **extra):
    org, jingle = Organization.get(), Jingle.default()
    return Pager.objects.create(
        name=name, per_screen=org.pager_per_screen, new_task_on=org.pager_buzz_new, show_assignee=org.pager_show_assignee,
        new_task_jingle=jingle, overdue_jingle=jingle, reminder_jingle=jingle, **extra)


def _preview(pager):
    tasks = list(pager.tasks()[:50])
    return {'rows': tasks[:pager.per_screen], 'open': len(tasks)}


@login_required
def pagers(request):
    require_organizer(request.user, 'manage pagers')
    all_pagers = list(Pager.objects.select_related(
        'follow_list__project', 'follow_section__list__project', 'follow_user', 'follow_project', 'new_task_jingle'))
    for pager in all_pagers:
        pager.preview = _preview(pager)
    return render(request, 'pagers/pagers.html', {
        'pagers': all_pagers, 'online': sum(1 for p in all_pagers if p.is_online),
    })


@login_required
@require_POST
def pair(request):
    """Someone typed the six-digit code a new pager is showing."""
    require_organizer(request.user, 'pair pagers')
    code = ''.join(ch for ch in request.POST.get('code', '') if ch.isdigit())
    pairing = PairingRequest.waiting(code) if len(code) == 6 else None
    if pairing is None:
        messages.error(request, "That code isn't showing on any pager right now. Codes last 10 minutes; restart the pager to get a new one.")
        return redirect('pagers')
    pager = _new_pager(f'Pager {Pager.objects.count() + 1}', model=pairing.model or 'ESP32 pager', buzzer=pairing.buzzer, firmware=pairing.firmware)
    pairing.pager = pager
    pairing.save(update_fields=['pager'])
    messages.success(request, 'Paired. Give it a name and pick what it follows.')
    return redirect('pager-detail', slug=pager.slug)


@login_required
@require_POST
def add(request):
    """Add a pager by hand (for a device you set up yourself): shows its key once."""
    require_organizer(request.user, 'add pagers')
    name = request.POST.get('name', '').strip() or f'Pager {Pager.objects.count() + 1}'
    pager = _new_pager(name[:80])
    _show_key(request, pager)
    return redirect('pager-detail', slug=pager.slug)


def _show_key(request, pager):
    token = pager.issue_token()
    messages.success(request, format_html(
        "{}'s device key, shown only this once: <code>{}</code>", pager.name, token), extra_tags='keep')


def _time(text, default):
    try:
        return datetime.strptime(text, '%H:%M').time()
    except (TypeError, ValueError):
        return default


@login_required
def pager_detail(request, slug):
    require_organizer(request.user, 'manage pagers')
    pager = get_object_or_404(Pager, slug=slug)
    if request.method == 'POST':
        _save(request, pager)
        return redirect('pager-detail', slug=pager.slug)
    lists = List.objects.active().filter(Q(project__isnull=True) | Q(project__archived_at__isnull=True)).select_related(
        'project').order_by('project__name', 'position', 'name')
    return render(request, 'pagers/pager.html', {
        'pager': pager, 'preview': _preview(pager), 'lists': lists,
        'sections': Section.objects.filter(list__in=lists).select_related('list', 'list__project'),
        'projects': Project.objects.active(), 'people': User.objects.filter(is_active=True).order_by('first_name', 'last_name', 'username'),
        'jingles': Jingle.objects.all(), 'periods': pager.quiet_periods.all(), 'days': list(enumerate(QuietPeriod.DAYS)),
        'tasks_url': request.build_absolute_uri(reverse('pager-tasks', args=[pager.slug])),
        'per_screen_choices': range(1, 7),
    })


def _save(request, pager):
    post = request.POST
    before = (pager.follow, pager.follow_list_id, pager.follow_section_id, pager.follow_user_id, pager.follow_project_id)
    name = post.get('name', '').strip()
    if name:
        pager.name = name[:80]
    follow = post.get('follow', pager.follow)
    pager.follow = follow if follow in dict(Pager.FOLLOWS) else 'none'
    pager.follow_list = List.objects.filter(pk=post.get('follow_list') or 0).first() if pager.follow == 'list' else None
    pager.follow_section = Section.objects.filter(pk=post.get('follow_section') or 0).first() if pager.follow == 'section' else None
    pager.follow_user = User.objects.filter(pk=post.get('follow_user') or 0).first() if pager.follow == 'person' else None
    pager.follow_project = Project.objects.filter(pk=post.get('follow_project') or 0).first() if pager.follow == 'person' else None
    if pager.order != post.get('order') and post.get('order') in dict(Pager.ORDERS):
        pager.order = post['order']
    if post.get('per_screen', '').isdigit():
        pager.per_screen = min(max(int(post['per_screen']), 1), 6)
    for flag in ('include_no_due', 'show_assignee', 'allow_check_off', 'new_task_on', 'overdue_on', 'reminder_on', 'quiet_on'):
        setattr(pager, flag, bool(post.get(flag)))
    for sound in ('new_task', 'overdue', 'reminder'):
        setattr(pager, f'{sound}_jingle', Jingle.objects.filter(pk=post.get(f'{sound}_jingle') or 0).first())
    if post.get('quiet_mode') in dict(Pager.QUIET_MODES):
        pager.quiet_mode = post['quiet_mode']
    if post.get('buzzer') in dict(Pager.BUZZERS):
        pager.buzzer = post['buzzer']
    if post.get('check_in_seconds', '').isdigit():
        pager.check_in_seconds = min(max(int(post['check_in_seconds']), 10), 600)
    pager.save()

    for period in pager.quiet_periods.all():
        prefix = f'period-{period.pk}-'
        if post.get(prefix + 'delete') or post.get('remove_period') == str(period.pk):
            period.delete()
            continue
        if prefix + 'start' not in post:
            continue
        period.name = post.get(prefix + 'name', '').strip()[:60] or 'Quiet hours'
        period.start, period.end = _time(post.get(prefix + 'start'), period.start), _time(post.get(prefix + 'end'), period.end)
        period.days = sorted({int(d) for d in post.getlist(prefix + 'days') if d.isdigit() and int(d) < 7})
        period.save()
    if 'add_period' in post:
        QuietPeriod.objects.create(pager=pager, name='Overnight', start=_time('22:00', None), end=_time('07:00', None), days=list(range(7)))
        pager.quiet_on = True
        pager.save(update_fields=['quiet_on'])

    after = (pager.follow, pager.follow_list_id, pager.follow_section_id, pager.follow_user_id, pager.follow_project_id)
    if after != before:
        pager.mark_seen()  # don't buzz for everything that was already there
    if 'add_period' not in post and 'remove_period' not in post:
        messages.success(request, f'{pager.name} is saved.')


@login_required
@require_POST
def pager_action(request, slug, action):
    require_organizer(request.user, 'manage pagers')
    pager = get_object_or_404(Pager, slug=slug)
    if action == 'buzz':
        pager.test_buzz_at = timezone.now()
        pager.save(update_fields=['test_buzz_at'])
        if pager.is_online:
            messages.success(request, f'{pager.name} will buzz the next time it checks in (within {pager.check_in_seconds} seconds).')
        else:
            messages.info(request, f"{pager.name} is offline. It will buzz when it's back.")
    elif action == 'key':
        _show_key(request, pager)
    elif action == 'unpair':
        name = pager.name
        pager.delete()
        messages.success(request, f'{name} is unpaired. Its key no longer works.')
        return redirect('pagers')
    referer = request.META.get('HTTP_REFERER', '')
    return redirect('pagers' if referer.rstrip('/').endswith('/pagers') else reverse('pager-detail', args=[pager.slug]))


@login_required
def jingles(request):
    require_organizer(request.user, 'edit jingles')
    if request.method == 'POST':
        return _save_jingle(request)
    all_jingles = list(Jingle.objects.all())
    wanted = request.GET.get('j', '')
    if wanted == 'new':
        current = Jingle(name='New jingle', bpm=132, steps=[-1] * STEPS)
    else:
        current = next((j for j in all_jingles if str(j.pk) == wanted), all_jingles[0] if all_jingles else Jingle(name='New jingle', steps=[-1] * STEPS))
    for jingle in all_jingles:
        jingle.used = jingle.used_by()
    steps = current.clean_steps()
    return render(request, 'pagers/jingles.html', {
        'jingles': all_jingles, 'current': current, 'steps_json': json.dumps(steps),
        'rows': [{'name': name, 'index': i, 'cells': [{'step': s, 'on': steps[s] == i} for s in range(STEPS)]} for i, name in enumerate(NOTE_NAMES)],
        'freqs_json': json.dumps(NOTE_FREQS), 'notes_json': json.dumps(current.notes()),
        'payload': json.dumps(current.payload('passive')),
    })


def _save_jingle(request):
    post = request.POST
    jingle = Jingle.objects.filter(pk=post.get('id') or 0).first()
    if post.get('delete') and jingle:
        if Jingle.objects.count() == 1:
            messages.error(request, 'Keep at least one jingle.')
        else:
            jingle.delete()
            messages.success(request, f'{jingle.name} was deleted. Pagers that used it are silent for that sound until you pick another.')
        return redirect('jingles')
    jingle = jingle or Jingle()
    jingle.name = post.get('name', '').strip()[:60] or 'Untitled jingle'
    bpm = int(post['bpm']) if post.get('bpm', '').isdigit() else 132
    jingle.bpm = min(max(bpm, 60), 240)
    try:
        jingle.steps = json.loads(post.get('steps', '[]'))
    except ValueError:
        jingle.steps = []
    jingle.steps = jingle.clean_steps()
    jingle.save()
    messages.success(request, f'{jingle.name} is saved.')
    return redirect(f'{reverse("jingles")}?j={jingle.pk}')
