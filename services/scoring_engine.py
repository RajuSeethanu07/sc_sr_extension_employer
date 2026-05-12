import re

# -----------------------------
# NORMALIZE (STRICT ALIGNMENT)
# -----------------------------
def normalize(text):
    """
    Standardized normalization to ensure dictionary keys align across all services.
    Retains specialized characters used in tech (C#, C++, .NET).
    """
    text = str(text or "").lower().strip()
    # Keep #, +, . (for C#, C++, .NET)
    text = re.sub(r'[^a-z0-9\s#+.]', ' ', text)
    
    # Refinement: Remove trailing dots from non-tech words to prevent "Java." failing "Java"
    words = text.split()
    cleaned_words = [w.rstrip('.') if len(w) > 3 and w.endswith('.') else w for w in words]
    
    return " ".join(cleaned_words)

# -----------------------------
# CALCULATE WEIGHTED MATCH SCORE 
# -----------------------------
def calculate_weighted_score(requirements, matched_list, debug_map, total_weight):
    """
    Calculates weighted score based on binary match ratio.
    """
    if not requirements or len(requirements) == 0:
        return float(total_weight) # If no reqs exist, don't penalize the candidate

    matched_count = 0
    # Use a set for O(1) optimized lookup
    norm_matched_list = {normalize(m) for m in matched_list}
    norm_debug_keys = {normalize(k) for k in (debug_map.keys() if debug_map else [])}

    for skill in requirements:
        key = normalize(skill)
        
        # Check if skill is in the confirmed list OR exists in the debug map
        if key in norm_matched_list or key in norm_debug_keys:
            matched_count += 1

    # Ratio calculation
    match_ratio = matched_count / len(requirements)
    
    # Scale to the weight
    return round(match_ratio * total_weight, 1)

# -----------------------------
# MAIN BUILD FUNCTION
# -----------------------------
def build_output(jd: dict, resume: dict, skills_result: dict, exp_result: dict):
    """
    Assembles the final structured JSON response for the API.
    """
    # 1. DATA EXTRACTION
    p_req = jd.get("primary_skills") or []
    g_req = jd.get("good_to_have") or []

    primary_data = skills_result.get("primarySkillsMatch", {})
    good_data = skills_result.get("goodToHave", {})

    p_matched = primary_data.get("matchedSkills", []) or []
    g_matched = good_data.get("matchedSkills", []) or []

    p_missing = primary_data.get("missingSkills", []) or []
    g_missing = good_data.get("missingSkills", []) or []

    p_debug = primary_data.get("debug", {}) or {}
    g_debug = good_data.get("debug", {}) or {}

    # 2. SCORING LOGIC
    # Primary Skills: 55 Points
    primary_score = calculate_weighted_score(p_req, p_matched, p_debug, 55)
    
    # Good to Have: 20 Points
    good_score = calculate_weighted_score(g_req, g_matched, g_debug, 20)

    # Experience: 20 Points
    req_min = jd.get("experience_min_years") or 0
    cand_exp = float(exp_result.get("total_years") or exp_result.get("tech_experience_years") or 0.0)
    
    # Meets min req = full 20 pts (Using epsilon +0.01 for float precision safety)
    exp_score = 20.0 if (cand_exp + 0.01) >= req_min else 0.0

    # Location: 5 Points
    loc_jd_raw = jd.get("location", "")
    loc_res_raw = resume.get("location", "")
    
    loc_jd = normalize(loc_jd_raw)
    loc_res = normalize(loc_res_raw)
    
    loc_matched = False
    # If JD is remote or unspecified, give points
    if not loc_jd or any(x in loc_jd for x in ["remote", "any", "unspecified"]):
        loc_matched = True
    elif loc_res:
        # Check for partial match (e.g. "San Francisco" in "San Francisco, CA")
        loc_matched = loc_res in loc_jd or loc_jd in loc_res
    
    location_score = 5.0 if loc_matched else 0.0

    # 3. TOTAL SCORE
    overall_score = round(primary_score + good_score + exp_score + location_score, 1)

    # 4. EXPERIENCE STRING FORMATTING
    req_exp_str = f"{req_min}+ years"
    
    c_years = int(cand_exp)
    # Correctly round months to avoid "12 months" (should roll into a year)
    c_months = int(round((cand_exp - c_years) * 12))
    if c_months >= 12:
        c_years += 1
        c_months = 0
    
    y_s = "year" if c_years == 1 else "years"
    m_s = "month" if c_months == 1 else "months"
    
    if c_years == 0 and c_months == 0:
        cand_exp_str = "0 months"
    else:
        parts = []
        if c_years > 0: parts.append(f"{c_years} {y_s}")
        if c_months > 0: parts.append(f"{c_months} {m_s}")
        cand_exp_str = " ".join(parts)

    # 5. ASSEMBLE JSON
    return {
        "message": "Resume processed successfully",
        "overall_score": overall_score,  # CRITICAL: Added for Chrome Extension root access
        "data": {
            "finalScores": {
                "snsScoringResult": {
                    "resumeMatch": {
                        "OverallScore": overall_score,
                        "scoreOutOf": 100
                    },
                    "scoreBreakdown": {
                        "primarySkillsMatch": {
                            "score": primary_score,
                            "weight": 55,
                            "matchedSkills": p_matched,
                            "missingSkills": p_missing,
                            "explanation": f"Matched {len(p_matched)}/{len(p_req)} primary skills.",
                            "requirements": p_req
                        },
                        "goodToHave": {
                            "score": good_score,
                            "weight": 20,
                            "matchedSkills": g_matched,
                            "missingSkills": g_missing,
                            "explanation": f"Matched {len(g_matched)}/{len(g_req)} good-to-have skills.",
                            "requirements": g_req
                        },
                        "experienceMatch": {
                            "score": exp_score,
                            "weight": 20,
                            "requiredExperience": req_exp_str,
                            "candidateExperience": cand_exp_str,
                            "explanation": f"Candidate has {cand_exp_str} ({'Meets' if exp_score > 0 else 'Does not meet'} {req_min}yr req)."
                        },
                        "locationMatch": {
                            "score": location_score,
                            "weight": 5,
                            "jobLocationRequirement": loc_jd_raw or "Remote/Any",
                            "candidateLocation": loc_res_raw or "Not specified",
                            "matched": loc_matched
                        }
                    }
                }
            }
        }
    }