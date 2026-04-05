import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from datetime import datetime, timedelta
import random

wb = openpyxl.Workbook()

ws_projects = wb.active
ws_projects.title = "Projects"

header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
header_font = Font(bold=True, color="FFFFFF")
thin_border = Border(
    left=Side(style='thin'), right=Side(style='thin'),
    top=Side(style='thin'), bottom=Side(style='thin')
)

ws_projects.append([
    "Factory Name", "Factory Address", "Country", "Installation Name",
    "Product Name", "CN Code", "Production Volume", "Production Unit",
    "Production Route", "Reporting Year", "Operator Name", "Operator ID"
])
for cell in ws_projects[1]:
    cell.fill = header_fill
    cell.font = header_font
    cell.border = thin_border
    cell.alignment = Alignment(horizontal="center")

ws_projects.append([
    "Bangladesh Cement Ltd", "Chittagong Export Processing Zone, Chittagong",
    "Bangladesh", "CEPZ_CL_001", "Cement Clinker", "2523.10",
        1500000, "tonnes", "Dry Process", 2026,
    "Mohammad Rahman", "OPR-BD-2024-001"
])

for col in range(1, 13):
    ws_projects.column_dimensions[get_column_letter(col)].width = 20

ws_electricity = wb.create_sheet("Electricity")

ws_electricity.append([
    "Month", "Start Date", "End Date", "Consumption (kWh)", "Unit",
    "Issuer Name", "Installation Name", "Consumer ID", "Statement Date"
])
for cell in ws_electricity[1]:
    cell.fill = header_fill
    cell.font = header_font
    cell.border = thin_border
    cell.alignment = Alignment(horizontal="center")

base_consumption = 2800000
for i in range(12):
    month = i + 1
    start = datetime(2026, month, 1)
    end = datetime(2026, month, 28) if month != 2 else datetime(2026, 2, 28)  # 2026 is not a leap year
    consumption = base_consumption + random.randint(-150000, 150000)
    ws_electricity.append([
        f"2026-{month:02d}", start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"),
        consumption, "kWh", "Bangladesh Power Development Board",
        "Bangladesh Cement Ltd", "77383458", end.strftime("%Y-%m-%d")
    ])

for col in range(1, 10):
    ws_electricity.column_dimensions[get_column_letter(col)].width = 18

ws_natural_gas = wb.create_sheet("Natural Gas")

ws_natural_gas.append([
    "Month", "Start Date", "End Date", "Consumption (m3)", "Unit",
    "Issuer Name", "Installation Name", "Consumer ID", "Statement Date"
])
for cell in ws_natural_gas[1]:
    cell.fill = header_fill
    cell.font = header_font
    cell.border = thin_border
    cell.alignment = Alignment(horizontal="center")

base_gas = 185000
for i in range(12):
    month = i + 1
    start = datetime(2026, month, 1)
    end = datetime(2026, month, 28) if month != 2 else datetime(2026, 2, 28)  # 2026 is not a leap year
    consumption = base_gas + random.randint(-10000, 10000)
    ws_natural_gas.append([
        f"2026-{month:02d}", start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"),
        consumption, "m3", "Petrobangla",
        "Bangladesh Cement Ltd", "GAS-CLP-2024-001", end.strftime("%Y-%m-%d")
    ])

for col in range(1, 10):
    ws_natural_gas.column_dimensions[get_column_letter(col)].width = 18

ws_coal = wb.create_sheet("Coal")

ws_coal.append([
    "Month", "Start Date", "End Date", "Consumption (tons)", "Unit",
    "Supplier Name", "Invoice Number", "Calorific Value (kcal/kg)"
])
for cell in ws_coal[1]:
    cell.fill = header_fill
    cell.font = header_font
    cell.border = thin_border
    cell.alignment = Alignment(horizontal="center")

