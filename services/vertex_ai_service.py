"""
Vertex AI Service for CBAM Report Explanations and AI Insights

Provides two modes:
1. SAFE MODE (explain_report): Data-only explanations with structured JSON output
2. ADVANCED MODE (generate_insights): Deep analysis with structured JSON output
"""

import os
import json
import time
import re
from typing import Any
from datetime import datetime

try:
    import vertexai
    from vertexai.generative_models import GenerativeModel
    from google.oauth2 import service_account
    VERTEX_AI_AVAILABLE = True
except ImportError:
    VERTEX_AI_AVAILABLE = False


# Separate caches for explanations and insights
explanation_cache: dict[str, dict] = {}
insights_cache: dict[str, dict] = {}
CACHE_TTL_HOURS = 24


def _get_vertex_credentials():
    """Load Vertex AI credentials from environment variables."""
    key_file_path = os.getenv("KEY_FILE_PATH")
    google_creds_json = os.getenv("GOOGLE_CREDENTIALS_JSON")
    gs_project = os.getenv("GS_PROJECT")
    gs_location = os.getenv("GS_LOCATION", "us-central1")
    
    if not gs_project:
        return None, None, None
    
    credentials = None
    if google_creds_json:
        credentials_dict = json.loads(google_creds_json)
        credentials = service_account.Credentials.from_service_account_info(credentials_dict)
    elif key_file_path:
        credentials = service_account.Credentials.from_service_account_file(key_file_path)
    
    return credentials, gs_project, gs_location


def _get_explanation_cache_key(project_id: str) -> str:
    """Generate cache key for explanation."""
    return f"{project_id}_explain_v1"


def _get_insights_cache_key(project_id: str) -> str:
    """Generate cache key for insights."""
    return f"{project_id}_insights_v1"


def _is_cache_valid(cache_entry: dict) -> bool:
    """Check if cache entry is still valid (within TTL)."""
    if not cache_entry:
        return False
    timestamp = cache_entry.get("timestamp", 0)
    age_hours = (time.time() - timestamp) / 3600
    return age_hours < CACHE_TTL_HOURS


def _invalidate_explanation_cache(project_id: str):
    """Invalidate explanation cache for a project."""
    key = _get_explanation_cache_key(project_id)
    if key in explanation_cache:
        del explanation_cache[key]


def _invalidate_insights_cache(project_id: str):
    """Invalidate insights cache for a project."""
    key = _get_insights_cache_key(project_id)
    if key in insights_cache:
        del insights_cache[key]


def get_fallback_explanation() -> dict:
    """Returns a generic pre-written explanation when Vertex AI fails."""
    return {
        "summary": {
            "total_emissions": 0,
            "scope1": 0,
            "scope2": 0,
            "production": 0,
            "intensity": 0
        },
        "breakdown": [],
        "data_quality": {
            "level": "unknown",
            "completeness": 0
        },
        "fallback": True,
        "message": "This report summarizes greenhouse gas emissions based on energy consumption data extracted from utility bills. Emissions were calculated using standard emission factors for fuels (IPCC) and country-specific electricity grid factors (IEA)."
    }


