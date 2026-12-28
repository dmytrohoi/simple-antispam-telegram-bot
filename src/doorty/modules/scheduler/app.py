__all__ = ("SchedulerApp",)

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from apscheduler.jobstores.base import BaseJobStore, ConflictingIdError
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from loguru import logger
from sqlalchemy import create_engine

from .custom_job_executor import AsyncExecutorWithLoggerContext

if TYPE_CHECKING:
    from doorty.config.models.scheduler import SchedulerConfig


OVERDUE_DELAY = timedelta(minutes=1)


class SchedulerApp:
    """Async Background Scheduler with the desired scheduled functions."""

    __scheduler: "AsyncIOScheduler"
    config: "SchedulerConfig"

    def __init__(self, config: "SchedulerConfig"):
        """
        Initialize the scheduler.

        Args:
            config (SchedulerConfig): The scheduler configuration.

        """
        self.config = config
        Path(config.jobstores.file_name).parent.mkdir(
            exist_ok=True, parents=True
        )

        engine = create_engine(
            self.config.jobstores.sqlite_url,
        )

        jobstores: dict[str, BaseJobStore] = {
            "default": SQLAlchemyJobStore(
                engine=engine,
            ),
        }

        self.__scheduler = AsyncIOScheduler(
            jobstores=jobstores,
            # A job that is late still has to run, but only once
            job_defaults={"misfire_grace_time": None, "coalesce": True},
        )

    def get_job(self, job_id: str):
        """
        Get a job with given ID.

        Args:
            job_id (str): id of the job

        Returns:
            Job | None: job object if found, None otherwise

        """
        # Find if job exists
        job = self.__scheduler.get_job(job_id=job_id)
        if not job:
            logger.debug(f"Job {job_id} not found")
            return None

        logger.info(f"Job {job_id} found: {job}")
        return job

    def schedule_job(
        self,
        func: Callable,
        trigger: CronTrigger | IntervalTrigger | DateTrigger,
        job_id: str,
        kwargs: dict | None = None,
        *,
        replace_existing: bool = True,
    ):
        """
        Add a new job to the scheduler.

        Args:
            func (Callable): The function to be scheduled.
            trigger (CronTrigger | IntervalTrigger | DateTrigger): The trigger
                for the job.
            job_id (str): The ID of the job.
            kwargs (dict, optional): Keyword arguments to pass to the function.
            replace_existing (bool, optional): Whether to replace an existing
                job with the same ID.

        Raises:
            ValueError: If the job ID is empty or the function is not callable.

        """
        try:
            job = self.__scheduler.add_job(
                func=func,
                trigger=trigger,
                id=job_id,
                name=job_id,
                kwargs=kwargs,
                replace_existing=replace_existing,
            )
        except ConflictingIdError:
            logger.warning(f"Job {job_id} already exists")
            return

        logger.info(
            f"Added job {job_id}: next_run={job.next_run_time}, "
            f"trigger={job.trigger}"
        )

    def cancel_job(self, job_id: str):
        """
        Remove a job with given ID.

        Args:
            job_id (str): id of the job

        Returns:
            bool: True if job was removed, False otherwise (job not found)

        """
        # Find if job exists
        job = self.__scheduler.get_job(job_id=job_id)
        if not job:
            logger.debug(f"Job {job_id} not found")
            return False

        self.__scheduler.remove_job(job_id=job_id)
        logger.info(f"Removed job {job_id}")
        return True

    def cancel_group_jobs(self, chat_id: int):
        """
        Remove all jobs of a group.

        Args:
            chat_id (int): ID of the group

        """
        for job in self.__scheduler.get_jobs():
            if job.kwargs.get("chat_id") == chat_id:
                self.__scheduler.remove_job(job_id=job.id)

    def start(self):
        """Start the scheduler."""
        self.__scheduler.add_executor(AsyncExecutorWithLoggerContext())
        self.__scheduler.start(paused=True)
        now = datetime.now(UTC)
        for job in self.__scheduler.get_jobs():
            if job.next_run_time < now:
                # The time ended while the bot was off. The person could press
                # the button meanwhile, so wait for updates from Telegram
                job.modify(next_run_time=now + OVERDUE_DELAY)
        self.__scheduler.resume()
        logger.info("Scheduler started")

        # Print all restored jobs
        jobs_info = [
            (j.id, j.next_run_time)
            for j in self.__scheduler.get_jobs()
        ]
        logger.info(f"Jobs restored: {jobs_info}")

    def stop(self):
        """Stop the scheduler, saved jobs continue after the next start."""
        if self.__scheduler.running:
            self.__scheduler.shutdown(wait=False)
