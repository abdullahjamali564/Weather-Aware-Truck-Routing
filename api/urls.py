from django.urls import path

from .views import route_plan_view

urlpatterns = [
    path('routes/', route_plan_view, name='route-plan'),
]
