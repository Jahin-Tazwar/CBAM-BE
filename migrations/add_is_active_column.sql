-- Add is_active column to energy_data table
-- Disabled records are excluded from all calculations, aggregations, and reports

ALTER TABLE energy_data 
ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT true;

CREATE INDEX IF NOT EXISTS idx_energy_data_is_active ON energy_data(is_active);

COMMENT ON COLUMN energy_data.is_active IS 'Whether this record is active and included in calculations. false = disabled/excluded.';
