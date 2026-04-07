"""
CBAM Pipeline: Methodology Generator Module

Generates methodology summary and detailed sections based on:
- Project data (country, production info)
- Calculation metadata (factors used, data quality)

Single source of truth for both:
- UI (short summary)
- Excel report (detailed sections)
"""

from typing import TypedDict


class MethodologyResult(TypedDict):
    """Result of methodology generation."""
    method_type: str
    summary: list[str]
    sections: list[dict[str, str]]


def generate_methodology(
    project_data: dict,
    calculation_metadata: dict
) -> MethodologyResult:
    """
    Generate methodology based on project data and calculation metadata.
    
    Args:
        project_data: Project information (country, production_volume, etc.)
        calculation_metadata: Calculation details from emissions module
        
    Returns:
        MethodologyResult with method_type, summary (UI), and sections (Excel)
    """
    country = project_data.get("factory_country", "Unknown")
    has_real_data = calculation_metadata.get("has_real_data", True)
    used_default_factors = calculation_metadata.get("used_default_factors", True)
    used_country_factor = calculation_metadata.get("used_country_factor", False)
    has_supplier_data = calculation_metadata.get("has_supplier_data", False)
    fallback_used = calculation_metadata.get("fallback_used", False)
    estimation_used = calculation_metadata.get("estimation_used", False)
    completeness = calculation_metadata.get("completeness", 1.0)
    factors_used = calculation_metadata.get("factors_used", {})
    energy_types = calculation_metadata.get("energy_types_used", [])
    
    method_type = _determine_method_type(has_real_data, used_default_factors)
    
    summary = _build_summary(
        used_default_factors=used_default_factors,
        used_country_factor=used_country_factor,
        has_supplier_data=has_supplier_data,
        fallback_used=fallback_used,
        estimation_used=estimation_used,
        country=country,
        energy_types=energy_types,
        completeness=completeness,
        factors_used=factors_used
    )
    
    sections = _build_sections(
        project_data=project_data,
        calculation_metadata=calculation_metadata,
        energy_types=energy_types,
        factors_used=factors_used,
        completeness=completeness
    )
    
    return {
        "method_type": method_type,
        "summary": summary,
        "sections": sections
    }


def _determine_method_type(has_real_data: bool, used_default_factors: bool) -> str:
    """Determine the method type based on data and factor usage."""
    if has_real_data and used_default_factors:
        return "Mixed Methodology"
    elif has_real_data and not used_default_factors:
        return "Actual Data"
    else:
        return "Default Method"


def _build_summary(
    used_default_factors: bool,
    used_country_factor: bool,
    has_supplier_data: bool,
    fallback_used: bool,
    estimation_used: bool,
    country: str,
    energy_types: list[str] | None = None,
    completeness: float = 1.0,
    factors_used: dict | None = None
) -> list[str]:
    """Build summary lines for UI display."""
    summary = []
    
    if used_default_factors:
        summary.append("Emissions calculated using standard emission factors (IPCC/IEA)")
    
    if used_country_factor:
        summary.append(f"Scope 2 emissions calculated using grid factor for {country}")
    
    if not has_supplier_data:
        summary.append("No supplier-specific emission data provided")
    
    if fallback_used:
        summary.append("Fallback emission factors used where country-specific data unavailable")
    
    if estimation_used:
        summary.append("Some values estimated due to missing data")
    
    if energy_types:
        summary.append(f"Energy types used: {', '.join(energy_types)}")
    
    if completeness < 1.0:
        months_covered = int(completeness * 12)
        summary.append(f"Data completeness: {int(completeness * 100)}% ({months_covered}/12 months)")
    elif completeness == 1.0:
        summary.append("Data completeness: 100% (12/12 months verified)")
    
    if factors_used:
        elec_factor = factors_used.get("electricity")
        if elec_factor:
            summary.append(f"Electricity factor: {elec_factor} kgCO2e/MWh")
        
        gas_factor = factors_used.get("natural_gas")
        if gas_factor:
            summary.append(f"Natural gas factor: {gas_factor} kgCO2e/m3")
    
    return summary


