"""
Vertex AI Service for CBAM Report Explanations

Provides AI-powered explanations for CBAM reports using Vertex AI.
This is ONLY for explanation/interpretation - NOT for extraction or calculations.

Uses the same Vertex AI setup as vision_analyze.py for consistency.
"""

import vertexai
from vertexai.generative_models import GenerativeModel, GenerationConfig
import os
import json
import time
from typing import Any
from datetime import datetime, timedelta
from google.oauth2 import service_account
from dotenv import load_dotenv

load_dotenv()

# Credentials setup (same as vision_analyze.py)
SERVICE_ACCOUNT_FILE = os.getenv("KEY_FILE_PATH")
GOOGLE_CREDENTIALS_JSON = os.getenv("GOOGLE_CREDENTIALS_JSON")
GS_PROJECT = os.getenv("GS_PROJECT")
GS_LOCATION = os.getenv("GS_LOCATION", "global")

credentials = None

if GOOGLE_CREDENTIALS_JSON:
    try:
        credentials_dict = json.loads(GOOGLE_CREDENTIALS_JSON)
        credentials = service_account.Credentials.from_service_account_info(credentials_dict)
    except Exception as e:
        print(f"[Vertex AI] Failed to load credentials from JSON: {e}")
elif SERVICE_ACCOUNT_FILE:
    try:
        credentials = service_account.Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE)
    except Exception as e:
        print(f"[Vertex AI] Failed to load credentials from file: {e}")

# Initialize Vertex AI (same as vision_analyze.py)
VERTEX_AI_INITIALIZED = False
if GS_PROJECT and credentials:
    try:
        vertexai.init(project=GS_PROJECT, location=GS_LOCATION, credentials=credentials)
        VERTEX_AI_INITIALIZED = True
        print(f"[Vertex AI] Initialized successfully with project={GS_PROJECT}, location={GS_LOCATION}")
    except Exception as e:
        print(f"[Vertex AI] Init failed: {e}")
        VERTEX_AI_INITIALIZED = False

# Model configuration
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

generation_config = GenerationConfig(
    temperature=0.7,
    max_output_tokens= 1024,
)

# Cache for explanations: {cache_key: {"explanation": str, "timestamp": float}}
explanation_cache: dict[str, dict] = {}
CACHE_TTL_HOURS = 24


def _get_cache_key(project_id: str, report_version: str = "v1") -> str:
    """Generate cache key for explanation."""
    return f"{project_id}_{report_version}"


def _is_cache_valid(cache_entry: dict) -> bool:
    """Check if cache entry is still valid (within TTL)."""
    if not cache_entry:
        return False
    timestamp = cache_entry.get("timestamp", 0)
    age_hours = (time.time() - timestamp) / 3600
    return age_hours < CACHE_TTL_HOURS


def _invalidate_cache(project_id: str):
    """Invalidate cache for a specific project."""
    key_prefix = f"{project_id}_"
    keys_to_remove = [k for k in explanation_cache.keys() if k.startswith(key_prefix)]
    for key in keys_to_remove:
        del explanation_cache[key]


def get_fallback_explanation() -> str:
    """
    Returns a generic pre-written explanation when Vertex AI fails.
    
    This is user-facing explanation text, NOT methodology text.
    The fallback is designed to be readable by non-experts.
    """
    return """This report summarizes greenhouse gas emissions based on energy consumption data extracted from utility bills.

Emissions were calculated using standard emission factors for fuels (IPCC) and country-specific electricity grid factors (IEA).

Total emissions include both direct emissions (Scope 1) from on-site fuel combustion (such as natural gas, diesel, coal), and indirect emissions (Scope 2) from purchased electricity used in operations.

Results are based on available data and standard assumptions, and may vary depending on data completeness and accuracy. The methodology used follows EU CBAM regulatory requirements for emission accounting.

For detailed technical methodology, please refer to the Methodology section of this report."""


