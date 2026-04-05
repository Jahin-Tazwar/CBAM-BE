"""
CBAM Pipeline: Data Validation Module

Validates energy data completeness, detects anomalies, and flags data quality issues.
"""

from datetime import datetime, timedelta
from typing import TypedDict, Literal
from supabase import Client
import os
from dotenv import load_dotenv

load_dotenv()


class ValidationResult(TypedDict):
    completeness: float
    missing_months: list[str]
    quality: Literal["high", "medium", "low"]
    warnings: list[str]
    errors: list[str]
    reporting_year: int
    data_summary: dict
    other_years_found: list[dict]


class DataSpike(TypedDict):
    month: str
    value: float
    expected_range: tuple[float, float]
    deviation_percent: float


def validate_project_data(
    supabase: Client,
    project_id: str,
    reporting_year: int
) -> ValidationResult:
    """
    Validates all energy data for a project for a specific reporting year.
    
    Checks:
    - Missing months (should have 12 months for full year)
    - Duplicate entries
    - Abnormal spikes (>3x standard deviation)
    - Data from other years (warning)
    
    Returns validation result with quality score.
    """
    result: ValidationResult = {
        "completeness": 0.0,
        "missing_months": [],
        "quality": "high",
        "warnings": [],
        "errors": [],
        "reporting_year": reporting_year,
        "data_summary": {},
        "other_years_found": []
    }
    
    expected_months = _get_expected_months(reporting_year)
    
    all_data = supabase.table("energy_data").select("*").eq(
        "project_id", project_id
    ).eq("is_active", True).execute()
    
    if not all_data.data:
        result["errors"].append("No energy data found for this project. Upload energy bills first.")
        result["quality"] = "low"
        result["completeness"] = 0.0
        return result
    
    data_by_year = _group_data_by_year(all_data.data)
    
    years_found = sorted(data_by_year.keys())
    result["data_summary"] = {
        "total_records": len(all_data.data),
        "years_found": years_found,
        "records_by_year": {str(year): len(records) for year, records in data_by_year.items()}
    }
    
    if years_found and years_found[0] != reporting_year:
        for year in years_found:
            if year != reporting_year:
                records = data_by_year[year]
                months = sorted(set(r.get("period_month", "") for r in records if r.get("period_month")))
                result["other_years_found"].append({
                    "year": year,
                    "record_count": len(records),
                    "months": months
                })
                result["warnings"].append(
                    f"Found {len(records)} records from year {year}, but report is for {reporting_year}. "
                    f"Months: {', '.join(months[:5])}{'...' if len(months) > 5 else ''}"
                )
    
    data = data_by_year.get(reporting_year, [])
    
    if not data:
        result["errors"].append(
            f"No energy data found for reporting year {reporting_year}. "
            f"Available data is for: {', '.join(str(y) for y in years_found if y != reporting_year)}. "
            f"Either upload data for {reporting_year} or update the project's reporting year."
        )
        result["quality"] = "low"
        result["completeness"] = 0.0
        return result
    
    existing_months = set()
    duplicates = []
    energy_by_month = {}
    
    for record in data:
        month = record.get("period_month")
        if not month:
            continue
            
        existing_months.add(month)
        
        if month not in energy_by_month:
            energy_by_month[month] = []
        energy_by_month[month].append(record)
    
    for month, records in energy_by_month.items():
        if len(records) > 1:
            energy_types = [r.get("energy_type") for r in records]
            if len(energy_types) != len(set(energy_types)):
                duplicates.append(month)
    
    missing = expected_months - existing_months
    result["missing_months"] = sorted(list(missing))
    result["completeness"] = round((12 - len(missing)) / 12, 4)
    
    if duplicates:
        result["warnings"].append(f"Duplicate entries found for months: {', '.join(duplicates)}")
    
    spikes = _detect_spikes(energy_by_month)
    if spikes:
        result["warnings"].append(f"Abnormal spikes detected in: {', '.join([s['month'] for s in spikes])}")
    
    result["quality"] = _determine_quality(result["completeness"], duplicates, spikes)
    
    if result["completeness"] < 0.5:
        result["errors"].append(f"Data completeness ({result['completeness']:.1%}) is below 50% threshold")
    
    return result


