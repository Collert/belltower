from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import serializers

from .models import Comment, List, Project, Section, Task, display_name, is_organizer
from .permissions import app_may, check_task_update, require_admin, require_organizer
from .services import actor_name, set_completed, source_of


def _request(serializer):
    return serializer.context['request']


def _request_user(serializer):
    return _request(serializer).user


def _usernames(**kwargs):
    return serializers.SlugRelatedField(
        many=True, required=False, slug_field='username', queryset=get_user_model().objects.all(), **kwargs)


def _counts(tasks):
    """(done, total) of top-level tasks, from a prefetched or plain related manager."""
    top = [t for t in tasks.all() if t.parent_id is None]
    return sum(t.completed for t in top), len(top)


class SectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Section
        fields = ['id', 'list', 'name', 'position']

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            fields['list'].queryset = List.objects.visible_to(request.user)
        return fields

    def validate(self, attrs):
        task_list = attrs.get('list', getattr(self.instance, 'list', None))
        if self.instance is not None and task_list != self.instance.list:
            raise serializers.ValidationError({'list': "A section can't move to another list."})
        require_admin(_request_user(self), task_list, 'change sections')
        return attrs

    def create(self, validated_data):
        validated_data.setdefault('position', validated_data['list'].sections.count())
        return super().create(validated_data)


class TaskSerializer(serializers.ModelSerializer):
    subtasks = serializers.PrimaryKeyRelatedField(many=True, read_only=True)
    is_overdue = serializers.BooleanField(read_only=True)
    came_from = serializers.CharField(read_only=True)
    assignee = serializers.SlugRelatedField(
        slug_field='username', queryset=get_user_model().objects.all(), required=False, allow_null=True,
        help_text='Username of the member doing it. Members can only assign themselves.',
    )
    assignee_name = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = [
            'id', 'title', 'description', 'completed', 'completed_at', 'created_at', 'due_at', 'all_day',
            'is_overdue', 'list', 'section', 'parent', 'subtasks', 'position', 'tag', 'assignee',
            'assignee_name', 'source', 'came_from', 'paged_at',
        ]
        read_only_fields = ['completed_at', 'created_at', 'source', 'paged_at']

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            # Only allow attaching tasks to lists the user can see.
            fields['list'].queryset = List.objects.visible_to(request.user)
            fields['parent'].queryset = Task.objects.visible_to(request.user)
            fields['section'].queryset = Section.objects.filter(list__in=List.objects.visible_to(request.user))
        return fields

    def get_assignee_name(self, obj):
        return display_name(obj.assignee) if obj.assignee else ''

    def validate(self, attrs):
        task_list = attrs.get('list', getattr(self.instance, 'list', None))
        moving = self.instance is not None and task_list != self.instance.list
        # A task moved to another list leaves its parent and section behind unless new ones are given.
        parent = attrs.get('parent', None if moving else getattr(self.instance, 'parent', None))
        if parent is not None:
            if parent.list_id != task_list.id:
                raise serializers.ValidationError({'parent': 'Parent task must be in the same list.'})
            if self.instance is not None and parent.pk == self.instance.pk:
                raise serializers.ValidationError({'parent': 'A task cannot be its own parent.'})
        section = attrs.get('section', None if moving else getattr(self.instance, 'section', None))
        if section is not None and section.list_id != task_list.id:
            raise serializers.ValidationError({'section': 'The section must be in the same list.'})
        assignee = attrs.get('assignee')
        if assignee is not None and not task_list.users.filter(pk=assignee.pk).exists():
            raise serializers.ValidationError({'assignee': 'Tasks can only be assigned to members of the list.'})
        return attrs

    def create(self, validated_data):
        request = _request(self)
        task_list = validated_data['list']
        require_admin(request.user, task_list, 'add tasks')
        validated_data.update(created_by=request.user, source=source_of(request))
        if 'position' not in validated_data:
            siblings = task_list.tasks.filter(parent=validated_data.get('parent'))
            validated_data['position'] = siblings.count()
        task = super().create(validated_data)
        if task.parent_id:
            task.list.log(f'added a subtask to "{task.parent.title}"', actor_name(request))
        return task

    def update(self, instance, validated_data):
        request = _request(self)
        user = request.user
        new_list = validated_data.pop('list', instance.list)
        if new_list != instance.list:
            require_admin(user, instance.list, 'move tasks')
            require_admin(user, new_list, 'add tasks')
            instance.move_to(new_list)  # brings its subtasks along
        check_task_update(user, instance, validated_data)
        if 'completed' in validated_data:
            set_completed(instance, validated_data.pop('completed'), actor_name(request))
        return super().update(instance, validated_data)


