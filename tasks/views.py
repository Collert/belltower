"""The web pages for tasks: My tasks, Projects, a project, a list, a task.

Every change is a small POST that redirects back to the page it came from; the page's
script (static/belltower/app.js) swaps the fresh page in without a reload.
"""
from datetime import datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import services
from .models import Comment, List, Project, Section, SectionTemplate, Task, display_name, is_organizer, visible_lists
from .permissions import NotAllowed, check_task_update, require_admin, require_organizer

User = get_user_model()


# ---------- helpers ----------

def back(request, default='/'):
    """Where a POST goes when it's done: ``next`` if given, else the page it came from."""
    for target in (request.POST.get('next'), request.META.get('HTTP_REFERER')):
        if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
            return redirect(target)
    return redirect(default)


def parse_due(day, at=''):
    """('2026-09-12', '09:30') → (aware datetime, all_day). No time = due by the end of that day."""
    if not day:
        return None, False
    try:
        date = datetime.strptime(day, '%Y-%m-%d').date()
        clock = datetime.strptime(at, '%H:%M').time() if at else None
    except ValueError:
        return None, False
    moment = datetime.combine(date, clock or time(23, 59, 59))
    return timezone.make_aware(moment), clock is None


def parse_date(text):
    try:
        return datetime.strptime(text, '%Y-%m-%d').date() if text else None
    except ValueError:
        return None


def get_list(request, pk, archived=False):
    lists = List.objects.visible_to(request.user).select_related('project')
    return get_object_or_404(lists if archived else lists.filter(archived_at__isnull=True), pk=pk)


def get_task(request, pk):
    return get_object_or_404(
        Task.objects.visible_to(request.user).select_related('list', 'list__project', 'section', 'assignee', 'parent', 'created_by'), pk=pk)


def with_counts(tasks):
    return tasks.annotate(
        sub_total=Count('subtasks', distinct=True), sub_done=Count('subtasks', filter=Q(subtasks__completed=True), distinct=True),
    ).select_related('assignee', 'list', 'list__project', 'section')


def progress(lists):
    """{list id: (done, total)} counting top-level tasks."""
    rows = Task.objects.filter(list__in=lists, parent__isnull=True).values('list').annotate(
        total=Count('id'), done=Count('id', filter=Q(completed=True)))
    return {row['list']: (row['done'], row['total']) for row in rows}


def people(user_ids=None):
    users = User.objects.filter(is_active=True).order_by('first_name', 'last_name', 'username')
    return users if user_ids is None else users.filter(pk__in=user_ids)


# ---------- My tasks ----------

