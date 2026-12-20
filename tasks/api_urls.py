from rest_framework.routers import DefaultRouter

from . import api

# Paths work with or without the trailing slash (/api/lists/88/tasks and …/tasks/).
router = DefaultRouter(trailing_slash='/?')
router.register('projects', api.ProjectViewSet, basename='api-project')
router.register('lists', api.ListViewSet, basename='api-list')
router.register('sections', api.SectionViewSet, basename='api-section')
router.register('tasks', api.TaskViewSet, basename='api-task')
router.register('users', api.UserViewSet, basename='api-user')

urlpatterns = router.urls
