import re
import asyncio
import logging
import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from services.llm_service import get_semantic_matches
from services.embedding_engine import get_embeddings_batch

logger = logging.getLogger("skill_matcher")

# -----------------------------
# CONFIG (Tuned for Employer-Side Rigor)
# -----------------------------
EMBEDDING_THRESHOLD = 0.72     # Slightly stricter for technical accuracy
LLM_VALIDATION_FLOOR = 0.35    
DYNAMIC_INFERENCE_FLOOR = 0.45 # Threshold for "implied" skills from projects

# -----------------------------
# UTILS
# -----------------------------
embedding_cache = {}

def normalize(text):
    text = str(text or "").lower().strip()
    # Support for C++, C#, .NET, etc.
    text = re.sub(r'[^a-z0-9\s#+.]', ' ', text)
    return " ".join(text.split())

def keyword_match(jd_skill, cand_skill):
    jd, cand = normalize(jd_skill), normalize(cand_skill)
    if not jd or not cand: return False
    if jd == cand: return True
    
    jd_tokens = set(jd.split())
    cand_tokens = set(cand.split())
    
    # Check for direct subset (e.g., "Python" matches "Python Programming")
    return jd_tokens.issubset(cand_tokens)

# -----------------------------
# EMBEDDING MANAGEMENT
# -----------------------------
async def build_embedding_cache(all_skills):
    """Prefetch vectors in batch to minimize API overhead."""
    unique_skills = list(set(normalize(s) for s in all_skills if s))
    to_fetch = [s for s in unique_skills if s not in embedding_cache]
    
    if not to_fetch: return
    try:
        vectors = await get_embeddings_batch(to_fetch)
        for skill, vec in zip(to_fetch, vectors):
            if vec is not None:
                # Store as reshaped numpy array for fast cosine math
                embedding_cache[skill] = np.array(vec).reshape(1, -1)
    except Exception as e:
        logger.error(f"❌ Embedding Cache Error: {e}")

def get_cached_embedding(skill):
    return embedding_cache.get(normalize(skill))

# -----------------------------
# LLM SEMANTIC MAPPING
# -----------------------------
async def get_llm_match_map(jd_list, candidate_context):
    """
    Sends JD requirements and the Deep Scan narrative to the LLM.
    Discovers skills hidden in work history or project details.
    """
    if not jd_list or not candidate_context: return {}
    try:
        # candidate_context here contains: "Skills: ... Experience: ... Projects: ..."
        response = await get_semantic_matches(jd_list, candidate_context) or {}
        matches = response.get("matches", []) or []
        
        return {
            normalize(m.get("jd_skill")): {
                "candidate": m.get("candidate_skill"),
                "score": float(m.get("score") or 0.0),
                "reasoning": m.get("reasoning", "")
            }
            for m in matches if m.get("jd_skill")
        }
    except Exception as e:
        logger.error(f"❌ LLM Mapping Error: {e}")
        return {}

# -----------------------------
# CORE EXTRACTION LOGIC
# -----------------------------
async def extract_matches(jd_list, candidate_skills, work_context=""):
    if not jd_list: return {}
    final_map = {}
    
    # Batch process all skills for vector matching
    await build_embedding_cache(list(jd_list) + list(candidate_skills))
    
    # LLM considers the Skills AND the full Deep Scan Narrative
    combined_context = f"Skills List: {', '.join(candidate_skills)}. Full Background: {work_context}"
    llm_map = await get_llm_match_map(jd_list, combined_context)

    for jd_skill in jd_list:
        norm_jd = normalize(jd_skill)
        jd_emb = get_cached_embedding(jd_skill)
        
        # --- LAYER 1: KEYWORD HIT ---
        keyword_hit, matched_keyword_skill = False, None
        for cand in candidate_skills:
            if keyword_match(jd_skill, cand):
                keyword_hit = True
                matched_keyword_skill = cand
                break

        # --- LAYER 2: VECTOR (EMBEDDING) HIT ---
        best_emb_score, best_cand_name = 0.0, None
        if jd_emb is not None:
            for cand in candidate_skills:
                cand_emb = get_cached_embedding(cand)
                if cand_emb is None: continue
                # Calculate semantic distance
                score = float(cosine_similarity(jd_emb, cand_emb)[0][0])
                if score > best_emb_score:
                    best_emb_score, best_cand_name = score, cand
                if best_emb_score >= 0.98: break # Optimization: exit early on near-perfect match

        # --- LAYER 3: LLM VALIDATION ---
        llm_entry = llm_map.get(norm_jd)
        is_llm_validated = False
        llm_cand, llm_score = None, 0.0

        if llm_entry:
            llm_cand = llm_entry.get("candidate")
            llm_score = llm_entry.get("score")
            
            # Use Dynamic Inference Floor to decide if LLM 'found' the skill in the project text
            if llm_score >= DYNAMIC_INFERENCE_FLOOR:
                is_llm_validated = True

        # --- FINAL DECISION ---
        is_matched = (keyword_hit or is_llm_validated or best_emb_score >= EMBEDDING_THRESHOLD)

        if is_matched:
            # Determine display label (Priority: Keyword > LLM > Embedding)
            if keyword_hit: 
                display_match = matched_keyword_skill
            elif is_llm_validated: 
                display_match = llm_cand
            else: 
                display_match = best_cand_name

            final_map[norm_jd] = {
                "jd_skill": jd_skill,
                "matched_with": display_match,
                "embedding_score": round(best_emb_score, 3),
                "llm_score": llm_score,
                "keyword": keyword_hit,
                "llm": is_llm_validated,
                "reasoning": llm_entry.get("reasoning") if (llm_entry and is_llm_validated) else "Semantic similarity detected via vector search."
            }
            
    return final_map

# -----------------------------
# MAIN ENTRY POINT
# -----------------------------
async def match_skills(jd_json, rich_context):
    """
    Handles the Deep Scan input from the Orchestrator.
    Differentiates between Primary and Good-to-Have requirements.
    """
    primary_reqs = jd_json.get("primary_skills") or []
    good_reqs = jd_json.get("good_to_have") or []
    
    # Destructure rich context (Support for Deep Scan Narrative)
    if isinstance(rich_context, dict):
        candidate_skills = rich_context.get("explicit_skills") or []
        work_context = rich_context.get("full_work_context") or ""
    else:
        # Fallback for simpler test cases
        candidate_skills = rich_context or []
        work_context = ""

    # Execute both requirement pools in parallel
    primary_map, good_map = await asyncio.gather(
        extract_matches(primary_reqs, candidate_skills, work_context),
        extract_matches(good_reqs, candidate_skills, work_context)
    )

    # Filter original lists to those that were matched
    p_matched = [s for s in primary_reqs if normalize(s) in primary_map]
    g_matched = [s for s in good_reqs if normalize(s) in good_map]

    return {
        "primarySkillsMatch": {
            "matched_count": len(p_matched),
            "total_count": len(primary_reqs),
            "matchedSkills": p_matched,
            "missingSkills": [s for s in primary_reqs if s not in p_matched],
            "debug": primary_map
        },
        "goodToHave": {
            "matched_count": len(g_matched),
            "total_count": len(good_reqs),
            "matchedSkills": g_matched,
            "missingSkills": [s for s in good_reqs if s not in g_matched],
            "debug": good_map
        }
    }