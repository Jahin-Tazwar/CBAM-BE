"""
AI Document Extraction Module

Analyzes energy bills and documents using Gemini Vision AI to extract raw energy data.
Supports: Images (all formats), Multi-page PDFs, Multi-sheet Excel, CSV.
Only extracts data - does NOT calculate emissions (that's done later in the pipeline).
"""

import vertexai
import vertexai.preview.generative_models as generative_models
from vertexai.generative_models import GenerativeModel, Part, GenerationConfig, Tool
import os
import io
import mimetypes
import json
import time
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional
import pandas as pd
from PIL import Image
from dotenv import load_dotenv
from google.oauth2 import service_account

load_dotenv()

SERVICE_ACCOUNT_FILE = os.getenv("KEY_FILE_PATH")
GOOGLE_CREDENTIALS_JSON = os.getenv("GOOGLE_CREDENTIALS_JSON")

if GOOGLE_CREDENTIALS_JSON:
    credentials_dict = json.loads(GOOGLE_CREDENTIALS_JSON)
    credentials = service_account.Credentials.from_service_account_info(credentials_dict)
elif SERVICE_ACCOUNT_FILE:
    credentials = service_account.Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE)
else:
    raise ValueError("Either KEY_FILE_PATH or GOOGLE_CREDENTIALS_JSON must be set")

vertexai.init(project=os.getenv("GS_PROJECT"), location=os.getenv("GS_LOCATION"), credentials=credentials)

generation_config = GenerationConfig(
    temperature=0.0,
    top_p=0.001,
    top_k=1,
)

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

# Use Vertex AI Search grounding (the-eye data store)
DATA_STORE_PATH = (
    f"projects/{os.getenv('GS_PROJECT')}/"
    f"locations/global/"
    f"collections/default_collection/"
    f"dataStores/{os.getenv('DATA_STORE_ID')}"
)
from vertexai.generative_models import grounding

tools = [
    Tool.from_retrieval(
        retrieval=grounding.Retrieval(
            source=grounding.VertexAISearch(datastore=DATA_STORE_PATH),
        )
    )
]

model = GenerativeModel(
    MODEL_NAME,
    tools=tools,
    system_instruction=[
        "You are 'The Eye', a strict CBAM (Carbon Border Adjustment Mechanism) auditor.",
        "Your goal is to extract activity data and map it to EU Regulation 2023/956.",
        "Always return a SINGLE valid JSON object. Do not explain your reasoning outside the JSON.",
        "If a specific CN Code is not found in the grounding data, use standard CBAM classifications."
    ]
)

MAX_PDF_PAGES = 20
MAX_EXCEL_ROWS_PER_SHEET = 200
MAX_PARALLEL_PAGES = 4


MINIMUM_VALUES = {
    'electricity': 50,
    'natural_gas': 10,
    'diesel': 10,
    'coal': 10,
    'lpg': 5,
    'steam': 100,
    'fuel_oil': 10,
}


SUPPORTED_IMAGE_TYPES = {
    'image/jpeg': 'JPEG',
    'image/jpg': 'JPEG',
    'image/png': 'PNG',
    'image/gif': 'GIF',
    'image/webp': 'WEBP',
    'image/bmp': 'BMP',
    'image/tiff': 'TIFF',
}


def _check_vision_support() -> bool:
    """Check if the configured model supports vision/image input."""
    vision_keywords = ['1.5', '2.0-flash', '2.0-flash-vision', 'pro', 'vision', 'gemini']
    model_lower = MODEL_NAME.lower()
    return any(keyword in model_lower for keyword in vision_keywords)


