"""
Processing: Aggregation Module

Aggregates energy consumption data by type and period.
"""

from typing import TypedDict
from supabase import Client


class AggregatedEnergy(TypedDict):
    project_id: str
    reporting_year: int
    
    # Totals by Energy Type
    total_electricity_kwh: float
    total_electricity_mwh: float
    total_natural_gas_m3: float
    total_natural_gas_mwh: float
    total_diesel_liters: float
    total_coal_tons: float
    total_lpg_kg: float
    total_steam_gj: float
    total_fuel_oil_liters: float
    total_biomass_kg: float
    
    # Monthly Breakdown
    monthly_breakdown: dict[str, dict[str, float]]
    
    # Record Count
    total_records: int


def aggregate_energy(
    supabase: Client,
    project_id: str,
    reporting_year: int
) -> AggregatedEnergy:
    """
    Aggregates all energy consumption for a project for a specific year.
    Converts units to standard CBAM reporting units.
    
    Only includes data from the specified reporting_year.
    """
    result: AggregatedEnergy = {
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
    
    all_data = supabase.table("energy_data").select("*").eq(
        "project_id", project_id
    ).eq("is_active", True).execute()
    
    for record in all_data.data:
        month = record.get("period_month", "")
        
        if not month or len(month) < 4:
            continue
        
        try:
            record_year = int(month[:4])
        except ValueError:
            continue
        
        if record_year != reporting_year:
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


def get_data_summary(supabase: Client, project_id: str) -> dict:
    """
    Returns summary of all energy data for a project, grouped by year.
    Useful for debugging and understanding what data exists.
    """
    all_data = supabase.table("energy_data").select(
        "energy_type, metric_value, metric_unit, period_month"
    ).eq("project_id", project_id).eq("is_active", True).execute()
    
    summary = {
        "total_records": len(all_data.data),
        "by_year": {},
        "by_energy_type": {},
        "total_by_type": {}
    }
    
    for record in all_data.data:
        month = record.get("period_month", "") or ""
        year = "unknown"
        if len(month) >= 4:
            try:
                year = str(int(month[:4]))
            except ValueError:
                pass
        
        if year not in summary["by_year"]:
            summary["by_year"][year] = {"count": 0, "records": []}
        summary["by_year"][year]["count"] += 1
        
        etype = record.get("energy_type", "unknown")
        if etype not in summary["by_energy_type"]:
            summary["by_energy_type"][etype] = {"count": 0}
        summary["by_energy_type"][etype]["count"] += 1
        
        value = record.get("metric_value", 0)
        unit = record.get("metric_unit", "")
        
        converted_value = _convert_to_base_unit(value, unit, etype)
        if etype not in summary["total_by_type"]:
            summary["total_by_type"][etype] = 0
        summary["total_by_type"][etype] += converted_value
    
    return summary


def _convert_to_base_unit(value: float, unit: str, energy_type: str) -> float:
    """Convert energy value to base unit for aggregation."""
    if energy_type == "electricity":
        return _to_kwh(value, unit)
    elif energy_type == "natural_gas":
        return _to_m3(value, unit)
    elif energy_type == "diesel" or energy_type == "fuel_oil":
        return _to_liters(value, unit)
    elif energy_type == "coal":
        return _to_tons(value, unit)
    elif energy_type == "lpg" or energy_type == "biomass":
        return _to_kg(value, unit)
    elif energy_type == "steam":
        return _to_gj(value, unit)
    return value


def _aggregate_by_type(
    result: AggregatedEnergy,
    energy_type: str,
    value: float,
    unit: str,
    month: str
):
    """Helper to aggregate by energy type."""
    
    if energy_type == "electricity":
        kwh = _to_kwh(value, unit)
        result["total_electricity_kwh"] += kwh
        result["monthly_breakdown"][month]["electricity_kwh"] = \
            result["monthly_breakdown"][month].get("electricity_kwh", 0) + kwh
    
    elif energy_type == "natural_gas":
        m3 = _to_m3(value, unit)
        result["total_natural_gas_m3"] += m3
        result["monthly_breakdown"][month]["natural_gas_m3"] = \
            result["monthly_breakdown"][month].get("natural_gas_m3", 0) + m3
    
    elif energy_type == "diesel":
        liters = _to_liters(value, unit)
        result["total_diesel_liters"] += liters
        result["monthly_breakdown"][month]["diesel_liters"] = \
            result["monthly_breakdown"][month].get("diesel_liters", 0) + liters
    
    elif energy_type == "coal":
        tons = _to_tons(value, unit)
        result["total_coal_tons"] += tons
        result["monthly_breakdown"][month]["coal_tons"] = \
            result["monthly_breakdown"][month].get("coal_tons", 0) + tons
    
    elif energy_type == "lpg":
        kg = _to_kg(value, unit)
        result["total_lpg_kg"] += kg
        result["monthly_breakdown"][month]["lpg_kg"] = \
            result["monthly_breakdown"][month].get("lpg_kg", 0) + kg
    
    elif energy_type == "steam":
        gj = _to_gj(value, unit)
        result["total_steam_gj"] += gj
        result["monthly_breakdown"][month]["steam_gj"] = \
            result["monthly_breakdown"][month].get("steam_gj", 0) + gj
    
    elif energy_type == "fuel_oil":
        liters = _to_liters(value, unit)
        result["total_fuel_oil_liters"] += liters
        result["monthly_breakdown"][month]["fuel_oil_liters"] = \
            result["monthly_breakdown"][month].get("fuel_oil_liters", 0) + liters
    
    elif energy_type == "biomass":
        kg = _to_kg(value, unit)
        result["total_biomass_kg"] += kg
        result["monthly_breakdown"][month]["biomass_kg"] = \
            result["monthly_breakdown"][month].get("biomass_kg", 0) + kg


def _to_kwh(value: float, unit: str) -> float:
    """Convert to kWh."""
    if unit == "kWh":
        return value
    elif unit == "MWh":
        return value * 1000
    return 0.0


def _to_m3(value: float, unit: str) -> float:
    """Convert to cubic meters."""
    if unit == "m3":
        return value
    return 0.0


def _to_liters(value: float, unit: str) -> float:
    """Convert to liters."""
    if unit == "liters":
        return value
    elif unit == "m3":
        return value * 1000
    return 0.0


def _to_tons(value: float, unit: str) -> float:
    """Convert to tons."""
    if unit == "tons":
        return value
    elif unit == "kg":
        return value / 1000
    return 0.0


def _to_kg(value: float, unit: str) -> float:
    """Convert to kilograms."""
    if unit == "kg":
        return value
    elif unit == "tons":
        return value * 1000
    return 0.0


def _to_gj(value: float, unit: str) -> float:
    """Convert to GJ."""
    if unit == "GJ":
        return value
    elif unit == "kWh":
        return value * 0.0036
    elif unit == "MWh":
        return value * 3.6
    return 0.0


def _m3_to_mwh(m3: float) -> float:
    """Convert cubic meters of natural gas to MWh."""
    # Average calorific value: ~11 kWh/m3
    return round(m3 * 0.011, 4)


def get_monthly_totals_by_type(
    supabase: Client,
    project_id: str,
    reporting_year: int
) -> dict[str, dict[str, float]]:
    """
    Returns month-by-month breakdown of all energy types.
    Useful for charts and detailed reporting.
    """
    aggregated = aggregate_energy(supabase, project_id, reporting_year)
    return aggregated["monthly_breakdown"]


def get_yearly_totals(
    supabase: Client,
    project_id: str,
    reporting_year: int
) -> dict[str, float]:
    """
    Returns simplified yearly totals for CBAM reporting.
    """
    agg = aggregate_energy(supabase, project_id, reporting_year)
    
    return {
        "electricity_mwh": agg["total_electricity_mwh"],
        "natural_gas_mwh": agg["total_natural_gas_mwh"],
        "diesel_liters": agg["total_diesel_liters"],
        "coal_tons": agg["total_coal_tons"],
        "lpg_kg": agg["total_lpg_kg"],
        "steam_gj": agg["total_steam_gj"],
        "total_records": agg["total_records"]
    }
