from datetime import date
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd

import scraper.core.worker as worker_module
import app.services.scraper_service as scraper_service_module
import app.services.scraper_runner as scraper_runner_module
from scraper.core.checkpoint import CheckpointManager
from scraper.core.config import ScraperConfig
from scraper.core.logger import ScraperLogger
from scraper.core.worker import ScraperWorker
from app.api.routes.scraper import get_job_scraped_projects
from app.models.models import Project, ScrapeJob
from app.services.scraper_service import ScraperService


def build_checkpoint_manager(tmp_path):
    config = ScraperConfig(
        output_csv=str(tmp_path / "projects.csv"),
        checkpoint_file=str(tmp_path / "checkpoint.json"),
        failed_pages_csv=str(tmp_path / "failed_pages.csv"),
        failed_projects_csv=str(tmp_path / "failed_projects.csv"),
        output_xlsx=str(tmp_path / "projects.xlsx"),
        run_log_file=str(tmp_path / "scraper.log"),
    )
    return CheckpointManager(config, ScraperLogger(log_file=config.run_log_file))


def build_mocked_worker(tmp_path, monkeypatch):
    config = ScraperConfig(
        output_csv=str(tmp_path / "projects.csv"),
        checkpoint_file=str(tmp_path / "checkpoint.json"),
        failed_pages_csv=str(tmp_path / "failed_pages.csv"),
        failed_projects_csv=str(tmp_path / "failed_projects.csv"),
        output_xlsx=str(tmp_path / "projects.xlsx"),
        run_log_file=str(tmp_path / "scraper.log"),
        max_project_retries=1,
        retry_backoff_seconds=0,
    )
    worker = ScraperWorker.__new__(ScraperWorker)
    worker.config = config
    worker.logger = Mock()
    worker.checkpoint_manager = CheckpointManager(
        config,
        worker.logger,
        db_backed=True,
    )
    worker.checkpoint_manager.load_existing_project_index({})
    driver = Mock()
    worker.browser_manager = Mock()
    worker.browser_manager.get_thread_driver.return_value = driver
    worker.captcha_solver = Mock()
    worker.project_extractor = Mock()
    worker.cert_extractor = Mock()
    worker.cert_extractor.get_cert_dates_with_retries.return_value = {}
    worker.csv_writer = Mock()
    worker.csv_writer.save_scraped_project_row.side_effect = lambda df, *_args, **_kwargs: df
    worker.existing_projects_map = {}
    worker.on_progress = Mock()
    worker.on_record_scraped = Mock()
    worker.end_of_results_reached = False
    worker.page_all_skipped = False

    class ImmediateWait:
        def __init__(self, *_args, **_kwargs):
            pass

        def until(self, *_args, **_kwargs):
            return True

    monkeypatch.setattr(worker_module, "WebDriverWait", ImmediateWait)
    monkeypatch.setattr(worker_module.time, "sleep", lambda _seconds: None)
    return worker


def build_task(page_number, rera_id, *, is_update=False):
    return {
        "page_number": page_number,
        "project_index": 0,
        "project_url": f"https://example.test/project/{rera_id}",
        "organization": "Test promoter",
        "last_modified": "17-05-2030",
        "project_district": "Pune",
        "is_update": is_update,
        "rera_id": rera_id,
        "project_name": f"Project {rera_id[-2:]}",
    }


def build_project_dataframe(rera_id):
    return pd.DataFrame(
        [
            {
                "registration_number": rera_id,
                "project_name": f"Project {rera_id[-2:]}",
                "Project Name": f"Project {rera_id[-2:]}",
                "district": "Pune",
            }
        ]
    )


def build_checkpoint_data():
    return {
        "scraped_projects": [],
        "scraped_ids": [],
        "completed_pages": [],
        "last_interrupted": None,
        "job_start_page": 1,
    }


def patch_cancellation_database(monkeypatch, job):
    class FakeSession:
        def commit(self):
            pass

        def close(self):
            pass

    class FakeRepository:
        def __init__(self, _session):
            self.job = job

        def get_job(self, _job_id):
            return self.job

        def get_job_for_update(self, _job_id):
            return self.job

        def update_job_status(self, _job_id, status, **values):
            self.job.status = status
            for key, value in values.items():
                setattr(self.job, key, value)
            return self.job

        def add_log(self, *_args, **_kwargs):
            pass

    monkeypatch.setattr(scraper_service_module, "SessionLocal", FakeSession)
    monkeypatch.setattr(scraper_service_module, "ScraperRepository", FakeRepository)


