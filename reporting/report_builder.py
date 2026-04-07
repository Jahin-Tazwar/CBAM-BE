"""
Report Builder Module

Orchestrates the complete CBAM report generation pipeline:
1. Validate project data
2. Aggregate energy consumption
3. Calculate emissions
4. Allocate per production unit
5. Build structured report
6. Export to Excel (with quarterly support for transitional format)
"""

import uuid
from datetime import datetime
from typing import Literal
from supabase import Client
from core.config import get_supabase
from processing.aggregation import aggregate_energy, get_yearly_totals
from processing.validation import validate_project_data
from processing.methodology_generator import generate_methodology, get_calculation_metadata
from calculations.emissions import calculate_emissions_from_aggregated, get_product_category
from calculations.allocation import calculate_per_tonne, compare_to_benchmark


def generate_cbam_report(
    project_id: str,
    user_id: str,
    reporting_format: Literal["transitional", "final"] = "transitional",
    supabase: Client | None = None
) -> dict:
    """
    Generate a complete CBAM report for a project.
    
    Args:
        project_id: The project to generate report for
        user_id: The user requesting the report
        reporting_format: 'transitional' (2023-2025 with quarterly) or 'final' (2026+)
        supabase: Optional Supabase client
    
    Returns:
        dict with complete report data and Excel file URL
    """
    if supabase is None:
        supabase = get_supabase()
    
    project = supabase.table("projects").select("*").eq("id", project_id).single().execute()
    
    if not project.data:
        raise ValueError(f"Project {project_id} not found")
    
    proj = project.data
    reporting_year = proj.get("reporting_year", datetime.now().year)
    country = proj.get("factory_country", "Unknown")
    
    validation = validate_project_data(supabase, project_id, reporting_year)
    aggregated = aggregate_energy(supabase, project_id, reporting_year)
    totals = get_yearly_totals(supabase, project_id, reporting_year)
    
    emission_result = calculate_emissions_from_aggregated(
        aggregated,
        country=country,
        reporting_format=reporting_format
    )
    
    production_volume = proj.get("production_volume", 0)
    production_unit = proj.get("production_unit", "tonnes")
    
    allocation_result = calculate_per_tonne(
        total_emissions_tco2e=emission_result["total_tco2e"],
        production_volume=production_volume,
        production_unit=production_unit,
        scope1_emissions=emission_result["scope1_tco2e"],
        scope2_emissions=emission_result["scope2_tco2e"]
    )
    
    product_category = get_product_category(proj.get("cn_code", ""))
    benchmark = compare_to_benchmark(
        allocation_result["emissions_per_tonne"],
        product_category or "Unknown"
    )
    
    cbam_report = _build_report_structure(
        proj=proj,
        reporting_year=reporting_year,
        reporting_format=reporting_format,
        validation=validation,
        aggregated=aggregated,
        totals=totals,
        emission_result=emission_result,
        allocation_result=allocation_result,
        benchmark=benchmark,
        product_category=product_category
    )
    
    cbam_reports_table = supabase.table("cbam_reports").insert({
        "project_id": project_id,
        "user_id": user_id,
        "reporting_format": reporting_format,
        "reporting_period_start": f"{reporting_year}-01-01",
        "reporting_period_end": f"{reporting_year}-12-31",
        "production_volume": production_volume,
        "production_unit": production_unit,
        "product_name": proj.get("product_name"),
        "cn_code": proj.get("cn_code"),
        "total_electricity_mwh": aggregated.get("total_electricity_mwh", 0),
        "total_natural_gas_mwh": aggregated.get("total_natural_gas_mwh", 0),
        "total_diesel_liters": aggregated.get("total_diesel_liters", 0),
        "total_coal_tons": aggregated.get("total_coal_tons", 0),
        "total_lpg_kg": aggregated.get("total_lpg_kg", 0),
        "total_steam_gj": aggregated.get("total_steam_gj", 0),
        "emissions_scope1": emission_result["scope1_tco2e"],
        "emissions_scope2": emission_result["scope2_tco2e"],
        "emissions_total": emission_result["total_tco2e"],
        "emissions_per_tonne": allocation_result["emissions_per_tonne"],
        "completeness_score": validation["completeness"],
        "missing_months": validation["missing_months"],
        "data_quality": validation["quality"],
        "json_report": cbam_report,
        "status": "draft"
    }).execute()
    
    report_record = cbam_reports_table.data[0] if cbam_reports_table.data else {}
    
    from reporting.excel_export import export_cbam_excel, save_excel_to_supabase
    
    excel_buffer = export_cbam_excel(cbam_report, supabase=supabase, project_id=project_id)
    excel_path = save_excel_to_supabase(excel_buffer, project_id, supabase, user_id, cbam_report)
    
    supabase.table("cbam_reports").update({
        "excel_file_path": excel_path
    }).eq("id", report_record.get("id")).execute()
    
    excel_url = f"{get_supabase().supabase_url}/storage/v1/object/public/cbam_reports/{excel_path}"
    
    return {
        "status": "success",
        "report_id": cbam_report["report_id"],
        "project_id": project_id,
        "validation": validation,
        "emissions": emission_result,
        "allocation": allocation_result,
        "json_report": cbam_report,
        "excel_url": excel_url,
        "db_record_id": report_record.get("id")
    }


