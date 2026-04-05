"""
Test Script: Image Extraction with Grounding Logs

Usage:
    python test_image_extraction.py <image_url>

Example:
    python test_image_extraction.py "https://example.com/bill.jpg"
"""

import sys
import os
import json
import io
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
import requests
from PIL import Image

# Add Scripts directory to path
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS_DIR)

from dotenv import load_dotenv
env_path = os.path.join(SCRIPTS_DIR, ".env")
load_dotenv(env_path)

import vertexai
from vertexai.generative_models import GenerativeModel, Part, GenerationConfig, Tool, grounding
from google.oauth2 import service_account

# Configuration
SERVICE_ACCOUNT_FILE = os.getenv("KEY_FILE_PATH")
if not SERVICE_ACCOUNT_FILE:
    raise ValueError("KEY_FILE_PATH not found in .env file")
DATA_STORE_PATH = (
    f"projects/{os.getenv('GS_PROJECT')}/"
    f"locations/global/collections/default_collection/"
    f"dataStores/{os.getenv('DATA_STORE_ID')}"
)

credentials = service_account.Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE)

vertexai.init(
    project=os.getenv("GS_PROJECT"),
    location=os.getenv("GS_LOCATION"),
    credentials=credentials
)

generation_config = GenerationConfig(
    temperature=0.0,
    top_p=0.001,
    top_k=1,
)

tools = [
    Tool.from_retrieval(
        retrieval=grounding.Retrieval(
            source=grounding.VertexAISearch(datastore=DATA_STORE_PATH),
        )
    )
]

model = GenerativeModel(
    model_name=os.getenv("GEMINI_MODEL"),
    generation_config=generation_config,
    tools=tools
)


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


def download_image(url: str) -> tuple[bytes, str]:
    """Download image from URL and return bytes + mime type."""
    print(f"Downloading image from: {url}")
    response = requests.get(url, timeout=30, verify=False)
    response.raise_for_status()
    
    mime_type = response.headers.get('content-type', 'image/png')
    if not mime_type.startswith('image'):
        mime_type = 'image/png'
    
    return response.content, mime_type


def prepare_image(file_bytes: bytes) -> tuple[bytes, str]:
    """Validate and prepare image for Gemini Vision."""
    try:
        img = Image.open(io.BytesIO(file_bytes))
        print(f"  Original image: {img.size}, mode={img.mode}")
        
        if img.mode in ('RGBA', 'P', 'LA', 'PA'):
            background = Image.new('RGB', img.size, (255, 255, 255))
            if img.mode == 'P':
                img = img.convert('RGBA')
            background.paste(img, mask=img.split()[-1] if len(img.split()) == 4 else None)
            img = background
        elif img.mode != 'RGB':
            img = img.convert('RGB')
        
        output = io.BytesIO()
        img.save(output, format='PNG', optimize=False)
        print(f"  Prepared image: {img.size}, mode=RGB")
        
        return output.getvalue(), 'image/png'
        
    except Exception as e:
        print(f"  Warning: Could not process image, using raw bytes: {e}")
        return file_bytes, 'image/png'


def extract_with_logging(image_url: str):
    """Extract energy data from image URL and log grounding results."""
    print("=" * 80)
    print("CBAM ENERGY DATA EXTRACTION TEST")
    print("=" * 80)
    
    # Download image
    file_bytes, mime_type = download_image(image_url)
    print(f"  Downloaded: {len(file_bytes)} bytes, mime={mime_type}")
    
    # Prepare image
    processed_bytes, processed_mime = prepare_image(file_bytes)
    
    # Create document part
    document_part = Part.from_data(data=processed_bytes, mime_type=processed_mime)
    
    print("\n" + "=" * 80)
    print("SENDING TO GEMINI WITH GROUNDING...")
    print("=" * 80)
    
    # Generate content with grounding
    response = model.generate_content(
        [document_part, EXTRACTION_PROMPT],
        generation_config=generation_config
    )
    
    # Log grounding metadata
    print("\n" + "=" * 80)
    print("GROUNDING / VERTEX AI SEARCH RESULTS")
    print("=" * 80)
    
    grounding_metadata = response.candidates[0].grounding_metadata if response.candidates else None
    
    if grounding_metadata:
        print(f"\nGrounding chunks: {len(grounding_metadata.grounding_chunks)}")
        for i, chunk in enumerate(grounding_metadata.grounding_chunks):
            print(f"\n  Chunk {i+1}:")
            print(f"    URI: {chunk.uri}")
            print(f"    Title: {chunk.title}")
            print(f"    Content: {chunk.content[:200]}...")
        
        print(f"\nGrounding supports: {len(grounding_metadata.grounding_supports)}")
        for i, support in enumerate(grounding_metadata.grounding_supports):
            print(f"\n  Support {i+1}:")
            print(f"    Segment: {support.segment.text}")
            print(f"    Confidence: {support.confidence_scores}")
    else:
        print("\n  No grounding metadata found.")
    
    # Log full response
    print("\n" + "=" * 80)
    print("RAW AI RESPONSE")
    print("=" * 80)
    print(response.text)
    
    # Parse JSON
    print("\n" + "=" * 80)
    print("PARSED EXTRACTION RESULTS")
    print("=" * 80)
    
    clean_json = response.text.replace("```json", "").replace("```", "").strip()
    
    try:
        data = json.loads(clean_json)
        records = data if isinstance(data, list) else data.get("records", [])
        
        if not isinstance(records, list):
            records = [records]
        
        print(f"\nTotal records extracted: {len(records)}\n")
        
        for i, record in enumerate(records):
            print(f"  Record {i+1}:")
            print(f"    energy_type: {record.get('energy_type', 'N/A')}")
            print(f"    value: {record.get('value', 'N/A')}")
            print(f"    unit: {record.get('unit', 'N/A')}")
            print(f"    label: {record.get('label', 'N/A')}")
            print(f"    period_month: {record.get('period_month', 'N/A')}")
            print()
        
        # Summary
        print("=" * 80)
        print("SUMMARY")
        print("=" * 80)
        print(f"  Total records: {len(records)}")
        for record in records:
            etype = record.get('energy_type', 'unknown')
            value = record.get('value', 0)
            unit = record.get('unit', '')
            label = record.get('label', 'unknown')
            print(f"  → {etype}: {value} {unit} (label: {label})")
        
    except json.JSONDecodeError as e:
        print(f"\n  ERROR: Could not parse JSON response: {e}")
        print(f"  Raw response: {response.text[:500]}...")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python test_image_extraction.py <image_url>")
        print("Example: python test_image_extraction.py https://example.com/bill.jpg")
        sys.exit(1)
    
    image_url = sys.argv[1]
    extract_with_logging(image_url)
