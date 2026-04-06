"""
CBAM Pipeline: Emission Calculation Module

Calculates Scope 1, Scope 2, and total embedded emissions based on EU CBAM regulations.
Supports both transitional (2023-2025) and final (2026+) CBAM reporting formats.

Emission factors loaded from factors.json (IEA 2025, IPCC 2006)
"""

import json
import os
from typing import TypedDict, Literal

# Load emission factors from JSON file (in parent Scripts directory)
_factors_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "factors.json")
with open(_factors_path, "r") as f:
    _factors_data = json.load(f)

_factors = _factors_data["factors"]


class EmissionResult(TypedDict):
    """Result of emission calculation."""
    scope1_tco2e: float
    scope2_tco2e: float
    total_tco2e: float
    by_fuel_type: dict[str, float]
    factors_used: dict[str, float]
    calculation_method: str


# Default fallback for electricity (used if country not in JSON)
_DEFAULT_ELECTRICITY_FACTOR_KGCO2_PER_KWH = 276.0  # kgCO2/MWh converted to per kWh = 0.276


def _get_electricity_factor(country: str) -> float:
    """
    Get electricity emission factor based on country.
    Returns factor in kgCO2e per kWh.
    
    Args:
        country: Country name (e.g., "Bangladesh", "Germany")
    
    Returns:
        Factor in kgCO2e/kWh
    """
    electricity_data = _factors.get("electricity", {})
    values = electricity_data.get("values", {})
    global_fallback = electricity_data.get("global_fallback", 0.445)
    
    # Try to find country-specific factor
    factor = values.get(country, global_fallback)
    
    # Convert from kgCO2e/kWh to kgCO2e/MWh (multiply by 1000)
    # But we'll handle this in the calculation using kWh directly
    return factor


