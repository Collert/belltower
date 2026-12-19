from django.contrib import admin

from .models import List, Organization, Project, Section, SectionTemplate, Task


class TaskInline(admin.TabularInline):
    model = Task
    fields = ['title', 'completed', 'due_at', 'section', 'parent']
    extra = 0


class SectionInline(admin.TabularInline):
    model = Section
    extra = 0


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ['name', 'starts_on', 'ends_on', 'source', 'archived_at']
    list_filter = ['source']
    search_fields = ['name']


@admin.register(List)
class ListAdmin(admin.ModelAdmin):
    list_display = ['name', 'project', 'kind', 'created_at', 'archived_at']
    list_filter = ['kind', 'project']
    filter_horizontal = ['users', 'admins']
    inlines = [SectionInline, TaskInline]


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ['title', 'list', 'completed', 'created_at', 'due_at']
    list_filter = ['completed', 'list']
    search_fields = ['title', 'description']


admin.site.register(Organization)
admin.site.register(SectionTemplate)
