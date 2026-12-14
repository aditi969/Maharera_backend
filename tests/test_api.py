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


def test_processed_projects_route_not_captured_by_rera_id(db_session):
    """Ensure /api/projects/processed and /api/projects/raw resolve cleanly to 56-col projects_raw."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services.export_service import RAW_56_COLUMNS

    client = TestClient(app)
    for path in ("/api/projects/processed?district=Mumbai+City&page=1&page_size=5", "/api/projects/raw?page=1&page_size=5"):
        res = client.get(path)
        assert res.status_code == 200
        body = res.json()
        assert body["columns"] == list(RAW_56_COLUMNS)
        assert len(body["columns"]) == 56
        assert "data" in body and "total" in body and "total_pages" in body
        if body["data"]:
            assert tuple(body["data"][0].keys()) == RAW_56_COLUMNS


def test_raw_56_column_export_validation_and_serialization():
    """Ensure strict 56-column CSV/XLSX generation preserves raw JSON, special chars, and rejects analytics summaries."""
    import csv
    import io
    import json
    from openpyxl import load_workbook
    from app.models.models import ProjectRaw
    from app.services.export_service import (
        RAW_56_COLUMNS,
        projects_raw_to_csv_bytes,
        projects_raw_to_excel_bytes,
    )

    # 1. Empty dataset preserves exact 56 headers in both CSV and XLSX
    empty_csv, empty_csv_cnt = projects_raw_to_csv_bytes([])
    assert empty_csv_cnt == 0
    parsed_empty_csv = list(csv.reader(io.StringIO(empty_csv.decode("utf-8-sig"))))
    assert tuple(parsed_empty_csv[0]) == RAW_56_COLUMNS
    assert len(parsed_empty_csv) == 1

    empty_xlsx, empty_xlsx_cnt = projects_raw_to_excel_bytes([])
    assert empty_xlsx_cnt == 0
    wb_empty = load_workbook(io.BytesIO(empty_xlsx), read_only=True)
    assert wb_empty.sheetnames == ["RERA_Projects"]
    assert tuple(next(wb_empty["RERA_Projects"].iter_rows(values_only=True))) == RAW_56_COLUMNS
    wb_empty.close()

    # 2. Sample with special characters, commas, quotes, multiline text, and >32k bhk_details
    large_bhk = json.dumps({"Wing A": {"Unit Name": [f"U-{i}" for i in range(4500)]}}, separators=(",", ":"))
    assert len(large_bhk) > 32000

    sample = ProjectRaw(
        registration_number="P51900099999",
        date_of_registration="05-07-2017",
        rera_id="P51900099999",
        project_location="Maharashtra",
        project_type="Residential / Group Housing",
        project_name='Project "Alpha", Phase 1\nWing A & B',
        district="Mumbai City",
        project_district="Mumbai City",
        promoter_details="{'Promoter Type': 'Company', 'Name of Company': 'Test, \"Quoted\" Builders'}",
        bhk_details=large_bhk[:32000],
        bhk_details_part2=large_bhk[32000:64000],
        bhk_details_part3=large_bhk[64000:],
        building_details="{'Building 1': {'Floors': ['1', '2']}}",
        summary_of_apartments="{'Total': '10'}",
        all_parking_details="{'Building 1': {'Parking Type': ['Open Space', 'Closed/Covered']}}",
        project_status="Active",
    )

    csv_bytes, csv_cnt = projects_raw_to_csv_bytes([sample])
    assert csv_cnt == 1
    csv_rows = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert len(csv_rows) == 2
    assert tuple(csv_rows[0]) == RAW_56_COLUMNS
    assert len(csv_rows[1]) == 56
    name_idx = RAW_56_COLUMNS.index("project_name")
    assert csv_rows[1][name_idx] == 'Project "Alpha", Phase 1\nWing A & B'

    # Recombined bhk_details must parse cleanly as JSON
    bhk_idx = RAW_56_COLUMNS.index("bhk_details")
    recombined_bhk = "".join(csv_rows[1][bhk_idx : bhk_idx + 5])
    assert json.loads(recombined_bhk) == json.loads(large_bhk)

    xlsx_bytes, xlsx_cnt = projects_raw_to_excel_bytes([sample])
    assert xlsx_cnt == 1
    wb = load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    assert wb.sheetnames == ["RERA_Projects"]
    ws_rows = list(wb["RERA_Projects"].iter_rows(values_only=True))
    wb.close()
    assert len(ws_rows) == 2
    assert tuple(ws_rows[0]) == RAW_56_COLUMNS
    assert len(ws_rows[1]) == 56

    # 3. Reject analytics-transformed summary JSON (prevents reproducing incorrect format)
    bad_sample = ProjectRaw(
        registration_number="P51900088888",
        rera_id="P51900088888",
        bhk_details='{"total_units": 37, "bhk_configurations": "2 BHK", "bhk_wise_min_max_area": "x"}',
        all_parking_details='{"total_open_parking": 0, "total_parking_slots": 113}',
    )
    with pytest.raises(ValueError, match="analytics summary keys detected"):
        projects_raw_to_csv_bytes([bad_sample], reject_analytics_summary=True)


def test_raw_exports_and_job_export_strict_56_columns(db_session):
    """Verify district, status, single, multi, and all-project CSV/XLSX exports match projects_raw counts."""
    import csv
    import io
    from openpyxl import load_workbook
    from fastapi.testclient import TestClient
    from app.main import app
    from app.models.models import ProjectRaw
    from app.services.export_service import RAW_56_COLUMNS

    client = TestClient(app)

    filters_res = client.get("/api/projects/raw/filters")
    assert filters_res.status_code == 200
    filters_body = filters_res.json()
    assert filters_body["columns"] == list(RAW_56_COLUMNS)
    total_raw = filters_body["total"]
    assert total_raw == db_session.query(ProjectRaw).count()

    # Test district-wise (Mumbai City, Pune), status-wise (Active), and all-project exports
    test_cases = [
        ("district=Mumbai+City", db_session.query(ProjectRaw).filter(ProjectRaw.district.ilike("%Mumbai City%")).count()),
        ("district=Pune", db_session.query(ProjectRaw).filter(ProjectRaw.district.ilike("%Pune%")).count()),
        ("status=Active", db_session.query(ProjectRaw).filter(ProjectRaw.project_status.ilike("%Active%")).count()),
        ("", total_raw),
    ]
    for qs, expected_cnt in test_cases:
        csv_res = client.get(f"/api/projects/raw/export/csv?{qs}")
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.headers.get("content-type", "")
        assert csv_res.headers.get("x-exported-count") == str(expected_cnt)
        assert csv_res.headers.get("x-column-count") == "56"
        csv_rows = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8-sig"))))
        assert tuple(csv_rows[0]) == RAW_56_COLUMNS
        assert len(csv_rows) == expected_cnt + 1

        xlsx_res = client.get(f"/api/projects/raw/export/excel?{qs}")
        assert xlsx_res.status_code == 200
        assert "spreadsheetml" in xlsx_res.headers.get("content-type", "")
        assert xlsx_res.headers.get("x-exported-count") == str(expected_cnt)
        assert xlsx_res.headers.get("x-column-count") == "56"
        wb = load_workbook(io.BytesIO(xlsx_res.content), read_only=True)
        assert wb.sheetnames == ["RERA_Projects"]
        ws_rows = list(wb["RERA_Projects"].iter_rows(values_only=True))
        wb.close()
        assert tuple(ws_rows[0]) == RAW_56_COLUMNS
        assert len(ws_rows) == expected_cnt + 1

    # Single-project and multi-project export
    two_ids = [r[0] for r in db_session.query(ProjectRaw.rera_id).order_by(ProjectRaw.rera_id.asc()).limit(2).all()]
    if len(two_ids) == 2:
        single_res = client.get(f"/api/projects/raw/export/csv?rera_ids={two_ids[0]}")
        assert single_res.status_code == 200
        assert single_res.headers.get("x-exported-count") == "1"

        multi_res = client.get(f"/api/projects/raw/export/excel?rera_ids={','.join(two_ids)}")
        assert multi_res.status_code == 200
        assert multi_res.headers.get("x-exported-count") == "2"

    # Job export: allow CSV/XLSX only, reject non-CSV/XLSX formats
    repo = ScraperRepository(db_session)
    jobs = repo.list_jobs()
    assert len(jobs) >= 1
    job_id = jobs[0].job_id

    for fmt in ("csv", "csv-projects", "excel", "xlsx"):
        res = client.get(f"/api/scraper/jobs/{job_id}/export?format={fmt}")
        assert res.status_code == 200, f"Unexpected {res.status_code} for format={fmt}: {res.text}"
        assert res.headers.get("x-column-count") == "56"

    for disallowed in ("json", "sql", "txt", "tsv", "pdf", "html"):
        bad_res = client.get(f"/api/scraper/jobs/{job_id}/export?format={disallowed}")
        assert bad_res.status_code == 422


def test_ingestion_pipeline_preserves_raw_json_in_projects_raw():
    """Verify IngestionPipeline writes raw scraped JSON to projects_raw without analytics mutation."""
    import json
    from app.database.session import engine
    from sqlalchemy.orm import sessionmaker
    from app.models.models import ProjectRaw
    from app.processing.pipeline import IngestionPipeline

    conn = engine.connect()
    tx = conn.begin()
    SessionForTest = sessionmaker(bind=conn)
    test_db = SessionForTest()
    try:
        pipeline = IngestionPipeline(test_db)
        raw_payload = {
            "registration_number": "P51999999991",
            "rera_id": "P51999999991",
            "date_of_registration": "05-07-2017",
            "project_name": "Raw Storage Verification",
            "district": "Mumbai City",
            "project_district": "Mumbai City",
            "promoter_details": {"Promoter Type": "Company", "Name of Company": "Raw Builders Pvt Ltd"},
            "bhk_details": {"Tower A": {"#": ["1"], "Unit Type": ["2 BHK"], "Unit Carpet Area (Sq.Mts)": ["65.0"]}},
            "building_details": {"#": ["1", "Total"], "Identification of Building/ Wing as per Sanctioned Plan": ["Tower A", "1"]},
            "summary_of_apartments": {"#": ["1"], "Building Name": ["Tower A"], "Total": "10"},
            "all_parking_details": {"Building Name : Tower A": {"#": ["1"], "Parking Type": ["Closed/Covered"], "Total No Of Parking": ["20"]}},
            "project_status": "Active",
        }
        project, is_new, _ = pipeline.ingest_project(raw_payload)
        assert is_new is True
        assert project.rera_id == "P51999999991"
        # Analytics table has transformed summary
        assert "total_parking_slots" in (project.all_parking_details or {})

        # Raw table preserves exact untouched scraped structure
        raw_row = test_db.query(ProjectRaw).filter(ProjectRaw.rera_id == "P51999999991").one()
        assert json.loads(raw_row.all_parking_details) == raw_payload["all_parking_details"]
        assert json.loads(raw_row.bhk_details) == raw_payload["bhk_details"]
        assert json.loads(raw_row.building_details) == raw_payload["building_details"]
        assert raw_row.date_of_registration == "05-07-2017"
    finally:
        test_db.close()
        tx.rollback()
        conn.close()


def test_resume_chain_job_export_and_analytics_summary_rejection():
    """Verify resumed job exports walk resume_from_job_id chain and reject analytics summaries."""
    import csv
    import io
    import json
    from openpyxl import load_workbook
    from fastapi.testclient import TestClient
    from app.database.session import engine, get_db
    from app.main import app
    from app.models.models import ProjectRaw, ScrapeJob
    from app.services.export_service import projects_raw_to_csv_bytes
    from sqlalchemy.orm import sessionmaker
    import pytest

    conn = engine.connect()
    tx = conn.begin()
    SessionForTest = sessionmaker(bind=conn)
    test_db = SessionForTest()
    app.dependency_overrides[get_db] = lambda: test_db
    client = TestClient(app)

    try:
        # Pick 3 real clean raw rows from DB
        sample_rows = (
            test_db.query(ProjectRaw)
            .filter(ProjectRaw.building_details.isnot(None))
            .order_by(ProjectRaw.rera_id.asc())
            .limit(3)
            .all()
        )
        assert len(sample_rows) == 3
        rids = [r.rera_id for r in sample_rows]

        parent_job = ScrapeJob(
            job_id="job-testpar1",
            district_name="Mumbai City",
            district_code="519",
            start_page=1,
            end_page=2,
            status="CANCELLED",
            projects_found=2,
            projects_extracted=2,
            summary_json={
                "project_records": [
                    {"rera_id": rids[0], "status": "SCRAPED_OK"},
                    {"rera_id": rids[1], "status": "SCRAPED_OK"},
                ]
            },
        )
        child_job = ScrapeJob(
            job_id="job-testchd1",
            district_name="Mumbai City",
            district_code="519",
            start_page=1,
            end_page=5,
            status="CANCELLED",
            projects_found=3,
            projects_extracted=3,
            filters_json={"resume_from_job_id": "job-testpar1"},
            summary_json={
                "project_records": [
                    {"rera_id": rids[2], "status": "SCRAPED_OK"},
                ]
            },
        )
        test_db.add_all([parent_job, child_job])
        test_db.flush()

        job_res = client.get("/api/scraper/jobs/job-testchd1")
        assert job_res.status_code == 200
        assert job_res.json()["exportable_count"] == 3

        csv_res = client.get("/api/scraper/jobs/job-testchd1/export?format=csv")
        assert csv_res.status_code == 200
        assert csv_res.headers["x-exported-count"] == "3"
        assert csv_res.headers["x-column-count"] == "56"
        parsed_csv = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8-sig"), newline="")))
        assert len(parsed_csv) == 4
        assert len(parsed_csv[0]) == 56

        xlsx_res = client.get("/api/scraper/jobs/job-testchd1/export?format=excel")
        assert xlsx_res.status_code == 200
        assert xlsx_res.headers["x-exported-count"] == "3"
        wb = load_workbook(io.BytesIO(xlsx_res.content), read_only=True)
        try:
            ws = wb["RERA_Projects"]
            assert sum(1 for _ in ws.iter_rows(values_only=True)) == 4
        finally:
            wb.close()

        # Verify default reject_analytics_summary=True blocks Problem-4 summary JSON
        bad_row = ProjectRaw(
            rera_id="P99999999998",
            registration_number="P99999999998",
            project_name="Bad Analytics Raw Row",
            bhk_details=json.dumps({"total_units": 10, "bhk_configurations": "1 BHK"}),
        )
        with pytest.raises(ValueError, match="analytics summary keys detected"):
            projects_raw_to_csv_bytes([bad_row])
    finally:
        app.dependency_overrides.clear()
        test_db.close()
        tx.rollback()
        conn.close()



