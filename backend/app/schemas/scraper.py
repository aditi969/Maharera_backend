"""Pydantic v2 schemas for Scraper endpoints."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StartJobRequest(BaseModel):
    district_name: Optional[str] = "Raigarh"
    district_code: Optional[str] = "520"
    start_page: int = Field(default=1, ge=1)
    end_page: Optional[int] = Field(default=2, ge=1)
    scrape_all_pages: bool = False                     # Scrape entire website / all available pages
    headless: bool = True
    max_workers: int = Field(default=1, ge=1, le=4)

    # MahaRERA Search Filters
    project_type_category: str = "Registered Projects"  # "Registered Projects" | "Revoked Projects"
    search_query: Optional[str] = ""                   # Project Name or MahaRERA Registration Number
    pincode: Optional[str] = ""                        # 6-digit Pincode
    completion_date: Optional[str] = ""                # Completion Date string / YYYY-MM-DD
    state: Optional[str] = "MAHARASHTRA"               # State
    division: Optional[str] = ""                       # Division
    taluka: Optional[str] = ""                         # Taluka
    village: Optional[str] = ""                        # Village

    # Smart Scraping Controls
    smart_date_check: bool = True                      # Enable smart last-modified-date comparison

    @model_validator(mode="after")
    def validate_page_range(self) -> "StartJobRequest":
        if not self.scrape_all_pages:
            if self.end_page is None:
                raise ValueError("End page is required when page range is specified.")
            if self.end_page < self.start_page:
                raise ValueError("End page must be greater than or equal to start page.")
        return self


class ScrapeJobCreate(BaseModel):
    district_name: str
    district_code: str
    start_page: int = 1
    end_page: int = 5
    headless: bool = True
    max_workers: int = 2


class ScrapeJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job_id: str
    district_name: str
    district_code: str
    start_page: int
    end_page: int
    headless: bool
    max_workers: int
    status: str
    projects_found: int = 0
    projects_extracted: int = 0
    projects_failed: int = 0
    exportable_count: Optional[int] = None
    current_page: int = 1
    certificates_extracted: int = 0
    certificates_failed: int = 0
    captcha_attempts: int = 0
    captcha_solved: int = 0
    captcha_retries: int = 0
    captcha_failed: int = 0
    filters_json: Optional[Dict[str, Any]] = None
    summary_json: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    latest_warning_or_error: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ScrapeLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: str
    level: str
    message: str
    extra: Optional[Dict[str, Any]] = None
    created_at: datetime


class ScrapePreviewRequest(BaseModel):
    district_name: Optional[str] = None
    search_query: Optional[str] = None
    pincode: Optional[str] = None
    completion_date: Optional[str] = None
    project_type_category: Optional[str] = "Registered Projects"


class ScrapePreviewResponse(BaseModel):
    matching_in_database: int
    existing_projects: List[Dict[str, Any]]
    sample_records: List[Dict[str, Any]]
    filters_applied: Dict[str, Any]


class ScrapedProjectItem(BaseModel):
    rera_id: str
    project_name: Optional[str] = None
    project_status: Optional[str] = None
    project_type: Optional[str] = None
    district: Optional[str] = None
    taluka: Optional[str] = None
    locality: Optional[str] = None
    pin_code: Optional[str] = None
    promoter_details: Optional[str] = None
    proposed_completion_date: Optional[str] = None
    last_modified: Optional[str] = None
    website_last_modified: Optional[str] = None
    stored_last_modified: Optional[str] = None
    action: Optional[str] = None
    decision_status: Optional[str] = None  # SCRAPED_OK, UPDATED_RESCRAPED, UNCHANGED_SKIPPED, FAILED
    total_buildings: Optional[int] = 0
    bank_name: Optional[str] = None
    raw_data: Optional[Dict[str, Any]] = None


class JobScrapedDataResponse(BaseModel):
    job_id: str
    district_name: str
    total_count: int
    scraped_count: int
    skipped_count: int
    failed_count: int
    projects: List[ScrapedProjectItem]
    export_files: Dict[str, Optional[str]]
