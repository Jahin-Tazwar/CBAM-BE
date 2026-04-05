"""
CBAM Pipeline: Product Allocation Module

Distributes total emissions per production unit (per tonne) based on EU CBAM rules.
"""

from typing import TypedDict, Literal


class AllocationResult(TypedDict):
    """Result of emission allocation."""
    production_volume: float
    production_unit: str
    total_emissions_tco2e: float
    emissions_per_tonne: float
    emissions_per_unit: float
    scope1_per_tonne: float
    scope2_per_tonne: float
    allocation_method: str
    implicit_conversion_factor: float


def calculate_per_tonne(
    total_emissions_tco2e: float,
    production_volume: float,
    production_unit: str = "tonnes",
    scope1_emissions: float = 0.0,
    scope2_emissions: float = 0.0
) -> AllocationResult:
    """
    Calculate embedded emissions per production unit.
    
    Args:
        total_emissions_tco2e: Total embedded emissions in tonnes CO2e
        production_volume: Total production volume
        production_unit: Unit of measurement (default: tonnes)
        scope1_emissions: Scope 1 portion (optional, for breakdown)
        scope2_emissions: Scope 2 portion (optional, for breakdown)
    
    Returns:
        AllocationResult with per-tonne breakdown
    """
    result: AllocationResult = {
        "production_volume": production_volume,
        "production_unit": production_unit,
        "total_emissions_tco2e": total_emissions_tco2e,
        "emissions_per_tonne": 0.0,
        "emissions_per_unit": 0.0,
        "scope1_per_tonne": 0.0,
        "scope2_per_tonne": 0.0,
        "allocation_method": "mass_based",
        "implicit_conversion_factor": 0.0
    }
    
    if production_volume <= 0:
        return result
    
    if production_unit == "tonnes":
        result["emissions_per_tonne"] = round(total_emissions_tco2e / production_volume, 4)
        result["emissions_per_unit"] = result["emissions_per_tonne"]
        result["scope1_per_tonne"] = round(scope1_emissions / production_volume, 4) if scope1_emissions else 0.0
        result["scope2_per_tonne"] = round(scope2_emissions / production_volume, 4) if scope2_emissions else 0.0
    
    elif production_unit == "kg":
        tonnes = production_volume / 1000
        result["emissions_per_tonne"] = round(total_emissions_tco2e / tonnes, 4)
        result["emissions_per_unit"] = round(result["emissions_per_tonne"] / 1000, 6)
    
    elif production_unit == "MWh":
        result["emissions_per_unit"] = round(total_emissions_tco2e / production_volume, 4)
        result["emissions_per_tonne"] = 0.0
    
    elif production_unit == "Nm3":
        result["emissions_per_unit"] = round(total_emissions_tco2e / production_volume, 6)
        result["emissions_per_tonne"] = 0.0
    
    else:
        result["emissions_per_tonne"] = round(total_emissions_tco2e / production_volume, 4)
        result["emissions_per_unit"] = result["emissions_per_tonne"]
    
    if production_volume > 0:
        result["implicit_conversion_factor"] = round(
            total_emissions_tco2e / production_volume * 1000, 
            4
        )
    
    return result


def calculate_batch_allocation(
    batch_data: list[dict],
    production_volume: float,
    production_unit: str = "tonnes"
) -> dict:
    """
    Calculate allocation for batch production where each batch has different emissions.
    Used for steel and aluminum with multiple production routes.
    """
    total_emissions = sum(b.get("emissions_tco2e", 0) for b in batch_data)
    scope1 = sum(b.get("scope1_emissions", 0) for b in batch_data)
    scope2 = sum(b.get("scope2_emissions", 0) for b in batch_data)
    
    allocation = calculate_per_tonne(
        total_emissions,
        production_volume,
        production_unit,
        scope1,
        scope2
    )
    
    result = dict(allocation)
    result["batch_count"] = len(batch_data)
    result["batch_details"] = [
        {
            "batch_id": b.get("id"),
            "emissions": b.get("emissions_tco2e", 0),
            "share_percent": round(
                (b.get("emissions_tco2e", 0) / total_emissions * 100) 
                if total_emissions > 0 else 0, 
                2
            )
        }
        for b in batch_data
    ]
    
    return result


