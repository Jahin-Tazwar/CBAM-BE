"""
CBAM Pipeline: Excel Export Module

Exports CBAM reports in Excel format conforming to EU CBAM submission requirements.
Supports both transitional and final reporting formats with 5 sheets:
1. Summary_Report
2. Energy_Data
3. Emission_Calculation
4. Audit_Trail
5. Methodology
"""

from typing import TypedDict, Literal
from datetime import datetime
from io import BytesIO
from supabase import Client
from dotenv import load_dotenv

load_dotenv()

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False


class ExcelExportConfig(TypedDict):
    """Configuration for Excel export."""
    format: Literal["transitional", "final"]


def export_cbam_excel(
    report: dict,
    supabase: Client | None = None,
    project_id: str | None = None,
    config: ExcelExportConfig | None = None
) -> BytesIO:
    """
    Exports CBAM report to Excel format with 5 sheets.
    
    Args:
        report: CBAM report from cbam_report.py
        supabase: Supabase client for querying energy_data and audits
        project_id: Project ID for querying related data
        config: Export configuration options
    
    Returns:
        BytesIO buffer containing the Excel file
    """
    if not OPENPYXL_AVAILABLE:
        raise ImportError("openpyxl is required for Excel export. Install with: pip install openpyxl")
    
    if config is None:
        config = {"format": report.get("reporting_format", "transitional")}
    
    wb = Workbook()
    
    _create_summary_sheet(wb, report)
    
    if supabase and project_id:
        quarter_months = report.get("quarter_months")
        _create_energy_data_sheet(wb, supabase, project_id, report, quarter_months)
    else:
        _create_energy_data_sheet_fallback(wb, report)
    
    _create_emission_calculation_sheet(wb, report)
    
    if supabase and project_id:
        quarter_months = report.get("quarter_months")
        _create_audit_trail_sheet(wb, supabase, project_id, report, quarter_months)
    
    _create_methodology_sheet(wb, report)
    
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    
    return buffer


def _create_summary_sheet(wb: Workbook, report: dict):
    """Creates Summary_Report sheet with all required columns."""
    ws = wb.active
    ws.title = "Summary_Report"
    
    headers = [
        "Reporting_Year", "Importer_Name", "Exporter_Name", "Country_of_Origin",
        "Installation_Name", "Product_Name", "CN_Code", "Quantity_tonnes",
        "Production_Route", "Direct_Emissions_tCO2e", "Indirect_Emissions_tCO2e",
        "Total_Emissions_tCO2e", "Emissions_per_tonne", "Methodology",
        "Data_Completeness_%", "CBAM_Risk_Level"
    ]
    
    _style_header_row(ws, headers)
    
    inst = report.get("installation_details", {})
    prod = report.get("product_details", {})
    emb = report.get("embedded_emissions", {})
    data_q = report.get("data_quality", {})
    
    importer_name = inst.get("importer_name", "Not specified")
    exporter_name = inst.get("name", "Not specified")
    country = inst.get("country", "Unknown")
    installation_name = inst.get("installation_id", inst.get("name", "Not specified"))
    product_name = prod.get("name", "Not specified")
    cn_code = prod.get("cn_code", "Not specified")
    quantity = prod.get("production_volume", 0)
    production_route = prod.get("production_route", "Not specified")
    direct_emissions = emb.get("scope1_tco2e", 0)
    indirect_emissions = emb.get("scope2_tco2e", 0)
    total_emissions = emb.get("total_tco2e", 0)
    emissions_per_tonne = emb.get("emissions_per_tonne", 0)
    methodology = report.get("calculation_parameters", {}).get("method", "Default")
    data_completeness = int(data_q.get("score", 0) * 100)
    risk_level = emb.get("cbam_risk_level", "Medium")
    
    values = [
        report.get("reporting_period", {}).get("year", datetime.now().year),
        importer_name,
        exporter_name,
        country,
        installation_name,
        product_name,
        cn_code,
        quantity,
        production_route,
        direct_emissions,
        indirect_emissions,
        total_emissions,
        emissions_per_tonne,
        methodology,
        data_completeness,
        risk_level
    ]
    
    for col, value in enumerate(values, 1):
        ws.cell(2, col, value)
    
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 22
    
    _auto_format_cells(ws, 2, len(headers))


