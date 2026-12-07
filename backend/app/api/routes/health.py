"""System and CAPTCHA Health Check API Routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from app.core.timezone_utils import now_ist
from app.database.session import get_db
from app.models.models import Project
from app.services.captcha_health_service import (
    check_captcha_health,
    get_captcha_operational_metrics,
    run_synthetic_ocr_test,
    find_tesseract_path,
)
from app.services.website_health_service import (
    get_website_health_overview,
    mark_notifications_read,
    run_and_record_website_health_check,
)

router = APIRouter(prefix="/health", tags=["Health & Diagnostics"])


@router.get("")
def general_health(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """System-wide health check covering API, database, and CAPTCHA engine."""
    total_projects = db.query(Project).count()
    captcha_health = check_captcha_health(db, run_self_test=False)

    return {
        "status": "healthy" if captcha_health["status"] != "unhealthy" else "degraded",
        "app_name": "RERA Insight",
        "version": "1.0.0",
        "database": "connected",
        "total_projects": total_projects,
        "captcha": {
            "status": captcha_health["status"],
            "status_label": captcha_health["status_label"],
            "tesseract_version": captcha_health["engine"]["tesseract"]["version"],
            "opencv_version": captcha_health["engine"]["opencv"]["version"],
            "solve_rate_percent": captcha_health["metrics"]["solve_rate_percent"],
            "total_attempts": captcha_health["metrics"]["total_attempts"],
            "total_accepted": captcha_health["metrics"]["total_accepted"],
        },
        "timestamp": now_ist().isoformat(),
    }


@router.get("/website")
def website_health(
    max_age_seconds: int = Query(120, ge=0, le=3600, description="Re-probe automatically if last check is older than this"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Return MahaRERA website availability state, recent check history, and alerts."""
    return get_website_health_overview(db, auto_check_if_stale_sec=max_age_seconds)


@router.post("/website/check")
def check_website_health_now(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Trigger an immediate live MahaRERA availability check and record any state transition alert."""
    return run_and_record_website_health_check(db)


@router.post("/notifications/read")
def read_notifications(
    ids: Optional[List[int]] = Body(default=None, embed=True),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Mark website monitoring notifications as read."""
    count = mark_notifications_read(db, notification_ids=ids)
    return {"marked_read": count}


@router.get("/captcha")
def captcha_health(
    run_test: bool = Query(True, description="Execute synthetic OCR self-test"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Detailed health check for CAPTCHA solver engine and OCR pipeline."""
    return check_captcha_health(db, run_self_test=run_test)


@router.get("/captcha/metrics")
def captcha_metrics(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """CAPTCHA operational metrics (attempts, solves, failures, success rate)."""
    return get_captcha_operational_metrics(db)


@router.post("/captcha/test")
def test_captcha_ocr() -> Dict[str, Any]:
    """Force an on-demand synthetic OCR test to measure recognition latency and accuracy."""
    tess_path = find_tesseract_path()
    return run_synthetic_ocr_test(tess_path)
