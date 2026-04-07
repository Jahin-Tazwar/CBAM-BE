"""
CBAM Pipeline - FastAPI Application

REST API for CBAM (Carbon Border Adjustment Mechanism) reporting.
Supports document upload, energy data processing, and CBAM report generation.
"""

import os
import asyncio
import mimetypes
import requests
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from fastapi import FastAPI, Depends, HTTPException, Header, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from core.config import Config, get_supabase, get_storage_url, SUPABASE_URL, SUPABASE_ANON_KEY, AUTH_USER_URL
from processing.document_processor import process_uploaded_bill
from processing.aggregation import aggregate_energy, get_yearly_totals, get_data_summary
from processing.validation import validate_project_data
from calculations.emissions import calculate_emissions_from_aggregated
from calculations.allocation import calculate_per_tonne
from reporting.report_builder import generate_cbam_report, generate_quarterly_reports
from reporting.excel_export import export_cbam_excel
from processing.methodology_generator import generate_methodology, get_calculation_metadata
from services.vertex_ai_service import explain_report, generate_insights, invalidate_project_cache

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.getenv("ALLOWED_ORIGIN")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(status_code=401, detail="No Authorization Header")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Invalid Authorization header format")
    return parts[1].strip()


def get_user(authorization: str = Header(None)) -> str:
    token = get_bearer_token(authorization)
    resp = requests.get(AUTH_USER_URL, headers={"Authorization": f"Bearer {token}", "apikey": SUPABASE_ANON_KEY}, timeout=10)
    if resp.status_code != 200:
        raise HTTPException(status_code=401, detail=f"Supabase auth failed: {resp.text}")
    payload = resp.json()
    user_id = payload.get("id") or (payload.get("user_metadata") or {}).get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail=f"Supabase /auth/v1/user response missing user id")
    return user_id


class UploadBillReq(BaseModel):
    file_path: str
    project_id: str


class UploadBillsReq(BaseModel):
    file_paths: list[str]
    project_id: str


class GenerateReportReq(BaseModel):
    project_id: str
    reporting_format: str = "transitional"


@app.get("/")
async def root():
    return {"status": "ok", "message": "CBAM Pipeline API"}
@app.head("/")
async def root():
    return {"status": "ok", "message": "CBAM Pipeline API"}


@app.options("/upload-bill")
async def upload_bill_options():
    return Response(status_code=200)


