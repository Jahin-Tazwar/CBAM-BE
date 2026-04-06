"""
Document Processor Module

Handles the complete flow from file upload to energy_data table:
1. Download file from storage
2. Detect file type using magic bytes
3. Run AI extraction
4. Clean and normalize with extraction_cleaner
5. Save to energy_data table with metadata
6. Handle duplicates with user warnings
"""

import os
import mimetypes
from datetime import datetime
from supabase import Client
from core.config import get_supabase, get_storage_url
from ai.vision_analyze import analyze_document, get_energy_type_from_unit
from processing.extraction_cleaner import clean_extraction_safe, calculate_confidence, normalize_label


ENERGY_TYPE_MAP = {
    "gas": "natural_gas",
    "natural gas": "natural_gas",
    "nat gas": "natural_gas",
    "ng": "natural_gas",
    "electricity": "electricity",
    "elec": "electricity",
    "power": "electricity",
    "diesel": "diesel",
    "fuel oil": "fuel_oil",
    "fuel": "fuel_oil",
    "coal": "coal",
    "lpg": "lpg",
    "steam": "steam",
}

# Map sheet names to energy types
SHEET_TO_ENERGY_TYPE = {
    "electricity": "electricity",
    "natural gas": "natural_gas",
    "natural gas " : "natural_gas",
    "coal": "coal",
    "diesel": "diesel",
    "lpg": "lpg",
    "steam": "steam",
    "fuel oil": "fuel_oil",
}


MAGIC_BYTES = {
    b'\xff\xd8\xff': 'image/jpeg',
    b'\x89PNG\r\n\x1a\n': 'image/png',
    b'GIF87a': 'image/gif',
    b'GIF89a': 'image/gif',
    b'%PDF': 'application/pdf',
    b'PK\x03\x04': 'application/zip',
    b'\xd0\xcf\x11\xe0': 'application/vnd.ms-excel',
}


SUPPORTED_EXTENSIONS = {
    'image/jpeg': ['.jpg', '.jpeg'],
    'image/png': ['.png'],
    'image/gif': ['.gif'],
    'image/webp': ['.webp'],
    'image/bmp': ['.bmp'],
    'image/tiff': ['.tiff', '.tif'],
    'application/pdf': ['.pdf'],
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
    'application/vnd.ms-excel': ['.xls'],
    'text/csv': ['.csv'],
}


UNIT_NORMALIZATION = {
    "m³": "m3",
    "m³": "m3",
    "m3": "m3",
    "m^3": "m3",
    "cubic meters": "m3",
    "kWh": "kWh",
    "kwh": "kWh",
    "KWH": "kWh",
    "MWh": "MWh",
    "mwh": "MWh",
    "MWH": "MWh",
    "liters": "liters",
    "L": "liters",
    "l": "liters",
    "Liters": "liters",
    "kg": "kg",
    "KG": "kg",
    "tons": "tons",
    "tonnes": "tons",
    "t": "tons",
    "GJ": "GJ",
    "gJ": "GJ",
}


def normalize_unit(unit: str) -> str:
    """Normalize unit strings to standard format."""
    if not unit:
        return "kWh"
    return UNIT_NORMALIZATION.get(unit.strip(), unit.strip())


def detect_mime_type(file_bytes: bytes, file_path: str) -> str:
    """
    Detect mime type using magic bytes, then fall back to extension.
    Returns the detected mime type or 'application/octet-stream' as fallback.
    """
    header = file_bytes[:16] if len(file_bytes) >= 16 else file_bytes
    
    for magic, mime in MAGIC_BYTES.items():
        if header.startswith(magic):
            if mime == 'application/zip':
                if file_path.endswith('.xlsx'):
                    return 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                elif file_path.endswith('.docx'):
                    return 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
            return mime
    
    guessed, _ = mimetypes.guess_type(file_path)
    if guessed:
        return guessed
    
    ext = os.path.splitext(file_path)[1].lower()
    extension_map = {
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.png': 'image/png',
        '.gif': 'image/gif',
        '.webp': 'image/webp',
        '.bmp': 'image/bmp',
        '.tiff': 'image/tiff',
        '.tif': 'image/tiff',
        '.pdf': 'application/pdf',
        '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        '.xls': 'application/vnd.ms-excel',
        '.csv': 'text/csv',
    }
    
    return extension_map.get(ext, 'application/octet-stream')