def _create_energy_data_sheet(
    wb: Workbook,
    supabase: Client,
    project_id: str,
    report: dict,
    quarter_months: list[int] | None = None
):
    """Creates Energy_Data sheet with records from energy_data table.
    
    If quarter_months is provided (e.g., [1,2,3] for Q1), only shows data for those months.
    """
    ws = wb.create_sheet("Energy_Data")
    
    headers = [
        "Month", "Energy_Type", "Value", "Unit", 
        "Electricity_kWh", "Gas_m3", "Coal_tons", "Diesel_liters",
        "Source_File", "Confidence"
    ]
    
    _style_header_row(ws, headers)
    
    reporting_year = report.get("reporting_period", {}).get("year", datetime.now().year)
    
    data = supabase.table("energy_data").select("*").eq(
        "project_id", project_id
    ).eq("is_active", True).order("period_month").execute()
    
    totals = {
        "electricity_kwh": 0,
        "gas_m3": 0,
        "coal_tons": 0,
        "diesel_liters": 0,
        "lpg_kg": 0,
        "steam_gj": 0
    }
    
    row = 2
    for record in data.data:
        month = record.get("period_month", "")
        record_year = int(month[:4]) if month and len(month) >= 4 else 0
        if record_year != reporting_year:
            continue
        
        # Filter by quarter months if provided
        if quarter_months:
            month_num = int(month.split("-")[1]) if month and "-" in month else 0
            if month_num not in quarter_months:
                continue
            
        energy_type = record.get("energy_type", "")
        metric_value = record.get("metric_value", 0)
        metric_unit = record.get("metric_unit", "")
        source_file = record.get("source_file", "")
        confidence = record.get("confidence_score", 0.9)
        
        electricity_kwh = 0
        gas_m3 = 0
        coal_tons = 0
        diesel_liters = 0
        
        if energy_type == "electricity":
            if metric_unit == "MWh":
                electricity_kwh = metric_value * 1000
                totals["electricity_kwh"] += electricity_kwh
            elif metric_unit == "kWh":
                electricity_kwh = metric_value
                totals["electricity_kwh"] += metric_value
        elif energy_type == "natural_gas":
            gas_m3 = metric_value
            totals["gas_m3"] += metric_value
        elif energy_type == "diesel":
            diesel_liters = metric_value if metric_unit == "liters" else 0
            totals["diesel_liters"] += diesel_liters
        elif energy_type == "coal":
            coal_tons = metric_value if metric_unit in ["tons", "tonnes"] else 0
            totals["coal_tons"] += coal_tons
        
        month_display = _format_month(month)
        
        ws.cell(row, 1, month_display)
        ws.cell(row, 2, _format_energy_type(energy_type))
        ws.cell(row, 3, metric_value)
        ws.cell(row, 4, metric_unit)
        ws.cell(row, 5, electricity_kwh)
        ws.cell(row, 6, gas_m3)
        ws.cell(row, 7, coal_tons)
        ws.cell(row, 8, diesel_liters)
        ws.cell(row, 9, source_file)
        ws.cell(row, 10, round(confidence, 2) if confidence else 0.9)
        row += 1
    
    row += 1
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    
    ws.cell(row, 1, "TOTALS")
    ws.cell(row, 1).font = Font(bold=True)
    ws.cell(row, 5, totals["electricity_kwh"])
    ws.cell(row, 6, totals["gas_m3"])
    ws.cell(row, 7, totals["coal_tons"])
    ws.cell(row, 8, totals["diesel_liters"])
    for col in range(1, 11):
        ws.cell(row, col).fill = PatternFill(start_color="E8E8E8", end_color="E8E8E8", fill_type="solid")
        ws.cell(row, col).font = Font(bold=True)
    
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 16


