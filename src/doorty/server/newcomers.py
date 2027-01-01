__all__ = ("ScheduledNewcomers",)

from dataclasses import asdict

from apscheduler.triggers.interval import IntervalTrigger

from doorty.modules.newcomers import Newcomer, NewcomerList
from doorty.modules.scheduler import SchedulerApp
from doorty.modules.scheduler.routes import kick_user_job


def get_job_id(chat_id: int, user_id: int) -> str:
    """
    Make the ID of the job that removes a person.
    """
    return f"kick_{chat_id}_{user_id}"


class ScheduledNewcomers(NewcomerList):
    """Every person is a job of APScheduler, they are saved on the disk."""

    def __init__(self, scheduler: SchedulerApp):
        self.scheduler = scheduler

    async def get(self, chat_id: int, user_id: int) -> Newcomer | None:
        job = self.scheduler.get_job(get_job_id(chat_id, user_id))
        return Newcomer(**job.kwargs) if job else None

    async def save(self, newcomer: Newcomer, minutes: int):
        self.scheduler.schedule_job(
            job_id=get_job_id(newcomer.chat_id, newcomer.user_id),
            func=kick_user_job,
            kwargs=asdict(newcomer),
            trigger=IntervalTrigger(minutes=minutes),
        )

    async def retry(self, newcomer: Newcomer):
        # The job is repeated by its trigger until it is forgotten
        pass

    async def forget(self, chat_id: int, user_id: int):
        self.scheduler.cancel_job(get_job_id(chat_id, user_id))

    async def forget_group(self, chat_id: int):
        self.scheduler.cancel_group_jobs(chat_id)
