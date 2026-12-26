import pytest

from validations import services
from validations.models import Ticket


def test_first_validation_is_accepted():
    assert services.validate_ticket(Ticket("T-1"), "VAL-07") == 1


def test_second_validation_is_rejected():
    ticket = Ticket("T-1")
    services.validate_ticket(ticket, "VAL-07")
    with pytest.raises(services.TicketAlreadyValidated):
        services.validate_ticket(ticket, "VAL-07")