def analyze_document(file_bytes: bytes, mime_type: str, fallback: bool = False) -> dict:
    """
    Analyzes document bytes and extracts raw energy data.
    
    Args:
        file_bytes: Raw bytes from uploaded file
        mime_type: Detected mime type
        fallback: If True, use simplified fallback prompt
    
    Returns:
        dict with extracted raw data (energy values, dates, etc.)
    """
    mime_type = mime_type.lower() if mime_type else ''
    
    if not _check_vision_support() and ('image' in mime_type or 'pdf' in mime_type):
        raise Exception(
            f"Model '{MODEL_NAME}' does not support image input. "
            f"Please use a vision-capable model like 'gemini-1.5-flash' or 'gemini-2.0-flash-vision'."
        )
    
    if 'spreadsheetml' in mime_type or 'excel' in mime_type or '.xlsx' in mime_type:
        return _analyze_excel(file_bytes, mime_type, fallback=fallback)
    elif 'csv' in mime_type or '.csv' in mime_type:
        return _analyze_csv(file_bytes, fallback=fallback)
    elif 'pdf' in mime_type or '.pdf' in mime_type:
        return _analyze_pdf(file_bytes, fallback=fallback)
    elif 'image' in mime_type or _is_image_mime_type(mime_type):
        return _analyze_image(file_bytes, mime_type, fallback=fallback)
    else:
        return _analyze_image(file_bytes, mime_type, fallback=fallback)


def _is_image_mime_type(mime_type: str) -> bool:
    """Check if mime type is a supported image type."""
    if not mime_type:
        return False
    for img_type in SUPPORTED_IMAGE_TYPES.keys():
        if img_type in mime_type:
            return True
    return False


def _validate_and_prepare_image(file_bytes: bytes, mime_type: str) -> tuple[bytes, str]:
    """
    Validate image and convert to optimal format for Gemini Vision.
    Returns (processed_bytes, mime_type).
    """
    try:
        img = Image.open(io.BytesIO(file_bytes))

        original_mode = img.mode
        needs_conversion = False

        if img.mode in ('RGBA', 'P', 'LA', 'PA'):
            needs_conversion = True
        elif img.mode == '1' or img.mode == 'L':
            needs_conversion = True

        if needs_conversion:
            background = Image.new('RGB', img.size, (255, 255, 255))
            if img.mode == 'P':
                img = img.convert('RGBA')
            background.paste(img, mask=img.split()[-1] if len(img.split()) == 4 else None)
            img = background
        elif img.mode != 'RGB':
            img = img.convert('RGB')

        output = io.BytesIO()
        img.save(output, format='PNG', optimize=False)

        return output.getvalue(), 'image/png'

    except Exception as e:
        return file_bytes, mime_type


def _analyze_image(file_bytes: bytes, mime_type: str, fallback: bool = False) -> dict:
    """Analyzes a single image file using Gemini Vision."""
    processed_bytes, processed_mime = _validate_and_prepare_image(file_bytes, mime_type)
    
    return _analyze_image_bytes(processed_bytes, processed_mime, 'single_image', fallback=fallback)


def _analyze_image_bytes(file_bytes: bytes, mime_type: str, source_context: str = '', fallback: bool = False) -> dict:
    """Send image bytes to Gemini Vision with retry logic."""
    max_retries = 3
    retry_delay = 2
    
    for attempt in range(max_retries):
        try:
            document_part = Part.from_data(data=file_bytes, mime_type=mime_type)
            
            context = f"[Source: {source_context}] " if source_context else ""
            
            if fallback:
                prompt = context + SIMPLIFIED_PROMPT
            else:
                prompt = context + EXTRACTION_PROMPT
            
            response = model.generate_content([document_part, prompt], generation_config=generation_config)
            
            parsed = _parse_response(response.text, source_context)
            
            validated = _validate_extracted_records(parsed.get('records', []))
            parsed['records'] = validated
            
            return parsed
            
        except Exception as e:
            error_msg = str(e).lower()
            if attempt < max_retries - 1:
                if 'empty' in error_msg or 'retry' in error_msg or 'does not support' in error_msg:
                    time.sleep(retry_delay * (attempt + 1))
                    continue
            raise Exception(f"Failed to analyze image: {e}")
    
    raise Exception("Failed to analyze image after retries")


