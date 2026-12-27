from django.urls import include, path
from rest_framework.routers import SimpleRouter

from workbench import views

router = SimpleRouter()
router.register("providers", views.ProviderViewSet)
router.register("projects", views.ProjectViewSet)
router.register("tasks", views.TaskViewSet)
router.register(r"projects/(?P<project>\d+)/backlog", views.BacklogViewSet, basename="backlog")

urlpatterns = [
    path("auth/", views.AuthView.as_view(), name="auth"),
    path("auth/signup/", views.SignUpView.as_view(), name="signup"),
    path("system/", views.SystemView.as_view(), name="system"),
    path("approvals/<int:pk>/", views.ApprovalView.as_view(), name="approval"),
    path("", include(router.urls)),
]
