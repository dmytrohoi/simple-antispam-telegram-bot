__all__ = ("GroupsApp",)

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    delete,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert

from doorty.config import ApplicationSettings
from doorty.utils.singleton import Singleton

from .models import GroupSettings, GroupSettingsUpdate

if TYPE_CHECKING:
    from doorty.config.models.groups import GroupsConfig

metadata = MetaData()

# Empty values mean that the group uses the default settings
groups = Table(
    "groups",
    metadata,
    Column("chat_id", BigInteger, primary_key=True, autoincrement=False),
    Column("title", String, nullable=False, default=""),
    Column("remove_user_after", Integer),
    Column("timeout_action", String),
    Column("language", String),
)

# People who may be allowed to change settings. It only helps to find their
# groups, the rights are always checked in Telegram
group_admins = Table(
    "group_admins",
    metadata,
    Column("chat_id", BigInteger, primary_key=True, autoincrement=False),
    Column("user_id", BigInteger, primary_key=True, index=True),
)


class GroupsApp(metaclass=Singleton):
    """Settings of groups."""

    def __init__(self, config: Optional["GroupsConfig"] = None):
        """
        Open the storage and create tables.

        Args:
            config (GroupsConfig): The storage configuration.

        """
        if not config:
            raise ValueError("config cannot be None")

        Path(config.file_name).parent.mkdir(exist_ok=True, parents=True)
        self.engine = create_engine(f"sqlite:///{config.file_name}")
        metadata.create_all(self.engine)

    def get(self, chat_id: int) -> GroupSettings:
        """
        Get settings of a group, defaults are used for empty values.
        """
        with self.engine.connect() as connection:
            row = connection.execute(
                select(groups).where(groups.c.chat_id == chat_id)
            ).mappings().first() or {}

        default = ApplicationSettings().default_settings  # type: ignore
        return GroupSettings(
            chat_id=chat_id,
            title=row.get("title") or "",
            remove_user_after=(
                row.get("remove_user_after") or default.remove_user_after
            ),
            timeout_action=row.get("timeout_action") or default.timeout_action,
            language=row.get("language") or default.language or "en",
        )

    def save_group(self, chat_id: int, title: str | None):
        """
        Remember a group and its current title.
        """
        query = insert(groups).values(chat_id=chat_id, title=title or "")
        with self.engine.begin() as connection:
            connection.execute(
                query.on_conflict_do_update(
                    index_elements=["chat_id"],
                    set_={"title": query.excluded.title},
                )
            )

    def choose_language(self, chat_id: int, language_code: str | None):
        """
        Use the language of the person who added the bot, if it is not chosen.

        Texts from the settings of the bot are always preferred, because they
        can be in any language.
        """
        settings = ApplicationSettings()  # type: ignore
        if (
            language_code != "uk"
            or settings.default_settings.language
            or settings.text_templates.model_fields_set
        ):
            return
        with self.engine.begin() as connection:
            connection.execute(
                update(groups)
                .where(
                    groups.c.chat_id == chat_id,
                    groups.c.language.is_(None),
                )
                .values(language="uk")
            )

    def change(self, chat_id: int, changes: GroupSettingsUpdate):
        """
        Save the values that are set in the update.
        """
        values = changes.model_dump(exclude_unset=True)
        if not values:
            return
        with self.engine.begin() as connection:
            connection.execute(
                insert(groups)
                .values(chat_id=chat_id, title="", **values)
                .on_conflict_do_update(index_elements=["chat_id"], set_=values)
            )

    def set_admins(self, chat_id: int, user_ids: Iterable[int]):
        """
        Replace the list of administrators of a group.
        """
        rows = [{"chat_id": chat_id, "user_id": x} for x in set(user_ids)]
        with self.engine.begin() as connection:
            connection.execute(
                delete(group_admins).where(group_admins.c.chat_id == chat_id)
            )
            if rows:
                connection.execute(insert(group_admins), rows)

    def set_admin(self, chat_id: int, user_id: int, is_admin: bool):
        """
        Add or remove one administrator of a group.
        """
        values = {"chat_id": chat_id, "user_id": user_id}
        with self.engine.begin() as connection:
            if is_admin:
                connection.execute(
                    insert(group_admins)
                    .values(**values)
                    .on_conflict_do_nothing()
                )
            else:
                connection.execute(
                    delete(group_admins).filter_by(**values)
                )

    def find_by_admin(self, user_id: int, limit: int) -> list[int]:
        """
        Find groups where the user may be an administrator.
        """
        with self.engine.connect() as connection:
            return list(
                connection.scalars(
                    select(groups.c.chat_id)
                    .join(
                        group_admins,
                        group_admins.c.chat_id == groups.c.chat_id,
                    )
                    .where(group_admins.c.user_id == user_id)
                    .order_by(groups.c.title, groups.c.chat_id)
                    .limit(limit)
                )
            )

    def move(self, old_chat_id: int, new_chat_id: int):
        """
        Keep settings when a group becomes a supergroup with a new ID.
        """
        with self.engine.begin() as connection:
            for table in (groups, group_admins):
                rows = [
                    {**row, "chat_id": new_chat_id}
                    for row in connection.execute(
                        select(table).where(table.c.chat_id == old_chat_id)
                    ).mappings()
                ]
                if rows:
                    connection.execute(
                        insert(table).prefix_with("OR REPLACE"), rows
                    )
        self.delete(old_chat_id)

    def delete(self, chat_id: int):
        """
        Forget everything about a group.
        """
        with self.engine.begin() as connection:
            for table in (groups, group_admins):
                connection.execute(
                    delete(table).where(table.c.chat_id == chat_id)
                )