def _validate_extracted_records(records: list) -> list:
    """
    Validate and filter extracted records to remove false positives.

    Rules:
    1. Remove values below minimum thresholds
    2. Remove likely IDs/codes (5+ consecutive digits)
    3. Remove values that are just numbers without proper context
    """
    if not records:
        return []

    validated = []

    for record in records:
        energy_type = record.get('energy_type', '')
        value = record.get('value')
        label = record.get('label', '').lower()

        if value is None:
            continue

        try:
            value_float = float(value)
        except (ValueError, TypeError):
            continue

        min_value = MINIMUM_VALUES.get(energy_type, 50)

        if value_float < min_value:
            continue

        if re.match(r'^\d{5,}$', str(value)):
            continue

        if label == 'previous' and value_float < 100:
            continue

        validated.append(record)

    return validated


def _analyze_csv(file_bytes: bytes, fallback: bool = False) -> dict:
    """Analyzes CSV files."""
    return _analyze_spreadsheet_data(file_bytes, 'text/csv', 'csv', fallback=fallback)


def _analyze_excel(file_bytes: bytes, mime_type: str, fallback: bool = False) -> dict:
    """Analyzes Excel files with support for multiple sheets."""
    return _analyze_spreadsheet_data(file_bytes, mime_type, 'excel', fallback=fallback)


def _analyze_spreadsheet_data(file_bytes: bytes, mime_type: str, source_type: str, fallback: bool = False) -> dict:
    """Analyzes spreadsheet data (Excel or CSV) with multi-sheet support."""
    max_retries = 2
    retry_delay = 3
    all_records = []
    sheets_processed = []
    
    for attempt in range(max_retries):
        try:
            if source_type == 'csv':
                df = pd.read_csv(io.BytesIO(file_bytes))
                all_records.extend(_process_spreadsheet_sheet(df, 'csv_file', MAX_EXCEL_ROWS_PER_SHEET, fallback=fallback))
                sheets_processed.append('csv_file')
            else:
                all_sheets = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None)
                
                for sheet_name, df in all_sheets.items():
                    truncated_df = df.head(MAX_EXCEL_ROWS_PER_SHEET)
                    records = _process_spreadsheet_sheet(truncated_df, sheet_name, MAX_EXCEL_ROWS_PER_SHEET, fallback=fallback)
                    all_records.extend(records)
                    sheets_processed.append(str(sheet_name))
            
            break
            
        except Exception as e:
            if attempt < max_retries - 1:
                time.sleep(retry_delay)
                continue
            raise Exception(f"Failed to read spreadsheet: {e}")
    
    if not all_records:
        prompt = SIMPLIFIED_PROMPT if fallback else SPREADSHEET_EXTRACTION_PROMPT
        content = [f"Extract energy data from this {source_type} file.\n\n{_get_spreadsheet_context(file_bytes, source_type)}\n\n{prompt}"]
        response = model.generate_content(content, generation_config=generation_config)
        return _parse_response(response.text, f'{source_type}_direct')
    
    validated = _validate_extracted_records(all_records)
    
    return {
        'records': validated,
        'timing': {'sheets_processed': sheets_processed},
        'extraction_notes': f'Processed {len(sheets_processed)} sheets'
    }


def _process_spreadsheet_sheet(df: pd.DataFrame, sheet_name: str, max_rows: int, fallback: bool = False) -> list:
    """Process a single spreadsheet sheet and extract records."""
    if df.empty:
        return []
    
    records = []
    
    try:
        markdown_table = df.to_markdown(index=False)
    except Exception:
        markdown_table = df.to_string(index=False)
    
    prompt = SIMPLIFIED_PROMPT if fallback else SPREADSHEET_EXTRACTION_PROMPT
    content = [f"Sheet: {sheet_name}\n\n{markdown_table}\n\n{prompt}"]
    
    try:
        response = model.generate_content(content, generation_config=generation_config)
        parsed = _parse_response(response.text, f'sheet_{sheet_name}')
        
        if parsed.get('records'):
            for record in parsed['records']:
                record['source_sheet'] = str(sheet_name)
                records.append(record)
    except Exception:
        records.extend(_extract_records_from_dataframe_fallback(df, sheet_name))
    
    return records