def test_unique_extractions_and_page_progress_are_independent(tmp_path):
    checkpoint = build_checkpoint_manager(tmp_path)

    checkpoint.record_project_status("P52000000001", "First", "NEW")
    assert checkpoint.record_scrape_success(
        "P52000000001",
        project_url="https://example.test/project/1",
    )

    checkpoint.update_page_telemetry(successful_page=1, current_page=2)
    checkpoint.record_project_status("P52000000002", "Second", "NEW")
    assert checkpoint.record_scrape_success(
        "P52000000002",
        project_url="https://example.test/project/2",
    )
    assert not checkpoint.record_scrape_success(
        "p52000000001",
        project_url="https://example.test/project/1-retry",
    )
    checkpoint.record_project_status(
        "P52000000001",
        "Duplicate result",
        "UNCHANGED_SKIPPED",
        action="Skip",
    )
    checkpoint.update_page_telemetry(successful_page=2)

    summary = checkpoint.get_summary_stats()
    assert summary["successfully_scraped"] == 2
    assert summary["total_saved_or_updated"] == 2
    assert summary["total_discovered"] == 2
    assert summary["unchanged_skipped"] == 0
    assert summary["current_page"] == 2
    assert summary["pages_processed"] == 2
    assert [record["status"] for record in summary["project_records"]] == [
        "SCRAPED_OK",
        "SCRAPED_OK",
    ]


def test_worker_streams_successes_as_they_are_extracted_across_pages(tmp_path, monkeypatch):
    worker = build_mocked_worker(tmp_path, monkeypatch)
    worker.captcha_solver.solve_captcha_fully_automated.return_value = True
    worker.project_extractor.extract_project_data.side_effect = [
        build_project_dataframe("P52000000021"),
        build_project_dataframe("P52000000022"),
        build_project_dataframe("P52000000021"),
    ]
    checkpoint_data = build_checkpoint_data()

    first = worker.scrape_single_project_task(
        build_task(1, "P52000000021"),
        checkpoint_data,
    )
    second = worker.scrape_single_project_task(
        build_task(2, "P52000000022"),
        checkpoint_data,
    )
    duplicate_update = worker.scrape_single_project_task(
        build_task(2, "P52000000021", is_update=True),
        checkpoint_data,
    )

    summary = worker.checkpoint_manager.get_summary_stats()
    extracted_events = [
        call.args[0]
        for call in worker.on_progress.call_args_list
        if call.args[0]["type"] == "project_extracted"
    ]
    assert first[0] and second[0] and duplicate_update[0], worker.logger.warning.call_args_list
    assert summary["successfully_scraped"] == 2
    assert [event["projects_extracted"] for event in extracted_events] == [1, 2, 2]
    assert worker.on_record_scraped.call_count == 3


def test_worker_retry_resolves_failure_and_counts_only_success(tmp_path, monkeypatch):
    worker = build_mocked_worker(tmp_path, monkeypatch)
    worker.captcha_solver.solve_captcha_fully_automated.side_effect = [False, True]
    worker.project_extractor.extract_project_data.return_value = build_project_dataframe("P52000000023")
    task = build_task(1, "P52000000023")
    checkpoint_data = build_checkpoint_data()

    failed_attempt = worker.scrape_single_project_task(task, checkpoint_data)
    assert failed_attempt == (False, None)
    assert worker.checkpoint_manager.get_summary_stats()["successfully_scraped"] == 0
    assert worker.checkpoint_manager.get_summary_stats()["failed_projects"] == 1

    retried = worker.scrape_single_project_task(task, checkpoint_data)
    summary = worker.checkpoint_manager.get_summary_stats()
    assert retried[0], worker.logger.warning.call_args_list
    assert summary["successfully_scraped"] == 1
    assert summary["failed_projects"] == 0
    assert worker.on_record_scraped.call_count == 1
    assert worker.checkpoint_manager.get_failed_projects() == []


def test_successful_retry_resolves_failure_without_double_counting(tmp_path):
    checkpoint = build_checkpoint_manager(tmp_path)
    project_url = "https://example.test/project/retried"

    checkpoint.record_project_status("P52000000003", "Retried project", "NEW")
    checkpoint.record_project_status(
        "P52000000003",
        "Retried project",
        "FAILED",
        action="Failed",
    )
    checkpoint.log_failed_project(1, 0, project_url, "temporary extraction failure")

    assert checkpoint.get_summary_stats()["failed_projects"] == 1
    assert checkpoint.get_summary_stats()["successfully_scraped"] == 0

    assert checkpoint.record_scrape_success(
        "P52000000003",
        project_url=project_url,
    )
    assert not checkpoint.record_scrape_success(
        "P52000000003",
        project_url=project_url,
    )

    summary = checkpoint.get_summary_stats()
    assert summary["failed_projects"] == 0
    assert summary["successfully_scraped"] == 1
    assert summary["total_discovered"] == 1
    assert summary["project_records"][0]["status"] == "SCRAPED_OK"
    assert checkpoint.get_failed_projects() == []