@login_required
def my_tasks(request):
    user, now = request.user, timezone.now()
    today = timezone.localdate()
    week_start = timezone.make_aware(datetime.combine(today - timedelta(days=today.weekday()), time.min))
    mine = with_counts(Task.objects.filter(assignee=user, list__in=visible_lists(user)))
    open_tasks = list(mine.filter(completed=False).order_by('due_at', 'position', 'id'))
    open_tasks.sort(key=lambda t: (t.due_at is None, t.due_at or now))
    done = list(mine.filter(completed=True, completed_at__gte=week_start).order_by('-completed_at'))

    end_of_today = timezone.make_aware(datetime.combine(today, time.max))
    overdue = [t for t in open_tasks if t.is_overdue]
    due_today = [t for t in open_tasks if t.due_at and not t.is_overdue and t.due_at <= end_of_today]
    later = len(open_tasks) - len(overdue) - len(due_today)

    by = 'date' if request.GET.get('by') == 'date' else 'project'
    groups = []
    if by == 'project':
        keyed = {}
        for task in open_tasks + [t for t in done if timezone.localtime(t.completed_at).date() == today]:
            project = task.list.project
            group = keyed.setdefault(f'p{project.pk}' if project else f'l{task.list_id}', {
                'name': project.name if project else task.list.name, 'lists': [], 'tasks': [],
                'url': f'/projects/{project.pk}/' if project else f'/lists/{task.list_id}/'})
            group['tasks'].append(task)
            if project and task.list.name not in group['lists']:
                group['lists'].append(task.list.name)
        groups = list(keyed.values())
    else:
        buckets = [('Overdue', overdue), ('Today', due_today), ('Tomorrow', []), ('This week', []), ('Later', []), ('No date', [])]
        index = {name: tasks for name, tasks in buckets}
        for task in open_tasks:
            if task in overdue or task in due_today:
                continue
            if not task.due_at:
                index['No date'].append(task)
                continue
            day = timezone.localtime(task.due_at).date()
            index['Tomorrow' if day == today + timedelta(days=1) else 'This week' if day <= today + timedelta(days=7) else 'Later'].append(task)
        groups = [{'name': name, 'url': '', 'tasks': tasks, 'count': True} for name, tasks in buckets if tasks]
    for group in groups:
        group['note'] = f'{len(group["tasks"])} open' if group.get('count') else ' · '.join(group['lists']) or 'A list on its own'

    hour = timezone.localtime(now).hour
    greeting = 'Good morning' if hour < 12 else 'Good afternoon' if hour < 18 else 'Good evening'
    projects = {t.list.project_id for t in open_tasks if t.list.project_id}
    summary = 'Nothing assigned to you right now.'
    if open_tasks:
        where = f' across {len(projects)} project{"s" if len(projects) != 1 else ""}' if projects else ''
        summary = f'{len(open_tasks)} open task{"s" if len(open_tasks) != 1 else ""}{where}.'
        if overdue:
            summary += ' One is overdue.' if len(overdue) == 1 else f' {len(overdue)} are overdue.'

    from pagers.models import Pager
    return render(request, 'tasks/my_tasks.html', {
        'greeting': greeting, 'summary': summary, 'by': by, 'groups': groups,
        'overdue': len(overdue), 'due_today': len(due_today), 'later': later,
        'done': len(done), 'total': len(done) + len(open_tasks),
        'my_pagers': Pager.objects.filter(follow='person', follow_user=user),
        'shared_lists': [] if open_tasks or is_organizer(user) else visible_lists(user)[:8],
    })


# ---------- Projects ----------

def _project_rows(projects, user):
    """Each project with its list count and how far along it is."""
    projects = list(projects)
    lists = List.objects.visible_to(user).filter(project__in=projects)
    counts = dict(lists.values_list('project').annotate(n=Count('id')))
    rows = Task.objects.filter(list__in=lists, parent__isnull=True).values('list__project').annotate(
        total=Count('id'), done=Count('id', filter=Q(completed=True)))
    done = {row['list__project']: (row['done'], row['total']) for row in rows}
    for project in projects:
        project.list_count = counts.get(project.pk, 0)
        project.done, project.total = done.get(project.pk, (0, 0))
    return projects


def _list_rows(lists):
    lists = list(lists.annotate(people=Count('users', distinct=True)))
    done = progress(lists)
    for task_list in lists:
        task_list.done, task_list.total = done.get(task_list.pk, (0, 0))
        task_list.next_due = Task.objects.filter(list=task_list, completed=False, due_at__isnull=False).order_by('due_at').first()
    return lists


