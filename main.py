import uvicorn
import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware

# Internal Imports
from core.database import MongoDB, save_jd_data, save_resume_profile, save_match_result
from services.orchestrator import RecruitmentOrchestrator
from services.parser import extract_text_from_pdf_bytes, clean_scraped_text

# -----------------------------
# LOGGING SETUP
# -----------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("MAIN_EMPLOYER_API")

# -----------------------------
# LIFECYCLE MANAGEMENT
# -----------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await MongoDB.connect()
        logger.info("✅ Employer DB connected. Ready to screen candidates.")
    except Exception as e:
        logger.error(f"❌ Database connection failed: {e}")
    
    yield 
    
    await MongoDB.close()
    logger.info("🔌 Database connection closed.")

# -----------------------------
# APP INITIALIZATION
# -----------------------------
app = FastAPI(
    title="Employer AI Recruitment - Enterprise Edition", 
    description="Hybrid handling of Scraped Text and Binary PDF Uploads",
    version="6.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# -----------------------------
# ENDPOINT 1: MASTER JD UPLOAD
# -----------------------------
@app.post("/upload-jd")
async def upload_master_jd(file: UploadFile = File(...)):
    """
    Employers use this to set the anchor Job Description.
    """
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="JD must be a PDF file.")

    try:
        jd_bytes = await file.read()
        jd_text = await extract_text_from_pdf_bytes(jd_bytes, file.filename)
        
        if not jd_text:
            raise HTTPException(status_code=400, detail="Could not extract text from JD PDF.")

        from services.parser import parse_jd
        from services.embedding_engine import get_embedding
        
        jd_json, jd_vector = await asyncio.gather(
            parse_jd(jd_text),
            get_embedding(jd_text)
        )

        jd_id = await save_jd_data(
            jd_json=jd_json,
            text_content=jd_text,
            jd_vector=jd_vector
        )

        return {
            "success": True,
            "jd_id": str(jd_id),
            "filename": file.filename,
            "text_content": jd_text,  
            "message": "Master JD processed and cached."
        }
    except Exception as e:
        logger.error(f"JD Upload Failed: {e}")
        raise HTTPException(status_code=500, detail="Internal processing error.")

# -----------------------------
# ENDPOINT 2: UNIVERSAL CANDIDATE ANALYSIS
# -----------------------------
@app.post("/analyze")
async def analyze_candidate(
    jd_text: str = Form(...),  
    resume_text: Optional[str] = Form(None), # From LinkedIn/Naukri DOM scrape
    resume_file: Optional[UploadFile] = File(None) # From Browser PDF Binary Fetch
):
    """
    Hybrid Endpoint: Processes candidate profiles from either scraped text OR raw file bytes.
    """
    try:
        final_resume_text = ""

        # 1. PROCESS BINARY PDF (Priority)
        if resume_file:
            logger.info(f"📁 Processing Binary Upload: {resume_file.filename}")
            pdf_bytes = await resume_file.read()
            # High-fidelity extraction directly from the file bytes
            final_resume_text = await extract_text_from_pdf_bytes(pdf_bytes, resume_file.filename)
        
        # 2. PROCESS SCRAPED DOM TEXT
        elif resume_text:
            logger.info("📄 Processing Scraped Web Text")
            final_resume_text = clean_scraped_text(resume_text)

        # Validation
        if not final_resume_text or len(final_resume_text.strip()) < 50:
            raise HTTPException(status_code=400, detail="Could not extract sufficient text from candidate profile.")

        # 3. AI ORCHESTRATION
        logger.info("🚀 AI Orchestration: Analyzing candidate against JD")
        report = await RecruitmentOrchestrator.process_candidate(jd_text, final_resume_text)

        if "error" in report:
            raise HTTPException(status_code=500, detail=report["error"])

        # 4. DATABASE PERSISTENCE
        try:
            jd_id = await save_jd_data(
                jd_json=report.get("jd_metadata", {}), 
                text_content=jd_text, 
                jd_vector=report.get("jd_vector")
            )
            
            email = await save_resume_profile(
                resume_json=report.get("resume_metadata", {}), 
                text_content=final_resume_text, 
                resume_vector=report.get("resume_vector")
            )
            
            if jd_id and email:
                await save_match_result(jd_id, email, report)
                report["jd_id"] = str(jd_id)
                logger.info(f"💾 Results saved for: {email}")

        except Exception as db_err:
            logger.warning(f"Persistence warning: {db_err}")

        # 5. PREPARE RESPONSE (Clean metadata for speed)
        report.pop("jd_vector", None)
        report.pop("resume_vector", None)
        report.pop("jd_metadata", None) 
        report.pop("resume_metadata", None)

        return {
            "success": True, 
            "overall_score": report.get("overall_score", 0),
            "candidate_name": report.get("candidate_name", "Candidate"),
            "data": report 
        }

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Critical Failure: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="System error during screening.")

@app.get("/health")
async def health_check():
    return {"status": "online", "mode": "enterprise_screening"}

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)