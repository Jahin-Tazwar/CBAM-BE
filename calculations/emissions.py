"""
CBAM Pipeline: Emission Calculation Module

Calculates Scope 1, Scope 2, and total embedded emissions based on EU CBAM regulations.
Supports both transitional (2023-2025) and final (2026+) CBAM reporting formats.
"""

from typing import TypedDict, Literal
from dataclasses import dataclass
import os
from dotenv import load_dotenv

load_dotenv()


@dataclass
class EmissionFactors:
    """Standard emission factors per EU CBAM Annex I.
    
    All combustion fuels are in kgCO2/MWh (equivalent to gCO2/kWh / 1000 * 1000 = same units)
    For gases: kWh/m³ × kgCO2/kWh × 1000 = kgCO2/m³, then /1000 to get kgCO2/kg for gases
    """
    
    # Scope 2 - Grid Electricity (kgCO2/MWh) - standard EU grid factor
    electricity_default: float = 276.0      # 0.276 tCO2/MWh = 276 kgCO2/MWh
    bd_grid_factor: float = 630.0           # 0.63 tCO2/MWh for Bangladesh
    eu_grid_avg: float = 276.0             # EU average
    
    # Scope 1 - Combustion (kgCO2/MWh)
    # Natural gas: ~11 kWh/m³ × 0.2 kgCO2/kWh ≈ 2.2 kgCO2/m³ ÷ 11 kWh/m³ × 1000 = 200 kgCO2/MWh
    natural_gas: float = 200.0              # kgCO2/MWh
    diesel: float = 2744.0                  # kgCO2/MWh (~3.1 kgCO2/liter, ~8.9 kWh/liter diesel)
    coal_avg: float = 3380.0                # kgCO2/MWh for bituminous coal (~34 MJ/kg)
    lpg: float = 2580.0                    # kgCO2/MWh (~2.58 kgCO2/kg, ~12.8 kWh/kg LPG)
    fuel_oil: float = 3150.0               # kgCO2/MWh (~3.15 kgCO2/liter, ~10 kWh/liter)
    biomass: float = 0.0                    # kgCO2/MWh (carbon neutral)
    
    # Steam/Heat (kgCO2/GJ)
    steam: float = 65.0
    
    # Conversion factors
    gas_cv: float = 11.0            # kWh per m3 natural gas
    

class EmissionResult(TypedDict):
    """Result of emission calculation."""
    scope1_tco2e: float
    scope2_tco2e: float
    total_tco2e: float
    by_fuel_type: dict[str, float]
    factors_used: dict[str, float]
    calculation_method: str


# Load from environment (allows override per installation)
_factors = EmissionFactors()

try:
    _factors.bd_grid_factor = float(os.getenv("BD_GRID_FACTOR", "630.0"))
    _factors.electricity_default = float(os.getenv("ELECTRICITY_FACTOR", "276.0"))
    _factors.natural_gas = float(os.getenv("GAS_FACTOR", "200.0"))
    _factors.diesel = float(os.getenv("DIESEL_FACTOR", "2744.0"))
    _factors.coal_avg = float(os.getenv("COAL_FACTOR", "3380.0"))
    _factors.lpg = float(os.getenv("LPG_FACTOR", "2580.0"))
except ValueError:
    pass


def calculate_emissions_from_aggregated(
    aggregated_data: dict,
    country: str = "BD",
    reporting_format: Literal["transitional", "final"] = "transitional"
) -> EmissionResult:
    """
    Calculate emissions from aggregated energy data.
    
    Args:
        aggregated_data: Output from aggregation.py
        country: Country code for electricity factor
        reporting_format: 'transitional' (uses default factors) or 'final' (uses actuals)
    
    Returns:
        EmissionResult with scope breakdown and fuel type breakdown
    """
    result: EmissionResult = {
        "scope1_tco2e": 0.0,
        "scope2_tco2e": 0.0,
        "total_tco2e": 0.0,
        "by_fuel_type": {},
        "factors_used": {},
        "calculation_method": "default"
    }
    
    elec_factor = _get_electricity_factor(country, reporting_format)
    result["factors_used"]["electricity"] = elec_factor
    
    electricity_mwh = aggregated_data.get("total_electricity_mwh", 0)
    scope2_elec = (electricity_mwh * elec_factor) / 1000
    result["scope2_tco2e"] = round(scope2_elec, 4)
    result["by_fuel_type"]["electricity"] = round(scope2_elec, 4)
    
    scope1_total = 0.0
    
    diesel_mwh = aggregated_data.get("total_diesel_liters", 0) * 8.9 / 1000
    diesel_emissions = (diesel_mwh * _factors.diesel) / 1000
    scope1_total += diesel_emissions
    result["by_fuel_type"]["diesel"] = round(diesel_emissions, 4)
    
    coal_tons = aggregated_data.get("total_coal_tons", 0)
    coal_mwh = coal_tons * 1000 * 6.67 / 1000
    coal_emissions = (coal_mwh * _factors.coal_avg) / 1000
    scope1_total += coal_emissions
    result["by_fuel_type"]["coal"] = round(coal_emissions, 4)
    
    lpg_kg = aggregated_data.get("total_lpg_kg", 0)
    lpg_mwh = lpg_kg * 12.8 / 1000
    lpg_emissions = (lpg_mwh * _factors.lpg) / 1000
    scope1_total += lpg_emissions
    result["by_fuel_type"]["lpg"] = round(lpg_emissions, 4)
    
    natural_gas_mwh = aggregated_data.get("total_natural_gas_mwh", 0)
    gas_emissions = (natural_gas_mwh * _factors.natural_gas) / 1000
    scope1_total += gas_emissions
    result["by_fuel_type"]["natural_gas"] = round(gas_emissions, 4)
    
    steam_gj = aggregated_data.get("total_steam_gj", 0)
    steam_emissions = (steam_gj * _factors.steam) / 1000
    scope1_total += steam_emissions
    result["by_fuel_type"]["steam"] = round(steam_emissions, 4)
    
    fuel_oil_liters = aggregated_data.get("total_fuel_oil_liters", 0)
    fuel_oil_mwh = fuel_oil_liters * 10 / 1000
    fuel_oil_emissions = (fuel_oil_mwh * _factors.fuel_oil) / 1000
    scope1_total += fuel_oil_emissions
    result["by_fuel_type"]["fuel_oil"] = round(fuel_oil_emissions, 4)
    
    result["scope1_tco2e"] = round(scope1_total, 4)
    result["total_tco2e"] = round(scope1_total + scope2_elec, 4)
    
    result["factors_used"]["diesel"] = _factors.diesel
    result["factors_used"]["coal"] = _factors.coal_avg
    result["factors_used"]["lpg"] = _factors.lpg
    result["factors_used"]["natural_gas"] = _factors.natural_gas
    result["factors_used"]["steam"] = _factors.steam
    result["factors_used"]["fuel_oil"] = _factors.fuel_oil
    
    return result