@login_required
def projects(request):
    user = request.user
    query = request.GET.get('q', '').strip()
    source = request.GET.get('source', '')
    archived = request.GET.get('show') == 'archived'

    all_projects = Project.objects.visible_to(user)
    all_lists = List.objects.visible_to(user).filter(project__isnull=True)
    sources = sorted({s for s in list(all_projects.values_list('source', flat=True)) + list(all_lists.values_list('source', flat=True)) if s})

    project_set = all_projects.filter(archived_at__isnull=not archived)
    list_set = all_lists.filter(archived_at__isnull=not archived)
    if source:
        wanted = '' if source == 'here' else source
        project_set, list_set = project_set.filter(source=wanted), list_set.filter(source=wanted)
    found_tasks = []
    if query:
        inner = List.objects.visible_to(user).filter(name__icontains=query, project__isnull=False).values('project')
        project_set = project_set.filter(Q(name__icontains=query) | Q(pk__in=inner))
        list_set = list_set.filter(name__icontains=query)
        found_tasks = with_counts(Task.objects.filter(list__in=visible_lists(user), title__icontains=query)).order_by('completed', 'due_at')[:20]
    if archived:
        project_set, list_set = project_set.order_by('-archived_at'), list_set.order_by('-archived_at')

    recent = [] if archived or query else list(all_projects.filter(archived_at__isnull=False).order_by('-archived_at')[:3])
    from .models import Organization
    return render(request, 'tasks/projects.html', {
        'query': query, 'source': source, 'sources': sources, 'archived': archived,
        'projects': _project_rows(project_set, user), 'lists': _list_rows(list_set), 'found_tasks': found_tasks,
        'active_count': all_projects.filter(archived_at__isnull=True).count() + all_lists.filter(archived_at__isnull=True).count(),
        'archived_count': all_projects.filter(archived_at__isnull=False).count() + all_lists.filter(archived_at__isnull=False).count(),
        'recent': recent, 'archive_days': Organization.get().archive_after_days,
    })


@login_required
@require_POST
def project_new(request):
    require_organizer(request.user, 'create projects')
    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, 'Give the project a name.')
        return back(request, '/projects/')
    starts = parse_date(request.POST.get('starts_on'))
    ends = parse_date(request.POST.get('ends_on')) or starts
    project = Project.objects.create(
        name=name[:200], starts_on=starts, ends_on=ends, location=request.POST.get('location', '').strip()[:200],
        resets_nightly=bool(request.POST.get('resets_nightly')), created_by=request.user,
        schedule_note='Every day' if request.POST.get('resets_nightly') else '')
    project.log('created this project', display_name(request.user))
    return redirect('project-detail', pk=project.pk)


def get_project(request, pk):
    return get_object_or_404(Project.objects.visible_to(request.user), pk=pk)


@login_required
def project_detail(request, pk):
    project, user = get_project(request, pk), request.user
    lists = List.objects.visible_to(user).filter(project=project)
    if not project.is_archived:
        lists = lists.filter(archived_at__isnull=True)
    lists = list(lists.annotate(people=Count('users', distinct=True), section_count=Count('sections', distinct=True)).prefetch_related('users'))
    done = progress(lists)
    now = timezone.now()
    from pagers.models import Pager
    pagers = [p for p in Pager.objects.select_related('follow_list', 'follow_section__list', 'follow_user', 'follow_project')
              if (p.follow == 'list' and p.follow_list in lists) or (p.follow == 'section' and p.follow_section and p.follow_section.list in lists)
              or (p.follow == 'person' and p.follow_project_id == project.pk)]
    totals = [0, 0, 0]  # done, total, overdue
    for task_list in lists:
        task_list.done, task_list.total = done.get(task_list.pk, (0, 0))
        open_tasks = Task.objects.filter(list=task_list, completed=False, parent__isnull=True)
        task_list.overdue = list(open_tasks.filter(due_at__lt=now).order_by('due_at')[:3])
        task_list.overdue_count = open_tasks.filter(due_at__lt=now).count()
        task_list.next = open_tasks.filter(due_at__gte=now).order_by('due_at').first()
        task_list.avatars = list(task_list.users.all()[:4])
        task_list.pager = next((p for p in pagers if p.follow_list_id == task_list.pk or (p.follow_section and p.follow_section.list_id == task_list.pk)), None)
        totals[0] += task_list.done
        totals[1] += task_list.total
        totals[2] += task_list.overdue_count
    member_ids = set(User.objects.filter(lists__in=lists).values_list('pk', flat=True))
    return render(request, 'tasks/project.html', {
        'project': project, 'lists': lists, 'done': totals[0], 'total': totals[1], 'overdue': totals[2],
        'people_count': len(member_ids), 'pagers': pagers if is_organizer(user) else [],
        'activity': project.activity.all()[:8], 'can_manage': is_organizer(user),
        'everyone': people() if is_organizer(user) else [], 'member_ids': member_ids, 'rail_current': f'p{project.pk}',
    })