@app.post("/upload-bill")
async def upload_bill(req: UploadBillReq, user_id: str = Depends(get_user)):
    """
    Upload an energy bill (PDF, Excel, CSV) and process it to energy_data table.
    
    This is the main entry point for adding energy consumption data.
    The file is analyzed by AI, extracted, and saved directly to the energy_data table.
    Supports multiple energy types per document.
    """
    try:
        supabase = get_supabase()
        project = supabase.table("projects").select("id").eq("id", req.project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        result = process_uploaded_bill(req.file_path, req.project_id, user_id, supabase)
        
        return {
            "status": "success",
            "message": f"Processed and saved {result['records_saved']} energy record(s)",
            "records_saved": result["records_saved"],
            "records": result["records"],
            "source_file": result.get("source_file"),
            "annotated_url": result.get("annotated_url")
        }
    
    except HTTPException:
        raise
    except Exception as e:
        print(f"Error uploading bill: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to process bill: {str(e)}")


@app.post("/upload-bills")
async def upload_bills(req: UploadBillsReq, user_id: str = Depends(get_user)):
    """
    Upload and process multiple energy bills in parallel.
    
    Uses ThreadPoolExecutor to process files concurrently for better performance.
    """
    try:
        supabase = get_supabase()
        
        # Verify project exists
        project = supabase.table("projects").select("id").eq("id", req.project_id).eq("user_id", user_id).single().execute()
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        # Thread pool for parallel processing
        executor = ThreadPoolExecutor(max_workers=min(len(req.file_paths), 5))
        loop = asyncio.get_event_loop()
        
        async def process_single_file(file_path: str):
            """Process a single file - runs in thread pool for true parallelism."""
            try:
                result = await loop.run_in_executor(
                    executor, 
                    process_uploaded_bill, 
                    file_path, 
                    req.project_id, 
                    user_id, 
                    supabase
                )
                return {
                    "status": "success",
                    "file_path": file_path,
                    "records_saved": result.get("records_saved", 0),
                    "records": result.get("records", []),
                    "source_file": result.get("source_file"),
                    "annotated_url": result.get("annotated_url"),
                    "error": None
                }
            except Exception as e:
                return {
                    "status": "error",
                    "file_path": file_path,
                    "records_saved": 0,
                    "records": [],
                    "source_file": None,
                    "annotated_url": None,
                    "error": str(e)
                }
        
        # Process all files concurrently
        print(f"[UPLOAD-BILLS] Processing {len(req.file_paths)} files in parallel...")
        tasks = [process_single_file(fp) for fp in req.file_paths]
        results = await asyncio.gather(*tasks)
        
        # Cleanup executor
        executor.shutdown(wait=False)
        
        # Aggregate results
        total_records = sum(r.get("records_saved", 0) for r in results)
        errors = [r for r in results if r.get("status") == "error"]
        successes = [r for r in results if r.get("status") == "success"]
        
        return {
            "status": "success" if len(errors) == 0 else "partial_success",
            "message": f"Processed {len(successes)}/{len(req.file_paths)} files, saved {total_records} records",
            "total_files": len(req.file_paths),
            "successful_files": len(successes),
            "failed_files": len(errors),
            "total_records_saved": total_records,
            "results": results
        }
    
    except HTTPException:
        raise
    except Exception as e:
        print(f"Error uploading bills: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to process bills: {str(e)}")


@app.get("/energy/{project_id}")
async def get_energy_data(project_id: str, user_id: str = Depends(get_user)):
    """Get all energy data for a project."""
    try:
        supabase = get_supabase()
        project = supabase.table("projects").select("id").eq("id", project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        data = supabase.table("energy_data").select("*").eq("project_id", project_id).execute()
        
        return {
            "status": "success",
            "records": data.data or [],
            "count": len(data.data) if data.data else 0
        }
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get energy data: {str(e)}")


@app.get("/aggregation/{project_id}")
async def get_aggregation(project_id: str, user_id: str = Depends(get_user)):
    """Get aggregated energy data for a project."""
    try:
        supabase = get_supabase()
        project = supabase.table("projects").select("*").eq("id", project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        reporting_year = project.data.get("reporting_year")
        
        aggregated = aggregate_energy(supabase, project_id, reporting_year)
        totals = get_yearly_totals(supabase, project_id, reporting_year)
        
        return {
            "status": "success",
            "project_id": project_id,
            "aggregated": aggregated,
            "totals": totals
        }
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to aggregate: {str(e)}")


@app.get("/validation/{project_id}")
async def get_validation(project_id: str, user_id: str = Depends(get_user)):
    """Get validation results for a project."""
    try:
        supabase = get_supabase()
        project = supabase.table("projects").select("*").eq("id", project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        reporting_year = project.data.get("reporting_year")
        validation = validate_project_data(supabase, project_id, reporting_year)
        
        return {
            "status": "success",
            "project_id": project_id,
            "validation": validation
        }
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to validate: {str(e)}")


@app.get("/debug-emissions/{project_id}")
async def debug_emissions(project_id: str, user_id: str = Depends(get_user)):
    """
    Debug endpoint to verify emission calculations.
    Returns detailed breakdown of input data, aggregation, and calculations.
    """
    try:
        supabase = get_supabase()
        project = supabase.table("projects").select("*").eq("id", project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        reporting_year = project.data.get("reporting_year")
        country = project.data.get("factory_country", "Unknown")
        
        data_summary = get_data_summary(supabase, project_id)
        aggregated = aggregate_energy(supabase, project_id, reporting_year)
        totals = get_yearly_totals(supabase, project_id, reporting_year)
        
        from calculations.emissions import calculate_emissions_from_aggregated, get_emission_factors_summary, calculate_monthly_emissions
        emission_result = calculate_emissions_from_aggregated(
            aggregated,
            country=country,
            reporting_format="transitional"
        )
        
        # Calculate monthly emissions for trend chart
        monthly_emissions = calculate_monthly_emissions(
            aggregated.get("monthly_breakdown", {}),
            country=country
        )
        
        production_volume = project.data.get("production_volume", 0)
        production_unit = project.data.get("production_unit", "tonnes")
        
        from calculations.allocation import calculate_per_tonne
        allocation_result = calculate_per_tonne(
            total_emissions_tco2e=emission_result["total_tco2e"],
            production_volume=production_volume,
            production_unit=production_unit,
            scope1_emissions=emission_result["scope1_tco2e"],
            scope2_emissions=emission_result["scope2_tco2e"]
        )
        
        validation = validate_project_data(supabase, project_id, reporting_year)
        
        aggregated["factors_used"] = emission_result["factors_used"]
        calc_metadata = get_calculation_metadata(aggregated, country, validation)
        project_for_methodology = {
            "factory_country": country,
            "production_volume": production_volume
        }
        methodology = generate_methodology(project_for_methodology, calc_metadata)
        
        return {
            "status": "success",
            "project": {
                "id": project_id,
                "reporting_year": reporting_year,
                "factory_country": country,
                "production_volume": production_volume,
                "production_unit": production_unit
            },
            "data_summary": data_summary,
            "aggregation": aggregated,
            "emission_factors": get_emission_factors_summary(),
            "emissions": emission_result,
            "monthly_emissions": monthly_emissions,
            "allocation": allocation_result,
            "calculation_explanation": {
                "scope1": "Direct emissions from combustion (natural_gas, diesel, coal, lpg, steam, fuel_oil)",
                "scope2": "Indirect emissions from purchased electricity",
                "electricity_factor_used": emission_result["factors_used"].get("electricity"),
                "electricity_mwh_input": aggregated.get("total_electricity_mwh"),
                "electricity_tco2e": f"{aggregated.get('total_electricity_mwh', 0)} MWh × {emission_result['factors_used'].get('electricity')} kgCO2/MWh ÷ 1000 = {emission_result.get('scope2_tco2e')} tCO2e",
                "natural_gas_explanation": f"Gas consumption in MWh: {aggregated.get('total_natural_gas_mwh', 0)} MWh. Factor: {emission_result['factors_used'].get('natural_gas')} kgCO2/MWh. Emissions: {aggregated.get('total_natural_gas_mwh', 0)} × {emission_result['factors_used'].get('natural_gas')} ÷ 1000 = {emission_result['by_fuel_type'].get('natural_gas', 0)} tCO2e"
            },
            "methodology": methodology,
            "validation": validation
        }
    
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Debug failed: {str(e)}")


@app.options("/generate-report")
async def generate_report_options():
    return Response(status_code=200)


@app.post("/generate-report")
async def create_cbam_report(req: GenerateReportReq, user_id: str = Depends(get_user)):
    """
    Generate a CBAM report for a project.
    
    This orchestrates the complete pipeline:
    1. Validate energy data
    2. Aggregate by month and type
    3. Calculate emissions (Scope 1 & 2)
    4. Allocate per production unit
    5. Generate Excel report
    
    For transitional format (2023-2025), use /generate-quarterly-reports for quarterly breakdown.
    """
    try:
        result = generate_cbam_report(
            project_id=req.project_id,
            user_id=user_id,
            reporting_format=req.reporting_format
        )
        
        return result
    
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        print(f"Error generating report: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to generate report: {str(e)}")


@app.post("/generate-quarterly-reports/{project_id}")
async def create_quarterly_reports(project_id: str, user_id: str = Depends(get_user)):
    """
    Generate quarterly CBAM reports for transitional period (2023-2025).
    
    Returns 4 quarterly reports (Q1, Q2, Q3, Q4) as required by EU transitional format.
    """
    try:
        supabase = get_supabase()
        project = supabase.table("projects").select("reporting_year").eq("id", project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        reporting_year = project.data.get("reporting_year")
        
        reports = generate_quarterly_reports(project_id, user_id, reporting_year, supabase)
        
        return {
            "status": "success",
            "project_id": project_id,
            "reporting_year": reporting_year,
            "quarters": reports
        }
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate quarterly reports: {str(e)}")


@app.get("/reports/{project_id}")
async def list_reports(project_id: str, user_id: str = Depends(get_user)):
    """List all CBAM reports for a project."""
    try:
        supabase = get_supabase()
        result = supabase.table("cbam_reports").select("*").eq("project_id", project_id).eq("user_id", user_id).order("created_at", desc=True).execute()
        
        return {
            "status": "success",
            "reports": result.data or [],
            "count": len(result.data) if result.data else 0
        }
    
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to fetch reports")


@app.get("/report/{report_id}")
async def get_report(report_id: str, user_id: str = Depends(get_user)):
    """Get a specific CBAM report."""
    try:
        supabase = get_supabase()
        result = supabase.table("cbam_reports").select("*").eq("id", report_id).eq("user_id", user_id).single().execute()
        
        if not result.data:
            raise HTTPException(status_code=404, detail="Report not found")
        
        return {"status": "success", "report": result.data}
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to fetch report")


@app.get("/report/{report_id}/excel")
async def download_report_excel(report_id: str, user_id: str = Depends(get_user)):
    """Download Excel file for a report."""
    try:
        supabase = get_supabase()
        result = supabase.table("cbam_reports").select("excel_file_path, json_report, project_id").eq("id", report_id).eq("user_id", user_id).single().execute()
        
        if not result.data:
            raise HTTPException(status_code=404, detail="Report not found")
        
        excel_path = result.data.get("excel_file_path")
        json_report = result.data.get("json_report")
        
        if not excel_path or not json_report:
            raise HTTPException(status_code=404, detail="Excel file not available. Regenerate the report.")
        
        report_project_id = result.data.get("project_id")
        excel_buffer = export_cbam_excel(json_report, supabase=supabase, project_id=report_project_id)
        
        rp = json_report.get("reporting_period", {})
        quarter_label = rp.get("quarter", "")
        if quarter_label:
            filename = f"CBAM_Report_{quarter_label}_{report_id}.xlsx"
        else:
            filename = f"CBAM_Report_annual_{report_id}.xlsx"
        
        return StreamingResponse(
            excel_buffer,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail="Failed to download Excel file")


@app.patch("/energy/{record_id}/toggle")
async def toggle_energy_record(record_id: str, user_id: str = Depends(get_user)):
    """Toggle a record's active status (enable/disable)."""
    try:
        supabase = get_supabase()
        
        record = supabase.table("energy_data").select("user_id, is_active, project_id").eq("id", record_id).single().execute()
        if not record.data:
            raise HTTPException(status_code=404, detail="Record not found")
        
        if record.data["user_id"] != user_id:
            raise HTTPException(status_code=403, detail="Unauthorized")
        
        new_status = not record.data["is_active"]
        supabase.table("energy_data").update({"is_active": new_status}).eq("id", record_id).execute()
        
        return {"status": "success", "is_active": new_status}
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to toggle record: {str(e)}")


@app.patch("/energy/project/{project_id}/file/{source_file}/toggle")
async def toggle_file_records(project_id: str, source_file: str, user_id: str = Depends(get_user)):
    """Toggle all records from a source file."""
    try:
        supabase = get_supabase()
        
        records = supabase.table("energy_data").select("id, user_id, is_active").eq("project_id", project_id).eq("source_file", source_file).execute()
        if not records.data:
            raise HTTPException(status_code=404, detail="No records found for this file")
        
        if any(r["user_id"] != user_id for r in records.data):
            raise HTTPException(status_code=403, detail="Unauthorized")
        
        any_active = any(r["is_active"] for r in records.data)
        new_status = not any_active
        
        supabase.table("energy_data").update({"is_active": new_status}).eq("project_id", project_id).eq("source_file", source_file).execute()
        
        return {"status": "success", "is_active": new_status, "records_affected": len(records.data)}
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to toggle file records: {str(e)}")


@app.get("/files/{project_id}")
async def list_project_files(project_id: str, user_id: str = Depends(get_user)):
    """List all uploaded files and their record counts for a project."""
    try:
        supabase = get_supabase()
        
        result = supabase.table("energy_data").select("source_file, source_file_url, energy_type, period_month, is_active").eq("project_id", project_id).execute()
        
        files = {}
        for record in (result.data or []):
            fname = record.get("source_file", "unknown")
            if fname not in files:
                files[fname] = {
                    "source_file": fname,
                    "source_file_url": record.get("source_file_url"),
                    "record_count": 0,
                    "active_count": 0,
                    "energy_types": set(),
                    "periods": set()
                }
            files[fname]["record_count"] += 1
            if record.get("is_active", True):
                files[fname]["active_count"] += 1
            if record.get("energy_type"):
                files[fname]["energy_types"].add(record["energy_type"])
            if record.get("period_month"):
                files[fname]["periods"].add(record["period_month"])
        
        for f in files.values():
            f["energy_types"] = sorted(list(f["energy_types"]))
            f["periods"] = sorted(list(f["periods"]))
        
        return {"files": list(files.values())}
    
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list files: {str(e)}")


@app.get("/projects/{project_id}/explain")
async def get_report_explanation(project_id: str, user_id: str = Depends(get_user)):
    """
    Get an AI-generated explanation of the CBAM report.
    
    Uses Vertex AI to provide regulation-aligned explanations of:
    - Emission drivers and contributors
    - Methodology compliance and reliability
    - Key assumptions and their impact
    - Recommendations for improvement
    
    Falls back to a generic explanation if Vertex AI fails.
    Results are cached for 24 hours to improve performance.
    """
    try:
        supabase = get_supabase()
        
        # Fetch project data
        project = supabase.table("projects").select("*").eq("id", project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        project_data = project.data
        reporting_year = project_data.get("reporting_year", datetime.now().year)
        country = project_data.get("factory_country", "Unknown")
        
        # Get aggregation and emissions data
        aggregated = aggregate_energy(supabase, project_id, reporting_year)
        
        from calculations.emissions import calculate_emissions_from_aggregated
        emission_result = calculate_emissions_from_aggregated(
            aggregated,
            country=country,
            reporting_format="transitional"
        )
        
        # Get validation data
        validation = validate_project_data(supabase, project_id, reporting_year)
        
        # Build project dict for the explain function
        project_dict = {
            "id": project_id,
            "factory_name": project_data.get("factory_name", "Unknown"),
            "factory_country": country,
            "product_name": project_data.get("product_name", "Unknown"),
            "cn_code": project_data.get("cn_code", "N/A"),
            "reporting_year": reporting_year,
            "production_volume": project_data.get("production_volume", 0),
            "production_unit": project_data.get("production_unit", "tonnes"),
        }
        
        # Get explanation from Vertex AI service
        explanation = explain_report(project_dict, emission_result, validation)
        
        return {
            "status": "success",
            "project_id": project_id,
            "explanation": explanation,
            "context": {
                "factory_name": project_dict["factory_name"],
                "country": country,
                "total_emissions": emission_result["total_tco2e"],
                "scope1": emission_result["scope1_tco2e"],
                "scope2": emission_result["scope2_tco2e"],
                "methodology": "Mixed Methodology"
            }
        }
    
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to generate explanation: {str(e)}")


@app.get("/projects/{project_id}/insights")
async def get_report_insights(project_id: str, user_id: str = Depends(get_user)):
    """
    Get AI-powered insights and deeper analysis of the CBAM report.
    
    This is ADVANCED MODE - includes:
    - Anomaly detection in emission patterns
    - Industry context and comparisons
    - Improvement recommendations
    - Risk identification
    
    Includes mandatory disclaimer that this is not a formal compliance assessment.
    """
    try:
        supabase = get_supabase()
        
        # Fetch project data
        project = supabase.table("projects").select("*").eq("id", project_id).eq("user_id", user_id).single().execute()
        
        if not project.data:
            raise HTTPException(status_code=404, detail="Project not found")
        
        project_data = project.data
        reporting_year = project_data.get("reporting_year", datetime.now().year)
        country = project_data.get("factory_country", "Unknown")
        
        # Get aggregation and emissions data
        aggregated = aggregate_energy(supabase, project_id, reporting_year)
        
        from calculations.emissions import calculate_emissions_from_aggregated
        emission_result = calculate_emissions_from_aggregated(
            aggregated,
            country=country,
            reporting_format="transitional"
        )
        
        # Get validation data
        validation = validate_project_data(supabase, project_id, reporting_year)
        
        # Build project dict for the insights function
        project_dict = {
            "id": project_id,
            "factory_name": project_data.get("factory_name", "Unknown"),
            "factory_country": country,
            "product_name": project_data.get("product_name", "Unknown"),
            "cn_code": project_data.get("cn_code", "N/A"),
            "reporting_year": reporting_year,
            "production_volume": project_data.get("production_volume", 0),
            "production_unit": project_data.get("production_unit", "tonnes"),
        }
        
        # Get insights from Vertex AI service
        insights = generate_insights(project_dict, emission_result, validation)
        
        return {
            "status": "success",
            "project_id": project_id,
            "insights": insights,
            "context": {
                "factory_name": project_dict["factory_name"],
                "country": country,
                "total_emissions": emission_result["total_tco2e"],
                "scope1": emission_result["scope1_tco2e"],
                "scope2": emission_result["scope2_tco2e"],
                "methodology": "Mixed Methodology"
            }
        }
    
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to generate insights: {str(e)}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)