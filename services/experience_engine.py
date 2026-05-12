import re
import asyncio
from datetime import datetime
from services.llm_service import classify_job_type

# -----------------------------
# SAFE FLOAT PARSER
# -----------------------------
def safe_float(value):
    """Converts strings like '5+ years' or '8.5' into float safely."""
    if value is None or value == "":
        return 0.0
    try:
        # Direct conversion if already numeric
        return float(value)
    except (ValueError, TypeError):
        # Extract the first numeric sequence found (e.g., "5.5 years" -> 5.5)
        match = re.search(r"\d+(\.\d+)?", str(value))
        return float(match.group()) if match else 0.0

# -----------------------------
# DATE PARSING
# -----------------------------
def parse_date(date_str):
    """Parses various date formats into datetime objects with fallback support."""
    if not date_str:
        return None

    date_str = str(date_str).strip().lower()

    # Normalize common 'Present' indicators
    if date_str in ["present", "current", "till now", "today", "ongoing", "now", "till date", "working"]:
        return datetime.now()

    # Clean the string for parsing: replace -, /, and . with spaces to match formats below
    date_str = re.sub(r"[-/.,]", " ", date_str).strip()

    formats = [
        "%b %Y", "%B %Y", "%Y",
        "%m %Y", "%d %m %Y",
        "%b %y", "%m %y", "%d %m %y"
    ]

    for fmt in formats:
        try:
            dt = datetime.strptime(date_str, fmt)
            # If only year is provided, default to January 1st
            if fmt == "%Y":
                return dt.replace(month=1, day=1)
            return dt
        except (ValueError, TypeError):
            continue
            
    # Final regex fallback for 4-digit years (e.g. "2018") if parsing fails
    year_match = re.search(r"\b(20|19)\d{2}\b", date_str)
    if year_match:
        return datetime(year=int(year_match.group()), month=1, day=1)
        
    return None

# -----------------------------
# MERGE EXPERIENCE (NO OVERLAP)
# -----------------------------
def merge_durations(experience_list):
    """
    Standardize overlapping dates to avoid over-counting years.
    Uses an Interval Merging Algorithm.
    """
    ranges = []
    current_time = datetime.now()
    
    for exp in experience_list:
        start = parse_date(exp.get("start_date"))
        # End date defaults to today if missing or 'Present'
        end = parse_date(exp.get("end_date")) or current_time
        
        if start and end and end >= start:
            # Cap the end date to today (no future-dating)
            end = min(end, current_time)
            ranges.append([start, end])

    if not ranges:
        return 0.0

    # Sort by start date and merge overlapping intervals
    ranges.sort(key=lambda x: x[0])
    merged = []
    for start, end in ranges:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)

    total_months = 0
    for start, end in merged:
        # Added +1 to ensure inclusive month calculation
        diff = (end.year - start.year) * 12 + (end.month - start.month) + 1
        total_months += max(diff, 0)

    return total_months / 12

# -----------------------------
# FINAL EXPERIENCE DECIDER
# -----------------------------
def get_final_experience(calculated, summary):
    """
    Fused logic: 
    Trusts the date math calculation primarily, but uses the summary
    if the resume has missing dates but a clear 'total years' statement.
    """
    if calculated > 0.5: # Significant calculated math exists
        if summary > 0:
            # If they are within 1.5 years of each other, trust the math
            if abs(calculated - summary) <= 1.5:
                return calculated
            # If discrepancy is huge, pick the higher (usually math is missing a role)
            return max(calculated, summary)
        return calculated
    
    return summary if summary > 0 else 0.0

# -----------------------------
# MAIN ASYNC FUNCTION
# -----------------------------
async def calculate_tech_experience(resume_data: dict):
    """
    Analyzes resume roles, classifies them via AI in parallel, 
    and calculates total technical years.
    """
    experience_list = resume_data.get("experience") or []
    
    # Try multiple common keys for summary years in case the parser varies
    summary_years = safe_float(
        resume_data.get("total_years_experience") or 
        resume_data.get("years_of_experience") or 
        resume_data.get("total_experience") or 0
    )

    if not experience_list:
        return {
            "total_years": summary_years,
            "tech_experience_years": summary_years,
            "status": "summary_only"
        }

    # 1. Parallel AI Classification
    tasks = []
    for exp in experience_list:
        role = exp.get("role") or "Unknown"
        desc = exp.get("description", "")
        tasks.append(classify_job_type(role, desc))
    
    role_types = await asyncio.gather(*tasks, return_exceptions=True)

    tech_experience_ranges = []
    breakdown = []

    # 2. Process Results
    for i, exp in enumerate(experience_list):
        role_name = exp.get("role") or "Unknown"
        # Default to TECH if AI service fails to ensure we don't skip roles
        role_type = role_types[i] if not isinstance(role_types[i], Exception) else "TECH"
        
        start = parse_date(exp.get("start_date"))
        end = parse_date(exp.get("end_date")) or datetime.now()

        # Calculate role duration for the breakdown report
        duration_years = 0.0
        if start and end:
            months = (end.year - start.year) * 12 + (end.month - start.month) + 1
            duration_years = max(months / 12, 0.0)

        # Only add to the 'Tech' bucket if classified as TECH
        if role_type == "TECH":
            tech_experience_ranges.append({
                "start_date": exp.get("start_date"),
                "end_date": exp.get("end_date")
            })

        breakdown.append({
            "role": role_name,
            "company": exp.get("company", "Unknown"),
            "type": role_type,
            "duration_years": round(duration_years, 2)
        })

    # 3. Final Assembly
    calculated_tech_years = merge_durations(tech_experience_ranges)
    final_years = round(get_final_experience(calculated_tech_years, summary_years), 1)

    return {
        "total_years": final_years, 
        "tech_experience_years": final_years,
        "total_roles_analyzed": len(experience_list),
        "breakdown": breakdown,
        "calculation_source": "date_math" if calculated_tech_years > 0.5 else "resume_summary"
    }