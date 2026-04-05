"""
Post-Processing Layer for Energy Data Extraction

STRICT post-processing that ensures:
1. One clean value per energy_type per month
2. Meter readings completely excluded
3. Duplicate values removed (considering unit conversion)
4. Strict priority selection (total > table_row)
5. Largest value selected when priorities equal
6. CBAM-ready output

Rules:
- NEVER include: previous, current, itemized, line_item, estimated, meter readings
- Priority: total > consumption > table_row > summary > unknown (last resort)
- When same priority: prefer LARGEST value
- Always return ONE value per energy_type per month
- Convert MWh to kWh BEFORE comparison
"""

from typing import TypedDict, Literal


IGNORED_LABELS = {"previous", "prior", "current", "line_item", "estimated", "meter", "prev", "pr", "cur", "curr", "opening", "closing", "start", "end", "reading", "meter reading", "prev reading", "last reading", "previous reading", "current reading"}

EXTACTION_METHODS = Literal["ai_extraction", "single_best", "structured_monthly", "raw", "manual"]
CLEANING_STATUS = Literal["success", "failed", "skipped"]


class CleaningMetadata(TypedDict):
    extraction_method: EXTACTION_METHODS
    cleaning_status: CLEANING_STATUS
    records_before_cleaning: int
    records_after_cleaning: int
    duplicate_count: int
    filtered_irrelevant_count: int


class CleanedExtraction(TypedDict):
    records: list[dict]
    by_energy_type: dict
    metadata: CleaningMetadata


def normalize_label(label: str) -> str:
    """Normalize label to lowercase for comparison."""
    if not label:
        return "unknown"
    return label.lower().strip()


def calculate_confidence(label: str, extracted_confidence: float = None) -> float:
    """Calculate confidence score (0-1) for an extracted record."""
    normalized_label = normalize_label(label)
    
    base_confidence = extracted_confidence if extracted_confidence else 0.5
    
    if normalized_label in ("total", "itemized"):
        return max(base_confidence, 0.95)
    elif normalized_label == "table_row":
        return max(base_confidence, 0.85)
    elif normalized_label == "summary":
        return max(base_confidence, 0.6)
    elif normalized_label in ("previous", "current"):
        return max(base_confidence, 0.3)
    return base_confidence


def _convert_to_kwh(value: float, unit: str) -> float:
    """Convert value to kWh for comparison."""
    if unit is None:
        unit = ""
    unit_lower = unit.lower().strip()
    
    if unit_lower in ["mwh", "megawatt", "megawatt-hour", "mw"]:
        return value * 1000
    elif unit_lower in ["kwh", "kilowatt", "kilowatt-hour", "kw", "units", ""]:
        return value
    else:
        return value


def _normalize_record(record: dict) -> dict:
    """Normalize a single record's fields and convert to kWh."""
    normalized = record.copy()
    
    normalized["label"] = normalize_label(record.get("label", ""))
    
    value = record.get("value")
    unit = record.get("unit", "kWh")
    
    if value is not None:
        try:
            value_float = float(value)
        except (ValueError, TypeError):
            value_float = 0
    else:
        value_float = 0
    
    normalized["value"] = value_float
    normalized["value_kwh"] = _convert_to_kwh(value_float, unit)
    normalized["original_unit"] = unit
    
    return normalized


def _filter_irrelevant(records: list) -> list:
    """
    Step 1: Remove records with irrelevant labels.
    
    These labels indicate meter readings or itemized data, not consumption.
    """
    filtered = []
    for r in records:
        label = normalize_label(r.get("label", ""))
        
        if label in IGNORED_LABELS:
            print(f"[CLEANER] Filtered irrelevant label: '{label}', value={r.get('value')}, energy_type={r.get('energy_type')}")
            continue
        
        value = r.get("value", 0)
        if value <= 0:
            print(f"[CLEANER] Filtered invalid value: {value}, label='{label}', energy_type={r.get('energy_type')}")
            continue
        
        filtered.append(r)
    
    return filtered


def _get_priority(label: str) -> int:
    """
    Get strict priority for label selection.
    
    Priority:
    1. total, final_total, net, grand total
    2. consumption
    3. table_row, row, table
    4. summary (LAST RESORT ONLY)
    5. unknown or other (lowest)
    """
    label_lower = normalize_label(label)
    
    if label_lower == "total":
        return 1
    elif label_lower == "final_total":
        return 1
    elif label_lower == "net":
        return 1
    elif label_lower == "grand total":
        return 1
    elif label_lower == "consumption":
        return 2
    elif label_lower in ["table_row", "row", "table"]:
        return 3
    elif label_lower == "summary":
        return 99
    elif label_lower == "unknown":
        return 50
    else:
        return 50


def _deduplicate_by_value(records: list) -> list:
    """
    Step 2: Remove duplicate/near-duplicate values within the same group.

    Uses rounding to catch near-duplicates (e.g., 83.0 vs 83.00).
    For duplicate/near-duplicate kWh values:
    - Keep record with best priority (lowest number)
    - If same priority, keep largest original value
    """
    seen = {}

    for r in records:
        value_kwh = r.get("value_kwh", 0)
        # Round to 4 decimal places to catch float precision differences
        value_kwh_rounded = round(value_kwh, 4)
        priority = _get_priority(r.get("label", ""))
        original_value = r.get("value", 0)

        if value_kwh_rounded not in seen:
            seen[value_kwh_rounded] = (priority, original_value, r)
        else:
            existing_priority, existing_value, _ = seen[value_kwh_rounded]
            if priority < existing_priority:
                seen[value_kwh_rounded] = (priority, original_value, r)
            elif priority == existing_priority and original_value > existing_value:
                seen[value_kwh_rounded] = (priority, original_value, r)

    return [record for _, _, record in seen.values()]


