from validations.models import Ticket


def validate_ticket(ticket: Ticket, device_id: str) -> int:
    """Record a validation and return how many the ticket has."""
    ticket.validations.append(device_id)
    return len(ticket.validations)
