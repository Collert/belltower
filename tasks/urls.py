from django.urls import path

from . import views

urlpatterns = [
    path('', views.my_tasks, name='my-tasks'),
    path('projects/', views.projects, name='projects'),
    path('projects/new/', views.project_new, name='project-new'),
    path('projects/<int:pk>/', views.project_detail, name='project-detail'),
    path('projects/<int:pk>/<slug:action>/', views.project_action, name='project-action'),
    path('lists/new/', views.list_new, name='list-new'),
    path('lists/<int:pk>/', views.list_detail, name='list-detail'),
    path('lists/<int:pk>/tasks/', views.task_new, name='task-new'),
    path('lists/<int:pk>/<slug:action>/', views.list_action, name='list-action'),
    path('sections/<int:pk>/<slug:action>/', views.section_action, name='section-action'),
    path('tasks/<int:pk>/', views.task_detail, name='task-detail'),
    path('tasks/<int:pk>/<slug:action>/', views.task_action, name='task-action'),
]
