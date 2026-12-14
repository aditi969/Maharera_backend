"""CAPTCHA Health Check & Operational Metrics Service.

Diagnoses OCR engine availability (Tesseract, OpenCV, Pillow),
performs real-time synthetic OCR self-tests, and aggregates operational metrics
(attempts, successes, rejections, solve rate) from scrape logs.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import desc, or_
from sqlalchemy.orm import Session

from app.models.models import ScrapeJob, ScrapeLog

try:
    import cv2
except ImportError:
    cv2 = None

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None

try:
    import pytesseract
except ImportError:
    pytesseract = None


def find_tesseract_path() -> Optional[str]:
    """Locate the Tesseract OCR executable on Windows and common paths."""
    candidate_paths = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        shutil.which("tesseract") or "",
    ]
    for path in candidate_paths:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def get_tesseract_version(tesseract_cmd: Optional[str]) -> Optional[str]:
    """Retrieve Tesseract version by executing tesseract --version."""
    if not tesseract_cmd:
        return None
    try:
        res = subprocess.run(
            [tesseract_cmd, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        output = res.stdout or res.stderr
        match = re.search(r"tesseract\s+([0-9\.\w\-]+)", output, re.IGNORECASE)
        if match:
            return match.group(1)
        return output.splitlines()[0] if output else "Installed"
    except Exception:
        return None


def run_synthetic_ocr_test(tesseract_cmd: Optional[str]) -> Dict[str, Any]:
    """Generate a clean synthetic CAPTCHA image in memory and test OCR latency."""
    if not tesseract_cmd or not pytesseract or not Image:
        return {
            "executed": False,
            "passed": False,
            "latency_ms": 0.0,
            "error": "Tesseract, PyTesseract, or Pillow not available",
        }

    try:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

        # Generate a clean high-contrast test image with known text
        test_text = "MAHA89"
        font = None
        font_candidates = [
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\calibri.ttf",
            r"C:\Windows\Fonts\consola.ttf",
            "arial.ttf",
        ]
        for fpath in font_candidates:
            try:
                font = ImageFont.truetype(fpath, 32)
                break
            except Exception:
                continue

        if not font:
            font = ImageFont.load_default()

        img = Image.new("L", (200, 60), color=255)
        draw = ImageDraw.Draw(img)
        draw.text((20, 12), test_text, fill=0, font=font)

        # Scale up with border padding to mirror real captcha solver preprocessing
        img_resized = img.resize((img.width * 2, img.height * 2), resample=Image.Resampling.NEAREST)

        start_time = time.perf_counter()

        # Custom config matching scraper/core/captcha.py
        tess_config = "--oem 3 --psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        recognized = pytesseract.image_to_string(img_resized, config=tess_config).strip().upper()
        clean_recognized = re.sub(r"[^A-Z0-9]", "", recognized)

        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
        passed = (test_text == clean_recognized or test_text in clean_recognized)

        return {
            "executed": True,
            "passed": passed,
            "latency_ms": elapsed_ms,
            "test_expected": test_text,
            "test_recognized": clean_recognized,
            "error": None if passed else f"Recognized '{clean_recognized}' instead of '{test_text}'",
        }
    except Exception as e:
        return {
            "executed": True,
            "passed": False,
            "latency_ms": 0.0,
            "error": str(e),
        }


_TIMESTAMPED_LOG_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\]\s+\[([^\]]+)\]\s+(.*)$"
)
_LEVEL_LOG_RE = re.compile(r"^\[(INFO|WARNING|ERROR|DEBUG)\]\s+(.*)$")
_OCR_ATTEMPT_RE = re.compile(
    r"Captcha OCR attempt\s+(\d+)\s*->\s*'([^']*)'", re.IGNORECASE
)


def _parse_log_origin(message: str) -> Tuple[str, str, str]:
    """Classify a ScrapeLog row into (stream_type, thread_name, clean_body).

    ScraperRunner emits each ScraperLogger event to PostgreSQL up to 3 times:
      1) 'timestamped': '[YYYY-MM-DD HH:MM:SS] [ThreadName] <body>'
      2) 'raw':         '<body>'
      3) 'level':       '[INFO] <body>'
    """
    msg = (message or "").strip()
    ts_match = _TIMESTAMPED_LOG_RE.match(msg)
    if ts_match:
        return "timestamped", ts_match.group(2).strip(), ts_match.group(3).strip()

    lvl_match = _LEVEL_LOG_RE.match(msg)
    if lvl_match:
        return "level", "default", lvl_match.group(2).strip()

    return "raw", "default", msg


def _select_canonical_job_logs(
    raw_logs: List[ScrapeLog],
) -> List[Tuple[ScrapeLog, str, str]]:
    """Return one deduplicated canonical log stream per job, preserving thread context."""
    parsed = [(log, *_parse_log_origin(log.message)) for log in raw_logs]
    stream_types = {stype for _, stype, _, _ in parsed}

    if "timestamped" in stream_types:
        chosen = "timestamped"
    elif "raw" in stream_types:
        chosen = "raw"
    else:
        chosen = "level"

    return [
        (log, thread_name, body)
        for log, stype, thread_name, body in parsed
        if stype == chosen
    ]


def _classify_captcha_body(body: str) -> Tuple[Optional[str], Dict[str, Any]]:
    """Identify the CAPTCHA lifecycle event encoded in a cleaned log message."""
    lower = body.lower()
    attempt_match = _OCR_ATTEMPT_RE.search(body)
    if attempt_match:
        return "attempt", {
            "attempt_no": int(attempt_match.group(1)),
            "ocr_text": attempt_match.group(2),
        }
    if "captcha ocr attempt" in lower:
        return "attempt", {"attempt_no": None, "ocr_text": ""}
    if "captcha accepted" in lower:
        return "accepted", {}
    if "invalid captcha" in lower:
        return "rejected", {}
    if "refreshing captcha" in lower:
        return "refresh", {}
    if "captcha_blocked" in lower:
        return "blocked", {}
    if "captcha attempt error" in lower:
        return "error", {}
    return None, {}


def _analyze_job_captcha_logs(
    job: Optional[ScrapeJob],
    raw_logs: List[ScrapeLog],
    job_id: str,
) -> Dict[str, Any]:
    """Compute retry counts, OCR accuracy %, and attempt-level verification for one job."""
    canonical = _select_canonical_job_logs(raw_logs)

    total_attempts = 0
    total_accepted = 0
    total_rejected = 0
    total_refreshes = 0
    total_blocked = 0
    first_try_solves = 0
    last_attempt_at: Optional[str] = None
    last_solved_at: Optional[str] = None

    pending_by_thread: Dict[str, Dict[str, Any]] = {}
    retries_in_solve: Dict[str, int] = {}
    attempts_detail: List[Dict[str, Any]] = []
    canonical_events: List[Dict[str, Any]] = []

    for log, thread_name, body in canonical:
        event_kind, meta = _classify_captcha_body(body)
        if not event_kind:
            continue

        ts_iso = log.created_at.isoformat() if log.created_at else None
        canonical_events.append({
            "id": log.id,
            "job_id": job_id,
            "level": log.level,
            "message": body,
            "thread": thread_name,
            "event_kind": event_kind,
            "timestamp": ts_iso,
        })

        if event_kind == "attempt":
            total_attempts += 1
            last_attempt_at = ts_iso or last_attempt_at
            prev_pending = pending_by_thread.get(thread_name)
            if prev_pending and prev_pending.get("is_correct") is None:
                prev_pending["verdict"] = "Unresolved"

            attempt_rec = {
                "id": log.id,
                "thread": thread_name,
                "attempt_no": meta.get("attempt_no"),
                "ocr_text": meta.get("ocr_text", ""),
                "is_retry": retries_in_solve.get(thread_name, 0) > 0,
                "is_correct": None,
                "verdict": "Unresolved",
                "timestamp": ts_iso,
            }
            pending_by_thread[thread_name] = attempt_rec
            attempts_detail.append(attempt_rec)

        elif event_kind == "accepted":
            total_accepted += 1
            last_attempt_at = ts_iso or last_attempt_at
            last_solved_at = ts_iso or last_solved_at
            pending = pending_by_thread.pop(thread_name, None)
            if pending is not None:
                pending["is_correct"] = True
                pending["verdict"] = "Correct"
                if (
                    retries_in_solve.get(thread_name, 0) == 0
                    and (pending.get("attempt_no") in (1, None))
                ):
                    first_try_solves += 1
            elif retries_in_solve.get(thread_name, 0) == 0:
                first_try_solves += 1
            retries_in_solve[thread_name] = 0

        elif event_kind == "rejected":
            total_rejected += 1
            last_attempt_at = ts_iso or last_attempt_at
            retries_in_solve[thread_name] = retries_in_solve.get(thread_name, 0) + 1
            pending = pending_by_thread.pop(thread_name, None)
            if pending is not None:
                pending["is_correct"] = False
                pending["verdict"] = "Incorrect"

        elif event_kind == "refresh":
            total_refreshes += 1

        elif event_kind == "blocked":
            total_blocked += 1
            pending = pending_by_thread.pop(thread_name, None)
            if pending is not None and pending.get("is_correct") is None:
                pending["is_correct"] = False
                pending["verdict"] = "Blocked"
            retries_in_solve[thread_name] = 0

        elif event_kind == "error":
            retries_in_solve[thread_name] = retries_in_solve.get(thread_name, 0) + 1
            pending = pending_by_thread.pop(thread_name, None)
            if pending is not None:
                pending["is_correct"] = False
                pending["verdict"] = "Error"

    retries_used = max(total_attempts - total_accepted, total_rejected) if total_attempts > 0 else 0
    ocr_accuracy = round((total_accepted / total_attempts) * 100, 1) if total_attempts > 0 else None

    total_sessions = total_accepted + total_blocked
    if total_sessions > 0:
        solve_rate = round((total_accepted / total_sessions) * 100, 1)
    elif total_attempts > 0:
        solve_rate = 0.0
    else:
        solve_rate = None

    avg_attempts = (
        round(total_attempts / total_accepted, 2)
        if total_accepted > 0
        else (float(total_attempts) if total_attempts > 0 else None)
    )

    if total_attempts == 0:
        verification_status = "NO_CAPTCHA_NEEDED"
        verification_label = "No CAPTCHA Used"
        is_correct = True
    elif total_accepted > 0 and total_blocked == 0:
        if retries_used == 0:
            verification_status = "VERIFIED_FIRST_TRY"
            verification_label = "Correct (1st-Try)"
        else:
            verification_status = "VERIFIED_WITH_RETRIES"
            verification_label = "Correct (With Retries)"
        is_correct = True
    elif total_accepted > 0 and total_blocked > 0:
        verification_status = "PARTIAL_BLOCKED"
        verification_label = "Partial (Had Blocked)"
        is_correct = False
    else:
        verification_status = "FAILED"
        verification_label = "Incorrect / Blocked"
        is_correct = False

    return {
        "job_id": job_id,
        "district_name": job.district_name if job else "Unknown",
        "start_page": job.start_page if job else None,
        "end_page": job.end_page if job else None,
        "job_status": job.status if job else "UNKNOWN",
        "projects_extracted": job.projects_extracted if job else 0,
        "projects_failed": job.projects_failed if job else 0,
        "started_at": job.started_at.isoformat() if job and job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job and job.completed_at else None,
        "created_at": job.created_at.isoformat() if job and job.created_at else None,
        "total_attempts": total_attempts,
        "total_accepted": total_accepted,
        "total_rejected": total_rejected,
        "retries_used": retries_used,
        "total_refreshes": total_refreshes,
        "total_blocked": total_blocked,
        "first_try_solves": first_try_solves,
        "ocr_accuracy_percent": ocr_accuracy,
        "solve_rate_percent": solve_rate,
        "avg_attempts_per_solve": avg_attempts,
        "is_correct": is_correct,
        "verification_status": verification_status,
        "verification_label": verification_label,
        "attempts": list(reversed(attempts_detail)),
        "_last_attempt_at": last_attempt_at,
        "_last_solved_at": last_solved_at,
        "_events": canonical_events,
    }


def get_captcha_operational_metrics(db: Session) -> Dict[str, Any]:
    """Aggregate deduplicated overall and per-job CAPTCHA operational metrics from scrape_logs."""
    try:
        jobs = db.query(ScrapeJob).order_by(desc(ScrapeJob.created_at)).all()
        job_map = {j.job_id: j for j in jobs}

        raw_logs = (
            db.query(ScrapeLog)
            .filter(
                or_(
                    ScrapeLog.message.ilike("%Captcha%"),
                    ScrapeLog.message.ilike("%CAPTCHA%"),
                )
            )
            .order_by(ScrapeLog.id.asc())
            .all()
        )

        logs_by_job: Dict[str, List[ScrapeLog]] = {}
        for log in raw_logs:
            logs_by_job.setdefault(log.job_id, []).append(log)

        ordered_job_ids: List[str] = [j.job_id for j in jobs]
        for jid in logs_by_job:
            if jid not in job_map:
                ordered_job_ids.append(jid)

        job_breakdown: List[Dict[str, Any]] = []
        all_events: List[Dict[str, Any]] = []

        attempts_count = 0
        accepted_count = 0
        rejected_count = 0
        blocked_count = 0
        refreshes_count = 0
        retries_count = 0
        first_try_count = 0
        last_attempt_at: Optional[str] = None
        last_solved_at: Optional[str] = None

        for jid in ordered_job_ids:
            analysis = _analyze_job_captcha_logs(job_map.get(jid), logs_by_job.get(jid, []), jid)
            events = analysis.pop("_events", [])
            job_last_attempt = analysis.pop("_last_attempt_at", None)
            job_last_solved = analysis.pop("_last_solved_at", None)

            attempts_count += analysis["total_attempts"]
            accepted_count += analysis["total_accepted"]
            rejected_count += analysis["total_rejected"]
            blocked_count += analysis["total_blocked"]
            refreshes_count += analysis["total_refreshes"]
            retries_count += analysis["retries_used"]
            first_try_count += analysis["first_try_solves"]
            all_events.extend(events)

            if job_last_attempt and (last_attempt_at is None or job_last_attempt > last_attempt_at):
                last_attempt_at = job_last_attempt
            if job_last_solved and (last_solved_at is None or job_last_solved > last_solved_at):
                last_solved_at = job_last_solved

            job_breakdown.append(analysis)

        total_sessions = accepted_count + blocked_count
        if total_sessions > 0:
            solve_rate = round((accepted_count / total_sessions) * 100, 1)
        elif accepted_count > 0:
            solve_rate = 100.0
        else:
            solve_rate = 100.0 if attempts_count == 0 else 0.0

        ocr_accuracy = (
            round((accepted_count / attempts_count) * 100, 1)
            if attempts_count > 0
            else 100.0
        )

        avg_attempts = (
            round(attempts_count / accepted_count, 2)
            if accepted_count > 0
            else (round(attempts_count, 2) if attempts_count > 0 else 1.0)
        )

        all_events.sort(key=lambda e: e["id"], reverse=True)
        recent_events = all_events[:15]

        return {
            "total_attempts": attempts_count,
            "total_accepted": accepted_count,
            "total_rejected": rejected_count,
            "total_retries": retries_count,
            "total_blocked": blocked_count,
            "total_refreshes": refreshes_count,
            "first_try_solves": first_try_count,
            "ocr_accuracy_percent": ocr_accuracy,
            "solve_rate_percent": solve_rate,
            "avg_attempts_per_solve": avg_attempts,
            "last_attempt_at": last_attempt_at,
            "last_solved_at": last_solved_at,
            "job_breakdown": job_breakdown,
            "recent_events": recent_events,
        }
    except Exception as e:
        return {
            "total_attempts": 0,
            "total_accepted": 0,
            "total_rejected": 0,
            "total_retries": 0,
            "total_blocked": 0,
            "total_refreshes": 0,
            "first_try_solves": 0,
            "ocr_accuracy_percent": 100.0,
            "solve_rate_percent": 100.0,
            "avg_attempts_per_solve": 1.0,
            "last_attempt_at": None,
            "last_solved_at": None,
            "job_breakdown": [],
            "recent_events": [],
            "error": str(e),
        }


def check_captcha_health(db: Session, run_self_test: bool = True) -> Dict[str, Any]:
    """Perform a complete health check of the CAPTCHA OCR subsystem and return operational metrics."""
    tess_path = find_tesseract_path()
    tess_version = get_tesseract_version(tess_path)
    tess_installed = bool(tess_path)

    cv2_installed = cv2 is not None
    cv2_version = getattr(cv2, "__version__", None) if cv2 else None
    clahe_supported = cv2_installed and hasattr(cv2, "createCLAHE")

    pil_installed = Image is not None
    pil_version = getattr(Image, "__version__", None) if Image else None

    # Determine status
    if tess_installed and cv2_installed:
        status = "healthy"
        status_label = "Operational (Dual-Engine: OpenCV + Tesseract)"
    elif tess_installed and pil_installed:
        status = "degraded"
        status_label = "Degraded (OpenCV missing; using PIL grayscale fallback)"
    else:
        status = "unhealthy"
        status_label = "Offline (Tesseract OCR executable not detected)"

    self_test_res = run_synthetic_ocr_test(tess_path) if run_self_test else None
    metrics = get_captcha_operational_metrics(db)

    return {
        "status": status,
        "status_label": status_label,
        "timestamp": datetime.now().isoformat(),
        "engine": {
            "tesseract": {
                "installed": tess_installed,
                "path": tess_path,
                "version": tess_version,
            },
            "opencv": {
                "installed": cv2_installed,
                "version": cv2_version,
                "clahe_supported": clahe_supported,
            },
            "pillow": {
                "installed": pil_installed,
                "version": pil_version,
            },
        },
        "self_test": self_test_res,
        "metrics": metrics,
    }
