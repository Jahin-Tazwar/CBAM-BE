"""Calculations module - emission calculations and allocation."""

from .emissions import calculate_emissions_from_aggregated, get_emission_factors_summary, get_product_category
from .allocation import calculate_per_tonne, compare_to_benchmark, validate_allocation