def _extract_records_from_dataframe_fallback(df: pd.DataFrame, sheet_name: str) -> list:
    """Fallback: Extract records directly from DataFrame when AI parsing fails."""
    records = []
    
    for idx, row in df.iterrows():
        for col in df.columns:
            val = row[col]
            if pd.notna(val) and isinstance(val, (int, float)):
                unit = _detect_unit_from_value(val, col)
                energy_type = _infer_energy_type(col, unit)
                
                if energy_type:
                    min_val = MINIMUM_VALUES.get(energy_type, 50)
                    if float(val) >= min_val:
                        records.append({
                            'energy_type': energy_type,
                            'value': float(val),
                            'unit': unit,
                            'label': 'table_row',
                            'period_month': None,
                            'source_sheet': str(sheet_name)
                        })
    
    return records


def _detect_unit_from_value(value: float, column_name: str) -> str:
    """Detect unit from column name and value."""
    col_lower = str(column_name).lower()
    
    if any(x in col_lower for x in ['kwh', 'electric', 'power', 'energy']):
        return 'kWh'
    elif any(x in col_lower for x in ['mwh', 'mega']):
        return 'MWh'
    elif any(x in col_lower for x in ['gas', 'natural', 'cubic', 'm3', 'm³']):
        return 'm3'
    elif any(x in col_lower for x in ['diesel', 'fuel', 'liter']):
        return 'liters'
    elif any(x in col_lower for x in ['coal', 'ton', 'kg']):
        return 'tons'
    elif any(x in col_lower for x in ['lpg']):
        return 'kg'
    elif any(x in col_lower for x in ['steam', 'gj']):
        return 'GJ'
    
    return 'kWh'


def _infer_energy_type(column_name: str, unit: str) -> Optional[str]:
    """Infer energy type from column name and unit."""
    col_lower = str(column_name).lower()
    unit_lower = unit.lower()
    
    if unit_lower in ['kwh', 'mwh']:
        if any(x in col_lower for x in ['gas', 'natural']):
            return 'natural_gas'
        return 'electricity'
    elif unit_lower in ['m3', 'cubic']:
        return 'natural_gas'
    elif unit_lower in ['liters', 'liter', 'l']:
        if 'diesel' in col_lower or 'fuel' in col_lower:
            return 'diesel'
        return 'fuel_oil'
    elif unit_lower in ['tons', 'tonnes', 'kg']:
        if 'coal' in col_lower:
            return 'coal'
        elif 'lpg' in col_lower:
            return 'lpg'
        return 'coal'
    elif unit_lower == 'gj':
        return 'steam'
    
    return 'electricity'


def _get_spreadsheet_context(file_bytes: bytes, source_type: str) -> str:
    """Get spreadsheet data as text context."""
    try:
        if source_type == 'csv':
            df = pd.read_csv(io.BytesIO(file_bytes))
        else:
            df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=0)
        
        return df.head(100).to_string(index=False)
    except Exception:
        return "[Could not parse spreadsheet data]"


