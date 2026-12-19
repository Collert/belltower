"""What a pager (the device) talks to. No hardware code lives here: this is the contract.

Pairing
    POST /api/pagers/pair            {"model", "buzzer": "passive"|"active", "firmware"}
        → {"code": "482913", "device_secret": "…", "expires_in": 600}
      The pager shows the code; someone types it on the Pagers page.
    POST /api/pagers/pair/claim      {"device_secret": "…"}
        → 202 {"status": "waiting"} until the code has been typed, then once
          200 {"status": "paired", "slug", "token", "tasks_url", "ack_url"}

Running (Authorization: Bearer <token>)
    GET  /api/pagers/<slug>/tasks?battery=92&firmware=0.3.1
        → what to draw and which sounds to play now (see ``tasks`` below)
    POST /api/pagers/<slug>/ack      {"task": 12, "done": false}
        → the middle button: acknowledges a task; with "done": true (and "Let the pager
          check tasks off" switched on) marks it done

An API key or signed-in admin or planner can GET the tasks endpoint too (a kitchen
display, say); only the pager's own key marks sounds as played.
"""
import json

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.authentication import BearerTokenAuthentication
from tasks.models import Task, display_name, is_organizer

from .models import Pager, PagerNotice, PairingRequest


def _body(request):
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body or b'{}')
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}
    return request.POST


def _error(message, status):
    return JsonResponse({'detail': message}, status=status)


def _bearer(request):
    header = request.headers.get('Authorization', '')
    return header[7:].strip() if header.startswith('Bearer ') else ''


def _authorize(request, pager):
    """'device' for the pager's own key, 'reader' for an organizer (key or session), else None."""
    token = _bearer(request)
    if token.startswith('btp_'):
        if Pager.by_token(token) == pager:
            request.api_caller = pager.name
            return 'device'
        return None
    user = request.user if request.user.is_authenticated else None
    if token:
        from rest_framework.request import Request
        try:
            result = BearerTokenAuthentication().authenticate(Request(request))
        except Exception:
            return None
        user = result[0] if result else None
    return 'reader' if user and is_organizer(user) else None


@csrf_exempt
@require_POST
def pair_start(request):
    data = _body(request)
    pairing, secret = PairingRequest.start(
        model=str(data.get('model', '')), buzzer=str(data.get('buzzer', 'passive')), firmware=str(data.get('firmware', '')))
    return JsonResponse({
        'code': pairing.code, 'device_secret': secret, 'expires_in': int(PairingRequest.LIFETIME.total_seconds()),
        'claim_url': request.build_absolute_uri(reverse('pager-pair-claim')),
    }, status=201)


@csrf_exempt
@require_POST
def pair_claim(request):
    pairing = PairingRequest.by_secret(str(_body(request).get('device_secret', '')))
    if pairing is None or (pairing.pager is None and timezone.now() - pairing.created_at > PairingRequest.LIFETIME):
        return _error('This pairing code has expired. Start again.', 404)
    if pairing.pager is None:
        return JsonResponse({'status': 'waiting'}, status=202)
    pager = pairing.pager
    token = pager.issue_token()
    pairing.delete()  # the key is handed over once
    return JsonResponse({
        'status': 'paired', 'slug': pager.slug, 'name': pager.name, 'token': token,
        'tasks_url': request.build_absolute_uri(reverse('pager-tasks', args=[pager.slug])),
        'ack_url': request.build_absolute_uri(reverse('pager-ack', args=[pager.slug])),
        'check_in_seconds': pager.check_in_seconds,
    })


