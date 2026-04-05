"""
Core Configuration Module

Shared configuration, Supabase client, and utilities.
"""

import os
from supabase import Client, create_client
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY")

if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
    raise RuntimeError("Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY env vars.")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)

AUTH_USER_URL = f"{SUPABASE_URL}/auth/v1/user"

class Config:
    """Application configuration."""
    
    # Emission factors (can be overridden by environment variables)
    BD_GRID_FACTOR = float(os.getenv("BD_GRID_FACTOR", "0.63"))
    ELECTRICITY_DEFAULT = float(os.getenv("ELECTRICITY_FACTOR", "0.67"))
    GAS_FACTOR = float(os.getenv("GAS_FACTOR", "2.02"))
    DIESEL_FACTOR = float(os.getenv("DIESEL_FACTOR", "3.10"))
    COAL_FACTOR = float(os.getenv("COAL_FACTOR", "3.38"))
    LPG_FACTOR = float(os.getenv("LPG_FACTOR", "2.98"))
    STEAM_FACTOR = float(os.getenv("STEAM_FACTOR", "65.0"))
    FUEL_OIL_FACTOR = float(os.getenv("FUEL_OIL_FACTOR", "3.15"))
    
    # Conversion factors
    GAS_CV = 11.0  # kWh per m3 natural gas
    
    # CBAM benchmarks
    BENCHMARKS = {
        "Cement": {"min": 0.4, "max": 0.86, "typical": 0.76},
        "Steel": {"min": 0.3, "max": 2.5, "typical": 1.5},
        "Aluminum": {"min": 0.5, "max": 16.0, "typical": 8.0},
        "Fertilizers": {"min": 0.5, "max": 3.0, "typical": 1.8},
        "Hydrogen": {"min": 0.0, "max": 15.0, "typical": 10.0},
        "Electricity": {"min": 0.2, "max": 1.0, "typical": 0.5}
    }
    
    @classmethod
    def get_electricity_factor(cls, country: str, reporting_format: str) -> float:
        """Get electricity emission factor based on country and format."""
        if reporting_format == "final":
            if country == "Bangladesh":
                return cls.BD_GRID_FACTOR
        return cls.ELECTRICITY_DEFAULT


def get_supabase() -> Client:
    """Returns the Supabase client."""
    return supabase


def get_storage_url() -> str:
    """Returns the public storage URL."""
    return f"{SUPABASE_URL}/storage/v1/object/public"