def build_report_context(
    project: dict,
    emissions: dict,
    validation: dict | None = None
) -> dict:
    """
    Build context dictionary from project, emissions, and validation data.
    
    This structured context is used to create prompts for Vertex AI.
    """
    context = {
        "factory_name": project.get("factory_name", "Unknown Facility"),
        "factory_country": project.get("factory_country", "Unknown"),
        "product_name": project.get("product_name", "Unknown Product"),
        "cn_code": project.get("cn_code", "N/A"),
        "reporting_year": project.get("reporting_year", datetime.now().year),
        "production_volume": project.get("production_volume", 0),
        "production_unit": project.get("production_unit", "tonnes"),
    }
    
    if emissions:
        context.update({
            "total_emissions_tco2e": round(emissions.get("total_tco2e", 0), 2),
            "scope1_tco2e": round(emissions.get("scope1_tco2e", 0), 2),
            "scope2_tco2e": round(emissions.get("scope2_tco2e", 0), 2),
            "emissions_per_tonne": round(emissions.get("total_tco2e", 0) / max(project.get("production_volume", 1), 1), 4),
            "energy_breakdown": emissions.get("by_fuel_type", {}),
        })
    
    if validation:
        context.update({
            "data_quality": validation.get("quality", "unknown"),
            "completeness": round(validation.get("completeness", 0) * 100, 1),
            "confidence_avg": round(validation.get("confidence_avg", 0) * 100, 1) if validation.get("confidence_avg") else None,
            "consistency_score": round(validation.get("consistency_score", 0) * 100, 1) if validation.get("consistency_score") else None,
        })
    
    return context


def _build_explanation_prompt(context: dict) -> str:
    """Build the prompt for Vertex AI with structured context."""
    
    energy_breakdown = context.get("energy_breakdown", {})
    energy_list = ", ".join([f"{k}: {v} tCO₂e" for k, v in energy_breakdown.items()]) if energy_breakdown else "No detailed breakdown"
    
    quality_info = context.get("data_quality", "unknown")
    completeness = context.get("completeness", 0)
    
    prompt = f"""You are an expert in EU CBAM (Carbon Border Adjustment Mechanism) regulations. 
Explain the following CBAM emission report in a clear, professional manner suitable for compliance officers and business managers.

REPORT DETAILS:
- Facility: {context['factory_name']}
- Country: {context['factory_country']}
- Product: {context['product_name']} (CN Code: {context['cn_code']})
- Reporting Year: {context['reporting_year']}

EMISSIONS SUMMARY:
- Total Emissions: {context['total_emissions_tco2e']} tCO₂e
- Scope 1 (Direct): {context['scope1_tco2e']} tCO₂e - from on-site fuel combustion
- Scope 2 (Indirect): {context['scope2_tco2e']} tCO₂e - from purchased electricity
- Emissions per Tonne: {context['emissions_per_tonne']} tCO₂e/tne
- Production Volume: {context['production_volume']} {context['production_unit']}

ENERGY BREAKDOWN:
{energy_list}

DATA QUALITY:
- Quality Level: {quality_info}
- Completeness: {completeness}% of expected data available

Please explain:
1. What are the main emission drivers and contributors in this facility?
2. Is the methodology used compliant with EU CBAM requirements and reliable?
3. What key assumptions were made and how might they affect results?
4. What recommendations would you give to improve emission reporting?

Provide a concise, actionable explanation (3-5 paragraphs)."""
    
    return prompt


def query_vertex_ai(question: str, context: dict) -> str:
    """
    Send a query to Vertex AI with context and return the explanation.
    
    This function:
    1. Checks cache first
    2. If cache miss, calls Vertex AI
    3. On failure, returns fallback
    4. Always returns a valid explanation (never fails)
    """
    # Check if Vertex AI is available
    if not VERTEX_AI_INITIALIZED:
        return get_fallback_explanation()
    
    # Check if credentials are valid
    if not credentials:
        return get_fallback_explanation()
    
    # Check cache first
    project_id = context.get("project_id", "unknown")
    cache_key = _get_cache_key(project_id)
    
    if cache_key in explanation_cache and _is_cache_valid(explanation_cache[cache_key]):
        return explanation_cache[cache_key]["explanation"]
    
    # Build prompt
    prompt = _build_explanation_prompt(context)
    
    try:
        # Use the same model setup as vision_analyze.py
        model = GenerativeModel(MODEL_NAME)
        
        response = model.generate_content(
            prompt,
            generation_config=generation_config
        )
        
        explanation = response.text.strip()
        
        # Cache the successful response
        explanation_cache[cache_key] = {
            "explanation": explanation,
            "timestamp": time.time()
        }
        
        return explanation
        
    except Exception as e:
        print(f"[Vertex AI] Error generating explanation: {e}")
        
        # Return fallback if Vertex fails
        return get_fallback_explanation()


def explain_report(project: dict, emissions: dict, validation: dict | None = None) -> str:
    """
    Main function to get report explanation.
    
    This is the primary entry point - use this instead of calling query_vertex_ai directly.
    """
    # Add project_id to context for caching
    context = build_report_context(project, emissions, validation)
    context["project_id"] = project.get("id", "unknown")
    
    default_question = "Explain this CBAM emission report comprehensively."
    return query_vertex_ai(default_question, context)


def invalidate_project_cache(project_id: str):
    """Public function to invalidate cache for a project."""
    _invalidate_cache(project_id)