def _create_energy_data_sheet_fallback(wb: Workbook, report: dict):
    """Creates Energy_Data sheet from report data (fallback when no supabase)."""
    ws = wb.create_sheet("Energy_Data")
    
    headers = [
        "Month", "Electricity_kWh", "Gas_m3", "Fuel_Type",
        "Source_File", "Extraction_Method", "Confidence_Score"
    ]
    
    _style_header_row(ws, headers)
    
    monthly = report.get("activity_data", {}).get("monthly_breakdown", {})
    energy_totals = report.get("activity_data", {}).get("energy_totals", {})
    
    if monthly:
        row = 2
        for month in sorted(monthly.keys()):
            data = monthly[month]
            month_display = _format_month(month)
            
            ws.cell(row, 1, month_display)
            ws.cell(row, 2, data.get("electricity_kwh", 0))
            ws.cell(row, 3, data.get("natural_gas_m3", 0))
            ws.cell(row, 4, "Mixed fuels")
            ws.cell(row, 5, "Multiple sources")
            ws.cell(row, 6, "AI (Gemini)")
            ws.cell(row, 7, 0.85)
            row += 1
    else:
        ws.cell(2, 1, "No data available")
        ws.cell(2, 2, energy_totals.get("electricity_mwh", 0) * 1000)
        ws.cell(2, 3, 0)
        ws.cell(2, 4, "Various")
        ws.cell(2, 5, "Multiple sources")
        ws.cell(2, 6, "AI (Gemini)")
        ws.cell(2, 7, 0.85)
    
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 18


def _create_emission_calculation_sheet(wb: Workbook, report: dict):
    """Creates Emission_Calculation sheet."""
    ws = wb.create_sheet("Emission_Calculation")
    
    headers = [
        "Input_Type", "Activity_Data", "Unit", "Emission_Factor",
        "Source_of_Factor", "Calculated_Emissions", "Scope"
    ]
    
    _style_header_row(ws, headers)
    
    emb = report.get("embedded_emissions", {})
    activity = report.get("activity_data", {})
    factors = report.get("calculation_parameters", {}).get("factors_used", {})
    energy_totals = activity.get("energy_totals", {})
    factors_source = report.get("calculation_parameters", {}).get("electricity_country", "Unknown Grid")
    
    row = 2
    
    electricity_mwh = energy_totals.get("electricity_mwh", 0)
    if electricity_mwh > 0:
        elec_kwh = electricity_mwh * 1000
        elec_factor = factors.get("electricity", 0.67)
        elec_emissions = emb.get("by_fuel_type", {}).get("electricity", 0)
        
        ws.cell(row, 1, "Electricity")
        ws.cell(row, 2, elec_kwh)
        ws.cell(row, 3, "kWh")
        ws.cell(row, 4, elec_factor)
        ws.cell(row, 5, f"{factors_source} Grid")
        ws.cell(row, 6, round(elec_emissions, 4))
        ws.cell(row, 7, "Scope 2")
        row += 1
    
    natural_gas_mwh = energy_totals.get("natural_gas_mwh", 0)
    if natural_gas_mwh > 0:
        gas_factor = factors.get("natural_gas", 2.02)
        gas_emissions = emb.get("by_fuel_type", {}).get("natural_gas", 0)
        
        ws.cell(row, 1, "Natural Gas")
        ws.cell(row, 2, natural_gas_mwh)
        ws.cell(row, 3, "MWh")
        ws.cell(row, 4, gas_factor)
        ws.cell(row, 5, "EU ETS MRR")
        ws.cell(row, 6, round(gas_emissions, 4))
        ws.cell(row, 7, "Scope 1")
        row += 1
    
    diesel_liters = energy_totals.get("diesel_liters", 0)
    if diesel_liters > 0:
        diesel_factor = factors.get("diesel", 3.10)
        diesel_emissions = emb.get("by_fuel_type", {}).get("diesel", 0)
        
        ws.cell(row, 1, "Diesel")
        ws.cell(row, 2, diesel_liters)
        ws.cell(row, 3, "liters")
        ws.cell(row, 4, diesel_factor)
        ws.cell(row, 5, "EU ETS MRR")
        ws.cell(row, 6, round(diesel_emissions, 4))
        ws.cell(row, 7, "Scope 1")
        row += 1
    
    coal_tons = energy_totals.get("coal_tons", 0)
    if coal_tons > 0:
        coal_factor = factors.get("coal", 3.38)
        coal_emissions = emb.get("by_fuel_type", {}).get("coal", 0)
        
        ws.cell(row, 1, "Coal")
        ws.cell(row, 2, coal_tons)
        ws.cell(row, 3, "tons")
        ws.cell(row, 4, coal_factor)
        ws.cell(row, 5, "EU ETS MRR")
        ws.cell(row, 6, round(coal_emissions, 4))
        ws.cell(row, 7, "Scope 1")
        row += 1
    
    lpg_kg = energy_totals.get("lpg_kg", 0)
    if lpg_kg > 0:
        lpg_factor = factors.get("lpg", 2.98)
        lpg_emissions = emb.get("by_fuel_type", {}).get("lpg", 0)
        
        ws.cell(row, 1, "LPG")
        ws.cell(row, 2, lpg_kg)
        ws.cell(row, 3, "kg")
        ws.cell(row, 4, lpg_factor)
        ws.cell(row, 5, "EU ETS MRR")
        ws.cell(row, 6, round(lpg_emissions, 4))
        ws.cell(row, 7, "Scope 1")
        row += 1
    
    steam_gj = energy_totals.get("steam_gj", 0)
    if steam_gj > 0:
        steam_factor = factors.get("steam", 65.0)
        steam_emissions = emb.get("by_fuel_type", {}).get("steam", 0)
        
        ws.cell(row, 1, "Steam")
        ws.cell(row, 2, steam_gj)
        ws.cell(row, 3, "GJ")
        ws.cell(row, 4, steam_factor)
        ws.cell(row, 5, "EU ETS MRR")
        ws.cell(row, 6, round(steam_emissions, 4))
        ws.cell(row, 7, "Scope 1")
        row += 1
    
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 20