def _group_data_by_year(data: list) -> dict:
    """Group energy data records by year."""
    by_year = {}
    for record in data:
        month = record.get("period_month", "")
        if month and len(month) >= 4:
            try:
                year = int(month[:4])
                if year not in by_year:
                    by_year[year] = []
                by_year[year].append(record)
            except ValueError:
                continue
    return by_year


def _get_expected_months(year: int) -> set[str]:
    """Returns set of expected YYYY-MM strings for a year."""
    return {f"{year}-{month:02d}" for month in range(1, 13)}


def _detect_spikes(energy_by_month: dict) -> list[DataSpike]:
    """
    Detects abnormal spikes using standard deviation.
    Flags values >3x standard deviation from mean.
    """
    spikes = []
    
    by_type = {}
    for month, records in energy_by_month.items():
        for record in records:
            etype = record.get("energy_type")
            if etype not in by_type:
                by_type[etype] = []
            by_type[etype].append({
                "month": month,
                "value": record.get("metric_value", 0)
            })
    
    for etype, entries in by_type.items():
        if len(entries) < 3:
            continue
            
        values = [e["value"] for e in entries]
        mean_val = sum(values) / len(values)
        
        if mean_val == 0:
            continue
            
        variance = sum((v - mean_val) ** 2 for v in values) / len(values)
        std_dev = variance ** 0.5
        
        threshold = mean_val + (3 * std_dev)
        
        for entry in entries:
            if entry["value"] > threshold:
                deviation = ((entry["value"] - mean_val) / mean_val) * 100
                spikes.append({
                    "month": entry["month"],
                    "value": entry["value"],
                    "expected_range": (0, round(threshold, 2)),
                    "deviation_percent": round(deviation, 1)
                })
    
    return spikes


def _determine_quality(
    completeness: float,
    duplicates: list,
    spikes: list
) -> Literal["high", "medium", "low"]:
    """Determines overall data quality."""
    
    if completeness >= 0.9 and not duplicates and not spikes:
        return "high"
    
    if completeness >= 0.7:
        return "medium"
    
    return "low"


def validate_single_entry(
    metric_value: float,
    energy_type: str,
    period_month: str,
    historical_avg: float | None = None
) -> tuple[bool, str]:
    """
    Validates a single energy data entry.
    Returns (is_valid, reason).
    """
    if metric_value <= 0:
        return False, "Metric value must be positive"
    
    if metric_value > 10_000_000:
        return False, "Metric value exceeds reasonable maximum"
    
    if energy_type == "electricity":
        if metric_value > 100_000_000:
            return False, "Electricity consumption exceeds reasonable maximum for single month"
    
    if historical_avg:
        if metric_value > historical_avg * 5:
            return False, f"Value is more than 5x the historical average ({historical_avg})"
    
    try:
        datetime.strptime(period_month, "%Y-%m")
    except ValueError:
        return False, "Invalid period_month format. Use YYYY-MM"
    
    return True, "Valid"


def get_data_coverage(
    supabase: Client,
    project_id: str,
    reporting_year: int
) -> dict:
    """
    Returns detailed coverage information for reporting.
    """
    expected_months = _get_expected_months(reporting_year)
    
    data = supabase.table("energy_data").select(
        "period_month, energy_type, metric_value"
    ).eq("project_id", project_id).eq("is_active", True).execute()
    
    coverage = {
        "total_records": len(data.data),
        "by_energy_type": {},
        "by_month": {},
        "missing_months": list(expected_months)
    }
    
    for record in data.data:
        month = record.get("period_month")
        etype = record.get("energy_type")
        value = record.get("metric_value", 0)
        
        if month in coverage["missing_months"]:
            coverage["missing_months"].remove(month)
        
        if month not in coverage["by_month"]:
            coverage["by_month"][month] = {"count": 0, "total_value": 0}
        coverage["by_month"][month]["count"] += 1
        coverage["by_month"][month]["total_value"] += value
        
        if etype not in coverage["by_energy_type"]:
            coverage["by_energy_type"][etype] = {"count": 0, "total_value": 0}
        coverage["by_energy_type"][etype]["count"] += 1
        coverage["by_energy_type"][etype]["total_value"] += value
    
    coverage["missing_months"].sort()
    coverage["completeness"] = round((12 - len(coverage["missing_months"])) / 12, 4)
    
    return coverage
