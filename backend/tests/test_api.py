"""Unit and integration tests for RERA Insight backend."""
import sys
import os
import time
import pytest
from pydantic import ValidationError
from sqlalchemy import func

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.database.session import SessionLocal, init_db
from app.models.models import Project, ScrapeJob
from app.repositories.scraper_repository import ScraperRepository
from app.services.project_service import ProjectService
from app.services.scraper_service import ScraperService
from app.schemas.scraper import StartJobRequest
from scraper.core.certificate import CertificateExtractor
from scraper.core.config import ScraperConfig
from scraper.core.logger import ScraperLogger


@pytest.fixture(scope="module")
def db_session():
    init_db()
    db = SessionLocal()
    yield db
    db.close()


def test_database_initialization(db_session):
    total = db_session.query(Project).count()
    assert total >= 10, f"Expected at least 10 projects, found {total}"


def test_project_listing_and_filtering(db_session):
    service = ProjectService(db_session)
    res = service.list_projects(page=1, page_size=5)
    assert res.total >= 10
    assert len(res.data) == 5
    assert res.page == 1
    assert res.total_pages >= 2

    # Search by RERA ID
    search_res = service.list_projects(search="P52000000003")
    assert search_res.total == 1
    assert search_res.data[0].rera_id == "P52000000003"
    assert search_res.data[0].project_name in ("Delta Tower", "Bliss Studio")

    # Search by promoter
    promo_res = service.list_projects(search="P52000000480")
    assert promo_res.total == 1
    assert promo_res.data[0].project_name in ("Shree Siddhivinayak Residency", "MORAJ MAA SHRISHTI")


def test_project_detail(db_session):
    service = ProjectService(db_session)
    project = service.get_project("P52000000003")
    assert project is not None
    assert project.rera_id == "P52000000003"
    assert project.district == "Raigarh"
    assert project.state_ut.upper() == "MAHARASHTRA"


def test_analytics_endpoints(db_session):
    service = ProjectService(db_session)
    overview = service.get_overview()
    assert overview["total_projects"] >= 10
    assert overview["active_projects"] >= 1
    assert overview["completed_projects"] >= 0
    assert overview["total_districts"] >= 1

    districts = service.get_districts()
    assert len(districts) >= 1
    district_names = [d["district"] for d in districts]
    assert "Raigarh" in district_names or "Pune" in district_names

    status_stats = service.get_status_breakdown()
    assert len(status_stats) >= 1

    trend = service.get_registration_trend()
    assert isinstance(trend, list)


def test_status_and_overview_aggregates_match_database_records(db_session):
    service = ProjectService(db_session)
    statuses = service.get_status_breakdown()
    total_projects = db_session.query(func.count(Project.rera_id)).scalar() or 0
    missing_status_count = (
        db_session.query(func.count(Project.rera_id))
        .filter(
            (Project.project_status.is_(None))
            | (func.trim(Project.project_status) == "")
        )
        .scalar()
        or 0
    )
    overview = service.get_overview()

    assert sum(item["count"] for item in statuses) == total_projects
    assert overview["total_projects"] == total_projects
    assert overview["active_projects"] == (
        db_session.query(func.count(Project.rera_id))
        .filter(func.lower(func.trim(Project.project_status)) == "active")
        .scalar()
        or 0
    )
    assert overview["completed_projects"] == (
        db_session.query(func.count(Project.rera_id))
        .filter(func.lower(func.trim(Project.project_status)) == "completed")
        .scalar()
        or 0
    )
    if missing_status_count:
        assert next(item["count"] for item in statuses if item["status"] == "Unknown") == missing_status_count

    districts = service.get_districts()
    assert sum(item["count"] for item in districts) == (
        db_session.query(func.count(Project.rera_id))
        .filter(Project.district.isnot(None), func.trim(Project.district) != "")
        .scalar()
        or 0
    )
    assert overview["total_districts"] == len(districts)

    recent = service.list_projects(
        page=1,
        page_size=max(total_projects, 1),
        sort_by="scraped_at",
        sort_dir="desc",
    )
    timestamps = [item.scraped_at for item in recent.data if item.scraped_at is not None]
    assert timestamps == sorted(timestamps, reverse=True)


def test_data_quality_metrics(db_session):
    service = ProjectService(db_session)
    dq = service.get_data_quality()
    assert dq["total_records"] >= 10
    assert dq["records_with_coordinates"] >= 10
    assert dq["cert_extraction_rate"] >= 0.0
    assert dq["completeness_score"] > 80.0


def test_scraper_job_lifecycle(db_session):
    from app.api.routes.scraper import cancel_scraping_job

    repo = ScraperRepository(db_session)
    jobs = repo.list_jobs()
    assert len(jobs) >= 1
    job_districts = [j.district_name for j in jobs]
    assert len(job_districts) >= 1 and any(j in job_districts for j in ["Raigarh", "Pune", "Mumbai City", ""])

    # Find job that has logs, or verify logs retrieval
    all_logs = []
    for j in jobs:
        logs = repo.get_logs(j.job_id)
        if logs:
            all_logs = logs
            break
    assert len(all_logs) >= 1


