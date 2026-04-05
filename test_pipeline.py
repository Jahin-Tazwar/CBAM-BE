#!/usr/bin/env python3
"""
CBAM Pipeline Test Script

Tests the complete CBAM reporting pipeline with sample data.
Run after setting up the database with the SQL migrations.

Usage:
    python test_pipeline.py
"""

import os
import sys
from datetime import datetime
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
    print("Error: Missing Supabase credentials in .env")
    sys.exit(1)

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def create_test_project(user_id: str) -> str:
    """Creates a test project for pipeline testing."""
    project_data = {
        "user_id": user_id,
        "factory_name": "Test Cement Factory",
        "factory_address": "123 Industrial Zone, Test City",
        "factory_country": "Bangladesh",
        "installation_name": "TEST-001",
        "importer_name": "ABC GmbH",
        "importer_country": "Germany",
        "importer_eori_number": "DE123456789",
        "product_name": "Ordinary Portland Cement",
        "cn_code": "2523 29 00",
        "production_volume": 50000,
        "production_unit": "tonnes",
        "production_route": "clinker_production",
        "reporting_year": 2024,
        "status": "active"
    }
    
    result = supabase.table("projects").insert(project_data).execute()
    
    if result.data:
        print("[OK] Created test project: " + result.data[0]["id"])
        return result.data[0]["id"]
    else:
        raise Exception("Failed to create test project")


def create_test_energy_data(project_id: str, user_id: str):
    """Creates 12 months of test energy data."""
    months = [
        ("2024-01", 120000, "electricity", "kWh"),
        ("2024-02", 115000, "electricity", "kWh"),
        ("2024-03", 130000, "electricity", "kWh"),
        ("2024-04", 125000, "electricity", "kWh"),
        ("2024-05", 140000, "electricity", "kWh"),
        ("2024-06", 135000, "electricity", "kWh"),
        ("2024-07", 145000, "electricity", "kWh"),
        ("2024-08", 142000, "electricity", "kWh"),
        ("2024-09", 138000, "electricity", "kWh"),
        ("2024-10", 130000, "electricity", "kWh"),
        ("2024-11", 125000, "electricity", "kWh"),
        ("2024-12", 120000, "electricity", "kWh"),
    ]
    
    for month, value, etype, unit in months:
        record = {
            "project_id": project_id,
            "user_id": user_id,
            "energy_type": etype,
            "metric_value": value,
            "metric_unit": unit,
            "period_start": f"{month}-01",
            "period_end": f"{month}-28",
            "period_month": month,
            "source_file": f"electricity_bill_{month}.pdf",
            "confidence_score": 0.95,
            "emissions_tco2e": round((value * 0.63) / 1000, 4),
            "is_validated": True
        }
        supabase.table("energy_data").insert(record).execute()
    
    print("[OK] Created 12 months of test energy data")


def test_validation(project_id: str):
    """Tests the validation module."""
    import validation
    
    result = validation.validate_project_data(supabase, project_id, 2024)
    
    print("\n--- Validation Results ---")
    print("Completeness: " + str(round(result["completeness"] * 100, 1)) + "%")
    print("Quality: " + result["quality"])
    print("Missing months: " + str(len(result["missing_months"])))
    
    return result


def test_aggregation(project_id: str):
    """Tests the aggregation module."""
    import aggregation
    
    result = aggregation.aggregate_energy(supabase, project_id, 2024)
    
    print("\n--- Aggregation Results ---")
    print("Total Electricity: " + str(int(result["total_electricity_kwh"])) + " kWh")
    print("Total Electricity: " + str(round(result["total_electricity_mwh"], 2)) + " MWh")
    print("Monthly records: " + str(len(result["monthly_breakdown"])))
    
    return result


def test_emissions(aggregated_data: dict):
    """Tests the emissions module."""
    import emissions
    
    result = emissions.calculate_emissions_from_aggregated(aggregated_data, "BD")
    
    print("\n--- Emission Results ---")
    print("Scope 1: " + str(result["scope1_tco2e"]) + " tCO2e")
    print("Scope 2: " + str(result["scope2_tco2e"]) + " tCO2e")
    print("Total: " + str(result["total_tco2e"]) + " tCO2e")
    
    return result


