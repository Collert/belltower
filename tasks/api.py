from django.contrib.auth import get_user_model
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from .models import Comment, List, Project, Section, Task, display_name
from .permissions import app_may, require_admin, require_organizer
from .serializers import (
    CommentSerializer, ListSerializer, MemberSerializer, ProjectSerializer, SectionSerializer, TaskSerializer,
    UserSerializer,
)
from .services import actor_name, send_to_pager


def _flag(value):
    return value.lower() in ('1', 'true', 'yes')


def _id_param(params, name):
    if not params[name].isdigit():
        raise ValidationError({name: f'Expected a {name} id.'})
    return int(params[name])


class UserViewSet(viewsets.ReadOnlyModelViewSet):
    """Active users, so apps can offer people to share lists with. `?search=` filters by username."""

    serializer_class = UserSerializer
    lookup_field = 'username'

    def get_queryset(self):
        queryset = get_user_model().objects.filter(is_active=True).order_by('username')
        search = self.request.query_params.get('search', '').strip()
        return queryset.filter(username__icontains=search) if search else queryset


class ProjectViewSet(viewsets.ModelViewSet):
    """Projects group every list for one event or job. Admins and planners make and change
    them; everyone else sees the projects that hold a list shared with them.

    Creating one can make its lists in the same call: `lists` is an array of lists, each
    with `name` and optionally `kind` (`planning`, `role`, `list`), `sections` (names),
    `users`, `admins`, `source_label` and `source_url`.

    `?archived=true` lists archived projects instead of active ones (`all` for both).
    `POST /api/projects/<id>/archive/` and `/restore/` archive and bring back a project
    with its lists.
    """

    serializer_class = ProjectSerializer

    def get_queryset(self):
        queryset = Project.objects.visible_to(self.request.user).prefetch_related('lists__tasks', 'lists__users')
        if self.action == 'list':
            archived = self.request.query_params.get('archived', 'false')
            if archived != 'all':
                queryset = queryset.filter(archived_at__isnull=not _flag(archived))
        return queryset

    def perform_destroy(self, instance):
        require_organizer(self.request.user, 'delete projects')
        instance.delete()

    @action(detail=True, methods=['post'])
    def archive(self, request, pk=None):
        project = self.get_object()
        require_organizer(request.user, 'archive projects')
        app_may(request, 'archive')
        if not project.is_archived:
            project.archive()
            project.log('archived the project', actor_name(request))
        return Response(self.get_serializer(self.get_queryset().get(pk=project.pk)).data)

    @action(detail=True, methods=['post'])
    def restore(self, request, pk=None):
        project = self.get_object()
        require_organizer(request.user, 'restore projects')
        app_may(request, 'archive')
        if project.is_archived:
            project.restore()
            project.log('restored the project', actor_name(request))
        return Response(self.get_serializer(self.get_queryset().get(pk=project.pk)).data)


class ListViewSet(viewsets.ModelViewSet):
    """Lists you can see: the ones shared with you (all of them for admins and planners).
    Changing or deleting a list, and managing its members, is for its admins.

    Filters: `?project=<id>`, `?project=none` (lists on their own), `?archived=true|all`.

    `GET` / `POST /api/lists/<id>/tasks/` reads the list's tasks or adds one.

    `POST /api/lists/<id>/members/` with `email` (or `username`) and `admin` adds someone or
    changes their role (leave `admin` out to add without changing an existing member's role);
    `DELETE /api/lists/<id>/members/<username>/` removes them. Both return the updated list.
    An email no account uses gives 404.

    `POST /api/lists/<id>/merge/` with `list` (another list's id, and optionally `name`)
    moves that list's tasks, sections, members and admins into this one, names it
    "This & Other", deletes the other list and returns the merged one.
    """

    serializer_class = ListSerializer

    def get_queryset(self):
        queryset = List.objects.visible_to(self.request.user).prefetch_related('users', 'admins', 'sections', 'tasks')
        params = self.request.query_params
        if self.action == 'list':
            archived = params.get('archived', 'false')
            if archived != 'all':
                queryset = queryset.filter(archived_at__isnull=not _flag(archived))
            if params.get('project') == 'none':
                queryset = queryset.filter(project__isnull=True)
            elif 'project' in params:
                queryset = queryset.filter(project_id=_id_param(params, 'project'))
        return queryset

    def perform_destroy(self, instance):
        require_admin(self.request.user, instance, 'delete the list')
        instance.delete()

    def _list_response(self, task_list):
        task_list = self.get_queryset().get(pk=task_list.pk)  # fresh prefetch
        return Response(self.get_serializer(task_list).data)

    @action(detail=True, methods=['get', 'post'])
    def tasks(self, request, pk=None):
        task_list = self.get_object()
        if request.method == 'POST':
            serializer = TaskSerializer(data={**request.data, 'list': task_list.pk}, context=self.get_serializer_context())
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        tasks = task_list.tasks.select_related('assignee', 'created_by').prefetch_related('subtasks')
        return Response(TaskSerializer(tasks, many=True, context=self.get_serializer_context()).data)

    @action(detail=True, methods=['post'])
    def members(self, request, pk=None):
        task_list = self.get_object()
        require_admin(request.user, task_list, 'manage members')
        app_may(request, 'people')
        serializer = MemberSerializer(data=request.data)
        if not serializer.is_valid():
            no_user = any(getattr(e, 'code', '') == 'no_user' for errors in serializer.errors.values() for e in errors)
            return Response(serializer.errors, status=status.HTTP_404_NOT_FOUND if no_user else status.HTTP_400_BAD_REQUEST)
        user, admin = serializer.validated_data['user'], serializer.validated_data['admin']
        if user == request.user and admin is False and task_list.admins.filter(pk=user.pk).exists():
            raise ValidationError("You can't remove your own admin role.")
        is_new = not task_list.users.filter(pk=user.pk).exists()
        task_list.add_member(user, admin=admin)
        if is_new:
            task_list.log(f'added {display_name(user)} to {task_list.name}', actor_name(request))
        return self._list_response(task_list)

    @action(detail=True, methods=['post'])
    def merge(self, request, pk=None):
        task_list = self.get_object()
        other_id = str(request.data.get('list', ''))
        if not other_id.isdigit() or int(other_id) == task_list.pk:
            raise ValidationError({'list': 'Give the id of another list to merge into this one.'})
        other = get_object_or_404(self.get_queryset(), pk=other_id)
        require_admin(request.user, task_list, 'merge lists')
        require_admin(request.user, other, 'merge lists')
        task_list.merge(other, name=(request.data.get('name') or '').strip() or None)
        return self._list_response(task_list)

    @action(detail=True, methods=['delete'], url_path=r'members/(?P<username>[^/]+)')
    def remove_member(self, request, pk=None, username=None):
        task_list = self.get_object()
        require_admin(request.user, task_list, 'manage members')
        app_may(request, 'people')
        user = get_object_or_404(task_list.users, username=username)
        if user == request.user:
            raise ValidationError("You can't remove yourself from a list you manage.")
        task_list.remove_member(user)
        return self._list_response(task_list)


