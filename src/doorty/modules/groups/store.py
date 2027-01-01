__all__ = ("Groups",)

from typing import TYPE_CHECKING

from doorty.config.models.templates_uk import UKRAINIAN_TEMPLATES

from .models import GroupSettings, GroupSettingsUpdate

if TYPE_CHECKING:
    from doorty.config import Settings
    from doorty.database import Database


class Groups:
    """Settings of groups of one bot."""

    def __init__(
        self,
        database: "Database",
        bot_id: int,
        settings: "Settings",
    ):
        self.database = database
        self.bot_id = bot_id
        self.settings = settings

    async def get(self, chat_id: int) -> GroupSettings:
        """
        Get settings of a group, defaults are used for empty values.
        """
        rows = await self.database.run(
            "SELECT * FROM groups WHERE bot_id = ? AND chat_id = ?",
            self.bot_id,
            chat_id,
        )
        row = rows[0] if rows else {}
        default = self.settings.default_settings
        language = row.get("language") or default.language or "en"
        return GroupSettings(
            chat_id=chat_id,
            title=row.get("title") or "",
            remove_user_after=(
                row.get("remove_user_after") or default.remove_user_after
            ),
            timeout_action=row.get("timeout_action") or default.timeout_action,
            language=language,
            additional_delay=default.additional_delay_for_permissions,
            texts=(
                UKRAINIAN_TEMPLATES
                if language == "uk"
                else self.settings.text_templates
            ),
        )

    async def is_known(self, chat_id: int) -> bool:
        """
        Check if the bot was added to a group and is still there.
        """
        return bool(
            await self.database.run(
                "SELECT 1 FROM groups WHERE bot_id = ? AND chat_id = ?",
                self.bot_id,
                chat_id,
            )
        )

    async def save(self, chat_id: int, title: str | None):
        """
        Remember a group and its current title.
        """
        await self.database.run(
            "INSERT INTO groups (bot_id, chat_id, title) VALUES (?, ?, ?) "
            "ON CONFLICT DO UPDATE SET title = excluded.title",
            self.bot_id,
            chat_id,
            title or "",
        )

    async def choose_language(self, chat_id: int, language_code: str | None):
        """
        Use the language of the person who added the bot, if it is not chosen.

        Texts from the settings of the bot are always preferred, because they
        can be in any language.
        """
        if (
            language_code != "uk"
            or self.settings.default_settings.language
            or self.settings.text_templates.model_fields_set
        ):
            return
        await self.database.run(
            "UPDATE groups SET language = 'uk' "
            "WHERE bot_id = ? AND chat_id = ? AND language IS NULL",
            self.bot_id,
            chat_id,
        )

    async def change(self, chat_id: int, changes: GroupSettingsUpdate):
        """
        Save the values that are set in the update.
        """
        values = changes.model_dump(exclude_unset=True)
        if not values:
            return
        # Names of columns are names of fields in GroupSettingsUpdate
        await self.database.run(
            f"INSERT INTO groups (bot_id, chat_id, {', '.join(values)}) "
            f"VALUES (?, ?, {', '.join('?' * len(values))}) "
            "ON CONFLICT DO UPDATE SET "
            + ", ".join(f"{x} = excluded.{x}" for x in values),
            self.bot_id,
            chat_id,
            *values.values(),
        )

    async def move(self, old_chat_id: int, new_chat_id: int):
        """
        Keep settings when a group becomes a supergroup with a new ID.
        """
        await self.database.run(
            "UPDATE OR REPLACE groups SET chat_id = ? "
            "WHERE bot_id = ? AND chat_id = ?",
            new_chat_id,
            self.bot_id,
            old_chat_id,
        )

    async def delete(self, chat_id: int):
        """
        Forget everything about a group.
        """
        await self.database.run(
            "DELETE FROM groups WHERE bot_id = ? AND chat_id = ?",
            self.bot_id,
            chat_id,
        )