def _analyze_pdf(file_bytes: bytes, fallback: bool = False) -> dict:
    """Analyzes PDF files with multi-page support and parallel processing."""
    import fitz
    
    all_records = []
    pages_data = []
    text_content = ""
    has_text = False
    
    try:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        total_pages = len(doc)
        
        for page_num in range(min(total_pages, MAX_PDF_PAGES)):
            page = doc[page_num]
            page_text = page.get_text()
            
            if page_text.strip():
                has_text = True
                text_content += f"\n--- Page {page_num + 1} ---\n{page_text}"
            
            mat = fitz.Matrix(2, 2)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img_bytes = pix.tobytes("png")
            
            pages_data.append({
                'page_num': page_num + 1,
                'image_bytes': img_bytes,
                'total_pages': total_pages
            })
        
        doc.close()
        
    except Exception as e:
        raise Exception(f"Failed to process PDF: {e}")
    
    if not pages_data:
        raise Exception("PDF contains no readable pages")
    
    if has_text and len(text_content.strip()) > 100:
        print(f"[PDF] Text-based PDF detected ({len(text_content)} chars), using text extraction")
        prompt = SIMPLIFIED_PROMPT if fallback else SPREADSHEET_EXTRACTION_PROMPT
        content = [f"Extract ALL energy consumption data from this PDF document.\n\n{text_content[:10000]}\n\n{prompt}"]
        response = model.generate_content(content, generation_config=generation_config)
        parsed = _parse_response(response.text, 'pdf_text')
        if parsed.get('records'):
            all_records.extend(parsed['records'])
    else:
        print(f"[PDF] Image-based PDF detected, using vision extraction")
        if len(pages_data) == 1:
            result = _analyze_image_bytes(
                pages_data[0]['image_bytes'],
                'image/png',
                f'pdf_page_{pages_data[0]["page_num"]}',
                fallback=fallback
            )
            if result.get('records'):
                for record in result['records']:
                    record['source_page'] = pages_data[0]['page_num']
                all_records.extend(result['records'])
        else:
            with ThreadPoolExecutor(max_workers=MAX_PARALLEL_PAGES) as executor:
                futures = {
                    executor.submit(_analyze_image_bytes, p['image_bytes'], 'image/png', f'pdf_page_{p["page_num"]}', fallback): p
                    for p in pages_data
                }
                
                for future in as_completed(futures):
                    page_info = futures[future]
                    try:
                        result = future.result(timeout=60)
                        if result.get('records'):
                            for record in result['records']:
                                record['source_page'] = page_info['page_num']
                            all_records.extend(result['records'])
                    except Exception as e:
                        pass
    
    validated = _validate_extracted_records(all_records)
    
    return {
        'records': validated,
        'timing': {
            'pages_processed': len(pages_data),
            'total_pages_in_pdf': pages_data[0]['total_pages'] if pages_data else 0
        },
        'extraction_notes': f'Processed {len(pages_data)} of {pages_data[0]["total_pages"] if pages_data else 0} pages'
    }


EXTRACTION_PROMPT = """
**SYSTEM ROLE & DIRECTIVE**
You are a strictly analytical CBAM Data Auditor. Your function is twofold:
1. EXTRACTION: Extract structured activity data and exact spatial coordinates from the provided document.
2. VALIDATION: Search "The Eye" (your grounded regulatory database) to classify the activity according to official EU CN Codes and determine the correct emission factor logic.

**GROUNDING PROTOCOL**
- Before final output, search "The Eye" for the specific material or fuel type found in the document (e.g., "Steel billet", "Electricity", "Mixed Gas").
- Identify the relevant EU Article or Annex that dictates how this specific data point must be reported.
- If "The Eye" contains a specific emission factor or global warming potential (GWP) for this category, prioritize it.

**ANTI-HALLUCINATION PROTOCOL (CRITICAL)**
1. NEVER guess, estimate, or approximate bounding box coordinates. If the exact numerical value cannot be visually located, return null.
2. CITATION RULE: In the 'regulatory_mapping' field, only provide citations that exist in the grounded text. If no match is found in "The Eye", state "No regulatory match found."
3. ZERO MARGIN RULE: Bounding boxes must perfectly wrap target digits only, excluding units and currency.

**OUTPUT SCHEMA**
Respond strictly in JSON format. Do not include markdown formatting like ```json.

{
  "document_classification": {
    "category": "String (e.g., Fuel Purchase, Production Data)",
    "type": "String (e.g., Diesel Invoice)"
  },
  "regulatory_mapping": {
    "cn_code": "String or null (Identify the CN Code from 'The Eye')",
    "legal_reference": "String (Cite the specific Article/Annex found in grounded data)",
    "factor_justification": "String (Briefly explain why this classification matches the document based on regulations)"
  },
  "spatial_reasoning": "String. Step-by-step visual path to the metric.",
  "provider_details": {
    "issuer_name": "String or null",
    "installation_name": "String or null",
    "id_number": "String or null"
  },
  "timing": {
    "start_date": "YYYY-MM-DD or null",
    "end_date": "YYYY-MM-DD or null",
    "statement_date": "YYYY-MM-DD or null"
  },
  "primary_metric": {
    "label": "String (Exact text label near value)",
    "value": "Float or null",
    "unit": "GJ, Tons, kg, Liters, m3, kWh",
    "bounding_box": "[ymin, xmin, ymax, xmax] (Normalized 0-1000)"
  },
  "audit_notes": "String. Detail any illegibility or calculation anomalies."
}
"""