class SectionViewSet(viewsets.ModelViewSet):
    """Sections: optional stages inside a list. `?list=<id>` filters. Deleting a section
    keeps its tasks, which leave the section."""

    serializer_class = SectionSerializer

    def get_queryset(self):
        queryset = Section.objects.filter(list__in=List.objects.visible_to(self.request.user))
        params = self.request.query_params
        return queryset.filter(list_id=_id_param(params, 'list')) if 'list' in params else queryset

    def perform_destroy(self, instance):
        require_admin(self.request.user, instance.list, 'delete sections')
        instance.delete()


class TaskViewSet(viewsets.ModelViewSet):
    """Tasks in lists you can see. Admins of a list add, edit and delete its tasks;
    members can complete tasks and take them on (`assignee` = themselves).

    Filters: `?list=<id>`, `?project=<id>`, `?section=<id>`, `?completed=true|false`,
    `?active=true` (not completed, in lists that aren't archived), `?overdue=true`,
    `?since=<ISO datetime>` (created after; lets devices poll for new tasks),
    `?assignee=<username>|me|none`.

    `GET` / `POST /api/tasks/<id>/comments/` reads the comments or adds one (`body`).
    `POST /api/tasks/<id>/page/` sends the task to the pagers that follow where it is.
    """

    serializer_class = TaskSerializer

    def get_queryset(self):
        queryset = Task.objects.visible_to(self.request.user).select_related('assignee', 'created_by').prefetch_related('subtasks')
        params = self.request.query_params
        if 'list' in params:
            queryset = queryset.filter(list_id=_id_param(params, 'list'))
        if 'project' in params:
            queryset = queryset.filter(list__project_id=_id_param(params, 'project'))
        if 'section' in params:
            queryset = queryset.filter(section_id=_id_param(params, 'section'))
        if 'completed' in params:
            queryset = queryset.filter(completed=_flag(params['completed']))
        if _flag(params.get('active', '')):
            queryset = queryset.active().filter(Q(list__project__isnull=True) | Q(list__project__archived_at__isnull=True))
        if _flag(params.get('overdue', '')):
            queryset = queryset.overdue()
        if 'since' in params:
            since = parse_datetime(params['since'])
            if since is None:
                raise ValidationError({'since': 'Expected an ISO 8601 datetime.'})
            queryset = queryset.filter(created_at__gt=since)
        if 'assignee' in params:
            assignee = params['assignee']
            if assignee == 'none':
                queryset = queryset.filter(assignee__isnull=True)
            elif assignee == 'me':
                queryset = queryset.filter(assignee=self.request.user)
            else:
                queryset = queryset.filter(assignee__username=assignee)
        return queryset

    def perform_destroy(self, instance):
        require_admin(self.request.user, instance.list, 'delete tasks')
        instance.delete()

    @action(detail=True, methods=['get', 'post'])
    def comments(self, request, pk=None):
        task = self.get_object()
        if request.method == 'POST':
            serializer = CommentSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(task=task, author=request.user)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        comments = Comment.objects.filter(task=task).select_related('author')
        return Response(CommentSerializer(comments, many=True).data)

    @action(detail=True, methods=['post'])
    def page(self, request, pk=None):
        task = self.get_object()
        pagers = send_to_pager(task, actor_name(request))
        return Response({'sent_to': [p.name for p in pagers], 'task': self.get_serializer(task).data})
