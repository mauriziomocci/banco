class Ticket:
    """A ticket and the validations recorded for it."""

    def __init__(self, code: str) -> None:
        self.code = code
        self.validations: list[str] = []


TICKETS = {"T-4812": Ticket("T-4812"), "T-4813": Ticket("T-4813")}
