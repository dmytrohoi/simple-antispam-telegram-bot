__all__ = ("UKRAINIAN_TEMPLATES",)

from .templates import TemplatesSettings

UKRAINIAN_TEMPLATES = TemplatesSettings(
    welcome_message_text=(
        "Вітаємо, {user}!\nНатисніть кнопку нижче, щоб показати, що ви "
        "не бот ⤵️"
    ),
    confirm_button_text="Я не бот",
    confirmed_member_text="Вітаємо, {user}!\nТепер ви з нами.",
    user_left_text="{user} більше не в групі.",
    kicked_user_text="{user} не натискає кнопку, тому доступ закрито.",
    kick_user_error_text="Не вдалося видалити {user} з групи.",
    additional_text_for_permissions=(
        "\n\n<i><b>ПРИМІТКА:</b>\nДоступ до групи відкриється після "
        "{access_dt}</i>"
    ),
    button_click_user_id_mismatch_text="Ця кнопка не для вас.",
    button_click_confirmed_member_text="Готово, ви в групі.",
    invited_not_by_admin_text=(
        "Я не можу працювати в цій групі, бо мене додала людина, "
        "яка не є моїм адміністратором. 😢"
    ),
    invited_by_admin_text="Починаю працювати в цій групі. 😊",
    missing_rights_text=(
        "Я ще не можу охороняти цю групу. Зробіть мене адміністратором "
        "і ввімкніть право <b>блокувати користувачів</b>."
    ),
    settings_button_text="⚙️ Налаштування",
    settings_text=(
        "⚙️ <b>Налаштування цієї групи</b>\n\n"
        "Час, щоб натиснути кнопку: <b>{minutes} хв</b>\n"
        "Немає відповіді: <b>{action}</b>\n\n"
        "Змінювати це можуть лише адміністратори, які мають право "
        "блокувати користувачів."
    ),
    settings_remove_text="Видалити, можна повернутися",
    settings_ban_text="Заблокувати назавжди",
    settings_close_text="Закрити",
    settings_not_allowed_text=(
        "Змінювати налаштування можуть лише адміністратори, які мають "
        "право блокувати користувачів."
    ),
    private_start_text=(
        "Додайте мене до групи, залиште право <b>блокувати "
        "користувачів</b>, а потім надішліть там /settings."
    ),
    trial_text="Стук-стук! 🚪\nОсь що бачить новий учасник вашої групи:",
    trial_done_text=(
        "<b>Двері відчинено</b> 🎉\nБільше від нових учасників нічого не "
        "треба. Тих, хто мовчить {minutes} хв, я випроваджую."
    ),
    add_to_group_button_text="Додати до групи",
)
