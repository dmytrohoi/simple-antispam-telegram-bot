__all__ = ("GroupsConfig",)

from pydantic import BaseModel, Field


class GroupsConfig(BaseModel):
    """Storage of group settings."""

    file_name: str = Field(
        default="db/groups.db",
        description="File name for the SQLite database.",
    )