def _create_audit_trail_sheet(wb: Workbook, supabase: Client, project_id: str, report: dict, quarter_months: list[int] | None = None):
    """Creates Audit_Trail sheet with ONLY records used for the reporting year."""
    ws = wb.create_sheet("Audit_Trail")
    
    headers = [
        "File_Name", "Energy_Type", "Value", "Unit", "Period_Month",
        "Source_Label", "Confidence", "Method", "Cleaning_Status",
        "Bounding_Box", "Extracted_At", "Verified"
    ]
    
    _style_header_row(ws, headers)
    
    reporting_year = report.get("reporting_period", {}).get("year", datetime.now().year)
    
    energy_data = supabase.table("energy_data").select(
        "source_file, energy_type, metric_value, metric_unit, bounding_box, created_at, is_validated, period_month, source_label, extraction_confidence, extraction_method, cleaning_status"
    ).eq("project_id", project_id).eq("is_active", True).order("period_month").execute()
    
    row = 2
    records_included = 0
    for record in energy_data.data:
        period_month = record.get("period_month", "")
        record_year = int(period_month[:4]) if period_month and len(period_month) >= 4 else 0
        
        if record_year != reporting_year:
            continue
        
        # Filter by quarter months if provided
        if quarter_months:
            month_num = int(period_month.split("-")[1]) if period_month and "-" in period_month else 0
            if month_num not in quarter_months:
                continue
        
        records_included += 1
        file_name = record.get("source_file", "")
        energy_type = record.get("energy_type", "")
        metric_value = record.get("metric_value", 0)
        metric_unit = record.get("metric_unit", "")
        bounding_box = record.get("bounding_box")
        created_at = record.get("created_at", "")
        is_validated = record.get("is_validated", False)
        source_label = record.get("source_label", "unknown")
        extraction_confidence = record.get("extraction_confidence", 0.8)
        extraction_method = record.get("extraction_method", "ai_extraction")
        cleaning_status = record.get("cleaning_status", "success")
        
        if isinstance(bounding_box, dict):
            bbox_str = f"({bounding_box.get('x1', 0)}, {bounding_box.get('y1', 0)}, {bounding_box.get('x2', 0)}, {bounding_box.get('y2', 0)})"
        elif isinstance(bounding_box, list) and len(bounding_box) == 4:
            bbox_str = f"[ymin:{bounding_box[0]}, xmin:{bounding_box[1]}, ymax:{bounding_box[2]}, xmax:{bounding_box[3]}]"
        else:
            bbox_str = "N/A"
        
        timestamp = ""
        if created_at:
            if isinstance(created_at, str):
                try:
                    dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                    timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
                except:
                    timestamp = created_at
        
        ws.cell(row, 1, file_name)
        ws.cell(row, 2, _format_energy_type(energy_type))
        ws.cell(row, 3, metric_value)
        ws.cell(row, 4, metric_unit)
        ws.cell(row, 5, _format_month(period_month))
        ws.cell(row, 6, source_label)
        ws.cell(row, 7, round(extraction_confidence, 2) if extraction_confidence else 0.8)
        ws.cell(row, 8, extraction_method)
        ws.cell(row, 9, cleaning_status)
        ws.cell(row, 10, bbox_str)
        ws.cell(row, 11, timestamp)
        ws.cell(row, 12, "Yes" if is_validated else "No")
        row += 1
    
    if records_included == 0:
        ws.cell(row, 1, f"No energy data records found for reporting year {reporting_year}")
    
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 18