def test_scraper_detached_instance_fix_and_dto(db_session):
    """Verify start_job returns a complete, serialized DTO dict without DetachedInstanceError."""
    # Ensure no running job
    running = db_session.query(ScrapeJob).filter(ScrapeJob.status.in_(["STARTING", "RUNNING"])).all()
    for r in running:
        r.status = "COMPLETED"
    db_session.commit()

    service = ScraperService.get_instance()
    req = StartJobRequest(
        district_name="Raigarh",
        district_code="520",
        start_page=1,
        end_page=2,
        max_workers=1,
        headless=True
    )
    job_dto = service.start_job(req)
    assert isinstance(job_dto, dict)
    assert "job_id" in job_dto
    assert job_dto["status"] == "STARTING"
    assert job_dto["district_name"] == "Raigarh"
    assert "projects_extracted" in job_dto
    assert "current_page" in job_dto
    assert job_dto["started_at"] is None

    # Cancel the started job cleanly
    cancellation = cancel_scraping_job(job_dto["job_id"], db=db_session)
    assert cancellation["status"] in ("CANCELLING", "CANCELLED")
    deadline = time.monotonic() + 15
    cancelled_job = None
    while time.monotonic() < deadline:
        db_session.expire_all()
        cancelled_job = db_session.query(ScrapeJob).filter(
            ScrapeJob.job_id == job_dto["job_id"]
        ).one()
        if cancelled_job.status == "CANCELLED":
            break
        time.sleep(0.1)
    assert cancelled_job is not None
    assert cancelled_job.status == "CANCELLED"
    assert cancelled_job.completed_at is not None


def test_scraper_schema_page_validation():
    """Verify that end_page < start_page is caught by Pydantic validation."""
    with pytest.raises(ValidationError):
        StartJobRequest(
            district_name="Raigarh",
            district_code="520",
            start_page=5,
            end_page=2,
        )


def test_scraper_worker_count_limit():
    for worker_count in range(1, 5):
        assert StartJobRequest(max_workers=worker_count).max_workers == worker_count
    with pytest.raises(ValidationError):
        StartJobRequest(max_workers=5)


def test_certificate_extractor_optimization():
    """Verify CertificateExtractor quickly detects absence of certificate button."""
    config = ScraperConfig(cert_load_timeout=2)
    logger = ScraperLogger()
    extractor = CertificateExtractor(config, logger)

    # Calling extract_cert_fields_from_text on sample certificate text
    sample_text = (
        "MAHARASHTRA REAL ESTATE REGULATORY AUTHORITY\n"
        "REGISTRATION CERTIFICATE OF PROJECT\n"
        "Commencing From: 01/06/2018 and ending with 31/12/2024\n"
        "Dated: 15/05/2018\n"
    )
    fields = extractor.extract_cert_fields_from_text(sample_text)
    assert fields["commencing_from"] == "01-06-2018"
    assert fields["ending_with"] == "31-12-2024"
    assert fields["leftmost_date"] == "15-05-2018"


def test_smart_date_comparison_logic():
    """Verify smart last modified date comparison matches user test specification."""
    from scraper.core.date_utils import compare_last_modified, format_date_display

    # Example 1: Date matches -> Skip
    action1, reason1 = compare_last_modified("10-08-2026", "10-08-2026")
    assert action1 == "UNCHANGED_SKIPPED"
    assert "matches" in reason1.lower()

    # Example 2: Date changed -> Re-scrape and Update
    action2, reason2 = compare_last_modified("12-07-2026", "18-08-2026")
    assert action2 == "UPDATED_RESCRAPED"
    assert "changed" in reason2.lower()

    # Example 3: Existing Not Found -> New Project
    action3, reason3 = compare_last_modified(None, "20-08-2026")
    assert action3 == "NEW"

    # Example 4: Multi-format comparison (ISO vs DD-MM-YYYY)
    action4, reason4 = compare_last_modified("18-08-2026", "2026-08-18")
    assert action4 == "UNCHANGED_SKIPPED"

    # Example 5: Missing or invalid website date -> Must NOT assume unchanged! Must re-scrape
    action5, reason5 = compare_last_modified("10-08-2026", None)
    assert action5 == "UPDATED_RESCRAPED"
    action6, reason6 = compare_last_modified("10-08-2026", "Not Available")
    assert action6 == "UPDATED_RESCRAPED"

    # Date display format normalization
    assert format_date_display("2026-11-10") == "10-11-2026"
    assert format_date_display("10/11/2026") == "10-11-2026"
    assert format_date_display(None) == "Not Available"


