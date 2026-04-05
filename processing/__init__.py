"""Processing module - data aggregation and validation."""

from .aggregation import aggregate_energy, get_yearly_totals, get_monthly_totals_by_type
from .validation import validate_project_data, get_data_coverage
from .document_processor import process_uploaded_bill, process_batch