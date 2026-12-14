"""Analytics API routes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.services.project_service import ProjectService

router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get("/overview")
def get_overview(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Overview KPI metrics calculated strictly from stored database records."""
    service = ProjectService(db)
    return service.get_overview()


@router.get("/districts")
def get_districts(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """District-wise project distribution."""
    service = ProjectService(db)
    return service.get_districts()


@router.get("/status")
def get_status_breakdown(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """Project status distribution."""
    service = ProjectService(db)
    return service.get_status_breakdown()


@router.get("/project-types")
def get_project_types(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """Project type distribution (Residential, Commercial, Plotted, Mixed, etc.)."""
    service = ProjectService(db)
    return service.get_project_types()


@router.get("/registration-trend")
def get_registration_trend(
    district: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    granularity: str = Query(default="month", pattern="^(month|year)$"),
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Monthly or yearly project registration trend, optionally filtered by district or status."""
    service = ProjectService(db)
    return service.get_registration_trend(
        district=district,
        status=status,
        granularity=granularity,
    )


@router.get("/completion-trend")
def get_completion_trend(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """Yearly project completion trend."""
    service = ProjectService(db)
    return service.get_completion_trend()


@router.get("/district-scrape-time")
def get_district_scrape_time(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    """Aggregate scraping duration, job count, and extracted projects per district from scrape_jobs."""
    from app.models.models import ScrapeJob

    jobs = (
        db.query(ScrapeJob)
        .filter(ScrapeJob.started_at.isnot(None), ScrapeJob.completed_at.isnot(None))
        .all()
    )
    by_dist: Dict[str, Dict[str, Any]] = {}
    for job in jobs:
        dist = (job.district_name or "Unknown").strip()
        if dist.startswith("Query:") or dist.startswith("Pin:") or dist == "All Districts":
            continue
        sec = max(0.0, (job.completed_at - job.started_at).total_seconds())
        entry = by_dist.setdefault(
            dist,
            {
                "district": dist,
                "total_seconds": 0.0,
                "jobs_count": 0,
                "projects_extracted": 0,
            },
        )
        entry["total_seconds"] += sec
        entry["jobs_count"] += 1
        entry["projects_extracted"] += int(job.projects_extracted or 0)

    results = []
    for entry in by_dist.values():
        total_sec = round(entry["total_seconds"], 1)
        extracted = entry["projects_extracted"]
        results.append(
            {
                "district": entry["district"],
                "total_seconds": total_sec,
                "total_minutes": round(total_sec / 60.0, 2),
                "jobs_count": entry["jobs_count"],
                "projects_extracted": extracted,
                "avg_seconds_per_project": round(total_sec / extracted, 1) if extracted > 0 else None,
            }
        )
    results.sort(key=lambda r: r["total_seconds"], reverse=True)
    return results