def test_preview_endpoint(db_session):
    """Verify POST /api/scraper/preview searches DB and returns preview matches."""
    from app.api.routes.scraper import preview_scraping_job
    from app.schemas.scraper import ScrapePreviewRequest

    req = ScrapePreviewRequest(
        district_name="Raigarh",
        search_query="",
        pincode="",
    )
    res = preview_scraping_job(req, db=db_session)
    assert res.matching_in_database >= 1
    assert len(res.existing_projects) >= 1
    assert "rera_id" in res.existing_projects[0]
    assert "last_modified" in res.existing_projects[0]


def test_csv_writer_inplace_update(tmp_path):
    """Verify CsvWriter updates existing row in place by RERA ID without duplicating rows."""
    from scraper.core.csv_writer import CsvWriter
    import pandas as pd

    test_csv = str(tmp_path / "test_output.csv")
    config = ScraperConfig(output_csv=test_csv)
    logger = ScraperLogger()
    writer = CsvWriter(config=config, logger=logger)

    # 1. Write initial row
    initial_row = pd.DataFrame([{
        "Registration Number": "P51900000070",
        "Project Name": "A. M. Residency",
        "District": "Mumbai City",
        "State/UT": "MAHARASHTRA",
        "Last Modified": "10-08-2026",
        "Promoter Name": "Alfa Mana",
    }])
    writer.save_scraped_project_row(initial_row, test_csv)

    # Verify CSV has 1 row
    df1 = pd.read_csv(test_csv)
    assert len(df1) == 1
    assert df1.iloc[0]["Registration Number"] == "P51900000070"
    assert df1.iloc[0]["Last Modified"] == "10-08-2026"
    assert df1.iloc[0]["Promoter Name"] == "Alfa Mana"

    # 2. Update existing row with newer last modified and updated promoter name, but missing District
    updated_row = pd.DataFrame([{
        "Registration Number": "P51900000070",
        "Project Name": "A. M. Residency Updated",
        "Last Modified": "18-08-2026",
        "Promoter Name": "Alfa Mana Realtors Pvt Ltd",
    }])
    writer.save_scraped_project_row(updated_row, test_csv, is_update=True)

    # Verify CSV still has only 1 row (no duplicate) and preserved prior District
    df2 = pd.read_csv(test_csv)
    assert len(df2) == 1
    assert df2.iloc[0]["Registration Number"] == "P51900000070"
    assert df2.iloc[0]["Last Modified"] == "18-08-2026"
    assert df2.iloc[0]["Project Name"] == "A. M. Residency Updated"
    assert df2.iloc[0]["Promoter Name"] == "Alfa Mana Realtors Pvt Ltd"
    assert df2.iloc[0]["District"] == "Mumbai City"  # Preserved!


def test_csv_import_recombines_split_columns():
    """CSV import restores long values split across numbered continuation columns."""
    import pandas as pd
    from import_csv import recombine_split_columns

    df = pd.DataFrame([{
        "bhk_details_part3": "C",
        "bhk_details": "A",
        "bhk_details_part2": "B",
        "Promoter_Details": "Name",
        "Promoter_Details_part2": " Inc.",
        "Project Name": "Unchanged",
    }])

    result = recombine_split_columns(df)

    assert result.loc[0, "bhk_details"] == "ABC"
    assert result.loc[0, "Promoter_Details"] == "Name Inc."
    assert result.loc[0, "Project Name"] == "Unchanged"
    assert "bhk_details_part2" not in result.columns
    assert "bhk_details_part3" not in result.columns
    assert "Promoter_Details_part2" not in result.columns


def test_optional_page_range_validation():
    """Verify that StartJobRequest supports both custom page ranges and all-pages mode."""
    # 1. Valid custom page range (e.g. 10 to 50)
    req_range = StartJobRequest(
        scrape_all_pages=False,
        start_page=10,
        end_page=50,
        search_query="Immense Heights",
    )
    assert req_range.scrape_all_pages is False
    assert req_range.start_page == 10
    assert req_range.end_page == 50

    # 2. Invalid custom page range (start > end) must raise validation error
    with pytest.raises(ValidationError):
        StartJobRequest(
            scrape_all_pages=False,
            start_page=50,
            end_page=10,
        )

    # 3. All pages mode (scrape_all_pages=True) allows end_page=None
    req_all = StartJobRequest(
        scrape_all_pages=True,
        start_page=1,
        end_page=None,
        search_query="Immense Heights",
    )
    assert req_all.scrape_all_pages is True
    assert req_all.start_page == 1
    assert req_all.end_page is None


def test_website_health_classifies_blocks_separately_from_server_errors():
    from app.services.website_health_service import classify_http_response

    assert classify_http_response(401, "")[0] == "BLOCKED"
    assert classify_http_response(403, "")[0] == "BLOCKED"
    assert classify_http_response(429, "")[0] == "BLOCKED"
    assert classify_http_response(200, "Please solve this CAPTCHA")[0] == "BLOCKED"
    assert classify_http_response(503, "Service Unavailable")[0] == "NOT_WORKING"
    assert classify_http_response(200, "<select id='edit-project-district'></select>")[0] == "WORKING"
    assert classify_http_response(200, "MahaRERA has loaded")[0] == "NOT_WORKING"