def test_failed_project_is_not_counted_as_extracted_and_url_deduplicates(tmp_path):
    checkpoint = build_checkpoint_manager(tmp_path)
    project_url = "https://example.test/project/no-rera-id"

    checkpoint.record_project_status("UNKNOWN-P1-I0", "Unidentified project", "FAILED")
    checkpoint.log_failed_project(1, 0, project_url, "permanent extraction failure")

    assert checkpoint.record_scrape_success(
        None,
        project_url=project_url,
        status_rera_id="UNKNOWN-P1-I0",
    )
    assert not checkpoint.record_scrape_success(
        None,
        project_url=project_url,
        status_rera_id="UNKNOWN-P1-I0",
    )
    summary = checkpoint.get_summary_stats()
    assert summary["successfully_scraped"] == 1
    assert summary["failed_projects"] == 0
    assert checkpoint.get_failed_projects() == []


def test_extracted_rera_id_replaces_temporary_discovery_key(tmp_path):
    checkpoint = build_checkpoint_manager(tmp_path)
    checkpoint.record_project_status("UNKNOWN-P1-I0", "Project", "NEW")

    assert checkpoint.record_scrape_success(
        "P52000000017",
        project_url="https://example.test/project/identified",
        status_rera_id="UNKNOWN-P1-I0",
    )

    summary = checkpoint.get_summary_stats()
    assert summary["total_discovered"] == 1
    assert summary["project_records"][0]["rera_id"] == "P52000000017"
    assert summary["project_records"][0]["status"] == "SCRAPED_OK"


def test_cancelled_navigation_stops_before_persisting_project(tmp_path, monkeypatch):
    worker = build_mocked_worker(tmp_path, monkeypatch)
    cancel_event = threading.Event()
    driver = Mock()
    driver.get.side_effect = lambda _url: cancel_event.set()
    worker.browser_manager.get_thread_driver.return_value = driver

    success, result = worker.scrape_single_project_task(
        build_task(1, "P52000000999"),
        build_checkpoint_data(),
        cancel_event,
    )

    assert not success
    assert result is None
    worker.on_record_scraped.assert_not_called()
    assert worker.checkpoint_manager.get_summary_stats()["successfully_scraped"] == 0
    worker.browser_manager.close_thread_driver.assert_called_once()


def test_pre_cancelled_job_does_not_create_browser(tmp_path, monkeypatch):
    worker = build_mocked_worker(tmp_path, monkeypatch)
    cancel_event = threading.Event()
    cancel_event.set()

    result = worker.run_scrape(page_start=1, page_end=1, cancel_event=cancel_event)

    assert result.empty
    worker.browser_manager.create_driver.assert_not_called()


def test_runner_observes_persisted_cancellation_request(monkeypatch):
    class FakeQuery:
        def filter(self, *_args):
            return self

        def scalar(self):
            return "CANCELLING"

    class FakeSession:
        def query(self, *_args):
            return FakeQuery()

        def close(self):
            pass

    monkeypatch.setattr(scraper_runner_module, "SessionLocal", FakeSession)
    cancel_event = threading.Event()

    scraper_runner_module.monitor_cancel_request(
        "job-cancel-requested",
        cancel_event,
        threading.Event(),
        poll_interval=0,
    )

    assert cancel_event.is_set()


def test_progress_snapshot_and_pipe_output_happen_before_job_row_lock(monkeypatch):
    events = []
    job = SimpleNamespace(
        current_page=1,
        summary_json=None,
        projects_found=0,
        projects_extracted=0,
        projects_failed=0,
    )

    class FakeQuery:
        def filter(self, *_args):
            return self

        def with_for_update(self):
            events.append("row_lock")
            return self

        def first(self):
            return job

    class FakeSession:
        def query(self, *_args):
            return FakeQuery()

        def commit(self):
            events.append("commit")

        def rollback(self):
            raise AssertionError("progress update should not fail")

        def close(self):
            events.append("close")

    class FakeCheckpoint:
        def get_summary_stats(self):
            assert "row_lock" not in events
            events.append("stats")
            return {
                "total_discovered": 3,
                "successfully_scraped": 2,
                "failed_projects": 1,
            }

    worker = SimpleNamespace(checkpoint_manager=FakeCheckpoint())

    def fake_print(*_args, **_kwargs):
        assert "row_lock" not in events
        events.append("pipe_output")

    monkeypatch.setattr(scraper_runner_module, "SessionLocal", FakeSession)
    monkeypatch.setattr(scraper_runner_module, "print", fake_print, raising=False)

    scraper_runner_module.persist_job_progress_event(
        "job-progress",
        {"type": "page_started", "page": 2},
        worker,
    )

    assert events == ["stats", "pipe_output", "row_lock", "commit", "close"]
    assert job.current_page == 2
    assert job.projects_found == 3
    assert job.projects_extracted == 2
    assert job.projects_failed == 1