SPREADSHEET_EXTRACTION_PROMPT = """
**SYSTEM ROLE & DIRECTIVE**
You are a strictly analytical CBAM Data Auditor analyzing tabular energy data.

**TASK**
Extract ALL energy consumption records from this spreadsheet/table data.
Each row represents a different energy type, time period, or consumption entry.

**EXTRACTION RULES**
1. Extract EVERY row that contains energy consumption data
2. Do NOT aggregate or sum values - keep each row separate
3. Map energy types correctly:
   - Electricity/kWh/MWh → "electricity"
   - Gas/m3/cubic meters → "natural_gas"
   - Diesel/liters → "diesel"
   - Coal/tons → "coal"
   - LPG/kg → "lpg"
   - Steam/GJ → "steam"
   - Fuel oil/liters → "fuel_oil"

**OUTPUT FORMAT**
Return ONLY this JSON structure:

{
  "records": [
    {
      "energy_type": "electricity",
      "value": 1500.0,
      "unit": "kWh",
      "label": "table_row",
      "period_month": "2024-01"
    },
    {
      "energy_type": "natural_gas",
      "value": 500.0,
      "unit": "m3",
      "label": "table_row",
      "period_month": "2024-01"
    }
  ],
  "timing": {
    "start_date": "YYYY-MM-DD or null",
    "end_date": "YYYY-MM-DD or null"
  }
}

**CRITICAL**
- Extract ALL energy types present in the data
- If period/month is available, include it
- If multiple sheets exist, extract from ALL sheets
- Do NOT skip any energy consumption values
"""


SIMPLIFIED_PROMPT = """
**CRITICAL: ENERGY TYPE MAPPING**
Use EXACTLY these energy_type values:
- electricity
- natural_gas (NOT "gas")
- diesel
- coal
- lpg
- steam
- fuel_oil

**SIMPLE TASK: Find and extract energy consumption numbers from this document.**

Look for:
- Numbers with units like kWh, MWh, m3, liters, kg, tons
- Table rows with energy data
- Summary totals
- Monthly consumption values

For each value found, return:
{"records":[{"energy_type":"natural_gas","value":1500,"unit":"m3","label":"total","period_month":"2024-07"}]}

Include EVERY number you see associated with energy units.
Be generous - if it might be energy data, include it.
"""


def _get_fallback_extraction_prompt() -> str:
    """Fallback prompt with simplified instructions for when main extraction fails."""
    return SIMPLIFIED_PROMPT


