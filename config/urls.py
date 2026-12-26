from django.urls import include, path, re_path

from workbench.views import AppView

urlpatterns = [
    path("api/", include("workbench.urls")),
    re_path(r"^(?!api/|static/|ws/).*$", AppView.as_view(), name="app"),
]