def process_uploaded_bill(
    file_path: str,
    project_id: str,
    user_id: str,
    supabase: Client | None = None
) -> dict:
    """
    Process an uploaded bill/document and save ALL extracted energy records to energy_data table.
    
    Supports extracting multiple energy types from a single document.
    
    Args:
        file_path: Path in storage bucket (e.g., 'user_uploads/file.pdf')
        project_id: The project this document belongs to
        user_id: The user who uploaded the file
        supabase: Optional Supabase client (uses default if not provided)
    
    Returns:
        dict with processing result and list of saved energy_data records
    """
    if supabase is None:
        supabase = get_supabase()
    
    raw_bytes = supabase.storage.from_("cbam_uploads").download(file_path)
    
    mime_type = detect_mime_type(raw_bytes, file_path)
    
    # Try first extraction
    print(f"[PROCESSOR] Starting extraction for {file_path} (mime: {mime_type})")
    extracted_data = analyze_document(raw_bytes, mime_type)
    
    raw_records = extracted_data.get("records", [])
    
    # Fallback 1: Try alternative extraction if first returns nothing
    if not raw_records:
        print("[PROCESSOR] First extraction returned no records, retrying...")
        try:
            from ai.vision_analyze import _get_fallback_extraction_prompt
            extracted_data = analyze_document(raw_bytes, mime_type, fallback=True)
            raw_records = extracted_data.get("records", [])
        except Exception as e:
            print(f"[PROCESSOR] Fallback extraction failed: {e}")
    
    # Fallback 2: Try to extract raw_energy_data if available
    if not raw_records:
        raw_energy = extracted_data.get("raw_energy_data", {})
        if raw_energy.get("energy_type"):
            raw_records = [raw_energy]
            print(f"[PROCESSOR] Using raw_energy_data fallback: {raw_energy}")
    
    # Fallback 3: Save as raw records with low confidence if all else fails
    if not raw_records:
        print("[PROCESSOR] WARNING: No records extracted, attempting raw save...")
        # Check if we have any data that could be used
        if extracted_data:
            # Try to find any numeric data in the response
            all_data = extracted_data.get("records", [])
            if not all_data:
                all_data = [extracted_data] if isinstance(extracted_data, dict) else []
            
            for item in all_data:
                if isinstance(item, dict) and item.get("value"):
                    raw_records.append({
                        "energy_type": item.get("energy_type"),
                        "value": item.get("value"),
                        "unit": item.get("unit", "kWh"),
                        "label": "raw",
                        "period_month": item.get("period_month")
                    })
        
        if not raw_records:
            raise ValueError("No energy data could be extracted from this document")
        else:
            print(f"[PROCESSOR] Recovered {len(raw_records)} raw records")
    
    cleaned = clean_extraction_safe(raw_records)
    
    # Fallback 4: If cleaning returns empty, try with reduced validation
    if not cleaned.get("records"):
        print("[PROCESSOR] WARNING: Cleaning returned empty, retrying with raw records...")
        for record in raw_records:
            record["label"] = record.get("label", "unknown")
            record["value"] = float(record.get("value", 0))
        cleaned = clean_extraction_safe(raw_records)
    
    records = cleaned["records"]
    cleaning_metadata = cleaned["metadata"]
    extraction_method = cleaning_metadata["extraction_method"]
    cleaning_status = cleaning_metadata["cleaning_status"]
    
    timing = extracted_data.get("timing", {})
    bounding_box = extracted_data.get("bounding_box")
    
    file_name = os.path.basename(file_path)
    
    # Check for duplicates among ACTIVE records only
    duplicate_check = supabase.table("energy_data").select(
        "id, energy_type, period_month, metric_value, source_file"
    ).eq("project_id", project_id).eq("is_active", True).execute()
    
    # Build set of existing record signatures for quick lookup
    existing_signatures = set()
    for existing in (duplicate_check.data or []):
        sig = (
            existing.get("energy_type", ""),
            existing.get("period_month", ""),
            existing.get("metric_value", 0)
        )
        existing_signatures.add(sig)
    
    has_duplicates = len(existing_signatures) > 0
    
    saved_records = []
    errors = []
    duplicates_found = []
    
    storage_url = get_storage_url()
    annotated_url = f"{storage_url}/cbam_uploads/{file_path}"
    
    for idx, record in enumerate(records):
        energy_type = record.get("energy_type")
        
        if not energy_type:
            unit = record.get("unit", "")
            energy_type = get_energy_type_from_unit(unit)
        
        # Fallback: Try using source_sheet if energy_type still not set
        if not energy_type:
            source_sheet = record.get("source_sheet", "")
            if source_sheet:
                energy_type = SHEET_TO_ENERGY_TYPE.get(source_sheet.lower().strip())
        
        if not energy_type:
            errors.append(f"Record {idx + 1}: Could not determine energy type")
            continue
        
        # Normalize energy type to valid values
        energy_type = ENERGY_TYPE_MAP.get(energy_type.lower(), energy_type) if energy_type else energy_type
        
        # Validate energy type is in allowed list
        VALID_ENERGY_TYPES = {"electricity", "natural_gas", "diesel", "coal", "lpg", "steam", "fuel_oil"}
        if energy_type.lower() not in VALID_ENERGY_TYPES:
            errors.append(f"Record {idx + 1}: Invalid energy type '{energy_type}'")
            continue
        
        metric_value = record.get("value", 0)
        metric_unit = normalize_unit(record.get("unit", "kWh"))
        
        if metric_value <= 0:
            errors.append(f"Record {idx + 1}: Invalid value {metric_value}")
            continue
        
        period_month = record.get("period_month")
        if not period_month:
            start_date = timing.get("start_date")
            if start_date:
                period_month = start_date[:7]
            else:
                period_month = datetime.utcnow().strftime("%Y-%m")
        
        period_start = timing.get("start_date")
        period_end = timing.get("end_date")
        
        label = record.get("label", "") or ""
        source_label = normalize_label(label) if label else "unknown"
        confidence = calculate_confidence(label, record.get("confidence"))
        
        # Check if this record is a duplicate of an existing active record
        record_sig = (energy_type, period_month, metric_value)
        is_duplicate = record_sig in existing_signatures
        
        if is_duplicate:
            duplicates_found.append({
                "energy_type": energy_type,
                "period_month": period_month,
                "value": metric_value,
                "new_file": file_name
            })
        
        record_data = {
            "project_id": project_id,
            "user_id": user_id,
            "energy_type": energy_type,
            "metric_value": metric_value,
            "metric_unit": metric_unit,
            "period_start": period_start,
            "period_end": period_end,
            "period_month": period_month,
            "source_file": file_name,
            "source_file_url": annotated_url,
            "confidence_score": confidence,
            "extraction_notes": extracted_data.get("extraction_notes", ""),
            "raw_extraction": extracted_data,
            "bounding_box": record.get("bounding_box") or bounding_box,
            "source_label": source_label,
            "extraction_confidence": confidence,
            "extraction_method": extraction_method,
            "cleaning_status": cleaning_status,
            "is_validated": False,
            "is_active": not is_duplicate
        }
        
        result = supabase.table("energy_data").insert(record_data).execute()
        
        if result.data:
            saved_records.append({
                "energy_data_id": result.data[0]["id"],
                "energy_type": energy_type,
                "metric_value": metric_value,
                "metric_unit": metric_unit,
                "period_month": period_month,
                "source_label": source_label,
                "confidence": confidence
            })
    
    if not saved_records:
        raise ValueError(f"Could not save any energy records. Errors: {'; '.join(errors)}")
    
    warnings = []
    if duplicates_found:
        warnings.append(f"Warning: {len(duplicates_found)} record(s) were duplicates and saved as disabled.")
    if cleaning_status == "failed":
        warnings.append("Warning: Extraction cleaning failed. Data saved with raw values.")
    
    return {
        "status": "success",
        "records_saved": len(saved_records),
        "records": saved_records,
        "errors": errors if errors else None,
        "warnings": warnings if warnings else None,
        "duplicates_found": duplicates_found if duplicates_found else None,
        "source_file": file_name,
        "annotated_url": annotated_url,
        "extracted_data": extracted_data,
        "cleaning_metadata": cleaning_metadata
    }


def process_batch(
    file_paths: list[str],
    project_id: str,
    user_id: str,
    supabase: Client | None = None
) -> dict:
    """
    Process multiple uploaded files for a project.
    
    Args:
        file_paths: List of file paths in storage
        project_id: The project these documents belong to
        user_id: The user who uploaded the files
        supabase: Optional Supabase client
    
    Returns:
        dict with batch processing summary
    """
    results = {
        "processed": [],
        "failed": [],
        "total_files": len(file_paths),
        "total_records_saved": 0
    }
    
    for file_path in file_paths:
        try:
            result = process_uploaded_bill(file_path, project_id, user_id, supabase)
            results["processed"].append({
                "file_path": file_path,
                "records_saved": result["records_saved"],
                "records": result["records"]
            })
            results["total_records_saved"] += result["records_saved"]
        except Exception as e:
            results["failed"].append({
                "file_path": file_path,
                "error": str(e)
            })
    
    results["success_count"] = len(results["processed"])
    results["failure_count"] = len(results["failed"])
    
    return results