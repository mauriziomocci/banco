from django.http import HttpRequest, JsonResponse
from django.views import View

from validations.models import TICKETS
from validations.services import validate_ticket


class ValidationView(View):
    def get(self, request: HttpRequest, code: str) -> JsonResponse:
        return JsonResponse({"code": code, "validations": TICKETS[code].validations})

    def post(self, request: HttpRequest, code: str) -> JsonResponse:
        count = validate_ticket(TICKETS[code], "VAL-07")
        return JsonResponse({"validations": count}, status=201)
