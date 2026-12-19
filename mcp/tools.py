"""Tools exposed to AI agents over MCP.

Each tool runs as the authenticated user and goes through the same serializers as the
REST API, so validation and the rules about who may do what are identical.
"""

from dataclasses import dataclass
from typing import Callable

from django.shortcuts import get_object_or_404

from tasks import services
from tasks.models import Comment, List, Project, Task, visible_lists
from tasks.permissions import check_task_update, require_admin, require_organizer
from tasks.serializers import CommentSerializer, ListSerializer, ProjectSerializer, SectionSerializer, TaskSerializer


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable

    def definition(self):
        return {'name': self.name, 'description': self.description, 'inputSchema': self.input_schema}


TOOLS = {}

ID = {'type': 'integer'}
DATE = {'type': ['string', 'null'], 'format': 'date', 'description': 'e.g. 2026-10-06'}
DATETIME = {'type': ['string', 'null'], 'format': 'date-time', 'description': 'ISO 8601, e.g. 2026-10-06T18:00:00Z'}


def tool(name, description, properties=None, required=()):
    def register(handler):
        schema = {'type': 'object', 'properties': properties or {}, 'required': list(required)}
        TOOLS[name] = Tool(name, description, schema, handler)
        return handler
    return register


def _lists(request):
    return List.objects.visible_to(request.user)


def _tasks(request):
    return Task.objects.visible_to(request.user)


def _projects(request):
    return Project.objects.visible_to(request.user)


def _context(request):
    return {'request': request}


def _save(serializer):
    serializer.is_valid(raise_exception=True)
    serializer.save()
    return serializer.data


# ---------- projects ----------

@tool('list_projects', 'List projects (each groups the lists for one event or job). Archived ones are left out unless asked for.',
      {'include_archived': {'type': 'boolean', 'default': False}})
def list_projects(request, include_archived=False):
    projects = _projects(request).prefetch_related('lists__users', 'lists__tasks')
    if not include_archived:
        projects = projects.active()
    return ProjectSerializer(projects, many=True, context=_context(request)).data


@tool(
    'create_project', 'Create a project. Only admins and planners can. Projects with an end date archive themselves a '
    'couple of days after it; resets_nightly is for daily checklists.',
    {
        'name': {'type': 'string'},
        'starts_on': DATE, 'ends_on': DATE,
        'location': {'type': 'string'},
        'resets_nightly': {'type': 'boolean', 'default': False},
    },
    required=['name'],
)
def create_project(request, name, starts_on=None, ends_on=None, location='', resets_nightly=False):
    data = {'name': name, 'starts_on': starts_on, 'ends_on': ends_on, 'location': location, 'resets_nightly': resets_nightly}
    return _save(ProjectSerializer(data=data, context=_context(request)))


@tool('archive_project', 'Archive a project and its lists now, or bring an archived one back with restore=true.',
      {'project_id': ID, 'restore': {'type': 'boolean', 'default': False}}, required=['project_id'])
def archive_project(request, project_id, restore=False):
    require_organizer(request.user, 'archive projects')
    project = get_object_or_404(_projects(request), pk=project_id)
    project.restore() if restore else project.archive()
    return ProjectSerializer(project, context=_context(request)).data


# ---------- lists ----------

@tool('list_lists', 'List the task lists you can see, with their sections and counts. Pass project_id for one project\'s lists.',
      {'project_id': ID})
def list_lists(request, project_id=None):
    lists = visible_lists(request.user)
    if project_id is not None:
        lists = lists.filter(project_id=project_id)
    return ListSerializer(lists, many=True, context=_context(request)).data


@tool(
    'create_list', 'Create a task list, on its own or inside a project (admins and planners only). You are added as '
    'a member automatically. Sections are optional stages inside the list.',
    {
        'name': {'type': 'string'},
        'project_id': ID,
        'sections': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Section names, in order.'},
        'users': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Usernames of other members.'},
    },
    required=['name'],
)
def create_list(request, name, project_id=None, sections=(), users=()):
    data = {'name': name, 'project': project_id, 'users': list(users)}
    if sections:
        data.update(sections=list(sections), kind='planning')
    return _save(ListSerializer(data=data, context=_context(request)))


@tool('rename_list', 'Rename a task list.', {'list_id': ID, 'name': {'type': 'string'}}, required=['list_id', 'name'])
def rename_list(request, list_id, name):
    task_list = get_object_or_404(_lists(request), pk=list_id)
    return _save(ListSerializer(task_list, data={'name': name}, partial=True, context=_context(request)))


@tool('add_section', 'Add a section (a stage such as "Day of") to a list.', {'list_id': ID, 'name': {'type': 'string'}},
      required=['list_id', 'name'])
def add_section(request, list_id, name):
    return _save(SectionSerializer(data={'list': list_id, 'name': name}, context=_context(request)))


@tool(
    'merge_lists', 'Merge one list into another: its tasks, sections, members and admins move over, the name becomes '
    '"Target & Source", and the source list is deleted. You must be an admin of both.',
    {'target_list_id': ID, 'source_list_id': ID}, required=['target_list_id', 'source_list_id'],
)
def merge_lists(request, target_list_id, source_list_id):
    target = get_object_or_404(_lists(request), pk=target_list_id)
    source = get_object_or_404(_lists(request).exclude(pk=target.pk), pk=source_list_id)
    require_admin(request.user, target, 'merge lists')
    require_admin(request.user, source, 'merge lists')
    target.merge(source)
    return ListSerializer(target, context=_context(request)).data