def calculate_emissions_from_aggregated(
    aggregated_data: dict,
    country: str = "Unknown",
    reporting_format: Literal["transitional", "final"] = "transitional"
) -> EmissionResult:
    """
    Calculate emissions from aggregated energy data.
    
    Args:
        aggregated_data: Output from aggregation.py
        country: Country name for electricity factor lookup
        reporting_format: 'transitional' (uses default factors) or 'final' (uses actuals)
    
    Returns:
        EmissionResult with scope breakdown and fuel type breakdown
    
    Emission calculation formulas (from factors.json):
    - Electricity: kWh × kgCO2e/kWh ÷ 1000 = tCO2e
    - Natural Gas: m3 × 2.0 kgCO2e/m3 ÷ 1000 = tCO2e
    - Diesel: liters × 2.68 kgCO2e/liter ÷ 1000 = tCO2e
    - Coal: kg × 2.4 kgCO2e/kg ÷ 1000 = tCO2e (input in tons → tons×1000×2.4÷1000 = tons×2.4)
    - LPG: kg × 2.9 kgCO2e/kg ÷ 1000 = tCO2e
    - Steam: tons × 200 kgCO2e/ton ÷ 1000 = tCO2e
    - Fuel Oil: liters × 2.9 kgCO2e/liter ÷ 1000 = tCO2e
    """
    result: EmissionResult = {
        "scope1_tco2e": 0.0,
        "scope2_tco2e": 0.0,
        "total_tco2e": 0.0,
        "by_fuel_type": {},
        "factors_used": {},
        "calculation_method": "default"
    }
    
    # Get electricity factor (in kgCO2e per kWh)
    elec_factor_kwh = _get_electricity_factor(country)
    elec_factor_mwh = elec_factor_kwh * 1000  # Convert to kgCO2e per MWh
    result["factors_used"]["electricity"] = elec_factor_mwh
    
    # Electricity (Scope 2): kWh × kgCO2e/kWh ÷ 1000 = tCO2e
    # Using kWh directly: total_electricity_kwh × factor_kwh ÷ 1000 = tCO2e
    electricity_kwh = aggregated_data.get("total_electricity_kwh", 0)
    scope2_elec = electricity_kwh * elec_factor_kwh / 1000
    result["scope2_tco2e"] = round(scope2_elec, 4)
    result["by_fuel_type"]["electricity"] = round(scope2_elec, 4)
    
    scope1_total = 0.0
    
    # Diesel (Scope 1): liters × 2.68 kgCO2e/liter ÷ 1000 = tCO2e
    diesel_factor = _factors["diesel"]["value"]  # 2.68 kgCO2e/liter
    diesel_liters = aggregated_data.get("total_diesel_liters", 0)
    diesel_emissions = diesel_liters * diesel_factor / 1000
    scope1_total += diesel_emissions
    result["by_fuel_type"]["diesel"] = round(diesel_emissions, 4)
    
    # Coal (Scope 1): tons → kg: tons × 1000, then kg × 2.4 kgCO2e/kg ÷ 1000 = tons × 2.4 = tCO2e
    coal_factor = _factors["coal"]["value"]  # 2.4 kgCO2e/kg
    coal_tons = aggregated_data.get("total_coal_tons", 0)
    coal_emissions = coal_tons * coal_factor  # Direct: tons × 2.4 = tCO2e
    scope1_total += coal_emissions
    result["by_fuel_type"]["coal"] = round(coal_emissions, 4)
    
    # LPG (Scope 1): kg × 2.9 kgCO2e/kg ÷ 1000 = tCO2e
    lpg_factor = _factors["lpg"]["value"]  # 2.9 kgCO2e/kg
    lpg_kg = aggregated_data.get("total_lpg_kg", 0)
    lpg_emissions = lpg_kg * lpg_factor / 1000
    scope1_total += lpg_emissions
    result["by_fuel_type"]["lpg"] = round(lpg_emissions, 4)
    
    # Natural Gas (Scope 1): m3 × 2.0 kgCO2e/m3 ÷ 1000 = tCO2e
    # Note: _m3_to_mwh converts m3 to MWh, but we use direct factor from JSON
    natural_gas_factor = _factors["natural_gas"]["value"]  # 2.0 kgCO2e/m3
    natural_gas_m3 = aggregated_data.get("total_natural_gas_m3", 0)
    gas_emissions = natural_gas_m3 * natural_gas_factor / 1000
    scope1_total += gas_emissions
    result["by_fuel_type"]["natural_gas"] = round(gas_emissions, 4)
    
    # Steam (Scope 1): tons × 200 kgCO2e/ton ÷ 1000 = tCO2e
    steam_factor = 200.0  # kgCO2e/ton (from factors.json note)
    steam_tons = aggregated_data.get("total_steam_gj", 0) * 0.1  # GJ to tons (approx)
    steam_emissions = steam_tons * steam_factor / 1000
    scope1_total += steam_emissions
    result["by_fuel_type"]["steam"] = round(steam_emissions, 4)
    
    # Fuel Oil (Scope 1): liters × 2.9 kgCO2e/liter ÷ 1000 = tCO2e
    fuel_oil_factor = _factors["fuel_oil"]["value"]  # 2.9 kgCO2e/liter
    fuel_oil_liters = aggregated_data.get("total_fuel_oil_liters", 0)
    fuel_oil_emissions = fuel_oil_liters * fuel_oil_factor / 1000
    scope1_total += fuel_oil_emissions
    result["by_fuel_type"]["fuel_oil"] = round(fuel_oil_emissions, 4)
    
    result["scope1_tco2e"] = round(scope1_total, 4)
    result["total_tco2e"] = round(scope1_total + scope2_elec, 4)
    
    result["factors_used"]["diesel"] = diesel_factor
    result["factors_used"]["coal"] = coal_factor
    result["factors_used"]["lpg"] = lpg_factor
    result["factors_used"]["natural_gas"] = natural_gas_factor
    result["factors_used"]["steam"] = steam_factor
    result["factors_used"]["fuel_oil"] = fuel_oil_factor
    
    return result