def generate_quarterly_reports(
    project_id: str,
    user_id: str,
    reporting_year: int,
    supabase: Client | None = None
) -> list[dict]:
    """
    Generate 4 quarterly reports for transitional period (2023-2025).
    
    Args:
        project_id: The project to generate reports for
        user_id: The user requesting the reports
        reporting_year: The year to generate reports for
        supabase: Optional Supabase client
    
    Returns:
        List of 4 quarterly report results
    """
    if supabase is None:
        supabase = get_supabase()
    
    project = supabase.table("projects").select("*").eq("id", project_id).single().execute()
    
    if not project.data:
        raise ValueError(f"Project {project_id} not found")
    
    proj = project.data
    country = proj.get("factory_country", "Unknown")
    production_volume = proj.get("production_volume", 0)
    production_unit = proj.get("production_unit", "tonnes")
    
    quarters = [
        ("Q1", 1, 3),
        ("Q2", 4, 6),
        ("Q3", 7, 9),
        ("Q4", 10, 12)
    ]
    
    reports = []
    for q_name, start_month, end_month in quarters:
        aggregated = _aggregate_energy_for_quarter(supabase, project_id, reporting_year, start_month, end_month)
        totals = _get_quarterly_totals(aggregated)
        validation = _validate_quarter_data(aggregated, reporting_year, start_month, end_month)
        
        emission_result = calculate_emissions_from_aggregated(
            aggregated,
            country=country,
            reporting_format="transitional"
        )
        
        allocation_result = calculate_per_tonne(
            total_emissions_tco2e=emission_result["total_tco2e"],
            production_volume=production_volume,
            production_unit=production_unit,
            scope1_emissions=emission_result["scope1_tco2e"],
            scope2_emissions=emission_result["scope2_tco2e"]
        )
        
        product_category = get_product_category(proj.get("cn_code", ""))
        benchmark = compare_to_benchmark(
            allocation_result["emissions_per_tonne"],
            product_category or "Unknown"
        )
        
        cbam_report = _build_report_structure(
            proj=proj,
            reporting_year=reporting_year,
            reporting_format="transitional",
            validation=validation,
            aggregated=aggregated,
            totals=totals,
            emission_result=emission_result,
            allocation_result=allocation_result,
            benchmark=benchmark,
            product_category=product_category
        )
        
        cbam_report["reporting_period"]["quarter"] = q_name
        cbam_report["reporting_period"]["quarter_start_month"] = start_month
        cbam_report["reporting_period"]["quarter_end_month"] = end_month
        cbam_report["quarter_months"] = list(range(start_month, end_month + 1))
        
        period_start = f"{reporting_year}-{start_month:02d}-01"
        period_end = f"{reporting_year}-{end_month:02d}-{28 if end_month == 2 else 30 if end_month in [4, 6, 9, 11] else 31}"
        
        cbam_reports_table = supabase.table("cbam_reports").insert({
            "project_id": project_id,
            "user_id": user_id,
            "reporting_format": "transitional",
            "reporting_period_start": period_start,
            "reporting_period_end": period_end,
            "production_volume": production_volume,
            "production_unit": production_unit,
            "product_name": proj.get("product_name"),
            "cn_code": proj.get("cn_code"),
            "total_electricity_mwh": aggregated.get("total_electricity_mwh", 0),
            "total_natural_gas_mwh": aggregated.get("total_natural_gas_mwh", 0),
            "total_diesel_liters": aggregated.get("total_diesel_liters", 0),
            "total_coal_tons": aggregated.get("total_coal_tons", 0),
            "total_lpg_kg": aggregated.get("total_lpg_kg", 0),
            "total_steam_gj": aggregated.get("total_steam_gj", 0),
            "emissions_scope1": emission_result["scope1_tco2e"],
            "emissions_scope2": emission_result["scope2_tco2e"],
            "emissions_total": emission_result["total_tco2e"],
            "emissions_per_tonne": allocation_result["emissions_per_tonne"],
            "completeness_score": validation["completeness"],
            "missing_months": validation["missing_months"],
            "data_quality": validation["quality"],
            "json_report": cbam_report,
            "status": "draft"
        }).execute()
        
        report_record = cbam_reports_table.data[0] if cbam_reports_table.data else {}
        
        from reporting.excel_export import export_cbam_excel, save_excel_to_supabase
        
        excel_buffer = export_cbam_excel(cbam_report, supabase=supabase, project_id=project_id)
        excel_path = save_excel_to_supabase(excel_buffer, project_id, supabase, user_id, cbam_report)
        
        supabase.table("cbam_reports").update({
            "excel_file_path": excel_path
        }).eq("id", report_record.get("id")).execute()
        
        excel_url = f"{get_supabase().supabase_url}/storage/v1/object/public/cbam_reports/{excel_path}"
        
        reports.append({
            "status": "success",
            "quarter": q_name,
            "period_start": period_start,
            "period_end": period_end,
            "report_id": cbam_report["report_id"],
            "project_id": project_id,
            "validation": validation,
            "emissions": emission_result,
            "allocation": allocation_result,
            "json_report": cbam_report,
            "excel_url": excel_url,
            "db_record_id": report_record.get("id")
        })
    
    return reports