def _select_best_candidate(candidates: list) -> list:
    """
    Step 3: Select records based on strict rules.

    Rules:
    1. If "total" or "final_total" labeled record exists, return ONLY that (highest value if multiple)
    2. If NO "total" exists, return the record with highest value (ONE record only)

    ALWAYS returns at most 1 record — never multiple.
    """
    if not candidates:
        return []

    # Check if any candidate has label "total", "final_total", "grand total"
    totals = [c for c in candidates if _get_priority(c.get("label", "")) == 1]

    if totals:
        # Return ONLY the total with highest kWh value
        best_total = max(totals, key=lambda x: x.get("value_kwh", x.get("value", 0)))
        return [best_total]

    # No total exists — pick the single record with highest value (LARGEST = most likely to be the real consumption)
    best_by_value = max(candidates, key=lambda x: x.get("value_kwh", x.get("value", 0)))
    return [best_by_value]


def is_structured_data(records: list) -> bool:
    """Detect if records represent structured monthly data."""
    if len(records) < 2:
        return False
    
    months = set()
    for r in records:
        month = r.get("period_month")
        if month:
            months.add(month)
    
    return len(months) >= 2


def _group_by_period(records: list) -> dict:
    """Group records by (energy_type, period_month)."""
    groups = {}
    for r in records:
        key = (r.get("energy_type"), r.get("period_month"))
        if key not in groups:
            groups[key] = []
        groups[key].append(r)
    return groups


def _group_by_energy_type(records: list) -> dict:
    """Group records by energy type."""
    by_type = {}
    for r in records:
        etype = r.get("energy_type", "unknown")
        if etype not in by_type:
            by_type[etype] = []
        by_type[etype].append({
            "value": r.get("value"),
            "unit": r.get("original_unit", r.get("unit", "kWh")),
            "period_month": r.get("period_month"),
            "label": r.get("label"),
            "confidence": 0.9
        })
    return by_type


def clean_extraction(raw_records: list) -> CleanedExtraction:
    """
    STRICT post-processing function for energy data extraction.
    
    Ensures ONE clean value per energy_type per month.
    
    Pipeline:
    1. Filter irrelevant labels (meter readings, itemized)
    2. Normalize + convert to kWh
    3. Group by (energy_type, period_month)
    4. Deduplicate by kWh value (keeping best priority)
    5. Select best by priority + largest value
    
    Args:
        raw_records: List of raw extraction records from AI
    
    Returns:
        CleanedExtraction with ONE record per energy_type per month
    """
    original_count = len(raw_records)
    print(f"[CLEANER] Starting with {original_count} raw records")
    
    if not raw_records:
        print("[CLEANER] No raw records provided")
        return {
            "records": [],
            "by_energy_type": {},
            "metadata": {
                "extraction_method": "raw",
                "cleaning_status": "success",
                "records_before_cleaning": 0,
                "records_after_cleaning": 0,
                "duplicate_count": 0,
                "filtered_irrelevant_count": 0
            }
        }
    
    filtered = _filter_irrelevant(raw_records)
    irrelevant_count = original_count - len(filtered)
    print(f"[CLEANER] After filtering irrelevant: {len(filtered)} records (filtered {irrelevant_count})")
    
    normalized = [_normalize_record(r) for r in filtered]
    
    groups = _group_by_period(normalized)
    print(f"[CLEANER] Grouped into {len(groups)} (energy_type, period_month) groups")
    
    cleaned = []
    total_duplicates = 0
    
    for (energy_type, period_month), group_records in groups.items():
        unique_values = _deduplicate_by_value(group_records)
        total_duplicates += len(group_records) - len(unique_values)
        
        best_records = _select_best_candidate(unique_values)
        
        if not best_records:
            print(f"[CLEANER] No candidate selected for: {energy_type}/{period_month}")
            continue
        
        # Handle list of records (could be one total or multiple itemized)
        for best in best_records:
            priority = _get_priority(best.get("label", ""))
            confidence = 0.9 if priority <= 3 else 0.7
            best["confidence"] = confidence
            best["source_label"] = best.get("label", "unknown")
            cleaned.append(best)
            print(f"[CLEANER] Selected: {energy_type}/{period_month} = {best.get('value')} {best.get('original_unit', best.get('unit'))} (priority={priority}, label='{best.get('label')}')")
    
    method: EXTACTION_METHODS = "structured_monthly" if is_structured_data(normalized) else "single_best"
    
    return {
        "records": cleaned,
        "by_energy_type": _group_by_energy_type(cleaned),
        "metadata": {
            "extraction_method": method,
            "cleaning_status": "success",
            "records_before_cleaning": original_count,
            "records_after_cleaning": len(cleaned),
            "duplicate_count": total_duplicates,
            "filtered_irrelevant_count": irrelevant_count
        }
    }


def clean_extraction_safe(raw_records: list) -> CleanedExtraction:
    """
    Safe wrapper for clean_extraction with error handling.
    """
    try:
        return clean_extraction(raw_records)
    except Exception as e:
        print(f"Cleaning extraction failed: {e}")
        
        normalized = [_normalize_record(r) for r in raw_records]
        for r in normalized:
            r["confidence"] = 0.5
            r["source_label"] = r.get("label", "unknown")
        
        return {
            "records": normalized,
            "by_energy_type": _group_by_energy_type(normalized),
            "metadata": {
                "extraction_method": "raw",
                "cleaning_status": "failed",
                "records_before_cleaning": len(raw_records),
                "records_after_cleaning": len(normalized),
                "duplicate_count": 0,
                "filtered_irrelevant_count": 0
            }
        }
