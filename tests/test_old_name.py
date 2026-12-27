"""The project was renamed to Doorty, old installations have to work."""

from datetime import datetime, timedelta

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler

from doorty.config.config import Settings
from doorty.modules.scheduler.routes import kick_user_job


def test_settings_with_the_old_prefix(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "sastb_administrators=42,\n"
        "sastb_telegram__port=9000\n"
        "sastb_default_settings__remove_user_after=7\n"
        "doorty_default_settings__remove_user_after=9\n"
    )
    monkeypatch.setitem(Settings.model_config, "env_file", env)
    monkeypatch.delenv("doorty_administrators")
    monkeypatch.setenv("sastb_text_templates__confirm_button_text", "Hey")
    settings = Settings()
    assert settings.administrators == [42]
    assert settings.telegram.port == 9000
    assert settings.text_templates.confirm_button_text == "Hey"
    # The new name wins
    assert settings.default_settings.remove_user_after == 9


def test_checks_saved_under_the_old_name(tmp_path):
    def open_scheduler():
        store = SQLAlchemyJobStore(url=f"sqlite:///{tmp_path}/scheduler.db")
        scheduler = BackgroundScheduler(jobstores={"default": store})
        scheduler.start(paused=True)
        return scheduler

    old = open_scheduler()
    old.add_job(
        "sastb.modules.scheduler.routes.kick_user:kick_user_job",
        "date",
        run_date=datetime.now() + timedelta(hours=1),
        kwargs={"chat_id": -1, "user_id": 2, "message_id": 3},
        id="old",
    )
    old.shutdown()

    new = open_scheduler()
    assert new.get_job("old").func is kick_user_job
    new.shutdown()
