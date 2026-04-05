-- Migration: Add extraction metadata columns to energy_data
-- Purpose: Track extraction quality, source context, and cleaning status
-- Created: 2026-04-04
-- Rollback: Run the DROP statements at the end of this file

-- Add source_label column
-- Indicates the context of extraction (e.g., 'total', 'table_row', 'previous')
ALTER TABLE energy_data 
ADD COLUMN IF NOT EXISTS source_label TEXT NOT NULL DEFAULT 'unknown';

COMMENT ON COLUMN energy_data.source_label IS 
'Label indicating the context of extraction: total, table_row, previous, itemized, summary, unknown';

-- Add extraction_confidence column
-- Stores the confidence score (0-1) for this extraction
ALTER TABLE energy_data 
ADD COLUMN IF NOT EXISTS extraction_confidence FLOAT NOT NULL DEFAULT 0.8;

COMMENT ON COLUMN energy_data.extraction_confidence IS 
'Confidence score (0-1) for this extraction. Higher = more confident.';

-- Add extraction_method column
-- Indicates how the extraction was cleaned/processed
ALTER TABLE energy_data 
ADD COLUMN IF NOT EXISTS extraction_method TEXT NOT NULL DEFAULT 'ai_extraction';

COMMENT ON COLUMN energy_data.extraction_method IS 
'Method used: ai_extraction, single_best, structured_monthly, raw, manual';

-- Add cleaning_status column
-- Indicates the status of post-processing
ALTER TABLE energy_data 
ADD COLUMN IF NOT EXISTS cleaning_status TEXT NOT NULL DEFAULT 'success';

COMMENT ON COLUMN energy_data.cleaning_status IS 
'Status of post-processing: success, failed, skipped';

-- Create index for faster queries on extraction metadata
CREATE INDEX IF NOT EXISTS idx_energy_data_extraction_method 
ON energy_data(extraction_method);

CREATE INDEX IF NOT EXISTS idx_energy_data_cleaning_status 
ON energy_data(cleaning_status);

CREATE INDEX IF NOT EXISTS idx_energy_data_source_label 
ON energy_data(source_label);

-- ============================================
-- ROLLBACK SCRIPT (uncomment if needed)
-- ============================================
-- DROP INDEX IF EXISTS idx_energy_data_source_label;
-- DROP INDEX IF EXISTS idx_energy_data_cleaning_status;
-- DROP INDEX IF EXISTS idx_energy_data_extraction_method;
-- ALTER TABLE energy_data DROP COLUMN IF EXISTS cleaning_status;
-- ALTER TABLE energy_data DROP COLUMN IF EXISTS extraction_method;
-- ALTER TABLE energy_data DROP COLUMN IF EXISTS extraction_confidence;
-- ALTER TABLE energy_data DROP COLUMN IF EXISTS source_label;
