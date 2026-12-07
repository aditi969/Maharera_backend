"""Website Health & Availability Monitoring Service for MahaRERA Portal.

Performs live HTTP availability checks against MahaRERA, distinguishes between
connection/server outages (NOT_WORKING), rate-limits/access restrictions/CAPTCHA
challenges (BLOCKED), and normal operation (WORKING), persists check history in
PostgreSQL, and emits deduplicated incident/recovery notifications.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.timezone_utils import IST_ZONE, now_ist
from app.models.models import SystemNotification, WebsiteHealthCheck

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_CAPTCHA_MARKERS = (
    "captcha",
    "g-recaptcha",
    "h-captcha",
    "hcaptcha",
    "cf-turnstile",
    "verify you are human",
    "captchacanvas",
)

_BLOCK_WAF_MARKERS = (
    "attention required! | cloudflare",
    "just a moment...",
    "you have been blocked",
    "web application firewall",
    "request blocked",
    "access to this page has been denied",
    "sorry, you have been blocked",
)

_MAINTENANCE_MARKERS = (
    "under maintenance",
    "scheduled maintenance",
    "temporarily unavailable",
    "site is currently down",
)

_EXPECTED_PORTAL_MARKERS = (
    "maharashtra real estate regulatory authority",
    "project_district",
    "projects-search-result",
    "edit-project-district",
)


def classify_http_response(
    status_code: int,
    body_text: str,
    response_time_ms: Optional[float] = None,
) -> Tuple[str, str, str]:
    """Classify an HTTP response into (status, issue_type, reason).

    Strictly separates server errors (NOT_WORKING) from access blocks / CAPTCHAs (BLOCKED).
    """
    body_lower = (body_text or "").lower()

    if status_code in (401, 403, 451):
        return (
            "BLOCKED",
            f"HTTP_{status_code}_ACCESS_RESTRICTED",
            f"Access restricted by MahaRERA server (HTTP {status_code}).",
        )
    if status_code == 429:
        return (
            "BLOCKED",
            "HTTP_429_RATE_LIMIT",
            "Rate limiting detected from MahaRERA server (HTTP 429 Too Many Requests).",
        )

    if 500 <= status_code < 600:
        return (
            "NOT_WORKING",
            "SERVER_ERROR_5XX",
            f"MahaRERA server returned HTTP {status_code} error.",
        )

    if any(marker in body_lower for marker in _CAPTCHA_MARKERS):
        return (
            "BLOCKED",
            "CAPTCHA_CHALLENGE",
            "CAPTCHA challenge detected on MahaRERA search portal.",
        )

    if any(marker in body_lower for marker in _BLOCK_WAF_MARKERS):
        return (
            "BLOCKED",
            "BOT_PROTECTION_CHALLENGE",
            f"Access restriction / anti-bot challenge detected (HTTP {status_code}).",
        )

    if status_code != 200:
        return (
            "NOT_WORKING",
            "HTTP_ERROR",
            f"Required MahaRERA page returned unexpected HTTP {status_code}.",
        )

    if any(marker in body_lower for marker in _MAINTENANCE_MARKERS):
        return (
            "NOT_WORKING",
            "MAINTENANCE",
            "MahaRERA portal is currently displaying a maintenance notice.",
        )

    if not any(marker in body_lower for marker in _EXPECTED_PORTAL_MARKERS):
        return (
            "NOT_WORKING",
            "UNEXPECTED_CONTENT",
            "MahaRERA responded HTTP 200, but required search page content did not load.",
        )

    latency_note = f" ({round(response_time_ms)} ms)" if response_time_ms is not None else ""
    return (
        "WORKING",
        "OK",
        f"MahaRERA portal and required search page loaded successfully{latency_note}.",
    )


def probe_maharera_website(
    target_url: Optional[str] = None,
    timeout_sec: float = 12.0,
) -> Dict[str, Any]:
    """Perform a live HTTP health probe against the MahaRERA search portal."""
    url = target_url or settings.BASE_SEARCH_URL
    start = time.perf_counter()

    try:
        with httpx.Client(
            timeout=timeout_sec,
            follow_redirects=True,
            headers=_BROWSER_HEADERS,
        ) as client:
            resp = client.get(url)
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        status, issue_type, reason = classify_http_response(
            resp.status_code, resp.text or "", elapsed_ms
        )
        return {
            "status": status,
            "http_status_code": resp.status_code,
            "response_time_ms": elapsed_ms,
            "target_url": str(resp.url),
            "issue_type": issue_type,
            "reason": reason,
            "checked_at": now_ist(),
        }
    except httpx.TimeoutException:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return {
            "status": "NOT_WORKING",
            "http_status_code": None,
            "response_time_ms": elapsed_ms,
            "target_url": url,
            "issue_type": "TIMEOUT",
            "reason": f"Request timed out after {timeout_sec:.0f}s waiting for MahaRERA portal.",
            "checked_at": now_ist(),
        }
    except httpx.RequestError as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return {
            "status": "NOT_WORKING",
            "http_status_code": None,
            "response_time_ms": elapsed_ms,
            "target_url": url,
            "issue_type": "CONNECTION_ERROR",
            "reason": f"Network/connection error reaching MahaRERA ({type(exc).__name__}: {str(exc)[:180]}).",
            "checked_at": now_ist(),
        }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return {
            "status": "NOT_WORKING",
            "http_status_code": None,
            "response_time_ms": elapsed_ms,
            "target_url": url,
            "issue_type": "CHECK_ERROR",
            "reason": f"Health check encountered an unexpected error: {str(exc)[:180]}.",
            "checked_at": now_ist(),
        }


def _to_ist_iso(dt: Optional[datetime]) -> Optional[str]:
    if not dt:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST_ZONE).isoformat()
    return dt.astimezone(IST_ZONE).isoformat()


def _serialize_check(chk: WebsiteHealthCheck) -> Dict[str, Any]:
    return {
        "id": chk.id,
        "status": chk.status,
        "http_status_code": chk.http_status_code,
        "response_time_ms": chk.response_time_ms,
        "target_url": chk.target_url,
        "issue_type": chk.issue_type,
        "reason": chk.reason,
        "checked_at": _to_ist_iso(chk.checked_at),
    }


def _serialize_notification(n: SystemNotification) -> Dict[str, Any]:
    return {
        "id": n.id,
        "event_key": n.event_key,
        "severity": n.severity,
        "title": n.title,
        "message": n.message,
        "website_status": n.website_status,
        "is_read": n.is_read,
        "incident_active": n.incident_active,
        "created_at": _to_ist_iso(n.created_at),
    }


def _record_probe_result(
    db: Session,
    probe: Dict[str, Any],
) -> Tuple[WebsiteHealthCheck, Optional[SystemNotification]]:
    """Persist a WebsiteHealthCheck and create a deduplicated transition alert if status changed."""
    prev_check = (
        db.query(WebsiteHealthCheck)
        .order_by(desc(WebsiteHealthCheck.id))
        .first()
    )
    prev_status = prev_check.status if prev_check else None

    new_check = WebsiteHealthCheck(
        status=probe["status"],
        http_status_code=probe.get("http_status_code"),
        response_time_ms=probe.get("response_time_ms"),
        target_url=probe["target_url"],
        issue_type=probe.get("issue_type"),
        reason=probe.get("reason"),
        checked_at=probe.get("checked_at") or now_ist(),
    )
    db.add(new_check)
    db.flush()

    created_alert: Optional[SystemNotification] = None
    new_status = new_check.status

    if new_status != prev_status:
        if new_status in ("NOT_WORKING", "BLOCKED"):
            db.query(SystemNotification).filter(
                SystemNotification.incident_active.is_(True)
            ).update({"incident_active": False}, synchronize_session=False)

        if new_status == "NOT_WORKING":
            created_alert = SystemNotification(
                event_key="website_not_working",
                severity="CRITICAL",
                title="MahaRERA Website Unavailable",
                message=new_check.reason or "MahaRERA portal is currently unreachable or returning server errors.",
                website_status="NOT_WORKING",
                is_read=False,
                incident_active=True,
                created_at=now_ist(),
            )
            db.add(created_alert)
        elif new_status == "BLOCKED":
            created_alert = SystemNotification(
                event_key="website_blocked",
                severity="HIGH",
                title="MahaRERA Access Restricted / Blocked",
                message=new_check.reason or "Blocking mechanism, HTTP 403/429, or CAPTCHA gate detected.",
                website_status="BLOCKED",
                is_read=False,
                incident_active=True,
                created_at=now_ist(),
            )
            db.add(created_alert)
        elif new_status == "WORKING" and prev_status in ("NOT_WORKING", "BLOCKED"):
            db.query(SystemNotification).filter(
                SystemNotification.incident_active.is_(True)
            ).update({"incident_active": False}, synchronize_session=False)

            latency = (
                f" ({round(new_check.response_time_ms)} ms)"
                if new_check.response_time_ms is not None
                else ""
            )
            created_alert = SystemNotification(
                event_key="website_recovered",
                severity="RECOVERY",
                title="MahaRERA Website Recovered",
                message=f"MahaRERA portal is accessible again{latency} after previous {prev_status.replace('_', ' ')} state.",
                website_status="WORKING",
                is_read=False,
                incident_active=False,
                created_at=now_ist(),
            )
            db.add(created_alert)

    db.commit()
    db.refresh(new_check)
    if created_alert is not None:
        db.refresh(created_alert)
    return new_check, created_alert


def build_website_health_payload(
    db: Session,
    latest_check: Optional[WebsiteHealthCheck],
    new_alert: Optional[SystemNotification] = None,
) -> Dict[str, Any]:
    """Assemble current status, last working time, check history, and notifications."""
    last_working = (
        db.query(WebsiteHealthCheck)
        .filter(WebsiteHealthCheck.status == "WORKING")
        .order_by(desc(WebsiteHealthCheck.checked_at))
        .first()
    )
    recent_checks = (
        db.query(WebsiteHealthCheck)
        .order_by(desc(WebsiteHealthCheck.checked_at))
        .limit(12)
        .all()
    )
    notifications = (
        db.query(SystemNotification)
        .order_by(desc(SystemNotification.created_at))
        .limit(20)
        .all()
    )
    unread_count = (
        db.query(SystemNotification)
        .filter(SystemNotification.is_read.is_(False))
        .count()
    )

    return {
        "current": _serialize_check(latest_check) if latest_check else None,
        "last_working_at": _to_ist_iso(last_working.checked_at) if last_working else None,
        "history": [_serialize_check(c) for c in recent_checks],
        "notifications": [_serialize_notification(n) for n in notifications],
        "unread_notifications": unread_count,
        "new_alert": _serialize_notification(new_alert) if new_alert else None,
    }


def run_and_record_website_health_check(
    db: Session,
    target_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Run live website availability check, store history/alerts, and return full status payload."""
    probe = probe_maharera_website(target_url=target_url)
    latest_check, new_alert = _record_probe_result(db, probe)
    return build_website_health_payload(db, latest_check, new_alert=new_alert)


def get_website_health_overview(
    db: Session,
    auto_check_if_stale_sec: int = 120,
) -> Dict[str, Any]:
    """Return current website health & alerts, running a live probe if missing or stale."""
    latest = (
        db.query(WebsiteHealthCheck)
        .order_by(desc(WebsiteHealthCheck.checked_at))
        .first()
    )
    should_check = latest is None
    if latest and latest.checked_at and auto_check_if_stale_sec > 0:
        ref = latest.checked_at if latest.checked_at.tzinfo else latest.checked_at.replace(tzinfo=IST_ZONE)
        age = (now_ist() - ref).total_seconds()
        if age >= auto_check_if_stale_sec:
            should_check = True

    if should_check:
        return run_and_record_website_health_check(db)
    return build_website_health_payload(db, latest)


def mark_notifications_read(
    db: Session,
    notification_ids: Optional[List[int]] = None,
) -> int:
    """Mark specified (or all) system notifications as read."""
    q = db.query(SystemNotification).filter(SystemNotification.is_read.is_(False))
    if notification_ids:
        q = q.filter(SystemNotification.id.in_(notification_ids))
    updated = q.update({"is_read": True}, synchronize_session=False)
    db.commit()
    return int(updated or 0)