class CommentSerializer(serializers.ModelSerializer):
    author = serializers.SlugRelatedField(slug_field='username', read_only=True)
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = ['id', 'task', 'author', 'author_name', 'body', 'created_at']
        read_only_fields = ['task']

    def get_author_name(self, obj):
        return display_name(obj.author) if obj.author else ''


class UserSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    class Meta:
        model = get_user_model()
        fields = ['username', 'name']

    def get_name(self, obj):
        return obj.get_full_name()


class ListSerializer(serializers.ModelSerializer):
    users = _usernames(help_text='Usernames of members. The creator is always added.')
    admins = _usernames(help_text='Usernames of members who can add, edit and assign tasks. They are added as members too.')
    members = serializers.SerializerMethodField(help_text='Everyone in the list, with their email and role.')
    is_admin = serializers.SerializerMethodField(help_text='Whether you can manage this list.')
    sections = serializers.ListField(
        child=serializers.CharField(max_length=120), required=False, write_only=True,
        help_text='Section names, in order. Only when creating; after that use /api/sections/.',
    )
    archived = serializers.BooleanField(source='is_archived', read_only=True)
    open_task_count = serializers.SerializerMethodField()
    task_count = serializers.SerializerMethodField()
    done_count = serializers.SerializerMethodField()
    url = serializers.SerializerMethodField(help_text='This list in the web UI.')

    class Meta:
        model = List
        fields = [
            'id', 'name', 'project', 'kind', 'position', 'sections', 'users', 'admins', 'members', 'is_admin',
            'source', 'source_label', 'source_url', 'persistent', 'archived', 'created_at',
            'open_task_count', 'task_count', 'done_count', 'url',
        ]
        read_only_fields = ['created_at', 'source']

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            if 'project' in fields:
                fields['project'].queryset = Project.objects.visible_to(request.user)
        return fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['sections'] = [{'id': s.pk, 'name': s.name, 'position': s.position} for s in instance.sections.all()]
        return data

    def get_members(self, obj):
        admin_ids = {u.pk for u in obj.admins.all()}
        return [
            {'username': u.get_username(), 'name': u.get_full_name(), 'email': u.email, 'admin': u.pk in admin_ids}
            for u in obj.users.all()
        ]

    def get_is_admin(self, obj):
        user = _request_user(self)
        return is_organizer(user) or any(u.pk == user.pk for u in obj.admins.all())

    def get_open_task_count(self, obj):
        return sum(not t.completed for t in obj.tasks.all())

    def get_task_count(self, obj):
        return _counts(obj.tasks)[1]

    def get_done_count(self, obj):
        return _counts(obj.tasks)[0]

    def get_url(self, obj):
        return _request(self).build_absolute_uri(reverse('list-detail', args=[obj.pk]))

    def create(self, validated_data):
        request = _request(self)
        app_may(request, 'create')
        if validated_data.get('project') is not None:
            require_organizer(request.user, 'add lists to a project')
        admins = validated_data.pop('admins', [])
        sections = validated_data.pop('sections', [])
        validated_data.update(created_by=request.user, source=source_of(request))
        if sections and 'kind' not in validated_data:
            validated_data['kind'] = 'planning'
        if 'position' not in validated_data and validated_data.get('project'):
            validated_data['position'] = validated_data['project'].lists.count()
        task_list = super().create(validated_data)
        task_list.users.add(request.user, *admins)
        task_list.admins.add(request.user, *admins)
        task_list.add_sections(sections)
        if task_list.project_id is None:
            task_list.log(f'made the list "{task_list.name}"', actor_name(request))
        return task_list

    def update(self, instance, validated_data):
        user = _request_user(self)
        require_admin(user, instance, 'change the list')
        validated_data.pop('sections', None)
        if validated_data.get('project', instance.project) != instance.project:
            require_organizer(user, 'move a list between projects')
        admins = validated_data.pop('admins', None)
        task_list = super().update(instance, validated_data)
        if admins is not None:
            task_list.admins.set(admins)
        # Admins are always members; anyone no longer a member drops their admin role.
        task_list.users.add(*task_list.admins.all())
        task_list.admins.remove(*task_list.admins.exclude(pk__in=task_list.users.all()))
        task_list.tasks.exclude(assignee__isnull=True).exclude(assignee__in=task_list.users.all()).update(assignee=None)
        return task_list