def _sounds(pager, tasks, now):
    """Sounds the device should play now, each at most once per task. During quiet hours
    they wait (nothing is marked as played), except overdue ones when that's allowed."""
    quiet = pager.is_quiet(now)
    played = set(PagerNotice.objects.filter(pager=pager).values_list('task_id', 'kind'))
    wanted = []
    for task in tasks:
        if pager.new_task_on and (task.pk, 'new') not in played:
            wanted.append((task, 'new', pager.new_task_jingle))
        if task.due_at and not task.all_day:
            if pager.overdue_on and task.due_at <= now and (task.pk, 'overdue') not in played:
                wanted.append((task, 'overdue', pager.overdue_jingle))
            minutes_left = (task.due_at - now).total_seconds() / 60
            if pager.reminder_on and 0 < minutes_left <= pager.reminder_minutes and (task.pk, 'reminder') not in played:
                wanted.append((task, 'reminder', pager.reminder_jingle))
    sounds = []
    for task, kind, jingle in wanted:
        if quiet and not (kind == 'overdue' and pager.quiet_mode == 'overdue'):
            continue
        PagerNotice.objects.get_or_create(pager=pager, task=task, kind=kind)
        sounds.append({
            'event': {'new': 'new_task'}.get(kind, kind), 'task': task.pk,
            'jingle': jingle.payload(pager.buzzer) if jingle else None,
        })
    if pager.test_buzz_at:
        jingle = pager.new_task_jingle
        sounds.insert(0, {'event': 'test', 'task': None, 'jingle': jingle.payload(pager.buzzer) if jingle else None})
        Pager.objects.filter(pk=pager.pk).update(test_buzz_at=None)
    return sounds, quiet


@csrf_exempt
@require_GET
def tasks(request, slug):
    pager = get_object_or_404(Pager, slug=slug)
    who = _authorize(request, pager)
    if who is None:
        return _error("Give the pager's key, or an admin's or planner's API key.", 401)
    now = timezone.now()
    open_tasks = list(pager.tasks())
    payload = {
        'pager': {
            'name': pager.name, 'title': pager.screen_title, 'per_screen': pager.per_screen,
            'show_assignee': pager.show_assignee, 'allow_check_off': pager.allow_check_off,
            'check_in_seconds': pager.check_in_seconds,
        },
        'follows': pager.follows_text,
        'open': len(open_tasks),
        'tasks': [{
            'id': t.pk, 'title': t.title, 'due_at': t.due_at.isoformat() if t.due_at else None, 'all_day': t.all_day,
            'overdue': t.is_overdue, 'assignee': display_name(t.assignee) if t.assignee else '',
            'list': t.list.name, 'section': t.section.name if t.section else '',
        } for t in open_tasks],
        'quiet': pager.is_quiet(now),
        'sounds': [],
        'server_time': now.isoformat(),
    }
    if who == 'device':
        changes = {'last_seen_at': now}
        battery = request.GET.get('battery', '')
        if battery.isdigit():
            changes['battery'] = min(int(battery), 100)
        if request.GET.get('firmware'):
            changes['firmware'] = request.GET['firmware'][:20]
        if request.GET.get('buzzer') in ('passive', 'active'):
            changes['buzzer'] = pager.buzzer = request.GET['buzzer']
        Pager.objects.filter(pk=pager.pk).update(**changes)
        payload['sounds'], payload['quiet'] = _sounds(pager, open_tasks, now)
        # "Sent to pager": the pager has it on its screen now.
        Task.objects.filter(pk__in=[t.pk for t in open_tasks[:pager.per_screen]], paged_at__isnull=True).update(paged_at=now)
    return JsonResponse(payload)


@csrf_exempt
@require_POST
def ack(request, slug):
    pager = get_object_or_404(Pager, slug=slug)
    if _authorize(request, pager) != 'device':
        return _error("Give the pager's key.", 401)
    data = _body(request)
    task = next((t for t in pager.tasks() if str(t.pk) == str(data.get('task'))), None)
    if task is None:
        return _error('That task is not on this pager.', 404)
    now = timezone.now()
    Pager.objects.filter(pk=pager.pk).update(last_ack_title=task.title, last_ack_at=now, last_seen_at=now)
    done = bool(data.get('done')) and pager.allow_check_off
    if done:
        task.completed = True
        task.save(update_fields=['completed'])
        task.list.log(f'checked off "{task.title}"', pager.name)
    else:
        task.list.log(f'acknowledged "{task.title}"', pager.name)
    return JsonResponse({'acknowledged': task.pk, 'done': done})
