import asyncio
import logging
from typing import Dict, Any

# Internal Service Imports
from services.parser import parse_jd, parse_resume
from services.experience_engine import calculate_tech_experience
from services.skill_matcher import match_skills
from services.scoring_engine import build_output
from services.embedding_engine import get_embedding
from core.database import get_cached_jd, get_cached_resume, get_match_cache

# Set up structured logging for deep debugging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("ORCHESTRATOR")


class RecruitmentOrchestrator:
    """
    The Central Brain: Coordinates parsing, matching, and scoring logic.
    Optimized for the Employer-Side workflow where the JD is often cached 
    and the Resume is scraped from a live browser tab.
    """

    @staticmethod
    async def process_candidate(jd_text: str, resume_text: str) -> Dict[str, Any]:

        # --- STAGE 0: INITIAL VALIDATION ---
        if not jd_text or not resume_text:
            logger.error("Orchestrator received empty input strings.")
            return {"error": "Missing input: Both JD and Resume text are required.", "overall_score": 0}

        try:
            # --- STAGE 1: GLOBAL MATCH CACHE ---
            # Check if this specific JD-Resume combination has already been matched.
            # This saves massive LLM costs when an employer re-views the same tab.
            existing_match = await get_match_cache(jd_text, resume_text)

            if existing_match:
                logger.info("🎯 GLOBAL CACHE HIT: Reusing previous match results.")

                if "overall_score" not in existing_match:
                    try:
                        scoring_path = existing_match.get('data', {}).get('finalScores', {}).get('snsScoringResult', {})
                        score = scoring_path.get('resumeMatch', {}).get('OverallScore', 0)
                        existing_match["overall_score"] = round(float(score), 1)
                    except Exception:
                        existing_match["overall_score"] = 0

                return existing_match

            # --- STAGE 2: COMPONENT CACHE ---
            # For employers, the JD Cache is the "Master". 
            # We hit this almost 100% of the time after the first candidate.
            logger.info("🔍 Checking component caches...")

            jd_cache, resume_cache = await asyncio.gather(
                get_cached_jd(jd_text),         # ✅ Pass RAW TEXT for hashing
                get_cached_resume(resume_text)   # ✅ Pass RAW TEXT for hashing
            )

            jd_json, jd_vector = None, None
            resume_json, resume_vector = None, None

            # --- STAGE 3: JD PROCESSING (The Master JD) ---
            if jd_cache:
                temp = jd_cache.get("parsed_data")
                if temp:
                    logger.info("♻️ JD Cache Hit: Reusing Employer JD requirements.")
                    jd_json = temp
                    jd_vector = jd_cache.get("embedding")

            if not jd_json:
                logger.info("🧠 JD Cache Miss: Parsing new Master JD...")
                jd_json, jd_vector = await asyncio.gather(
                    parse_jd(jd_text),
                    get_embedding(jd_text)
                )

            # --- STAGE 4: RESUME PROCESSING (The Scraped Tab) ---
            if resume_cache:
                temp = resume_cache.get("parsed_data") or resume_cache.get("metadata")
                if temp:
                    logger.info("♻️ Resume Cache Hit: Reusing candidate profile.")
                    resume_json = temp
                    resume_vector = resume_cache.get("embedding")

            if not resume_json:
                logger.info("🧠 Resume Cache Miss: Parsing newly scraped resume tab...")
                resume_json, resume_vector = await asyncio.gather(
                    parse_resume(resume_text),
                    get_embedding(resume_text)
                )

            # --- STAGE 5: VALIDATION ---
            if not jd_json or "error" in jd_json:
                logger.error(f"JD parsing failed: {jd_json.get('error') if jd_json else 'Unknown'}")
                return {"error": "Job Description parsing failed", "overall_score": 0}

            if not resume_json or "error" in resume_json:
                logger.error(f"Resume parsing failed: {resume_json.get('error') if resume_json else 'Unknown'}")
                return {"error": "Resume parsing failed", "overall_score": 0}

            # --- STAGE 6: ANALYSIS (THE DEEP SCAN) ---
            candidate_name = resume_json.get('name', 'Candidate')
            logger.info(f"📊 Starting Deep Scan for: {candidate_name}")

            # 1. Aggregate Work Experience Narrative
            work_context = " ".join([
                f"{exp.get('designation', exp.get('role', ''))}: {exp.get('description', '')}"
                for exp in resume_json.get('experience', [])
            ])

            # 2. Aggregate Projects Narrative
            project_context = " ".join([
                f"Project {p.get('title', '')}: {p.get('description', '')}"
                for p in resume_json.get('projects', [])
            ])

            # 3. Aggregate Certifications Narrative
            cert_context = ", ".join([
                str(c.get('name', c)) for c in resume_json.get('certifications', [])
            ])

            # 4. Final Deep Scan Narrative
            # This block is what the 3-Layer Matcher uses to find "hidden" skills
            # like 'Routing' inside a project description.
            deep_scan_narrative = (
                f"WORK HISTORY: {work_context} | "
                f"PROJECTS: {project_context} | "
                f"CERTIFICATIONS: {cert_context}"
            )

            rich_resume_context = {
                "explicit_skills": resume_json.get('skills', []),
                "full_work_context": deep_scan_narrative,
                "raw_json": resume_json
            }

            # --- STAGE 7: PARALLEL MATCHING ---
            # match_skills uses Keyword -> Embedding -> LLM Semantic logic
            skills_result, exp_result = await asyncio.gather(
                match_skills(jd_json, rich_resume_context),
                calculate_tech_experience(resume_json)
            )

            # Sync experience metadata
            if isinstance(exp_result, dict):
                resume_json["total_years_experience"] = exp_result.get("total_years", 0)

            # Build final report using scoring_engine
            final_report = build_output(
                jd=jd_json,
                resume=resume_json,
                skills_result=skills_result,
                exp_result=exp_result
            )

            # --- STAGE 8: SCORE EXTRACTION & RESPONSE ---
            try:
                scoring_path = final_report.get('data', {}).get('finalScores', {}).get('snsScoringResult', {})
                raw_score = scoring_path.get('resumeMatch', {}).get('OverallScore', 0)
                overall_score = round(float(raw_score), 1)
            except Exception:
                overall_score = 0

            logger.info(f"✅ Matching Complete: {candidate_name} scored {overall_score}%")

            return {
                "success": True,
                "overall_score": overall_score,
                "candidate_name": candidate_name,
                "data": final_report.get('data', {}),
                "jd_metadata": jd_json,
                "resume_metadata": resume_json,
                "jd_vector": jd_vector,
                "resume_vector": resume_vector
            }

        except Exception as e:
            logger.error(f"🔥 Critical Orchestrator Failure: {str(e)}", exc_info=True)
            return {"error": str(e), "overall_score": 0}