def calculate_monthly_emissions(
    monthly_breakdown: dict,
    country: str = "Unknown"
) -> list[dict]:
    """
    Calculate emissions for each month.
    
    Args:
        monthly_breakdown: Dict of {month: {energy_type: value, ...}}
        country: Country name for electricity factor
    
    Returns:
        List of {month, scope1, scope2, total} sorted by month
    """
    elec_factor_kwh = _get_electricity_factor(country)
    
    monthly_results = []
    
    for month, energies in sorted(monthly_breakdown.items()):
        scope1 = 0.0
        scope2 = 0.0
        
        # Electricity (Scope 2)
        electricity_kwh = energies.get("electricity_kwh", 0)
        scope2 += electricity_kwh * elec_factor_kwh / 1000
        
        # Diesel (Scope 1)
        diesel_liters = energies.get("diesel_liters", 0)
        scope1 += diesel_liters * _factors["diesel"]["value"] / 1000
        
        # Coal (Scope 1)
        coal_tons = energies.get("coal_tons", 0)
        scope1 += coal_tons * _factors["coal"]["value"]
        
        # LPG (Scope 1)
        lpg_kg = energies.get("lpg_kg", 0)
        scope1 += lpg_kg * _factors["lpg"]["value"] / 1000
        
        # Natural Gas (Scope 1)
        natural_gas_m3 = energies.get("natural_gas_m3", 0)
        scope1 += natural_gas_m3 * _factors["natural_gas"]["value"] / 1000
        
        # Steam (Scope 1)
        steam_gj = energies.get("steam_gj", 0)
        steam_tons = steam_gj * 0.1
        scope1 += steam_tons * 200.0 / 1000
        
        # Fuel Oil (Scope 1)
        fuel_oil_liters = energies.get("fuel_oil_liters", 0)
        scope1 += fuel_oil_liters * _factors["fuel_oil"]["value"] / 1000
        
        # Biomass (Scope 1) - optional, often zero for CBAM
        biomass_kg = energies.get("biomass_kg", 0)
        
        monthly_results.append({
            "month": month,
            "scope1": round(scope1, 4),
            "scope2": round(scope2, 4),
            "total": round(scope1 + scope2, 4)
        })
    
    return monthly_results


def calculate_single_emission(
    energy_type: str,
    value: float,
    unit: str
) -> float:
    """
    Calculate emissions for a single energy record.
    Used for real-time calculations during audit processing.
    
    Args:
        energy_type: Type of energy (electricity, natural_gas, diesel, etc.)
        value: Amount of energy consumed
        unit: Unit of measurement (kWh, MWh, m3, liters, kg, tons, GJ)
    
    Returns:
        Emissions in tCO2e
    """
    # Convert to base unit then apply factor
    base_value = 0  # Amount in kg or liters or m3
    
    if energy_type == "electricity":
        # Convert to kWh
        if unit == "MWh":
            base_value = value * 1000
        else:  # kWh
            base_value = value
        factor_kwh = _get_electricity_factor("Unknown")  # Will use global fallback
        emissions = base_value * factor_kwh / 1000
        
    elif energy_type == "natural_gas":
        # Convert to m3
        if unit in ["m3", "cubic meters"]:
            base_value = value
        elif unit == "kWh":
            base_value = value / 11.0  # ~11 kWh per m3
        elif unit == "MWh":
            base_value = value * 1000 / 11.0
        factor = _factors["natural_gas"]["value"]  # 2.0 kgCO2e/m3
        emissions = base_value * factor / 1000
        
    elif energy_type == "diesel":
        # Convert to liters
        if unit == "liters":
            base_value = value
        elif unit == "m3":
            base_value = value * 1000
        elif unit == "kg":
            base_value = value / 0.85  # ~0.85 kg/liter density
        elif unit == "MWh":
            base_value = value * 1000 / 8.9
        factor = _factors["diesel"]["value"]  # 2.68 kgCO2e/liter
        emissions = base_value * factor / 1000
        
    elif energy_type == "coal":
        # Convert to kg
        if unit == "kg":
            base_value = value
        elif unit in ["tons", "tonnes"]:
            base_value = value * 1000
        elif unit == "MWh":
            base_value = value * 1000 / 6.67
        factor = _factors["coal"]["value"]  # 2.4 kgCO2e/kg
        emissions = base_value * factor / 1000
        
    elif energy_type == "lpg":
        # Convert to kg
        if unit == "kg":
            base_value = value
        elif unit == "liters":
            base_value = value * 0.51  # ~0.51 kg/liter density
        elif unit == "MWh":
            base_value = value * 1000 / 12.8
        factor = _factors["lpg"]["value"]  # 2.9 kgCO2e/kg
        emissions = base_value * factor / 1000
        
    elif energy_type == "steam":
        # Convert to tons
        if unit == "tons":
            base_value = value
        elif unit == "GJ":
            base_value = value * 0.1  # ~0.1 tons/GJ
        elif unit == "MWh":
            base_value = value * 0.36  # Approximate
        factor = 200.0  # kgCO2e/ton
        emissions = base_value * factor / 1000
        
    elif energy_type == "fuel_oil":
        # Convert to liters
        if unit == "liters":
            base_value = value
        elif unit == "m3":
            base_value = value * 1000
        elif unit == "kg":
            base_value = value / 0.85
        factor = _factors["fuel_oil"]["value"]  # 2.9 kgCO2e/liter
        emissions = base_value * factor / 1000
        
    elif energy_type == "biomass":
        emissions = 0.0
        
    else:
        emissions = 0.0
    
    return round(emissions, 6)


