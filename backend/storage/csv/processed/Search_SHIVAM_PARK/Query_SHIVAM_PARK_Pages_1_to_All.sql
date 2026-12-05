-- ====================================================================
-- RERA INSIGHT: PostgreSQL & PL/pgSQL Project Ingestion Script
-- Generated At: 2026-12-05T10:57:38.255794
-- Scrape Job:   job-c793fe0e
-- Total Rows:   3
-- ====================================================================

BEGIN;

-- Ensure schema and tables exist
CREATE TABLE IF NOT EXISTS projects (
    rera_id VARCHAR(32) PRIMARY KEY,
    registration_number VARCHAR(64),
    date_of_registration DATE,
    project_name VARCHAR(255),
    project_location TEXT,
    project_type VARCHAR(64),
    project_status VARCHAR(64),
    district VARCHAR(64),
    taluka VARCHAR(64),
    village VARCHAR(128),
    address TEXT,
    street_name VARCHAR(255),
    state_ut VARCHAR(64) DEFAULT 'MAHARASHTRA',
    locality VARCHAR(255),
    pin_code VARCHAR(16),
    longitude NUMERIC(10, 6),
    latitude NUMERIC(10, 6),
    survey_no VARCHAR(255),
    total_land_area VARCHAR(64),
    aggregate_area VARCHAR(64),
    land_area_applied VARCHAR(64),
    permissible_builtup_area VARCHAR(64),
    sanctioned_builtup_area VARCHAR(64),
    project_completion_date_original DATE,
    project_completion_date_revised DATE,
    boundaries_east TEXT,
    boundaries_west TEXT,
    boundaries_south TEXT,
    boundaries_north TEXT,
    promoter_details TEXT,
    has_investors VARCHAR(16),
    past_experience_info TEXT,
    litigations TEXT,
    bank_name VARCHAR(128),
    ifsc_code VARCHAR(32),
    bank_address TEXT,
    bhk_details JSONB,
    building_details JSONB,
    summary_of_apartments JSONB,
    all_parking_details JSONB,
    organization VARCHAR(128),
    last_modified VARCHAR(64),
    commencing_from DATE,
    leftmost_date DATE,
    ending_with DATE,
    cert_date_source VARCHAR(64),
    source_url TEXT,
    scrape_job_id VARCHAR(64),
    validation_status VARCHAR(32) DEFAULT 'VALID',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- PL/pgSQL Validation Trigger
CREATE OR REPLACE FUNCTION validate_project_record()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.latitude IS NOT NULL AND NEW.longitude IS NOT NULL THEN
        IF NEW.latitude < 15.60 OR NEW.latitude > 22.05 OR NEW.longitude < 72.60 OR NEW.longitude > 80.90 THEN
            NEW.validation_status := 'INVALID_COORDINATES';
        ELSE
            NEW.validation_status := 'VALID';
        END IF;
    END IF;
    NEW.updated_at = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_validate_project ON projects;
CREATE TRIGGER trg_validate_project
BEFORE INSERT OR UPDATE ON projects
FOR EACH ROW
EXECUTE FUNCTION validate_project_record();

-- Insert / Upsert Scraped Project Records
INSERT INTO projects (rera_id, registration_number, date_of_registration, project_name, project_location, project_type, project_status, district, taluka, village, address, street_name, state_ut, locality, pin_code, longitude, latitude, survey_no, total_land_area, aggregate_area, land_area_applied, permissible_builtup_area, sanctioned_builtup_area, project_completion_date_original, project_completion_date_revised, boundaries_east, boundaries_west, boundaries_south, boundaries_north, promoter_details, has_investors, past_experience_info, litigations, bank_name, ifsc_code, bank_address, organization, last_modified, commencing_from, leftmost_date, ending_with, cert_date_source, source_url, scrape_job_id, bhk_details, building_details, summary_of_apartments, all_parking_details)
VALUES ('P50500002280', 'P50500002280', '31/07/2017', 'SHIVAM PARK', 'Maharashtra', 'Residential / Group Housing', 'Completed', 'Nagpur', 'Nagpur (Rural)', 'Shankarpur', '7/74', NULL, 'MAHARASHTRA', NULL, '441108', '79.071419000000000', '21.056573000000000', '7/74', '1502.45', '0', '1502.45', '2553.56', '1802.34', '31/01/2019', NULL, 'PLOT NO 6', 'PUBLIC UTILITY', 'SURVEY NO 72', '9M WIDE ROAD', $${'Promoter Type': 'Partnership', 'Name of Partnership': 'SAMBHAV INFRA', 'Unit Number': '202', 'Building Name': 'YASHODHAM ENCLAVE', 'Street Name': 'WARDHA ROAD', 'Locality': 'AJNI SQUARE', 'Landmark': 'HALDIRAM', 'State/UT': 'MAHARASHTRA', 'District': 'Nagpur', 'Taluka': 'Nagpur (Urban)', 'Village': 'Nagpur (M Corp.)', 'Pin Code': '440015'}$$::jsonb, 'No', 'No', 'No', 'HDFC BANK', 'HDFC0002818', 'HINDUSTAN COLONY WARDHA ROAD NAGPUR-440015', 'SAMBHAV INFRA', '2017-07-31', '31-07-2017', '31-07-2017', '31-01-2019', 'commencing_from=PDF_TEXT; leftmost_date=PDF_TEXT; ending_with=PDF_TEXT', NULL, 'job-c793fe0e', $${}$$::jsonb, $${'#': ['1', '2', 'Total'], 'Identification of Building/ Wing as per Sanctioned Plan': ['JASMINE', 'TWIN UNIT', '2'], 'Identification of Wing as per Sanctioned Plan': ['NA', 'NA', '0'], 'Number of Sanctioned Floors (Including Basement+ Stilt+ Podium+ Service+ Habitable excluding terrace)': ['6', '3']}$$::jsonb, $${'#': ['1', '2', '3', '4', '5', '6', '7'], 'Building Name': ['JASMINE', 'JASMINE', 'JASMINE', 'JASMINE', 'JASMINE', 'TWIN UNIT', 'TWIN UNIT'], 'Apartment Type': ['2BHK', '2BHK', '2BHK', '2BHK', '2BHK', '2BHK', '2BHK'], 'Carpet Area (in Sqmts)': ['43.52', '43.66', '43.58', '42.04', '43.6', '50.32', '50.43'], 'Number of Apartment': ['6', '14', '9', '1', '3', '2', '2'], 'Total': '37'}$$::jsonb, $${'Building Name : JASMINE': {'#': ['1', '2'], 'Parking Type': ['Open Space', 'Closed/Covered'], 'Total No Of Parking 2 Wheelers': ['0', '0'], 'Total No Of Parking 4 Wheelers': ['0', '0'], 'Total No Of Parking Vehicle Bus': ['0', '0'], 'Total No Of Parking Visitors': ['0', '0'], 'Total No Of Parking': ['2', '1'], 'Allotted Parking 2 Wheelers': ['0', '0'], 'Allotted Parking 4 Wheelers': ['0', '0']}, 'Building Name : TWIN UNIT': {'#': ['1', '2'], 'Parking Type': ['Open Space', 'Closed/Covered'], 'Total No Of Parking 2 Wheelers': ['0', '0'], 'Total No Of Parking 4 Wheelers': ['0', '0'], 'Total No Of Parking Vehicle Bus': ['0', '0'], 'Total No Of Parking Visitors': ['0', '0'], 'Total No Of Parking': ['2', '0'], 'Allotted Parking 2 Wheelers': ['0', '0'], 'Allotted Parking 4 Wheelers': ['0', '0']}}$$::jsonb)
ON CONFLICT (rera_id) DO UPDATE SET
    registration_number = EXCLUDED.registration_number,
    date_of_registration = EXCLUDED.date_of_registration,
    project_name = EXCLUDED.project_name,
    project_location = EXCLUDED.project_location,
    project_type = EXCLUDED.project_type,
    project_status = EXCLUDED.project_status,
    district = EXCLUDED.district,
    taluka = EXCLUDED.taluka,
    village = EXCLUDED.village,
    address = EXCLUDED.address,
    street_name = EXCLUDED.street_name,
    state_ut = EXCLUDED.state_ut,
    locality = EXCLUDED.locality,
    pin_code = EXCLUDED.pin_code,
    longitude = EXCLUDED.longitude,
    latitude = EXCLUDED.latitude,
    survey_no = EXCLUDED.survey_no,
    total_land_area = EXCLUDED.total_land_area,
    aggregate_area = EXCLUDED.aggregate_area,
    land_area_applied = EXCLUDED.land_area_applied,
    permissible_builtup_area = EXCLUDED.permissible_builtup_area,
    sanctioned_builtup_area = EXCLUDED.sanctioned_builtup_area,
    project_completion_date_original = EXCLUDED.project_completion_date_original,
    project_completion_date_revised = EXCLUDED.project_completion_date_revised,
    boundaries_east = EXCLUDED.boundaries_east,
    boundaries_west = EXCLUDED.boundaries_west,
    boundaries_south = EXCLUDED.boundaries_south,
    boundaries_north = EXCLUDED.boundaries_north,
    promoter_details = EXCLUDED.promoter_details,
    has_investors = EXCLUDED.has_investors,
    past_experience_info = EXCLUDED.past_experience_info,
    litigations = EXCLUDED.litigations,
    bank_name = EXCLUDED.bank_name,
    ifsc_code = EXCLUDED.ifsc_code,
    bank_address = EXCLUDED.bank_address,
    organization = EXCLUDED.organization,
    last_modified = EXCLUDED.last_modified,
    commencing_from = EXCLUDED.commencing_from,
    leftmost_date = EXCLUDED.leftmost_date,
    ending_with = EXCLUDED.ending_with,
    cert_date_source = EXCLUDED.cert_date_source,
    source_url = EXCLUDED.source_url,
    scrape_job_id = EXCLUDED.scrape_job_id,
    bhk_details = EXCLUDED.bhk_details,
    building_details = EXCLUDED.building_details,
    summary_of_apartments = EXCLUDED.summary_of_apartments,
    all_parking_details = EXCLUDED.all_parking_details,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO projects (rera_id, registration_number, date_of_registration, project_name, project_location, project_type, project_status, district, taluka, village, address, street_name, state_ut, locality, pin_code, longitude, latitude, survey_no, total_land_area, aggregate_area, land_area_applied, permissible_builtup_area, sanctioned_builtup_area, project_completion_date_original, project_completion_date_revised, boundaries_east, boundaries_west, boundaries_south, boundaries_north, promoter_details, has_investors, past_experience_info, litigations, bank_name, ifsc_code, bank_address, organization, last_modified, commencing_from, leftmost_date, ending_with, cert_date_source, source_url, scrape_job_id, bhk_details, building_details, summary_of_apartments, all_parking_details)
VALUES ('P50500020886', 'P50500020886', '16/05/2019', 'SHIVAM PARK', 'Maharashtra', 'Residential / Group Housing', 'Completed', 'Nagpur', 'Nagpur (Rural)', 'Shankarpur', 'PLOT NO 6', 'BELTARODI SHANKARPUR ROAD', 'MAHARASHTRA', 'SHANKARPUR', '441108', '0.000000000000000', '0.000000000000000', 'PLOT NO 6', '1502.45', '0', '1502.45', '2091', '2091', '30/12/2023', '29/12/2024', 'PLOT NO 5', 'PLOT NO 6', 'OTHER KHASRA', '9M WIDE ROAD', $${'Promoter Type': 'Partnership', 'Name of Partnership': 'PADMAVATI INFRASTRUCTURE', 'Unit Number': '2ND FLOOR', 'Building Name': 'CHOUDHARI COMPLEX', 'Street Name': 'WARDHA ROAD', 'Locality': 'AJNI', 'Landmark': 'HALDIRAM', 'State/UT': 'MAHARASHTRA', 'District': 'Nagpur', 'Taluka': 'Nagpur (Urban)', 'Village': 'Nagpur (M Corp.)', 'Pin Code': '440015'}$$::jsonb, 'No', 'No', 'No', 'AU SMALL FINANCE BANK LIMITED', 'AUBL0002369', 'CA ROAD ITWARI NAGPUR', 'PADMAVATI INFRASTRUCTURE', '2023-12-27', NULL, '27-12-2023', '29-12-2024', 'commencing_from=NOT_IN_FORM_F; leftmost_date=PDF_TEXT; ending_with=PDF_TEXT', NULL, 'job-c793fe0e', $${}$$::jsonb, $${'#': ['1', '2', 'Total'], 'Identification of Building/ Wing as per Sanctioned Plan': ['TULIP-BUILDING', 'TWIN UNIT', '2'], 'Identification of Wing as per Sanctioned Plan': ['NA', 'NA', '0'], 'Number of Sanctioned Floors (Including Basement+ Stilt+ Podium+ Service+ Habitable excluding terrace)': ['5', '2']}$$::jsonb, $${'#': ['1', '2'], 'Building Name': ['TULIP-BUILDING', 'TWIN UNIT'], 'Apartment Type': ['2BHK', '2BHK'], 'Carpet Area (in Sqmts)': ['1440.12', '208'], 'Number of Apartment': ['34', '4'], 'Total': '38'}$$::jsonb, $${'Building Name : TULIP-BUILDING': {'#': ['1', '2'], 'Parking Type': ['Open Space', 'Closed/Covered'], 'Total No Of Parking 2 Wheelers': ['0', '0'], 'Total No Of Parking 4 Wheelers': ['0', '0'], 'Total No Of Parking Vehicle Bus': ['0', '0'], 'Total No Of Parking Visitors': ['0', '0'], 'Total No Of Parking': ['10', '59'], 'Allotted Parking 2 Wheelers': ['0', '0'], 'Allotted Parking 4 Wheelers': ['0', '0']}, 'Building Name : TWIN UNIT': {'#': ['1', '2'], 'Parking Type': ['Open Space', 'Closed/Covered'], 'Total No Of Parking 2 Wheelers': ['0', '0'], 'Total No Of Parking 4 Wheelers': ['0', '0'], 'Total No Of Parking Vehicle Bus': ['0', '0'], 'Total No Of Parking Visitors': ['0', '0'], 'Total No Of Parking': ['4', '0'], 'Allotted Parking 2 Wheelers': ['0', '0'], 'Allotted Parking 4 Wheelers': ['0', '0']}}$$::jsonb)
ON CONFLICT (rera_id) DO UPDATE SET
    registration_number = EXCLUDED.registration_number,
    date_of_registration = EXCLUDED.date_of_registration,
    project_name = EXCLUDED.project_name,
    project_location = EXCLUDED.project_location,
    project_type = EXCLUDED.project_type,
    project_status = EXCLUDED.project_status,
    district = EXCLUDED.district,
    taluka = EXCLUDED.taluka,
    village = EXCLUDED.village,
    address = EXCLUDED.address,
    street_name = EXCLUDED.street_name,
    state_ut = EXCLUDED.state_ut,
    locality = EXCLUDED.locality,
    pin_code = EXCLUDED.pin_code,
    longitude = EXCLUDED.longitude,
    latitude = EXCLUDED.latitude,
    survey_no = EXCLUDED.survey_no,
    total_land_area = EXCLUDED.total_land_area,
    aggregate_area = EXCLUDED.aggregate_area,
    land_area_applied = EXCLUDED.land_area_applied,
    permissible_builtup_area = EXCLUDED.permissible_builtup_area,
    sanctioned_builtup_area = EXCLUDED.sanctioned_builtup_area,
    project_completion_date_original = EXCLUDED.project_completion_date_original,
    project_completion_date_revised = EXCLUDED.project_completion_date_revised,
    boundaries_east = EXCLUDED.boundaries_east,
    boundaries_west = EXCLUDED.boundaries_west,
    boundaries_south = EXCLUDED.boundaries_south,
    boundaries_north = EXCLUDED.boundaries_north,
    promoter_details = EXCLUDED.promoter_details,
    has_investors = EXCLUDED.has_investors,
    past_experience_info = EXCLUDED.past_experience_info,
    litigations = EXCLUDED.litigations,
    bank_name = EXCLUDED.bank_name,
    ifsc_code = EXCLUDED.ifsc_code,
    bank_address = EXCLUDED.bank_address,
    organization = EXCLUDED.organization,
    last_modified = EXCLUDED.last_modified,
    commencing_from = EXCLUDED.commencing_from,
    leftmost_date = EXCLUDED.leftmost_date,
    ending_with = EXCLUDED.ending_with,
    cert_date_source = EXCLUDED.cert_date_source,
    source_url = EXCLUDED.source_url,
    scrape_job_id = EXCLUDED.scrape_job_id,
    bhk_details = EXCLUDED.bhk_details,
    building_details = EXCLUDED.building_details,
    summary_of_apartments = EXCLUDED.summary_of_apartments,
    all_parking_details = EXCLUDED.all_parking_details,
    updated_at = CURRENT_TIMESTAMP;

INSERT INTO projects (rera_id, registration_number, date_of_registration, project_name, project_location, project_type, project_status, district, taluka, village, address, street_name, state_ut, locality, pin_code, longitude, latitude, survey_no, total_land_area, aggregate_area, land_area_applied, permissible_builtup_area, sanctioned_builtup_area, project_completion_date_original, project_completion_date_revised, boundaries_east, boundaries_west, boundaries_south, boundaries_north, promoter_details, has_investors, past_experience_info, litigations, bank_name, ifsc_code, bank_address, organization, last_modified, commencing_from, leftmost_date, ending_with, cert_date_source, source_url, scrape_job_id, bhk_details, building_details, summary_of_apartments, all_parking_details)
VALUES ('P51600030019', 'P51600030019', '26/07/2021', 'OM SHIVAM PARK', 'Maharashtra', 'Residential / Group Housing', 'Completed', 'Nashik', 'Nashik', 'Nashik (M Corp.)', 'PLOT NO 56 AND 57 SURVEY NO 308/A OF PATHARDI SHIVAR NASHIK', 'SURVEY NO 308/A', 'MAHARASHTRA', 'PATHARDI NASHIK', '422010', '73.773292000000000', '19.944534300000000', 'PLOT NO 56 AND 57 SURVEY NO 308/A OF PATHARDI SHIVAR NASHIK', '817', '0', '817', '1358', '1358', '31/12/2025', NULL, 'OPEN SPACE', 'PLOT NO 57', 'COLONY ROAD', 'OPEN SPACE', $${'First Name': 'SHEELA', 'Middle Name': 'SANTOSH', 'Last Name': 'BORADE', 'Father Full Name': 'MOTIRAM THETE', 'Unit Number': 'PLOT NO 22 SUR NO 230', 'Building Name': 'SHIVAMRUT BUNGLOW', 'Street Name': 'EXPRESS INN ROAD', 'Locality': 'AMRUT NAGAR', 'Landmark': 'EKTA GREEN VALLEY', 'State/UT': 'MAHARASHTRA', 'District': 'Nashik', 'Taluka': 'Nashik', 'Village': 'Nashik (M Corp.)', 'Pin Code': '422010'}$$::jsonb, 'No', 'No', 'No', 'HDFC BANK', 'HDFC0CVCBLN', 'SHOP NO 1 SAMRUDDHI APPARTMENT PATHDRDI NASHIK', 'SHEELA SANTOSH BORADE', '2021-07-26', '26-07-2021', '26-07-2021', '31-12-2025', 'commencing_from=PDF_TEXT; leftmost_date=PDF_TEXT; ending_with=PDF_TEXT', NULL, 'job-c793fe0e', $${}$$::jsonb, $${'#': ['1', 'Total'], 'Identification of Building/ Wing as per Sanctioned Plan': ['OM SHIVAM PARK', '1'], 'Identification of Wing as per Sanctioned Plan': ['NA', '0'], 'Number of Sanctioned Floors (Including Basement+ Stilt+ Podium+ Service+ Habitable excluding terrace)': ['6']}$$::jsonb, $${'#': ['1', '2', '3', '4', '5', '6', '7', '8'], 'Building Name': ['OM SHIVAM PARK', 'OM SHIVAM PARK', 'OM SHIVAM PARK', 'OM SHIVAM PARK', 'OM SHIVAM PARK', 'OM SHIVAM PARK', 'OM SHIVAM PARK', 'OM SHIVAM PARK'], 'Apartment Type': ['1BHK', '1BHK', '1BHK', '1BHK', '1BHK', '1BHK', '1BHK', '1BHK'], 'Carpet Area (in Sqmts)': ['38.28', '39.73', '37.84', '37.42', '36.63', '35.59', '35.35', '34.39'], 'Number of Apartment': ['5', '5', '5', '5', '5', '5', '5', '5'], 'Total': '40'}$$::jsonb, $${'Building Name : OM SHIVAM PARK': {'#': ['1', '2'], 'Parking Type': ['Open Space', 'Closed/Covered'], 'Total No Of Parking 2 Wheelers': ['0', '0'], 'Total No Of Parking 4 Wheelers': ['0', '0'], 'Total No Of Parking Vehicle Bus': ['0', '0'], 'Total No Of Parking Visitors': ['0', '0'], 'Total No Of Parking': ['0', '50'], 'Allotted Parking 2 Wheelers': ['0', '0'], 'Allotted Parking 4 Wheelers': ['0', '0']}}$$::jsonb)
ON CONFLICT (rera_id) DO UPDATE SET
    registration_number = EXCLUDED.registration_number,
    date_of_registration = EXCLUDED.date_of_registration,
    project_name = EXCLUDED.project_name,
    project_location = EXCLUDED.project_location,
    project_type = EXCLUDED.project_type,
    project_status = EXCLUDED.project_status,
    district = EXCLUDED.district,
    taluka = EXCLUDED.taluka,
    village = EXCLUDED.village,
    address = EXCLUDED.address,
    street_name = EXCLUDED.street_name,
    state_ut = EXCLUDED.state_ut,
    locality = EXCLUDED.locality,
    pin_code = EXCLUDED.pin_code,
    longitude = EXCLUDED.longitude,
    latitude = EXCLUDED.latitude,
    survey_no = EXCLUDED.survey_no,
    total_land_area = EXCLUDED.total_land_area,
    aggregate_area = EXCLUDED.aggregate_area,
    land_area_applied = EXCLUDED.land_area_applied,
    permissible_builtup_area = EXCLUDED.permissible_builtup_area,
    sanctioned_builtup_area = EXCLUDED.sanctioned_builtup_area,
    project_completion_date_original = EXCLUDED.project_completion_date_original,
    project_completion_date_revised = EXCLUDED.project_completion_date_revised,
    boundaries_east = EXCLUDED.boundaries_east,
    boundaries_west = EXCLUDED.boundaries_west,
    boundaries_south = EXCLUDED.boundaries_south,
    boundaries_north = EXCLUDED.boundaries_north,
    promoter_details = EXCLUDED.promoter_details,
    has_investors = EXCLUDED.has_investors,
    past_experience_info = EXCLUDED.past_experience_info,
    litigations = EXCLUDED.litigations,
    bank_name = EXCLUDED.bank_name,
    ifsc_code = EXCLUDED.ifsc_code,
    bank_address = EXCLUDED.bank_address,
    organization = EXCLUDED.organization,
    last_modified = EXCLUDED.last_modified,
    commencing_from = EXCLUDED.commencing_from,
    leftmost_date = EXCLUDED.leftmost_date,
    ending_with = EXCLUDED.ending_with,
    cert_date_source = EXCLUDED.cert_date_source,
    source_url = EXCLUDED.source_url,
    scrape_job_id = EXCLUDED.scrape_job_id,
    bhk_details = EXCLUDED.bhk_details,
    building_details = EXCLUDED.building_details,
    summary_of_apartments = EXCLUDED.summary_of_apartments,
    all_parking_details = EXCLUDED.all_parking_details,
    updated_at = CURRENT_TIMESTAMP;

COMMIT;