@login_required
@require_POST
def project_action(request, pk, action):
    require_organizer(request.user, 'manage projects')
    project = get_project(request, pk)
    actor = display_name(request.user)
    if action == 'edit':
        name = request.POST.get('name', '').strip()
        if name:
            project.name = name[:200]
        project.starts_on = parse_date(request.POST.get('starts_on'))
        project.ends_on = parse_date(request.POST.get('ends_on')) or project.starts_on
        project.location = request.POST.get('location', '').strip()[:200]
        project.resets_nightly = bool(request.POST.get('resets_nightly'))
        project.save()
        messages.success(request, 'Project saved.')
    elif action == 'archive':
        project.archive()
        messages.success(request, f'{project.name} is archived. You can restore it from Projects.')
        return redirect('projects')
    elif action == 'restore':
        project.restore()
        project.log('restored this project', actor)
        messages.success(request, f'{project.name} is back.')
        return redirect('project-detail', pk=project.pk)
    elif action == 'delete':
        name = project.name
        project.delete()
        messages.success(request, f'{name} was deleted.')
        return redirect('projects')
    elif action == 'share':
        chosen = people(request.POST.getlist('users'))
        for task_list in project.lists.filter(archived_at__isnull=True):
            for person in chosen:
                task_list.add_member(person, admin=None)
        if chosen:
            project.log(f'shared every list with {", ".join(display_name(p) for p in chosen)}', actor)
            messages.success(request, f'Shared every list in {project.name} with {len(chosen)} {"person" if len(chosen) == 1 else "people"}.')
    else:
        raise Http404
    return back(request, f'/projects/{project.pk}/')


# ---------- Lists ----------

@login_required
@require_POST
def list_new(request):
    user = request.user
    name = request.POST.get('name', '').strip()
    if not name:
        messages.error(request, 'Give the list a name.')
        return back(request)
    project = None
    if request.POST.get('project'):
        require_organizer(user, 'add lists to a project')
        project = get_object_or_404(Project.objects.active(), pk=request.POST['project'])
    sections = []
    if request.POST.get('use_sections'):
        template = SectionTemplate.objects.filter(pk=request.POST.get('template') or 0).first()
        sections = template.sections if template else []
    task_list = List.objects.create(
        name=name[:200], project=project, created_by=user, kind='planning' if request.POST.get('use_sections') else 'list',
        position=project.lists.count() if project else 0)
    task_list.add_member(user, admin=True)
    for person in people(request.POST.getlist('users')):
        task_list.add_member(person, admin=None)
    task_list.add_sections(sections)
    task_list.log(f'made the list "{task_list.name}"', display_name(user))
    if request.POST.get('pager') and is_organizer(user):
        from pagers.models import Pager
        spare = next((p for p in Pager.objects.all() if not p.is_following), None)
        if spare:
            spare.follow, spare.follow_list = 'list', task_list
            spare.save()
            messages.success(request, f'{spare.name} now follows {task_list.name}.')
        else:
            messages.info(request, 'Every pager is already following something. Pick one on the Pagers page to follow this list.')
    return redirect('list-detail', pk=task_list.pk)


