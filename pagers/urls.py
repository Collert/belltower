from django.urls import path

from . import views

urlpatterns = [
    path('', views.pagers, name='pagers'),
    path('pair/', views.pair, name='pager-pair'),
    path('add/', views.add, name='pager-add'),
    path('jingles/', views.jingles, name='jingles'),
    path('<slug:slug>/', views.pager_detail, name='pager-detail'),
    path('<slug:slug>/<slug:action>/', views.pager_action, name='pager-action'),
]