def _build_sections(
    project_data: dict,
    calculation_metadata: dict,
    energy_types: list[str],
    factors_used: dict,
    completeness: float
) -> list[dict[str, str]]:
    """Build detailed sections for Excel export."""
    country = (project_data.get("factory_country", "Unknown") or "Unknown").strip()
    has_supplier_data = calculation_metadata.get("has_supplier_data", False)
    fallback_used = calculation_metadata.get("fallback_used", False)
    estimation_used = calculation_metadata.get("estimation_used", False)
    used_country_factor = calculation_metadata.get("used_country_factor", False)
    
    sections = []
    
    sections.append({
        "title": "Data Sources",
        "content": _build_data_sources_content(energy_types, has_supplier_data, country, used_country_factor)
    })
    
    sections.append({
        "title": "Data Processing",
        "content": _build_data_processing_content(completeness)
    })
    
    sections.append({
        "title": "Emission Calculation",
        "content": _build_emission_calculation_content(factors_used, energy_types)
    })
    
    sections.append({
        "title": "Assumptions",
        "content": _build_assumptions_content(completeness, fallback_used)
    })
    
    sections.append({
        "title": "Limitations",
        "content": _build_limitations_content(has_supplier_data, estimation_used, completeness)
    })
    
    return sections


def _build_data_sources_content(energy_types: list[str], has_supplier_data: bool, country: str, used_country_factor: bool) -> str:
    """Build Data Sources section content."""
    energy_list = ", ".join(energy_types) if energy_types else "No energy data"
    
    content = f"Energy consumption data was collected from utility bills and invoices for the following energy types: {energy_list}. "
    
    if has_supplier_data:
        content += "Supplier-specific emission data was provided by energy suppliers. "
    else:
        content += "Default emission factors from international standards (IPCC/IEA) were used for all calculations. "
    
    if used_country_factor:
        content += f"Country-specific grid emission factor for electricity was sourced for {country}."
    else:
        content += f"Country-specific grid emission factor for electricity was not available for {country}, so the global default factor was used."
    
    return content


def _build_data_processing_content(completeness: float) -> str:
    """Build Data Processing section content."""
    completeness_pct = int(completeness * 100)
    
    content = f"Raw energy data was extracted from uploaded documents using AI-powered extraction. "
    content += f"Data deduplication was performed to remove duplicate entries for the same period. "
    content += f"Invalid records were flagged and excluded from calculations. "
    content += f"Data completeness for the reporting period is {completeness_pct}%, meaning {12 - int(completeness * 12)} month(s) of data may be missing or incomplete."
    
    return content


def _build_emission_calculation_content(factors_used: dict, energy_types: list[str]) -> str:
    """Build Emission Calculation section content."""
    content = "Emissions were calculated using the following methodology:\n\n"
    
    if "electricity" in factors_used:
        ef = factors_used["electricity"]
        content += f"• Electricity (Scope 2): {ef} kgCO2e/MWh - Applied to all electricity consumption\n"
    
    if "natural_gas" in factors_used:
        ef = factors_used["natural_gas"]
        content += f"• Natural Gas (Scope 1): {ef} kgCO2e/m3\n"
    
    if "diesel" in factors_used:
        ef = factors_used["diesel"]
        content += f"• Diesel (Scope 1): {ef} kgCO2e/liter\n"
    
    if "coal" in factors_used:
        ef = factors_used["coal"]
        content += f"• Coal (Scope 1): {ef} kgCO2e/kg\n"
    
    if "lpg" in factors_used:
        ef = factors_used["lpg"]
        content += f"• LPG (Scope 1): {ef} kgCO2e/kg\n"
    
    content += "\nFormulas applied: kWh × kgCO2e/kWh ÷ 1000 = tCO2e for electricity; "
    content += "m3 × kgCO2e/m3 ÷ 1000 = tCO2e for gases; "
    content += "liters × kgCO2e/liter ÷ 1000 = tCO2e for liquids."
    
    return content