def test_cancel_job_is_idempotent_while_cancelling(monkeypatch):
    job = SimpleNamespace(status="CANCELLING")
    patch_cancellation_database(monkeypatch, job)
    service = ScraperService()

    assert service.cancel_job("job-cancelling")
    assert job.status == "CANCELLING"


def test_cancel_job_reconciles_stale_running_record_without_process(monkeypatch):
    job = SimpleNamespace(status="RUNNING", completed_at=None)
    patch_cancellation_database(monkeypatch, job)
    process = Mock()
    process.poll.return_value = 0
    service = ScraperService()
    service.active_processes["job-stale"] = process

    assert service.cancel_job("job-stale")
    assert job.status == "CANCELLED"
    assert job.completed_at is not None
    process.terminate.assert_not_called()


def test_cancel_remains_stopping_until_process_finalizer(monkeypatch):
    job = SimpleNamespace(
        status="RUNNING",
        completed_at=None,
        projects_extracted=0,
        projects_failed=0,
        started_at=None,
        error_message=None,
        summary_json=None,
    )
    patch_cancellation_database(monkeypatch, job)

    class SlowProcess:
        stdout = None
        returncode = 0
        terminated = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

    process = SlowProcess()
    service = ScraperService()
    service.active_processes["job-slow-stop"] = process

    assert service.cancel_job("job-slow-stop")
    assert job.status == "CANCELLING"
    assert "job-slow-stop" in service.cancel_requested
    assert not process.terminated

    service._stream_process_output("job-slow-stop", process)
    assert job.status == "CANCELLED"
    assert "job-slow-stop" not in service.cancel_requested


def test_job_projects_endpoint_hides_unextracted_rows_and_preserves_completion_date():
    project_ids = {
        "P52000000011",
        "P52000000012",
        "P52000000013",
        "P52000000014",
    }
    projects = [
        Project(
            rera_id=rera_id,
            project_name=f"Project {rera_id[-2:]}",
            project_completion_date_original=(
                None if rera_id == "P52000000014" else date(2030, 5, 17)
            ),
        )
        for rera_id in project_ids
    ]
    job = SimpleNamespace(
        job_id="test-job",
        district_name="Pune",
        status="RUNNING",
        projects_extracted=2,
        summary_json={
            "project_records": [
                {"rera_id": "P52000000010", "project_name": "Pending new", "status": "NEW"},
                {
                    "rera_id": "P52000000011",
                    "project_name": "Pending update",
                    "status": "UPDATED_RESCRAPED",
                    "action": "Re-scrape and Update",
                },
                {"rera_id": "P52000000012", "project_name": "Extracted", "status": "SCRAPED_OK"},
                {"rera_id": "P52000000013", "project_name": "Updated", "status": "UPDATED_SCRAPED_OK"},
                {"rera_id": "P52000000014", "project_name": "Skipped", "status": "UNCHANGED_SKIPPED"},
                {"rera_id": "P52000000015", "project_name": "Failed", "status": "FAILED"},
            ]
        },
    )

    class FakeQuery:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *_conditions):
            return self

        def first(self):
            return self.rows[0] if self.rows else None

        def all(self):
            return self.rows

    class FakeDB:
        def query(self, model):
            return FakeQuery([job] if model is ScrapeJob else projects)

    response = get_job_scraped_projects("test-job", FakeDB())
    response_ids = {project.rera_id for project in response.projects}

    assert response_ids == {
        "P52000000012",
        "P52000000013",
        "P52000000014",
        "P52000000015",
    }
    assert response.scraped_count == 2
    assert response.failed_count == 1
    assert response.skipped_count == 1
    extracted = next(project for project in response.projects if project.rera_id == "P52000000012")
    assert extracted.proposed_completion_date == "2030-05-17"
    skipped = next(project for project in response.projects if project.rera_id == "P52000000014")
    assert skipped.proposed_completion_date is None
