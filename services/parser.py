import pdfplumber
import fitz  # PyMuPDF
import io
import re
import json
import asyncio
from datetime import datetime
from typing import Dict, Any, List, Optional

# Internal Service Imports
from services.llm_service import call_llm

# -----------------------------
# 1. SAFE JSON PARSER
# -----------------------------
def safe_json_parse(text: str) -> Dict[str, Any]:
    """
    Isolates and parses JSON from LLM responses. 
    Handles common Markdown wrapping or trailing text issues.
    """
    try:
        if not text:
            return {"error": "Empty response from LLM"}

        # Remove Markdown code blocks
        clean_text = re.sub(r'```json\s*|```', '', text).strip()
        
        # Locate the core JSON object using regex (handles pre/post-amble text)
        match = re.search(r'(\{.*\})', clean_text, re.DOTALL)
        if match:
            clean_text = match.group(1)
        
        return json.loads(clean_text)
    except Exception as e:
        print(f"❌ JSON Parse Error: {e} | Raw Snippet: {text[:100]}...")
        return {"error": "Invalid JSON format from LLM", "details": str(e)}

# -----------------------------
# 2. SCRAPE CLEANING UTILS
# -----------------------------
def clean_scraped_text(text: str) -> str:
    """
    Cleans text scraped from Chrome browser tabs or PDFs.
    Removes artifacts common in LinkedIn/Naukri profiles and PDF renders.
    """
    if not text:
        return ""
    
    # 1. Remove HTML tags (in case of tab innerHTML scrapes)
    text = re.sub(r'<[^>]*>', ' ', text)
    
    # 2. Fix: Remove literal backslashes safely (escaped for Regex)
    text = re.sub(r'\\', '', text)
    
    # 3. Remove common scraping artifacts like or [1]
    # We escape the brackets \[ \] so regex treats them as literal characters
    text = re.sub(r'\\', '', text, flags=re.IGNORECASE)
    text = re.sub(r'\[\d+\]', '', text)
    
    # 4. Remove "Page X of Y" markers
    text = re.sub(r'Page\s*\d+\s*(of\s*\d+)?', '', text, flags=re.IGNORECASE)
    
    # 5. Strip non-ASCII and special symbols (emojis, icons)
    text = re.sub(r"[^\x20-\x7E\n\t]+", " ", text)
    
    # 6. Collapse multiple newlines/spaces for token efficiency
    text = re.sub(r'\n\s*\n', '\n', text)
    text = re.sub(r'[ \t]+', ' ', text)
    
    return text.strip()

# -----------------------------
# 3. EXPERIENCE CALCULATION
# -----------------------------
def parse_date_string(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    
    date_str = str(date_str).lower().strip()
    
    # Handle common "ongoing" keywords
    current_keywords = ["present", "current", "now", "till", "active", "today", "working"]
    if any(k in date_str for k in current_keywords):
        return datetime.now()

    # Normalize separators for parsing
    date_str = re.sub(r"[-/.,]", " ", date_str).strip()
    
    # Standard format attempts
    formats = ["%b %Y", "%B %Y", "%m %Y", "%Y", "%b %y", "%m %y"]
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    return None

def calculate_total_experience_years(experience_list: List[Dict]) -> float:
    """Calculates non-overlapping duration of work history."""
    if not experience_list or not isinstance(experience_list, list):
        return 0.0
    
    intervals = []
    for job in experience_list:
        start = parse_date_string(job.get("start_date"))
        end_raw = job.get("end_date")
        end = parse_date_string(end_raw) if end_raw else datetime.now()
        
        if start and end and start <= end:
            intervals.append((start, end))
    
    if not intervals:
        return 0.0
    
    # Merge Algorithm to handle overlapping roles/projects
    intervals.sort()
    merged_duration_days = 0
    curr_start, curr_end = intervals[0]

    for next_start, next_end in intervals[1:]:
        if next_start <= curr_end:
            curr_end = max(curr_end, next_end)
        else:
            merged_duration_days += (curr_end - curr_start).days
            curr_start, curr_end = next_start, next_end
    
    merged_duration_days += (curr_end - curr_start).days
    return round(merged_duration_days / 365.25, 1)

# -----------------------------
# 4. PDF EXTRACTION ENGINES
# -----------------------------
async def extract_text_from_pdf_bytes(file_bytes: bytes, filename: str = "document") -> str:
    """
    Dual-engine extraction for uploaded Master JDs.
    """
    if not file_bytes:
        return ""

    print(f"📄 Extracting PDF: {filename}") 
    stream = io.BytesIO(file_bytes)
    text = ""
    
    # Engine 1: pdfplumber (Layout preservation)
    try:
        with pdfplumber.open(stream) as pdf:
            text = "\n".join([page.extract_text(layout=True) or "" for page in pdf.pages])
    except Exception as e:
        print(f"⚠️ pdfplumber Engine Failed: {e}")

    # Engine 2: Fallback to PyMuPDF for scanned/complex layers
    if not text.strip() or len(text) < 150:
        try:
            doc = fitz.open(stream=file_bytes, filetype="pdf")
            text = "\n".join([p.get_text() for p in doc])
            doc.close()
        except Exception as e:
            print(f"⚠️ PyMuPDF Fallback Failed: {e}")

    return clean_scraped_text(text)

# -----------------------------
# 5. ASYNC LLM PARSING WRAPPERS
# -----------------------------
async def parse_jd(text: str) -> Dict[str, Any]:
    """Parses Master JD text into structured JSON."""
    from core.prompts import JD_PROMPT
    if not text:
        return {"error": "No JD text provided"}
    
    cleaned_jd = clean_scraped_text(text)
    prompt = JD_PROMPT.replace("{text}", cleaned_jd)
    
    response = await call_llm(prompt)
    return safe_json_parse(response)

async def parse_resume(text: str) -> Dict[str, Any]:
    """Parses scraped tab text/PDF into candidate metadata."""
    from core.prompts import RESUME_PROMPT
    if not text:
        return {"error": "No resume text provided"}
    
    # Clean artifacts from tab scrape
    cleaned_resume = clean_scraped_text(text)
    prompt = RESUME_PROMPT.replace("{text}", cleaned_resume)
    
    response = await call_llm(prompt)
    data = safe_json_parse(response)

    # Experience Sync: Ensure metadata reflects calculated duration
    if isinstance(data, dict) and "experience" in data:
        data["total_years_experience"] = calculate_total_experience_years(data["experience"])
        print(f"📊 Experience Sync: {data['total_years_experience']} yrs calculated.")
    
    return data