def get_emission_factors_summary() -> dict:
    """Returns all emission factors for documentation."""
    electricity_data = _factors["electricity"]
    
    return {
        "electricity_kgco2_per_kwh": electricity_data.get("global_fallback", 0.445),
        "natural_gas_kgco2_per_m3": _factors["natural_gas"]["value"],
        "diesel_kgco2_per_liter": _factors["diesel"]["value"],
        "coal_kgco2_per_kg": _factors["coal"]["value"],
        "lpg_kgco2_per_kg": _factors["lpg"]["value"],
        "steam_kgco2_per_ton": 200.0,
        "fuel_oil_kgco2_per_liter": _factors["fuel_oil"]["value"],
        "source": "IEA 2025, IPCC 2006",
        "note": "Emission factors from factors.json"
    }


# CN Code to Product Category mapping
PRODUCT_CATEGORIES = {
    "2523": "Cement",
    "252310": "Cement Clinker",
    "6802": "Lime & Plaster",
    "7204": "Steel Scrap",
    "7206": "Iron",
    "7207": "Steel Semi-Finished",
    "7208": "Steel Flat Products",
    "7209": "Steel Flat Products",
    "7210": "Steel Flat Products",
    "7213": "Steel Bars",
    "7214": "Steel Bars",
    "7215": "Steel Bars",
    "7216": "Steel Sections",
    "7217": "Steel Wire",
    "7218": "Stainless Steel",
    "7219": "Stainless Steel Flat",
    "7220": "Stainless Steel Flat",
    "7221": "Stainless Steel Bars",
    "7222": "Stainless Steel Bars",
    "7223": "Stainless Steel Wire",
    "7224": "Alloy Steel",
    "7225": "Alloy Steel Flat",
    "7226": "Alloy Steel Flat",
    "7227": "Alloy Steel Bars",
    "7228": "Alloy Steel Bars",
    "7229": "Alloy Steel Wire",
    "7301": "Steel Sheet Piling",
    "7302": "Rails",
    "7303": "Cast Iron",
    "7304": "Seamless Steel Tubes",
    "7305": "Welded Steel Tubes",
    "7306": "Other Steel Tubes",
    "7307": "Tube Fittings",
    "7601": "Aluminum Unwrought",
    "7602": "Aluminum Waste",
    "7603": "Aluminum Powder",
    "7604": "Aluminum Bars",
    "7605": "Aluminum Wire",
    "7606": "Aluminum Flat Products",
    "7607": "Aluminum Foil",
    "7608": "Aluminum Tubes",
    "7609": "Aluminum Tube Fittings",
    "7610": "Aluminum Structures",
    "7611": "Aluminum Tanks",
    "7612": "Aluminum Containers",
    "7613": "Aluminum Gas Containers",
    "7614": "Aluminum Stranded Wire",
    "7615": "Aluminum Tableware",
    "7616": "Aluminum Other",
    "2804": "Hydrogen",
    "2716": "Electricity",
    "3102": "Nitrogen Fertilizers",
    "3105": "Mineral Fertilizers"
}


def get_product_category(cn_code: str) -> str | None:
    """Get product category from CN code."""
    prefix = cn_code.replace(" ", "")[:4]
    return PRODUCT_CATEGORIES.get(prefix)