@login_required
def list_detail(request, pk):
    task_list, user = get_list(request, pk, archived=True), request.user
    show = request.GET.get('show', 'all')
    tasks = with_counts(task_list.tasks.filter(parent__isnull=True))
    counts = tasks.aggregate(total=Count('id', distinct=True), done=Count('id', filter=Q(completed=True), distinct=True))
    if show == 'open':
        tasks = tasks.filter(completed=False)
    elif show == 'done':
        tasks = tasks.filter(completed=True)
    tasks = list(tasks.order_by('completed', 'position', 'created_at', 'id'))
    sections = list(task_list.sections.all())
    all_counts = {row['section']: (row['done'], row['total']) for row in task_list.tasks.filter(parent__isnull=True).values('section').annotate(
        total=Count('id'), done=Count('id', filter=Q(completed=True)))}
    groups = []
    loose = [t for t in tasks if t.section_id is None]
    if loose or not sections:
        groups.append({'section': None, 'tasks': loose, 'count': all_counts.get(None, (0, 0))})
    for section in sections:
        groups.append({'section': section, 'tasks': [t for t in tasks if t.section_id == section.pk], 'count': all_counts.get(section.pk, (0, 0))})

    siblings = []
    if task_list.project:
        siblings = list(List.objects.visible_to(user).filter(project=task_list.project, archived_at__isnull=True))
        done = progress(siblings)
        for sibling in siblings:
            sibling.done, sibling.total = done.get(sibling.pk, (0, 0))
    members = list(task_list.users.order_by('first_name', 'last_name', 'username'))
    admin_ids = set(task_list.admins.values_list('pk', flat=True))
    can_edit = task_list.is_admin(user) and not task_list.is_archived
    return render(request, 'tasks/list.html', {
        'list': task_list, 'project': task_list.project, 'groups': groups, 'sections': sections, 'show': show,
        'done': counts['done'], 'total': counts['total'], 'siblings': siblings,
        'position': next((i + 1 for i, s in enumerate(siblings) if s.pk == task_list.pk), 0),
        'members': members, 'admin_ids': admin_ids, 'member_ids': {m.pk for m in members},
        'can_edit': can_edit, 'everyone': people() if can_edit else [],
        'pagers': list(task_list.pagers.all()) if is_organizer(user) else [],
        'other_lists': visible_lists(user).exclude(pk=task_list.pk) if can_edit else [],
        'move_projects': Project.objects.active() if is_organizer(user) else [],
        'rail_current': f'p{task_list.project_id}' if task_list.project_id else f'l{task_list.pk}',
    })


@login_required
@require_POST
def list_action(request, pk, action):
    task_list, user = get_list(request, pk, archived=True), request.user
    require_admin(user, task_list, 'manage this list')
    actor = display_name(user)
    home = f'/projects/{task_list.project_id}/' if task_list.project_id else '/projects/'
    if action == 'edit':
        name = request.POST.get('name', '').strip()
        if name:
            task_list.name = name[:200]
        if 'project' in request.POST and is_organizer(user):
            task_list.project = Project.objects.active().filter(pk=request.POST['project'] or 0).first()
        task_list.save()
        messages.success(request, 'List saved.')
    elif action == 'section':
        name = request.POST.get('name', '').strip()
        if name:
            task_list.add_sections([name])
            if task_list.kind == 'list':
                task_list.kind = 'planning'
                task_list.save(update_fields=['kind'])
    elif action == 'share':
        chosen = set(people(request.POST.getlist('users')))
        admins = set(request.POST.getlist('admins'))
        for member in task_list.users.all():
            if member not in chosen and member != user:
                task_list.remove_member(member)
        for person in chosen:
            task_list.add_member(person, admin=str(person.pk) in admins)
        task_list.log(f'changed who "{task_list.name}" is shared with', actor)
        messages.success(request, f'{task_list.name} is shared with {task_list.users.count()} {"person" if task_list.users.count() == 1 else "people"}.')
    elif action == 'merge':
        other = get_object_or_404(visible_lists(user), pk=request.POST.get('other') or 0)
        require_admin(user, other, 'merge it into another list')
        task_list.merge(other)
        messages.success(request, f'Merged. The list is now called "{task_list.name}".')
    elif action == 'page':
        from pagers.models import Pager, PagerNotice
        pagers = [p for p in Pager.objects.all() if p.follow in ('list', 'section') and (
            p.follow_list_id == task_list.pk or (p.follow_section and p.follow_section.list_id == task_list.pk))]
        if not pagers:
            messages.info(request, 'No pager follows this list yet. Set one up on the Pagers page.')
        else:
            open_tasks = task_list.tasks.filter(completed=False, parent__isnull=True)
            PagerNotice.objects.filter(pager__in=pagers, task__in=open_tasks, kind='new').delete()
            open_tasks.update(paged_at=timezone.now())
            task_list.log(f'sent "{task_list.name}" to {", ".join(p.name for p in pagers)}', actor)
            messages.success(request, f'Sent to {", ".join(p.name for p in pagers)}.')
    elif action == 'archive':
        task_list.archived_at = timezone.now()
        task_list.save(update_fields=['archived_at'])
        messages.success(request, f'{task_list.name} is archived.')
        return redirect(home)
    elif action == 'restore':
        task_list.archived_at = None
        task_list.last_activity_at = timezone.now()
        task_list.save(update_fields=['archived_at', 'last_activity_at'])
        messages.success(request, f'{task_list.name} is back.')
        return redirect('list-detail', pk=task_list.pk)
    elif action == 'delete':
        name = task_list.name
        task_list.delete()
        messages.success(request, f'{name} was deleted.')
        return redirect(home)
    else:
        raise Http404
    return back(request, f'/lists/{task_list.pk}/')