def _get_electricity_factor(
    country: str,
    reporting_format: str
) -> float:
    """Get electricity emission factor based on country and format."""
    
    if reporting_format == "final":
        if country == "BD":
            return _factors.bd_grid_factor
        elif country in ["CN", "IN", "TR", "UA"]:
            return _factors.electricity_default
        return _factors.electricity_default
    
    return _factors.electricity_default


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
    kwh = 0
    
    if energy_type == "electricity":
        if unit == "MWh":
            kwh = value * 1000
        else:
            kwh = value
    elif energy_type == "natural_gas":
        if unit == "m3":
            kwh = value * 11.0
        elif unit == "kWh":
            kwh = value
        elif unit == "MWh":
            kwh = value * 1000
    elif energy_type == "diesel":
        if unit == "liters":
            kwh = value * 8.9
        elif unit == "MWh":
            kwh = value * 1000
        elif unit == "kWh":
            kwh = value
    elif energy_type == "coal":
        if unit == "tons":
            kwh = value * 1000 * 6.67
        elif unit == "kg":
            kwh = value * 6.67
        elif unit == "MWh":
            kwh = value * 1000
        elif unit == "kWh":
            kwh = value
    elif energy_type == "lpg":
        if unit == "kg":
            kwh = value * 12.8
        elif unit == "liters":
            kwh = value * 6.5
        elif unit == "MWh":
            kwh = value * 1000
        elif unit == "kWh":
            kwh = value
    elif energy_type == "steam":
        if unit == "GJ":
            kwh = value * 277.78
        elif unit == "MWh":
            kwh = value * 1000
        elif unit == "kWh":
            kwh = value
    elif energy_type == "fuel_oil":
        if unit == "liters":
            kwh = value * 10
        elif unit == "MWh":
            kwh = value * 1000
        elif unit == "kWh":
            kwh = value
    elif energy_type == "biomass":
        kwh = 0
    
    if kwh <= 0:
        return 0.0
    
    factor_map = {
        "electricity": _factors.electricity_default,
        "natural_gas": _factors.natural_gas,
        "diesel": _factors.diesel,
        "coal": _factors.coal_avg,
        "lpg": _factors.lpg,
        "steam": _factors.steam,
        "fuel_oil": _factors.fuel_oil,
        "biomass": 0.0
    }
    
    factor = factor_map.get(energy_type, 0.0)
    emissions_tco2e = (kwh * factor) / 1000 / 1000
    
    return round(emissions_tco2e, 6)


def get_emission_factors_summary() -> dict:
    """Returns all emission factors for documentation."""
    return {
        "electricity_kgco2_per_mwh": _factors.electricity_default,
        "natural_gas_kgco2_per_mwh": _factors.natural_gas,
        "diesel_kgco2_per_mwh": _factors.diesel,
        "coal_kgco2_per_mwh": _factors.coal_avg,
        "lpg_kgco2_per_mwh": _factors.lpg,
        "steam_kgco2_per_gj": _factors.steam,
        "fuel_oil_kgco2_per_mwh": _factors.fuel_oil,
        "biomass_kgco2_per_mwh": _factors.biomass,
        "note": "All factors per EU CBAM Regulation 2023/956 Annex I. Combustion fuels in kgCO2/MWh, steam in kgCO2/GJ"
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