class ProjectListSerializer(ListSerializer):
    """A list given inside a new project: the project is implied."""

    class Meta(ListSerializer.Meta):
        fields = [f for f in ListSerializer.Meta.fields if f != 'project']


class ProjectSerializer(serializers.ModelSerializer):
    lists = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True,
        help_text='Only when creating: lists to make inside the project, each like a POST to /api/lists/ '
                  '(name, kind, sections, users, admins, source_label, source_url).',
    )
    archived = serializers.BooleanField(source='is_archived', read_only=True)
    archives_on = serializers.DateField(read_only=True)
    task_count = serializers.SerializerMethodField()
    done_count = serializers.SerializerMethodField()
    url = serializers.SerializerMethodField(help_text='This project in the web UI.')

    class Meta:
        model = Project
        fields = [
            'id', 'name', 'starts_on', 'ends_on', 'location', 'schedule_note', 'resets_nightly',
            'source', 'source_label', 'source_url', 'archived', 'archived_at', 'archives_on',
            'created_at', 'lists', 'task_count', 'done_count', 'url',
        ]
        read_only_fields = ['created_at', 'source', 'archived_at']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        lists = instance.lists.all()
        user = _request_user(self)
        if not is_organizer(user):
            lists = [lst for lst in lists if any(u.pk == user.pk for u in lst.users.all())]
        data['lists'] = [{'id': lst.pk, 'name': lst.name, 'kind': lst.kind} for lst in lists]
        return data

    def _tasks(self, obj):
        return [t for lst in obj.lists.all() for t in lst.tasks.all() if t.parent_id is None]

    def get_task_count(self, obj):
        return len(self._tasks(obj))

    def get_done_count(self, obj):
        return sum(t.completed for t in self._tasks(obj))

    def get_url(self, obj):
        return _request(self).build_absolute_uri(reverse('project-detail', args=[obj.pk]))

    def validate(self, attrs):
        starts = attrs.get('starts_on', getattr(self.instance, 'starts_on', None))
        ends = attrs.get('ends_on', getattr(self.instance, 'ends_on', None))
        if starts and ends and ends < starts:
            raise serializers.ValidationError({'ends_on': "A project can't end before it starts."})
        return attrs

    def create(self, validated_data):
        request = _request(self)
        require_organizer(request.user, 'make projects')
        app_may(request, 'create')
        if validated_data.get('resets_nightly'):
            app_may(request, 'reset')
        lists = validated_data.pop('lists', [])
        nested = [ProjectListSerializer(data=item, context=self.context) for item in lists]
        errors = [s.errors if not s.is_valid() else {} for s in nested]
        if any(errors):
            raise serializers.ValidationError({'lists': errors})
        validated_data.update(created_by=request.user, source=source_of(request))
        project = super().create(validated_data)
        for position, serializer in enumerate(nested):
            serializer.save(project=project, position=position)
        actor = actor_name(request)
        project.log(f'created {len(nested)} list{"" if len(nested) == 1 else "s"} for the event' if nested else 'made this project', actor)
        return project

    def update(self, instance, validated_data):
        request = _request(self)
        require_organizer(request.user, 'change projects')
        validated_data.pop('lists', None)
        if validated_data.get('resets_nightly') and not instance.resets_nightly:
            app_may(request, 'reset')
        return super().update(instance, validated_data)


class MemberSerializer(serializers.Serializer):
    """Add someone to a list (or change their role) by email or username."""

    email = serializers.EmailField(required=False)
    username = serializers.CharField(required=False)
    # Omitted: a new member joins as a plain member and an existing one keeps their role.
    admin = serializers.BooleanField(required=False, allow_null=True, default=None)

    def validate(self, attrs):
        users = get_user_model().objects.filter(is_active=True)
        if attrs.get('email'):
            matches = list(users.filter(email__iexact=attrs['email'])[:2])
            if len(matches) > 1:
                raise serializers.ValidationError({'email': 'More than one Bell Tower account uses that email.'})
        elif attrs.get('username'):
            matches = list(users.filter(username=attrs['username']))
        else:
            raise serializers.ValidationError('Give an email or a username.')
        if not matches:
            raise serializers.ValidationError({'email' if attrs.get('email') else 'username': 'No Bell Tower account matches.'}, code='no_user')
        attrs['user'] = matches[0]
        return attrs