base_coal = 42000
for i in range(12):
    month = i + 1
    start = datetime(2026, month, 1)
    end = datetime(2026, month, 28) if month != 2 else datetime(2026, 2, 28)  # 2026 is not a leap year
    consumption = base_coal + random.randint(-3000, 3000)
    ws_coal.append([
        f"2026-{month:02d}", start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"),
        consumption, "tons", "Indonesia Coal Supply",
        f"INV-COA-2026-{month:03d}", random.randint(5500, 6500)
    ])

for col in range(1, 9):
    ws_coal.column_dimensions[get_column_letter(col)].width = 20

ws_diesel = wb.create_sheet("Diesel")

ws_diesel.append([
    "Month", "Start Date", "End Date", "Consumption (liters)", "Unit",
    "Supplier Name", "Invoice Number", "Purpose"
])
for cell in ws_diesel[1]:
    cell.fill = header_fill
    cell.font = header_font
    cell.border = thin_border
    cell.alignment = Alignment(horizontal="center")

base_diesel = 8500
for i in range(12):
    month = i + 1
    start = datetime(2026, month, 1)
    end = datetime(2026, month, 28) if month != 2 else datetime(2026, 2, 28)  # 2026 is not a leap year
    consumption = base_diesel + random.randint(-500, 500)
    ws_diesel.append([
        "2026-{:02d}".format(month), start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"),
        consumption, "liters", "Bangladesh Petroleum Corp",
        "INV-DSL-2026-{:03d}".format(month), "Auxiliary Equipment"
    ])

for col in range(1, 9):
    ws_diesel.column_dimensions[get_column_letter(col)].width = 20

ws_production = wb.create_sheet("Production")

ws_production.append([
    "Month", "Production Volume (tonnes)", "Product", "CN Code", " kiln_operating_hours"
])
for cell in ws_production[1]:
    cell.fill = header_fill
    cell.font = header_font
    cell.border = thin_border
    cell.alignment = Alignment(horizontal="center")

base_production = 125000
for i in range(12):
    month = i + 1
    production = base_production + random.randint(-8000, 8000)
    ws_production.append([
        f"2026-{month:02d}", production, "Cement Clinker", "2523.10",
        random.randint(620, 720)
    ])

for col in range(1, 6):
    ws_production.column_dimensions[get_column_letter(col)].width = 25

ws_summary = wb.create_sheet("Summary")

ws_summary.append(["CBAM Data Summary - 2026"])
ws_summary.merge_cells("A1:D1")
ws_summary["A1"].font = Font(bold=True, size=14)
ws_summary["A1"].alignment = Alignment(horizontal="center")

ws_summary.append([])
ws_summary.append(["Energy Type", "Total Consumption", "Unit", "Emissions (tCO2e)"])

total_elec = sum(row[3].value for row in ws_electricity.iter_rows(min_row=2, max_row=13))
total_gas = sum(row[3].value for row in ws_natural_gas.iter_rows(min_row=2, max_row=13))
total_coal = sum(row[3].value for row in ws_coal.iter_rows(min_row=2, max_row=13))
total_diesel = sum(row[3].value for row in ws_diesel.iter_rows(min_row=2, max_row=13))

ws_summary.append(["Electricity", total_elec, "kWh", round(total_elec * 0.00067, 2)])
ws_summary.append(["Natural Gas", total_gas, "m3", round(total_gas * 2.02 / 1000 * 1000, 2)])
ws_summary.append(["Coal", total_coal, "tons", round(total_coal * 3.38, 2)])
ws_summary.append(["Diesel", total_diesel, "liters", round(total_diesel * 0.00310, 2)])

ws_summary.append([])
ws_summary.append(["Total Production", sum(row[1].value for row in ws_production.iter_rows(min_row=2, max_row=13)), "tonnes"])

for row in ws_summary.iter_rows(min_row=3, max_row=8):
    for cell in row:
        cell.border = thin_border

for col in range(1, 5):
    ws_summary.column_dimensions[get_column_letter(col)].width = 20

wb.save("C:\\project\\CBAM\\Audited_Previews\\raw_cement_data.xlsx")
print("Excel file created successfully!")