def _aggregate_energy_for_quarter(
    supabase: Client,
    project_id: str,
    reporting_year: int,
    start_month: int,
    end_month: int
) -> dict:
    """Aggregate energy data for a specific quarter."""
    from processing.aggregation import _aggregate_by_type, _m3_to_mwh, _to_kwh, _to_m3, _to_liters, _to_tons, _to_kg, _to_gj
    
    result = {
        "project_id": project_id,
        "reporting_year": reporting_year,
        "total_electricity_kwh": 0.0,
        "total_electricity_mwh": 0.0,
        "total_natural_gas_m3": 0.0,
        "total_natural_gas_mwh": 0.0,
        "total_diesel_liters": 0.0,
        "total_coal_tons": 0.0,
        "total_lpg_kg": 0.0,
        "total_steam_gj": 0.0,
        "total_fuel_oil_liters": 0.0,
        "total_biomass_kg": 0.0,
        "monthly_breakdown": {},
        "total_records": 0
    }
    
    data = supabase.table("energy_data").select("*").eq(
        "project_id", project_id
    ).eq("is_active", True).execute()
    
    for record in data.data:
        month = record.get("period_month", "")
        if not month:
            continue
        
        try:
            record_year = int(month[:4])
            record_month = int(month[5:7])
        except (ValueError, IndexError):
            continue
        
        if record_year != reporting_year or record_month < start_month or record_month > end_month:
            continue
        
        etype = record.get("energy_type", "")
        value = record.get("metric_value", 0)
        unit = record.get("metric_unit", "")
        
        if month not in result["monthly_breakdown"]:
            result["monthly_breakdown"][month] = {}
        
        _aggregate_by_type(result, etype, value, unit, month)
        result["total_records"] += 1
    
    result["total_electricity_mwh"] = round(result["total_electricity_kwh"] / 1000, 4)
    result["total_natural_gas_mwh"] = _m3_to_mwh(result["total_natural_gas_m3"])
    
    return result


def _get_quarterly_totals(aggregated: dict) -> dict:
    """Get simplified totals for a quarter."""
    return {
        "electricity_mwh": aggregated["total_electricity_mwh"],
        "natural_gas_mwh": aggregated["total_natural_gas_mwh"],
        "diesel_liters": aggregated["total_diesel_liters"],
        "coal_tons": aggregated["total_coal_tons"],
        "lpg_kg": aggregated["total_lpg_kg"],
        "steam_gj": aggregated["total_steam_gj"],
        "total_records": aggregated["total_records"]
    }


def _validate_quarter_data(
    aggregated: dict,
    reporting_year: int,
    start_month: int,
    end_month: int
) -> dict:
    """Validate data for a specific quarter."""
    expected_months = {f"{reporting_year}-{month:02d}" for month in range(start_month, end_month + 1)}
    existing_months = set(aggregated.get("monthly_breakdown", {}).keys())
    missing = expected_months - existing_months
    
    completeness = len(existing_months) / len(expected_months) if expected_months else 0
    
    quality = "high" if completeness >= 0.75 else "medium" if completeness >= 0.5 else "low"
    
    return {
        "completeness": round(completeness, 4),
        "missing_months": sorted(list(missing)),
        "quality": quality,
        "warnings": [],
        "errors": []
    }


