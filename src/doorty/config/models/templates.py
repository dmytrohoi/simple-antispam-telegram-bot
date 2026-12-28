__all__ = ("TemplatesSettings",)

from loguru import logger
from pydantic import BaseModel, Field, ValidationInfo, field_validator


class TemplatesSettings(BaseModel):
    """Default settings for the bot."""

    welcome_message_text: str = Field(
        default=(
            "Welcome, {user}!\nPress the button below to show that you're "
            "not a bot ⤵️"
        ),
        description="Welcome message for new members",
    )
    confirm_button_text: str = Field(
        default="I'm not a bot",
        description="Text for the confirmation button in the welcome message",
    )
    confirmed_member_text: str = Field(
        default="Welcome {user}!\nYou are now a member.",
        description="Text for the confirmation button in the welcome message",
    )
    user_left_text: str = Field(
        default="User {user} has left the group.",
        description="Text for the confirmation button in the welcome message",
    )
    kicked_user_text: str = Field(
        default="{user} has been kicked from the group.",
        description="Text for the confirmation button in the welcome message",
    )
    kick_user_error_text: str = Field(
        default="Failed to kick {user} from the group.",
        description="Text for the confirmation button in the welcome message",
    )
    additional_text_for_permissions: str = Field(
        default=(
            "\n\n<i><b>NOTE:</b>\nAccess to the group will be granted after "
            "{access_dt}</i>"
        ),
        description="Additional text for permissions",
    )
    button_click_user_id_mismatch_text: str = Field(
        default="It seems you are not the one who should confirm this action.",
        description="Text for the confirmation button in the welcome message",
    )
    button_click_confirmed_member_text: str = Field(
        default="You have confirmed your membership.",
        description="Text for the confirmation button in the welcome message",
    )
    invited_not_by_admin_text: str = Field(
        default=(
            "I can't start to work in this group, because I was invited "
            "by someone who is not an administrator. 😢"
        ),
        description="Text for invited not by admin",
    )
    invited_by_admin_text: str = Field(
        default="I will start to work in this group. 😊",
        description="Text for invited by admin",
    )
    missing_rights_text: str = Field(
        default=(
            "I can't guard this group yet. Make me an administrator and "
            "turn on the <b>Ban users</b> right."
        ),
        description="Text for a group where the bot can't remove users",
    )
    settings_button_text: str = Field(
        default="⚙️ Settings",
        description="Text for the button that opens settings",
    )
    settings_text: str = Field(
        default=(
            "⚙️ <b>Settings of this group</b>\n\n"
            "Time to press the button: <b>{minutes} min</b>\n"
            "No answer: <b>{action}</b>\n\n"
            "Only administrators who can ban users can change this."
        ),
        description="Text for the settings message",
    )
    settings_remove_text: str = Field(
        default="Remove, can rejoin",
        description="Text for the action that removes users without a ban",
    )
    settings_ban_text: str = Field(
        default="Ban forever",
        description="Text for the action that bans users",
    )
    settings_close_text: str = Field(
        default="Close",
        description="Text for the button that closes settings",
    )
    settings_not_allowed_text: str = Field(
        default="Only administrators who can ban users can change settings.",
        description="Text for users who can't change settings",
    )
    private_start_text: str = Field(
        default=(
            "Add me to your group, keep the <b>Ban users</b> right on, then "
            "send /settings there."
        ),
        description="How to start, it is shown after the trial of the door",
    )
    trial_text: str = Field(
        default=(
            "Knock, knock! 🚪\nThis is what a new member of your group sees:"
        ),
        description="Text for /start in a private chat, above the welcome",
    )
    trial_done_text: str = Field(
        default=(
            "<b>The door is open</b> 🎉\nThat's all your new members have to "
            "do. Those who stay silent for {minutes} min are shown out."
        ),
        description="Text after the button of the trial is pressed",
    )
    add_to_group_button_text: str = Field(
        default="Add to my group",
        description="Text for the button that adds the bot to a group",
    )

    @field_validator("welcome_message_text", "confirm_button_text")
    @classmethod
    def replace_empty(cls, value: str, info: ValidationInfo) -> str:
        """
        Use the default text: without the button everybody would be removed.
        """
        if value.strip():
            return value
        return cls.model_fields[info.field_name].default

    def fill(
        self,
        name: str,
        fallback: "TemplatesSettings | None" = None,
        **values: str | int,
    ) -> str:
        """
        Fill in a text, or the default one if its words in {} are wrong.

        Owners write these texts, and new members can't wait until they are
        corrected.

        Args:
            name (str): The name of the text.
            fallback (TemplatesSettings | None): Where to take the default
                text, English if it is empty.
            **values (str | int): What to put instead of the words in {}.

        """
        try:
            return getattr(self, name).format(**values)
        except (
            ArithmeticError,
            AttributeError,
            LookupError,
            TypeError,
            ValueError,
        ) as e:
            logger.error(f"Wrong words in {{}} in {name}: {e!r}")
            texts = fallback or type(self)()
            return getattr(texts, name).format(**values)