def calculate_rolling_average(
    historical_allocations: list[dict],
    current_allocation: dict,
    weight_current: float = 0.8
) -> dict:
    """
    Calculate rolling average with weighted current period.
    Useful for smoothing year-to-year variations.
    
    Args:
        historical_allocations: List of previous period allocations
        current_allocation: Current period allocation
        weight_current: Weight for current period (0-1), rest goes to historical avg
    """
    if not historical_allocations:
        return current_allocation
    
    historical_avg = sum(a.get("emissions_per_tonne", 0) for a in historical_allocations) / len(historical_allocations)
    current_val = current_allocation.get("emissions_per_tonne", 0)
    
    weight_historical = 1 - weight_current
    smoothed = (current_val * weight_current) + (historical_avg * weight_historical)
    
    return {
        **current_allocation,
        "emissions_per_tonne": round(smoothed, 4),
        "allocation_method": "rolling_average",
        "weights": {
            "current": weight_current,
            "historical": weight_historical,
            "historical_periods": len(historical_allocations)
        },
        "unsmoothed_value": current_val,
        "historical_average": round(historical_avg, 4)
    }


def validate_allocation(
    allocation: AllocationResult,
    category: str,
    expected_range: tuple[float, float] | None = None
) -> tuple[bool, str]:
    """
    Validates allocation result against expected ranges per product category.
    
    Returns:
        (is_valid, reason)
    """
    per_tonne = allocation.get("emissions_per_tonne", 0)
    
    category_ranges = {
        "Cement": (0.5, 1.5),
        "Steel": (1.5, 4.0),
        "Aluminum": (8.0, 20.0),
        "Fertilizers": (0.5, 3.0),
        "Hydrogen": (5.0, 30.0),
        "Electricity": (0.2, 1.0)
    }
    
    if expected_range:
        range_min, range_max = expected_range
    else:
        range_min, range_max = category_ranges.get(category, (0.1, 100.0))
    
    if per_tonne < range_min:
        return False, f"Emissions per tonne ({per_tonne}) below expected range ({range_min}-{range_max})"
    
    if per_tonne > range_max:
        return False, f"Emissions per tonne ({per_tonne}) above expected range ({range_min}-{range_max})"
    
    return True, "Within expected range"


# Product-specific benchmark ranges (tCO2e per tonne)
CBAM_BENCHMARKS = {
    "Cement": {
        "clinker": {"min": 0.52, "max": 0.86, "typical": 0.76},
        "cement": {"min": 0.40, "max": 0.75, "typical": 0.62}
    },
    "Steel": {
        "bf_bof": {"min": 1.5, "max": 2.5, "typical": 2.0},
        "electric_arc": {"min": 0.3, "max": 1.5, "typical": 0.9},
        "scrap": {"min": 0.1, "max": 0.5, "typical": 0.3}
    },
    "Aluminum": {
        "primary": {"min": 8.0, "max": 16.0, "typical": 12.0},
        "secondary": {"min": 0.5, "max": 3.0, "typical": 1.5}
    },
    "Fertilizers": {
        "ammonia": {"min": 1.5, "max": 3.0, "typical": 2.2},
        "urea": {"min": 1.0, "max": 2.5, "typical": 1.8}
    },
    "Hydrogen": {
        "steam_methane": {"min": 10.0, "max": 15.0, "typical": 12.0},
        "electrolysis": {"min": 0.0, "max": 5.0, "typical": 2.0}
    }
}


def get_benchmark(category: str, production_type: str | None = None) -> list[dict] | dict | None:
    """Get benchmark range for a product category."""
    if category in CBAM_BENCHMARKS:
        benchmarks = CBAM_BENCHMARKS[category]
        if production_type and production_type in benchmarks:
            return [benchmarks[production_type]]
        # Return all benchmarks as a list
        if isinstance(benchmarks, dict):
            return list(benchmarks.values())
        return [benchmarks] if isinstance(benchmarks, dict) and "min" in benchmarks else benchmarks
    return None


def compare_to_benchmark(
    emissions_per_tonne: float,
    category: str,
    production_type: str | None = None
) -> dict:
    """
    Compare calculated emissions to CBAM benchmarks.
    Returns comparison analysis.
    """
    benchmark = get_benchmark(category, production_type)
    
    if not benchmark:
        return {
            "has_benchmark": False,
            "emissions_per_tonne": emissions_per_tonne
        }
    
    if isinstance(benchmark, dict):
        if "min" in benchmark:
            benchmark = [benchmark]
        else:
            benchmark = list(benchmark.values()) if all(isinstance(v, dict) for v in benchmark.values()) else [benchmark]
    
    if not isinstance(benchmark, list) or not benchmark:
        return {
            "has_benchmark": False,
            "emissions_per_tonne": emissions_per_tonne
        }
    
    best_match = min(
        benchmark,
        key=lambda b: abs(emissions_per_tonne - b.get("typical", 0))
    )
    
    deviation = ((emissions_per_tonne - best_match["typical"]) / best_match["typical"]) * 100
    
    return {
        "has_benchmark": True,
        "emissions_per_tonne": emissions_per_tonne,
        "benchmark_typical": best_match["typical"],
        "deviation_percent": round(deviation, 1),
        "classification": "below" if deviation < -10 else "above" if deviation > 10 else "within",
        "best_matching_type": best_match
    }
