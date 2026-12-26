from django.urls import path

from validations.views import ValidationView

urlpatterns = [
    path("tickets/<str:code>/validations/", ValidationView.as_view(), name="validations"),
]