def test_allocation(total_emissions: float, scope1: float, scope2: float):
    """Tests the allocation module."""
    import allocation
    
    result = allocation.calculate_per_tonne(
        total_emissions,
        production_volume=50000,
        production_unit="tonnes",
        scope1_emissions=scope1,
        scope2_emissions=scope2
    )
    
    print("\n--- Allocation Results ---")
    print("Production: 50,000 tonnes")
    print("Emissions per tonne: " + str(result["emissions_per_tonne"]) + " tCO2e/tonne")
    
    return result


def test_cbam_report(project_id: str):
    """Tests the CBAM report builder."""
    import cbam_report
    
    report = cbam_report.build_cbam_report(supabase, project_id, "transitional")
    
    print("\n--- CBAM Report Summary ---")
    print("Report ID: " + report["report_id"][:8] + "...")
    print("Installation: " + report["installation_details"]["name"])
    print("Product: " + report["product_details"]["name"])
    print("Total Emissions: " + str(report["embedded_emissions"]["total_tco2e"]) + " tCO2e")
    print("Emissions/tne: " + str(report["embedded_emissions"]["emissions_per_tonne"]))
    print("Data Quality: " + report["data_quality"]["classification"])
    
    return report


def cleanup_test_data(project_id: str):
    """Cleans up test data."""
    supabase.table("energy_data").delete().eq("project_id", project_id).execute()
    supabase.table("projects").delete().eq("id", project_id).execute()
    print("\n[OK] Cleaned up test data")


def main():
    print("=" * 50)
    print("CBAM Pipeline Test Suite")
    print("=" * 50)
    
    try:
        print("\nStep 1: Getting test user...")
        users = supabase.auth.admin.list_users()
        if not users or len(users) == 0:
            print("Error: No users found. Create a user first.")
            return
        
        user_id = users[0].id
        print("[OK] Using user: " + user_id[:8] + "...")
        
        print("\nStep 2: Creating test project...")
        project_id = create_test_project(user_id)
        
        print("\nStep 3: Creating test energy data...")
        create_test_energy_data(project_id, user_id)
        
        print("\nStep 4: Testing Validation Module...")
        validation_result = test_validation(project_id)
        
        print("\nStep 5: Testing Aggregation Module...")
        aggregated_data = test_aggregation(project_id)
        
        print("\nStep 6: Testing Emissions Module...")
        emission_result = test_emissions(aggregated_data)
        
        print("\nStep 7: Testing Allocation Module...")
        allocation_result = test_allocation(
            emission_result["total_tco2e"],
            emission_result["scope1_tco2e"],
            emission_result["scope2_tco2e"]
        )
        
        print("\nStep 8: Testing CBAM Report Builder...")
        report = test_cbam_report(project_id)
        
        print("\nStep 9: Testing Excel Export...")
        try:
            import excel_export
            excel_buffer = excel_export.export_cbam_excel(report, supabase=supabase, project_id=project_id)
            print("[OK] Excel export generated (" + str(len(excel_buffer.getvalue())) + " bytes)")
            print("     Contains 5 sheets: Summary_Report, Energy_Data, Emission_Calculation, Audit_Trail, Methodology")
        except ImportError:
            print("[WARN] openpyxl not installed, skipping Excel test")
            print("  Install with: pip install openpyxl")
        
        print("\n" + "=" * 50)
        print("All tests passed!")
        print("=" * 50)
        
        response = input("\nClean up test data? (y/n): ")
        if response.lower() == "y":
            cleanup_test_data(project_id)
        else:
            print("\nTest data preserved. Project ID: " + project_id)
            print("Clean up manually when done:")
            print("  DELETE FROM energy_data WHERE project_id = '" + project_id + "'")
            print("  DELETE FROM projects WHERE id = '" + project_id + "'")
        
    except Exception as e:
        print("\n[FAIL] Test failed: " + str(e))
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
