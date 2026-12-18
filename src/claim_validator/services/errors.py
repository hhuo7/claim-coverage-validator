import uuid

from claim_validator.ids import format_id


class NotFoundError(Exception):
    def __init__(self, resource: str, resource_id: uuid.UUID) -> None:
        super().__init__(f"No {resource} with id {format_id(resource, resource_id)}.")
        self.resource = resource
        self.resource_id = resource_id
