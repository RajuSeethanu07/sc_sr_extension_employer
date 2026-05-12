import json
import os
import re
import asyncio
import logging
from openai import AsyncOpenAI
from dotenv import load_dotenv

# Import prompts from your core folder
from core.prompts import (
    JD_PROMPT,
    RESUME_PROMPT,
    CLASSIFY_PROMPT,
    SKILL_MAPPER_PROMPT
)

load_dotenv()

logger = logging.getLogger("LLM_SERVICE")

# Initialize Async client
client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# -----------------------------
# CONFIG
# -----------------------------
# Updated to 0.45 per strict user command
DYNAMIC_INFERENCE_FLOOR = float(os.getenv("DYNAMIC_INFERENCE_FLOOR", 0.45))
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o")
MAX_RETRIES = 2

# -----------------------------
# 1. ASYNC LLM CALL (PRODUCTION READY)
# -----------------------------
async def call_llm(prompt: str, use_json: bool = True) -> str:
    """
    Production async caller with automated retries and JSON enforcement.
    """
    for attempt in range(MAX_RETRIES + 1):
        try:
            extra_args = {}
            
            if use_json or "JSON" in prompt.upper():
                extra_args["response_format"] = {"type": "json_object"}

            res = await client.chat.completions.create(
                model=LLM_MODEL,
                messages=[
                    {
                        "role": "system", 
                        "content": "You are a professional recruitment AI specialized in ATS logic and semantic matching. Always provide high-precision output in structured JSON format."
                    },
                    {"role": "user", "content": prompt}
                ],
                temperature=0,
                **extra_args
            )

            return (res.choices[0].message.content or "").strip()

        except Exception as e:
            logger.warning(f"⚠️ OpenAI API Error (Attempt {attempt + 1}): {e}")
            if attempt < MAX_RETRIES:
                # Exponential backoff
                await asyncio.sleep(1 * (attempt + 1)) 
    
    return ""

# -----------------------------
# 2. SAFE JSON PARSER
# -----------------------------
def safe_json_parse(text: str):
    if not text:
        return {"error": "empty_response"}

    try:
        return json.loads(text)
    except Exception:
        try:
            # Robust cleaning of markdown code blocks
            clean_text = re.sub(r'```json\s*|\s*```', '', text).strip()
            # Find the actual JSON boundaries
            start = clean_text.find('{')
            end = clean_text.rfind('}')
            if start != -1 and end != -1:
                return json.loads(clean_text[start:end + 1])
            return json.loads(clean_text)
        except Exception as e:
            logger.error(f"❌ JSON Parse Critical Failure: {str(e)}")
            return {"error": "invalid_json_format", "raw_snippet": text[:100]}

# -----------------------------
# 3. CORE PARSERS
# -----------------------------
async def parse_jd(text: str):
    if not text: return {"error": "No text provided"}

    prompt = JD_PROMPT.replace("{text}", text)
    response = await call_llm(prompt)
    return safe_json_parse(response)

async def parse_resume(text: str):
    if not text: return {"error": "No text provided"}

    prompt = RESUME_PROMPT.replace("{text}", text)
    response = await call_llm(prompt)
    return safe_json_parse(response)

# -----------------------------
# 4. CLASSIFIER & MATCHER
# -----------------------------
async def classify_job_type(role_name: str, description: str) -> str:
    prompt = CLASSIFY_PROMPT.replace("{role_name}", role_name).replace("{description}", description)
    
    response = await call_llm(prompt, use_json=False)
    result = response.upper().strip()

    return "TECH" if "TECH" in result and "NON-TECH" not in result else "NON-TECH"

async def get_semantic_matches(jd_requirements: list, candidate_skills: list):
    """
    Filters matches based on the DYNAMIC_INFERENCE_FLOOR (0.45) for high precision.
    """
    if not jd_requirements or not candidate_skills:
        return {"matches": [], "total_matches": 0}

    prompt = SKILL_MAPPER_PROMPT.replace(
        "{jd_requirements}", json.dumps(jd_requirements)
    ).replace(
        "{candidate_skills}", json.dumps(candidate_skills)
    )

    response = await call_llm(prompt)
    parsed = safe_json_parse(response)
    
    matches = parsed.get("matches", [])
    filtered_matches = []

    for m in matches:
        try:
            # Score must meet or exceed the 0.45 threshold to be valid
            score = float(m.get("score", 0))
            if score >= DYNAMIC_INFERENCE_FLOOR:
                filtered_matches.append(m)
        except (ValueError, TypeError):
            continue

    return {
        "matches": filtered_matches,
        "total_matches": len(filtered_matches)
    }