@login_required
@require_POST
def section_action(request, pk, action):
    section = get_object_or_404(Section.objects.select_related('list'), pk=pk, list__in=List.objects.visible_to(request.user))
    require_admin(request.user, section.list, 'change sections')
    if action == 'rename':
        name = request.POST.get('name', '').strip()
        if name:
            section.name = name[:120]
            section.save(update_fields=['name'])
    elif action == 'delete':
        section.delete()  # its tasks stay in the list, without a section
        messages.success(request, f'Removed the section "{section.name}". Its tasks are still in the list.')
    else:
        raise Http404
    return back(request, f'/lists/{section.list_id}/')


# ---------- Tasks ----------

@login_required
@require_POST
def task_new(request, pk):
    task_list, user = get_list(request, pk), request.user
    require_admin(user, task_list, 'add tasks')
    title = request.POST.get('title', '').strip()
    if not title:
        return back(request, f'/lists/{task_list.pk}/')
    section = task_list.sections.filter(pk=request.POST.get('section') or 0).first()
    assignee = task_list.users.filter(pk=request.POST.get('assignee') or 0).first()
    if request.POST.get('assignee') and assignee is None and is_organizer(user):
        assignee = people([request.POST['assignee']]).first()
        if assignee:
            task_list.add_member(assignee, admin=None)
    due_at, all_day = parse_due(request.POST.get('due_date', ''), request.POST.get('due_time', ''))
    last = task_list.tasks.filter(parent__isnull=True).order_by('-position').first()
    task = Task.objects.create(
        list=task_list, section=section, title=title[:200], description=request.POST.get('description', '').strip(),
        assignee=assignee, due_at=due_at, all_day=all_day, tag=request.POST.get('tag', '').strip()[:60],
        created_by=user, position=(last.position + 1) if last else 0)
    task_list.log(f'added "{task.title}"' + (f' to {section.name}' if section else ''), display_name(user))
    return back(request, f'/lists/{task_list.pk}/')


