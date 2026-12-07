"""Scraper repository: CRUD queries for ScrapeJob and ScrapeLog."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.timezone_utils import now_ist
from app.models.models import ScrapeJob, ScrapeLog


class ScraperRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_job(self, job_data: Dict[str, Any]) -> ScrapeJob:
        job = ScrapeJob(**job_data)
        self.session.add(job)
        self.session.commit()
        self.session.refresh(job)
        return job

    def get_job(self, job_id: str) -> Optional[ScrapeJob]:
        return self.session.query(ScrapeJob).filter(ScrapeJob.job_id == job_id).first()

    def get_job_for_update(self, job_id: str) -> Optional[ScrapeJob]:
        return (
            self.session.query(ScrapeJob)
            .filter(ScrapeJob.job_id == job_id)
            .with_for_update()
            .first()
        )

    def list_jobs(self) -> List[ScrapeJob]:
        return self.session.query(ScrapeJob).order_by(ScrapeJob.created_at.desc()).all()

    def update_job_status(
        self,
        job_id: str,
        status: str,
        **kwargs: Any,
    ) -> Optional[ScrapeJob]:
        job = self.get_job(job_id)
        if not job:
            return None
        job.status = status
        for k, v in kwargs.items():
            if hasattr(job, k):
                setattr(job, k, v)
        job.updated_at = now_ist()
        self.session.commit()
        self.session.refresh(job)
        return job

    def add_log(
        self,
        job_id: str,
        level: str,
        message: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> ScrapeLog:
        log = ScrapeLog(job_id=job_id, level=level, message=message, extra=extra)
        self.session.add(log)
        self.session.commit()
        self.session.refresh(log)
        return log

    def get_latest_warnings_map(self, job_ids: List[str]) -> Dict[str, str]:
        """Return the latest WARNING or ERROR log message per job_id."""
        if not job_ids:
            return {}
        logs = (
            self.session.query(ScrapeLog.job_id, ScrapeLog.message)
            .filter(
                ScrapeLog.job_id.in_(job_ids),
                ScrapeLog.level.in_(["ERROR", "WARNING"]),
            )
            .order_by(ScrapeLog.id.desc())
            .all()
        )
        out: Dict[str, str] = {}
        for jid, msg in logs:
            if jid not in out and msg:
                out[jid] = str(msg).strip()[:300]
        return out

    def get_logs(self, job_id: str, limit: int = 200) -> List[ScrapeLog]:
        return (
            self.session.query(ScrapeLog)
            .filter(ScrapeLog.job_id == job_id)
            .order_by(ScrapeLog.created_at.asc())
            .limit(limit)
            .all()
        )

    def delete_job(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if not job:
            return False
        self.session.query(ScrapeLog).filter(ScrapeLog.job_id == job_id).delete(synchronize_session=False)
        self.session.delete(job)
        self.session.commit()
        return True

    def clear_all_jobs(self, include_running: bool = False) -> int:
        query = self.session.query(ScrapeJob)
        if not include_running:
            query = query.filter(ScrapeJob.status.notin_(["STARTING", "RUNNING", "CANCELLING"]))
        jobs = query.all()
        job_ids = [j.job_id for j in jobs]
        if job_ids:
            self.session.query(ScrapeLog).filter(ScrapeLog.job_id.in_(job_ids)).delete(synchronize_session=False)
            for j in jobs:
                self.session.delete(j)
            self.session.commit()
        return len(job_ids)