def _parse_response(response_text: str, source_context: str = '') -> dict:
    """Parse AI response to extract raw data."""
    
    if not response_text or not response_text.strip():
        raise Exception("Empty response from AI model. Please try again.")
    
    clean_json = response_text.replace("```json", "").replace("```", "").strip()
    
    try:
        data = json.loads(clean_json)
        
        records = data if isinstance(data, list) else data.get("records", [])
        
        if not isinstance(records, list):
            records = [records]
        
        # Fallback: If records is empty but primary_metric exists, extract from there
        if not records and isinstance(data, dict) and data.get("primary_metric"):
            pm = data["primary_metric"]
            if pm.get("value"):
                timing = data.get("timing", {})
                records = [{
                    "energy_type": _infer_energy_type_from_unit(pm.get("unit", "")),
                    "value": pm.get("value"),
                    "unit": pm.get("unit"),
                    "label": _normalize_label(pm.get("label", "")),
                    "period_month": _extract_period_month(timing)
                }]
        
        normalized = {
            "records": records,
            "timing": data.get("timing", {}) if isinstance(data, dict) else {},
            "extraction_notes": data.get("extraction_notes", f"Extracted from {source_context}") if isinstance(data, dict) else f"Extracted from {source_context}"
        }
        
        return normalized
        
    except json.JSONDecodeError:
        json_match = re.search(r'(\{.*\}|\[.*\])', clean_json, re.DOTALL)
        if json_match:
            try:
                data = json.loads(json_match.group())
                records = data if isinstance(data, list) else data.get("records", [])
                
                if not isinstance(records, list):
                    records = [records]
                
                # Fallback: If records is empty but primary_metric exists, extract from there
                if not records and isinstance(data, dict) and data.get("primary_metric"):
                    pm = data["primary_metric"]
                    if pm.get("value"):
                        timing = data.get("timing", {})
                        records = [{
                            "energy_type": _infer_energy_type_from_unit(pm.get("unit", "")),
                            "value": pm.get("value"),
                            "unit": pm.get("unit"),
                            "label": _normalize_label(pm.get("label", "")),
                            "period_month": _extract_period_month(timing)
                        }]
                
                return {
                    "records": records,
                    "timing": data.get("timing", {}) if isinstance(data, dict) else {},
                    "extraction_notes": f"Extracted from {source_context}"
                }
            except json.JSONDecodeError:
                pass
        
        preview = response_text[:300] if response_text else "(empty)"
        raise Exception(f"Failed to parse AI response as JSON. Response preview: {preview}")


def _infer_energy_type_from_unit(unit: str) -> str:
    """Map unit to energy_type."""
    unit_lower = unit.lower().strip()
    if unit_lower in ["m3", "cubic meters", "m³"]:
        return "natural_gas"
    elif unit_lower in ["kwh", "mwh"]:
        return "electricity"
    elif unit_lower in ["liters", "gallons"]:
        return "diesel"
    elif unit_lower in ["kg", "tons", "tonnes"]:
        return "coal"
    elif unit_lower == "gj":
        return "steam"
    return "natural_gas"


def _normalize_label(label: str) -> str:
    """Map label to standard values."""
    label_lower = label.lower().strip()
    if "total" in label_lower or "consump" in label_lower or "billed" in label_lower:
        return "total"
    elif "previous" in label_lower or "prior" in label_lower:
        return "previous"
    elif "current" in label_lower:
        return "current"
    return "table_row"


def _extract_period_month(timing: dict) -> str:
    """Extract YYYY-MM from timing data."""
    end_date = timing.get("end_date") if timing else None
    if end_date:
        return end_date[:7]
    start_date = timing.get("start_date") if timing else None
    if start_date:
        return start_date[:7]
    return None


def get_energy_type_from_unit(unit: str) -> Optional[str]:
    """Maps metric unit to energy type."""
    unit_mapping = {
        "kwh": "electricity",
        "mwh": "electricity",
        "m3": "natural_gas",
        "cubic meters": "natural_gas",
        "liters": "diesel",
        "l": "diesel",
        "kg": "coal",
        "tons": "coal",
        "tonnes": "coal",
        "gj": "steam",
        "gigajoules": "steam"
    }
    
    unit_clean = unit.strip().lower() if unit else ""
    return unit_mapping.get(unit_clean)


def get_bounding_box_url(file_path: str, bounding_box: Optional[list]) -> Optional[str]:
    """Generate URL for annotated image with bounding box."""
    if not bounding_box:
        return None
    
    try:
        import draw
        return draw.process_audit_supabase(file_path, bounding_box)
    except Exception:
        return None