@login_required
def task_detail(request, pk):
    task, user = get_task(request, pk), request.user
    task_list = task.list
    top = task
    while top.parent_id:
        top = top.parent
    neighbours = with_counts(task_list.tasks.filter(parent__isnull=True, section=top.section)).order_by('completed', 'position', 'created_at', 'id')
    subtasks = list(task.subtasks.select_related('assignee'))
    can_edit = task_list.is_admin(user) and not task_list.is_archived
    from pagers.models import Pager
    return render(request, 'tasks/task.html', {
        'task': task, 'list': task_list, 'project': task_list.project, 'top': top, 'neighbours': neighbours,
        'subtasks': subtasks, 'sub_done': sum(1 for s in subtasks if s.completed),
        'comments': task.comments.select_related('author'), 'can_edit': can_edit,
        'members': task_list.users.order_by('first_name', 'last_name', 'username'), 'sections': task_list.sections.all(),
        'due_date': timezone.localtime(task.due_at).strftime('%Y-%m-%d') if task.due_at else '',
        'due_time': timezone.localtime(task.due_at).strftime('%H:%M') if task.due_at and not task.all_day else '',
        'pagers': [p for p in Pager.objects.all() if p.covers(task)],
        'other_lists': visible_lists(user).exclude(pk=task_list.pk) if can_edit else [],
        'rail_current': f'p{task_list.project_id}' if task_list.project_id else f'l{task_list.pk}',
    })


@login_required
@require_POST
def task_action(request, pk, action):
    task, user = get_task(request, pk), request.user
    task_list, actor = task.list, display_name(user)
    here = f'/tasks/{task.pk}/'
    if task_list.is_archived:
        raise NotAllowed('This list is archived. Restore it to change its tasks.')
    if action == 'toggle':
        services.set_completed(task, not task.completed, actor)
    elif action == 'take':
        new = None if task.assignee_id == user.pk else user
        check_task_update(user, task, {'assignee': new})
        if new and not task_list.users.filter(pk=user.pk).exists():
            task_list.add_member(user, admin=None)
        task.assignee = new
        task.save(update_fields=['assignee'])
    elif action == 'update':
        post, changes = request.POST, {}
        if 'title' in post and post['title'].strip():
            changes['title'] = ' '.join(post['title'].split())[:200]
        if 'description' in post:
            changes['description'] = post['description'].strip()
        if 'tag' in post:
            changes['tag'] = post['tag'].strip()[:60]
        if 'assignee' in post:
            changes['assignee'] = task_list.users.filter(pk=post['assignee'] or 0).first()
        if 'section' in post:
            changes['section'] = task_list.sections.filter(pk=post['section'] or 0).first()
        if 'due_date' in post:
            changes['due_at'], changes['all_day'] = parse_due(post['due_date'], post.get('due_time', ''))
        check_task_update(user, task, changes)
        if 'assignee' in changes and changes['assignee'] != task.assignee and changes['assignee']:
            task_list.log(f'assigned "{task.title}" to {display_name(changes["assignee"])}', actor)
        for name, value in changes.items():
            setattr(task, name, value)
        task.save()
        if 'list' in post and post['list']:
            require_admin(user, task_list, 'move tasks')
            target = get_object_or_404(visible_lists(user), pk=post['list'])
            require_admin(user, target, 'add tasks')
            task.move_to(target)
            messages.success(request, f'Moved to {target.name}.')
    elif action == 'subtask':
        require_admin(user, task_list, 'add subtasks')
        title = request.POST.get('title', '').strip()
        if title:
            Task.objects.create(list=task_list, section=task.section, parent=task, title=title[:200], created_by=user,
                                position=task.subtasks.count())
    elif action == 'comment':
        body = request.POST.get('body', '').strip()
        if body:
            Comment.objects.create(task=task, author=user, body=body)
            task_list.log(f'commented on "{task.title}"', actor)
    elif action == 'page':
        require_admin(user, task_list, 'send tasks to a pager')
        pagers = services.send_to_pager(task, actor)
        if pagers:
            messages.success(request, f'Sent to {", ".join(p.name for p in pagers)}.')
        else:
            messages.info(request, 'No pager follows this task yet. Set one up on the Pagers page.')
    elif action == 'delete':
        require_admin(user, task_list, 'delete tasks')
        parent = task.parent_id
        task.delete()
        return redirect(f'/tasks/{parent}/' if parent else f'/lists/{task_list.pk}/')
    else:
        raise Http404
    return back(request, here)