@tool('delete_list', 'Delete a task list and all of its tasks.', {'list_id': ID}, required=['list_id'])
def delete_list(request, list_id):
    task_list = get_object_or_404(_lists(request), pk=list_id)
    require_admin(request.user, task_list, 'delete the list')
    task_list.delete()
    return {'deleted': True}


# ---------- tasks ----------

@tool(
    'list_tasks', 'List tasks in lists that are not archived: in one list, one project, or everywhere you can see. '
    'By default only open tasks. mine=true keeps only tasks assigned to you; overdue=true only those past their due time.',
    {
        'list_id': ID, 'project_id': ID,
        'include_completed': {'type': 'boolean', 'default': False},
        'mine': {'type': 'boolean', 'default': False},
        'overdue': {'type': 'boolean', 'default': False},
    },
)
def list_tasks(request, list_id=None, project_id=None, include_completed=False, mine=False, overdue=False):
    tasks = _tasks(request).filter(list__in=visible_lists(request.user)).prefetch_related('subtasks')
    if list_id is not None:
        tasks = tasks.filter(list_id=list_id)
    if project_id is not None:
        tasks = tasks.filter(list__project_id=project_id)
    if not include_completed:
        tasks = tasks.filter(completed=False)
    if mine:
        tasks = tasks.filter(assignee=request.user)
    if overdue:
        tasks = tasks.overdue()
    return TaskSerializer(tasks, many=True, context=_context(request)).data


TASK_FIELDS = {
    'title': {'type': 'string'},
    'description': {'type': 'string', 'description': 'Notes.'},
    'due_at': DATETIME,
    'all_day': {'type': 'boolean', 'description': 'Due on that day rather than at that time.'},
    'section_id': {**ID, 'description': 'A section of the same list.'},
    'tag': {'type': 'string'},
    'assignee': {'type': ['string', 'null'], 'description': 'Username of the list member doing it; null to unassign.'},
}


def _task_data(fields):
    data = dict(fields)
    if 'section_id' in data:
        data['section'] = data.pop('section_id')
    return data


@tool(
    'create_task', 'Add a task to a list.',
    {'list_id': ID, **TASK_FIELDS, 'parent_id': {**ID, 'description': 'Make this a subtask of another task in the same list.'}},
    required=['list_id', 'title'],
)
def create_task(request, list_id, title, parent_id=None, **fields):
    unknown = fields.keys() - TASK_FIELDS.keys()
    if unknown:
        raise TypeError(f"unexpected argument(s): {', '.join(sorted(unknown))}")
    data = {'list': list_id, 'title': title, 'parent': parent_id, **_task_data(fields)}
    return _save(TaskSerializer(data=data, context=_context(request)))


@tool(
    'update_task', 'Change a task. Only the fields you pass are updated; pass due_at=null to clear it.',
    {'task_id': ID, **TASK_FIELDS, 'completed': {'type': 'boolean'}},
    required=['task_id'],
)
def update_task(request, task_id, **changes):
    unknown = changes.keys() - TASK_FIELDS.keys() - {'completed'}
    if unknown:
        raise TypeError(f"unexpected argument(s): {', '.join(sorted(unknown))}")
    task = get_object_or_404(_tasks(request), pk=task_id)
    return _save(TaskSerializer(task, data=_task_data(changes), partial=True, context=_context(request)))


@tool('complete_task', 'Mark a task as done.', {'task_id': ID}, required=['task_id'])
def complete_task(request, task_id):
    return update_task(request, task_id, completed=True)


@tool('take_task', 'Assign a task to yourself, or let go of it with release=true.',
      {'task_id': ID, 'release': {'type': 'boolean', 'default': False}}, required=['task_id'])
def take_task(request, task_id, release=False):
    task = get_object_or_404(_tasks(request), pk=task_id)
    assignee = None if release else request.user
    check_task_update(request.user, task, {'assignee': assignee})
    if assignee and not task.list.users.filter(pk=assignee.pk).exists():
        task.list.add_member(assignee, admin=None)
    task.assignee = assignee
    task.save(update_fields=['assignee'])
    return TaskSerializer(task, context=_context(request)).data


@tool(
    'move_task', 'Move a task (and its subtasks) to another list. You must be an admin of both lists.',
    {'task_id': ID, 'list_id': ID}, required=['task_id', 'list_id'],
)
def move_task(request, task_id, list_id):
    task = get_object_or_404(_tasks(request), pk=task_id)
    return _save(TaskSerializer(task, data={'list': list_id}, partial=True, context=_context(request)))


@tool('add_comment', 'Comment on a task.', {'task_id': ID, 'body': {'type': 'string'}}, required=['task_id', 'body'])
def add_comment(request, task_id, body):
    task = get_object_or_404(_tasks(request), pk=task_id)
    if not body.strip():
        raise TypeError('body is empty')
    comment = Comment.objects.create(task=task, author=request.user, body=body.strip())
    return CommentSerializer(comment).data


@tool('send_task_to_pager', 'Make the pagers that follow a task\'s list, section or assignee buzz for it now.',
      {'task_id': ID}, required=['task_id'])
def send_task_to_pager(request, task_id):
    task = get_object_or_404(_tasks(request), pk=task_id)
    require_admin(request.user, task.list, 'send tasks to a pager')
    pagers = services.send_to_pager(task, services.actor_name(request))
    return {'sent_to': [pager.name for pager in pagers]}


@tool('delete_task', 'Delete a task and its subtasks.', {'task_id': ID}, required=['task_id'])
def delete_task(request, task_id):
    task = get_object_or_404(_tasks(request), pk=task_id)
    require_admin(request.user, task.list, 'delete tasks')
    task.delete()
    return {'deleted': True}