def build_report_context(
    project: dict,
    emissions: dict,
    validation: dict | None = None
) -> dict:
    """Build context dictionary from project, emissions, and validation data."""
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
        total = emissions.get("total_tco2e", 0)
        context.update({
            "total_emissions_tco2e": round(total, 2),
            "scope1_tco2e": round(emissions.get("scope1_tco2e", 0), 2),
            "scope2_tco2e": round(emissions.get("scope2_tco2e", 0), 2),
            "emissions_per_tonne": round(total / max(project.get("production_volume", 1), 1), 4),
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


def _build_safe_explain_prompt(context: dict) -> str:
    """
    Build SAFE MODE prompt - PURE INTERPRETATION, NO RAW NUMBERS.
    Only explains what data means, doesn't repeat values.
    """
    quality_info = context.get("data_quality", "unknown")
    completeness = context.get("completeness", 0)
    confidence_avg = context.get("confidence_avg", 0)
    
    # Calculate relative proportions for interpretation only
    scope1 = context.get("scope1_tco2e", 0)
    scope2 = context.get("scope2_tco2e", 0)
    total = scope1 + scope2
    scope1_pct = round((scope1 / total * 100), 1) if total > 0 else 0
    scope2_pct = round((scope2 / total * 100), 1) if total > 0 else 0
    
    # Get breakdown for contributors analysis (no values)
    energy_breakdown = context.get("energy_breakdown", {})
    contributors = sorted(energy_breakdown.items(), key=lambda x: x[1], reverse=True) if energy_breakdown else []
    top_contributor = contributors[0][0] if contributors else "unknown"
    
    # Get additional validation metrics for accurate interpretation
    consistency_score = context.get("consistency_score", 0)
    
    prompt = f"""You are a CBAM report interpreter. Your job is to EXPLAIN what the data means, NOT to display raw numbers.

CONTEXT (for interpretation only):
- Facility: {context['factory_name']}
- Country: {context['factory_country']}
- Product: {context['product_name']} (CN Code: {context['cn_code']})

RELATIVE EMISSION DISTRIBUTION (use for interpretation, don't display exact values):
- Scope 1 represents approximately {scope1_pct}% of total emissions
- Scope 2 represents approximately {scope2_pct}% of total emissions

TOP CONTRIBUTOR: {top_contributor}

DATA QUALITY METRICS:
- Quality Level: {quality_info}
- Completeness: {completeness}% of expected months have data
- Extraction Confidence: {confidence_avg}% average AI confidence in data extraction
- Consistency Score: {consistency_score}%

DATA QUALITY INTERPRETATION RULES (USE THESE EXACT DEFINITIONS):
- "high" quality = Data is complete (>90% of expected months have data), no duplicates, no outliers, reliable extraction (confidence >80%)
- "medium" quality = Most data present (>70% of expected months have data), reasonable extraction confidence (>60%)
- "low" quality = Significant data gaps or quality issues detected

IMPORTANT INTERPRETATION RULES:
1. DO NOT claim "mix of measurements and estimations" - we use standard IPCC and IEA emission factors which are authoritative international sources
2. Explain completeness as "what percentage of expected reporting periods have data"
3. Explain confidence as "how reliable the AI extraction was from documents"
4. DO NOT invent meanings - only describe what the metrics explicitly show

STRICT RULES:
1. DO NOT show raw numbers (emissions, totals, etc.) - these already exist in Overview
2. ONLY provide interpretation and explanation
3. Use relative terms like "majority", "dominant", "minimal", "significant"
4. Explain concepts (what Scope 1/2 mean) without repeating data
5. Be factual and accurate - only interpret what the metrics actually indicate

OUTPUT JSON FORMAT:
{{
  "emission_structure": "Short explanation of how emissions are distributed (Scope 1 vs 2 dominance)",
  "key_contributors": [
    "Explanation of which energy source is dominant",
    "Brief note on other contributors"
  ],
  "emission_types": {{
    "scope1": "What Scope 1 emissions mean (fuel combustion within facility)",
    "scope2": "What Scope 2 emissions mean (purchased electricity)"
  }},
  "data_quality_interpretation": {{
    "level_interpretation": "Accurate description of what this quality level means based on actual metrics",
    "completeness_note": "What the completeness percentage indicates about data coverage"
  }}

IMPORTANT: Return ONLY valid JSON. Be accurate - do not make up meanings that don't exist in our system."""
    
    return prompt


def _build_ai_insights_prompt(context: dict) -> str:
    """
    Build ADVANCED MODE prompt - deeper analysis with JSON output.
    Uses STRICT CAUTIOUS language, clear fact vs insight separation.
    """
    energy_breakdown = context.get("energy_breakdown", {})
    energy_list = ", ".join([f"{k}: {v} tCO₂e" for k, v in energy_breakdown.items()]) if energy_breakdown else "No detailed breakdown"
    
    quality_info = context.get("data_quality", "unknown")
    completeness = context.get("completeness", 0)
    production = context.get("production_volume", 0)
    total_emissions = context.get("total_emissions_tco2e", 0)
    scope1 = context.get("scope1_tco2e", 0)
    scope2 = context.get("scope2_tco2e", 0)
    intensity = context.get("emissions_per_tonne", 0)
    confidence_avg = context.get("confidence_avg", 0)
    consistency_score = context.get("consistency_score", 0)
    
    prompt = f"""You are an expert CBAM analyst providing deeper analysis and insights.

REPORT DATA:
- Facility: {context['factory_name']}
- Country: {context['factory_country']}
- Product: {context['product_name']} (CN Code: {context['cn_code']})
- Reporting Year: {context['reporting_year']}

EMISSIONS DATA:
- Total Emissions: {total_emissions} tCO₂e
- Scope 1: {scope1} tCO₂e
- Scope 2: {scope2} tCO₂e
- Emissions per Tonne: {intensity} tCO₂e/tne
- Production Volume: {production} {context['production_unit']}

ENERGY BREAKDOWN:
{energy_list}

DATA QUALITY:
- Quality Level: {quality_info}
- Completeness: {completeness}%
- Extraction Confidence: {confidence_avg}%
- Consistency Score: {consistency_score}%

MANDATORY STRICT RULES - FOLLOW THESE EXACTLY:

1. CAUTIOUS LANGUAGE (use these phrasings):
   - Use "may indicate" instead of "indicates"
   - Use "could suggest" instead of "suggests"
   - Use "industry estimates often range around" instead of "industry norms are"
   - Use "possible" or "potential" instead of "definite" or "certain"
   - Use "might benefit from" instead of "should improve"

2. NO UNJUSTIFIED ASSUMPTIONS (strict prohibitions):
   - DO NOT assume process emissions exist unless explicitly in data
   - DO NOT assume process emissions are missing unless explicitly shown
   - DO NOT assume inclusion or exclusion of emission types unless explicitly in data
   - DO NOT claim errors without direct evidence from data
   - DO NOT infer missing data unless completeness < 100%
   - DO NOT use domain knowledge not grounded in provided data

3. FACT VS INSIGHT SEPARATION (required structure):
   - "DATA-BASED FACTS:" section must contain ONLY observations directly from provided numbers
   - "AI INSIGHTS:" section must contain analysis with explicit disclaimer that it uses general industry knowledge

4. DISCLAIMER (mandatory):
   Include this exact text at the start: "This analysis includes AI-generated insights and may use general industry knowledge. It should not be considered a formal CBAM compliance assessment."

OUTPUT JSON FORMAT:
{{
  "disclaimer": "This analysis includes AI-generated insights and may use general industry knowledge. It should not be considered a formal CBAM compliance assessment.",
  "facts": [
    "Fact 1 (only from provided numbers)",
    "Fact 2 (only from provided numbers)"
  ],
  "key_findings": [
    {{"type": "warning", "icon": "⚠️", "title": "Possible concern", "description": "Cautious description"}},
    {{"type": "info", "icon": "🔥", "title": "Observation", "description": "Data-based observation"}},
    {{"type": "success", "icon": "✅", "title": "Positive finding", "description": "What is working well"}}
  ],
  "analysis": {{
    "anomalies": ["List of any statistical anomalies in the data - use cautious language"],
    "context": ["Industry context using cautious language like 'may', 'could', 'possible'"],
    "risks": ["Potential areas of concern - framed as possibilities, not certainties"]
  }},
  "recommendations": [
    "Actionable recommendation 1 (start with action verb)",
    "Actionable recommendation 2"
  ]
}}

IMPORTANT:
- Use CAUTIOUS language throughout (may, could, possible, potential)
- DO NOT make up facts not in the data
- Return ONLY valid JSON. No additional text."""
    
    return prompt


def _call_vertex_ai_json(prompt: str, project_id: str) -> dict | None:
    """Call Vertex AI and parse JSON response."""
    if not VERTEX_AI_AVAILABLE:
        print("[Vertex AI] SDK not available")
        return None
    
    credentials, project, location = _get_vertex_credentials()
    
    if not project:
        print("[Vertex AI] GS_PROJECT not configured")
        return None
    
    try:
        vertexai.init(project=project, location=location, credentials=credentials)
        model = GenerativeModel("gemini-2.5-flash")
        
        response = model.generate_content(
            prompt,
            generation_config={
                "temperature": 0.3,
                "max_output_tokens": 4096,
            }
        )
        
        # Parse JSON from response
        response_text = response.text.strip()
        
        # Try to extract JSON from response
        # Handle case where AI wraps JSON in markdown code blocks
        json_match = re.search(r'\{[\s\S]*\}', response_text)
        if json_match:
            try:
                result = json.loads(json_match.group())
                print(f"[Vertex AI] Successfully parsed JSON response")
                return result
            except json.JSONDecodeError as e:
                print(f"[Vertex AI] JSON parse error: {e}")
                print(f"[Vertex AI] Response preview: {response_text[:200]}")
        
        print(f"[Vertex AI] Failed to extract JSON from response")
        return None
        
    except Exception as e:
        print(f"[Vertex AI] Error: {e}")
        return None


def explain_report(project: dict, emissions: dict, validation: dict | None = None) -> dict:
    """
    SAFE MODE: Get a data-only structured explanation of the CBAM report.
    
    Returns structured JSON with:
    - summary (emissions, scope breakdown, production, intensity)
    - breakdown (list of energy sources)
    - data_quality (level, completeness)
    """
    project_id = project.get("id", "unknown")
    cache_key = _get_explanation_cache_key(project_id)
    
    # Check cache first
    if cache_key in explanation_cache and _is_cache_valid(explanation_cache[cache_key]):
        print(f"[Explain] Cache hit for project {project_id}")
        return explanation_cache[cache_key]["explanation"]
    
    # Build context and prompt
    context = build_report_context(project, emissions, validation)
    prompt = _build_safe_explain_prompt(context)
    
    print(f"[Explain] Generating safe explanation for project {project_id}")
    result = _call_vertex_ai_json(prompt, project_id)
    
    if result and isinstance(result, dict):
        # Ensure required fields exist
        if "summary" not in result:
            result["summary"] = {
                "total_emissions": context.get("total_emissions_tco2e", 0),
                "scope1": context.get("scope1_tco2e", 0),
                "scope2": context.get("scope2_tco2e", 0),
                "production": context.get("production_volume", 0),
                "intensity": context.get("emissions_per_tonne", 0)
            }
        if "breakdown" not in result:
            # Generate from energy_breakdown
            energy_breakdown = context.get("energy_breakdown", {})
            total_energy = sum(energy_breakdown.values()) if energy_breakdown else 1
            result["breakdown"] = [
                {
                    "source": source,
                    "value": round(value, 2),
                    "percentage": round((value / total_energy) * 100, 1) if total_energy > 0 else 0
                }
                for source, value in energy_breakdown.items()
            ]
        if "data_quality" not in result:
            result["data_quality"] = {
                "level": context.get("data_quality", "unknown"),
                "completeness": context.get("completeness", 0)
            }
        
        # For interpretation-only mode, ensure all required fields exist
        if "emission_structure" not in result:
            result["emission_structure"] = "Emission analysis based on provided data."
        if "key_contributors" not in result:
            result["key_contributors"] = ["Analysis based on available data."]
        if "emission_types" not in result:
            result["emission_types"] = {"scope1": "Direct emissions from facility", "scope2": "Indirect emissions from electricity"}
        if "data_quality_interpretation" not in result:
            result["data_quality_interpretation"] = {
                "level_interpretation": f"Quality level: {context.get('data_quality', 'unknown')}",
                "completeness_note": f"Completeness: {context.get('completeness', 0)}%"
            }
        
        # Cache the successful response
        explanation_cache[cache_key] = {
            "explanation": result,
            "timestamp": time.time()
        }
        
        print(f"[Explain] Successfully generated structured explanation")
        return result
    
    print("[Explain] Failed, using fallback")
    fallback = get_fallback_explanation()
    return fallback


def generate_insights(project: dict, emissions: dict, validation: dict | None = None) -> dict:
    """
    ADVANCED MODE: Get AI-powered insights with structured JSON output.
    
    Returns structured JSON with:
    - disclaimer
    - facts (data-based facts)
    - key_findings (array with type, icon, title, description)
    - analysis (anomalies, context, risks)
    - recommendations (array of strings)
    """
    project_id = project.get("id", "unknown")
    cache_key = _get_insights_cache_key(project_id)
    
    # Check cache first
    if cache_key in insights_cache and _is_cache_valid(insights_cache[cache_key]):
        print(f"[Insights] Cache hit for project {project_id}")
        return insights_cache[cache_key]["insights"]
    
    # Build context and prompt
    context = build_report_context(project, emissions, validation)
    prompt = _build_ai_insights_prompt(context)
    
    print(f"[Insights] Generating AI insights for project {project_id}")
    result = _call_vertex_ai_json(prompt, project_id)
    
    if result and isinstance(result, dict):
        # Ensure disclaimer is present
        if "disclaimer" not in result:
            result["disclaimer"] = "This analysis includes AI-generated insights and may use general industry knowledge. It should not be considered a formal CBAM compliance assessment."
        
        # Ensure required fields
        if "facts" not in result:
            result["facts"] = ["Data analysis completed"]
        if "key_findings" not in result:
            result["key_findings"] = []
        if "analysis" not in result:
            result["analysis"] = {"anomalies": [], "context": [], "risks": []}
        if "recommendations" not in result:
            result["recommendations"] = []
        
        # Cache the successful response
        insights_cache[cache_key] = {
            "insights": result,
            "timestamp": time.time()
        }
        
        print(f"[Insights] Successfully generated structured insights")
        return result
    
    print("[Insights] Failed to generate insights")
    return {
        "disclaimer": "Failed to generate AI insights.",
        "facts": [],
        "key_findings": [],
        "analysis": {"anomalies": [], "context": [], "risks": []},
        "recommendations": [],
        "error": True
    }


def invalidate_project_cache(project_id: str):
    """Public function to invalidate both caches for a project."""
    _invalidate_explanation_cache(project_id)
    _invalidate_insights_cache(project_id)