def _build_report_structure(
    proj: dict,
    reporting_year: int,
    reporting_format: str,
    validation: dict,
    aggregated: dict,
    totals: dict,
    emission_result: dict,
    allocation_result: dict,
    benchmark: dict,
    product_category: str | None
) -> dict:
    """Build the CBAM report structure."""
    
    risk_level = _calculate_risk_level(validation["completeness"], benchmark)
    
    return {
        "report_id": str(uuid.uuid4()),
        "report_version": "1.0",
        "generated_at": datetime.utcnow().isoformat() + "Z",
        
        "reporting_format": reporting_format,
        "reporting_period": {
            "start": f"{reporting_year}-01-01",
            "end": f"{reporting_year}-12-31",
            "year": reporting_year,
            "quarterly": reporting_format == "transitional"
        },
        "submission_deadline": f"{reporting_year + 1}-07-31" if reporting_format == "transitional" else f"{reporting_year + 1}-01-31",
        
        "installation_details": {
            "name": proj.get("factory_name"),
            "address": proj.get("factory_address"),
            "country": proj.get("factory_country"),
            "installation_id": proj.get("installation_name"),
            "id": proj.get("id"),
            "importer_name": proj.get("importer_name", "Not specified"),
            "importer_country": proj.get("importer_country", "Not specified"),
            "importer_eori_number": proj.get("importer_eori_number", "Not specified")
        },
        
        "operator_details": {
            "name": proj.get("operator_name", "Not specified"),
            "country": proj.get("factory_country")
        },
        
        "product_details": {
            "name": proj.get("product_name"),
            "cn_code": proj.get("cn_code"),
            "category": product_category,
            "production_route": proj.get("production_route"),
            "production_volume": proj.get("production_volume", 0),
            "production_unit": proj.get("production_unit", "tonnes")
        },
        
        "embedded_emissions": {
            "total_tco2e": emission_result["total_tco2e"],
            "scope1_tco2e": emission_result["scope1_tco2e"],
            "scope2_tco2e": emission_result["scope2_tco2e"],
            "emissions_per_tonne": allocation_result["emissions_per_tonne"],
            "emissions_per_unit": allocation_result["emissions_per_unit"],
            "by_fuel_type": emission_result["by_fuel_type"],
            "benchmark_comparison": benchmark,
            "cbam_risk_level": risk_level
        },
        
        "activity_data": {
            "total_records": aggregated["total_records"],
            "completeness": validation["completeness"],
            "missing_months": validation["missing_months"],
            "energy_totals": {
                "electricity_mwh": totals["electricity_mwh"],
                "natural_gas_mwh": totals["natural_gas_mwh"],
                "diesel_liters": totals["diesel_liters"],
                "coal_tons": totals["coal_tons"],
                "lpg_kg": totals["lpg_kg"],
                "steam_gj": totals["steam_gj"]
            },
            "monthly_breakdown": aggregated.get("monthly_breakdown", {})
        },
        
        "calculation_parameters": {
            "method": "default",
            "factors_used": emission_result["factors_used"],
            "electricity_country": proj.get("factory_country", "Unknown"),
            "reporting_format": reporting_format,
            "emission_factors_source": "EU CBAM Regulation 2023/956 Annex I"
        },
        
        "data_quality": {
            "score": validation["completeness"],
            "classification": validation["quality"],
            "warnings": validation["warnings"],
            "errors": validation["errors"],
            "validation_date": datetime.utcnow().isoformat() + "Z"
        },
        
        "allocation": {
            "method": "Production ratio",
            "production_volume": allocation_result["production_volume"],
            "production_unit": allocation_result["production_unit"],
            "description": "Emissions allocated equally per unit of production"
        },
        
        "methodology": _generate_methodology_for_report(proj, aggregated, validation, emission_result),
        
        "verification_status": {
            "status": "draft",
            "verified_by": None,
            "verified_at": None,
            "certified_by_third_party": False
        }
    }


def _generate_methodology_for_report(proj: dict, aggregated: dict, validation: dict, emission_result: dict) -> dict:
    """Generate methodology for the report."""
    aggregated["factors_used"] = emission_result.get("factors_used", {})
    
    calc_metadata = get_calculation_metadata(aggregated, proj.get("factory_country", "Unknown"), validation)
    
    project_data = {
        "factory_country": proj.get("factory_country", "Unknown"),
        "production_volume": proj.get("production_volume", 0)
    }
    
    return generate_methodology(project_data, calc_metadata)


def _calculate_risk_level(completeness: float, benchmark: dict | None) -> str:
    """Calculate CBAM risk level based on data completeness and benchmark."""
    if completeness < 0.5:
        return "High"
    
    if benchmark and isinstance(benchmark, dict):
        deviation = benchmark.get("deviation_percent", 0)
        if deviation > 50:
            return "High"
        elif deviation > 20:
            return "Medium"
    
    if completeness < 0.8:
        return "Medium"
    
    return "Low"