def _build_assumptions_content(completeness: float, fallback_used: bool) -> str:
    """Build Assumptions section content."""
    content = ""
    
    if completeness < 1.0:
        missing_months = int((1 - completeness) * 12)
        content += f"• Missing data ({missing_months} month(s)): Default values or estimation used for periods without complete data. "
    
    if fallback_used:
        content += "• Country-specific electricity factor for this country unavailable in the emission factors database: Used global default factor (445 gCO2/kWh) as fallback. "
    
    if not content:
        content = "No additional assumptions were required. All calculations were based on complete and verified activity data using standard emission factors."
    
    return content


def _build_limitations_content(has_supplier_data: bool, estimation_used: bool, completeness: float) -> str:
    """Build Limitations section content."""
    limitations = []
    
    if not has_supplier_data:
        limitations.append("No supplier-specific emission data available - default factors from international standards were used instead of actual supplier emissions")
    
    if estimation_used:
        limitations.append("Some values were estimated due to incomplete data in the reporting period")
    
    if completeness < 0.75:
        limitations.append(f"Data completeness is below 75% - results should be treated as indicative rather than definitive")
    
    if not limitations:
        limitations.append("No significant limitations identified - data was sufficient for accurate emission calculations")
    
    return "; ".join(limitations)


def get_calculation_metadata(
    aggregated_data: dict,
    country: str,
    validation: dict
) -> dict:
    """
    Get calculation metadata for methodology generation.
    
    This function extracts the information needed to determine what methodology
    was used and what notes should be included.
    
    Args:
        aggregated_data: Output from aggregation.py
        country: Country name for electricity factor lookup
        validation: Output from validate_project_data
        
    Returns:
        dict with calculation metadata
    """
    import json
    import os
    
    factors_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "factors.json")
    with open(factors_path, "r") as f:
        factors_data = json.load(f)
    
    electricity_values = factors_data.get("factors", {}).get("electricity", {}).get("values", {})
    global_fallback = factors_data.get("factors", {}).get("electricity", {}).get("global_fallback", 0.445)
    
    country_normalized = country.strip()
    
    has_real_data = aggregated_data.get("total_records", 0) > 0
    used_default_factors = True
    used_country_factor = country_normalized in electricity_values
    fallback_used = country_normalized not in electricity_values
    estimation_used = validation.get("completeness", 1.0) < 1.0
    
    energy_types_used = []
    if aggregated_data.get("total_electricity_kwh", 0) > 0:
        energy_types_used.append("Electricity")
    if aggregated_data.get("total_natural_gas_m3", 0) > 0:
        energy_types_used.append("Natural Gas")
    if aggregated_data.get("total_diesel_liters", 0) > 0:
        energy_types_used.append("Diesel")
    if aggregated_data.get("total_coal_tons", 0) > 0:
        energy_types_used.append("Coal")
    if aggregated_data.get("total_lpg_kg", 0) > 0:
        energy_types_used.append("LPG")
    if aggregated_data.get("total_steam_gj", 0) > 0:
        energy_types_used.append("Steam")
    if aggregated_data.get("total_fuel_oil_liters", 0) > 0:
        energy_types_used.append("Fuel Oil")
    if aggregated_data.get("total_biomass_kg", 0) > 0:
        energy_types_used.append("Biomass")
    
    return {
        "has_real_data": has_real_data,
        "used_default_factors": used_default_factors,
        "used_country_factor": used_country_factor,
        "has_supplier_data": False,
        "fallback_used": fallback_used,
        "estimation_used": estimation_used,
        "completeness": validation.get("completeness", 1.0),
        "factors_used": aggregated_data.get("factors_used", {}),
        "energy_types_used": energy_types_used
    }