def _create_methodology_sheet(wb: Workbook, report: dict):
    """Creates Methodology sheet with dynamic content from report."""
    ws = wb.create_sheet("Methodology")
    
    methodology = report.get("methodology", {})
    
    ws.cell(1, 1, "Method Type")
    ws.cell(1, 2, methodology.get("method_type", "Default Method"))
    ws.cell(1, 1).font = Font(bold=True)
    ws.cell(1, 2).font = Font(bold=True)
    
    ws.cell(2, 1, "")
    ws.cell(2, 2, "")
    
    ws.cell(3, 1, "Section")
    ws.cell(3, 2, "Content")
    ws.cell(3, 1).font = Font(bold=True, color="FFFFFF")
    ws.cell(3, 2).font = Font(bold=True, color="FFFFFF")
    ws.cell(3, 1).fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    ws.cell(3, 2).fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    
    sections = methodology.get("sections", [])
    row = 4
    for section in sections:
        ws.cell(row, 1, section.get("title", ""))
        ws.cell(row, 2, section.get("content", ""))
        
        ws.cell(row, 1).font = Font(bold=True)
        
        ws.cell(row, 1).alignment = Alignment(vertical="top", wrap_text=True)
        ws.cell(row, 2).alignment = Alignment(vertical="top", wrap_text=True)
        
        row += 1
    
    ws.column_dimensions["A"].width = 25
    ws.column_dimensions["B"].width = 80


def _style_header_row(ws, headers: list):
    """Applies header styling to the first row."""
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    header_alignment = Alignment(horizontal="center", vertical="center")
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(1, col, header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment


def _auto_format_cells(ws, start_row: int, end_col: int):
    """Applies auto-formatting to data cells."""
    number_alignment = Alignment(horizontal="right")
    
    for row in range(start_row, ws.max_row + 1):
        for col in range(1, end_col + 1):
            cell = ws.cell(row, col)
            if isinstance(cell.value, (int, float)):
                cell.alignment = number_alignment


def _format_month(month_str: str) -> str:
    """Formats YYYY-MM to Month YYYY format."""
    if not month_str or len(month_str) < 7:
        return month_str
    
    try:
        dt = datetime.strptime(month_str, "%Y-%m")
        return dt.strftime("%b %Y")
    except:
        return month_str


def _format_energy_type(energy_type: str) -> str:
    """Formats energy type for display."""
    type_map = {
        "electricity": "Electricity",
        "natural_gas": "Natural Gas",
        "diesel": "Diesel",
        "coal": "Coal",
        "lpg": "LPG",
        "steam": "Steam",
        "fuel_oil": "Fuel Oil",
        "biomass": "Biomass"
    }
    return type_map.get(energy_type, energy_type.replace("_", " ").title())


def save_excel_to_supabase(
    buffer: BytesIO,
    project_id: str,
    supabase,
    user_id: str,
    report: dict | None = None
) -> str:
    """
    Saves Excel file to Supabase storage.
    Returns the file path.
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    quarter = ""
    if report and isinstance(report, dict):
        rp = report.get("reporting_period", {})
        if isinstance(rp, dict):
            quarter_label = rp.get("quarter", "")
            year = rp.get("year", "")
            if quarter_label and year:
                quarter = f"_{quarter_label}_{year}"
            elif rp.get("year") and not quarter_label:
                quarter = "_annual"
    file_name = f"CBAM_Report{quarter}_{project_id}_{timestamp}.xlsx"
    file_path = f"reports/{user_id}/{file_name}"
    
    buffer.seek(0)
    supabase.storage.from_("cbam_reports").upload(
        file_path,
        buffer.getvalue(),
        {"content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    )
    
    return file_path
