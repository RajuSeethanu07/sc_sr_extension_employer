import os
import logging
import hashlib
import re
from typing import Optional, Any
from motor.motor_asyncio import AsyncIOMotorClient
from datetime import datetime, timezone
from dotenv import load_dotenv

# 🔥 Silence PyMongo logs
logging.getLogger("pymongo").setLevel(logging.CRITICAL)
logging.getLogger("pymongo.pool").setLevel(logging.CRITICAL)
logging.getLogger("pymongo.topology").setLevel(logging.CRITICAL)

load_dotenv()

# -----------------------------
# CONFIG
# -----------------------------
MONGO_URI = os.getenv("MONGODB_URI")
DB_NAME = os.getenv("DB_NAME", "ats_recruiter_db")

JD_COL = os.getenv("JD_COLLECTION", "jd_embeddings")
RESUME_COL = os.getenv("RESUME_COLLECTION", "resume_embeddings")
MATCH_COL = os.getenv("MATCH_COLLECTION", "match_results")

logger = logging.getLogger("DATABASE")


class MongoDB:
    client: Optional[Any] = None
    db: Optional[Any] = None

    @classmethod
    async def connect(cls):
        if cls.client is None:
            try:
                cls.client = AsyncIOMotorClient(
                    MONGO_URI,
                    maxPoolSize=50,
                    minPoolSize=5,
                    retryWrites=True,
                    serverSelectionTimeoutMS=30000,
                    connectTimeoutMS=30000,
                    socketTimeoutMS=30000
                )

                await cls.client.admin.command("ping")
                cls.db = cls.client[DB_NAME]

                # -----------------------------
                # INDEXES
                # -----------------------------
                await cls.db[JD_COL].create_index(
                    "content_hash",
                    unique=True,
                    sparse=True,
                    background=True,
                    name="unique_content_hash_v2"
                )

                await cls.db[RESUME_COL].create_index(
                    "content_hash",
                    unique=True,
                    sparse=True,
                    background=True,
                    name="unique_content_hash_v2"
                )

                # ✅ DO NOT CREATE email index again (already exists)

                # MATCH UNIQUE INDEX
                await cls.db[MATCH_COL].create_index(
                    [("jd_id", 1), ("resume_id", 1)],
                    unique=True,
                    background=True,
                    name="unique_match_pair_v3"
                )

                await cls.db[MATCH_COL].create_index(
                    [("jd_id", 1), ("overall_score", -1)],
                    background=True,
                    name="dashboard_sort_v2"
                )

                logger.info(f"✅ MongoDB Connected: {DB_NAME}")

            except Exception as e:
                logger.error(f"❌ MongoDB Connection Failed: {e}")
                cls.client = None
                cls.db = None

    @classmethod
    async def close(cls):
        if cls.client:
            cls.client.close()
            logger.info("🔌 MongoDB connection closed.")


# -----------------------------
# HASHING (STRONG NORMALIZATION)
# -----------------------------
def get_text_hash(text: str) -> str:
    if not text:
        return ""

    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^a-z0-9 ]", "", text)
    text = text.strip()

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# -----------------------------
# SAFE DB EXECUTOR
# -----------------------------
async def safe_db_operation(operation, *args, **kwargs):
    for attempt in range(2):
        try:
            return await operation(*args, **kwargs)
        except Exception as e:
            logger.warning(f"DB retry {attempt+1}: {e}")
    return None


# -----------------------------
# CACHE: JD
# -----------------------------
async def get_cached_jd(text_content: str):
    if MongoDB.db is None:
        await MongoDB.connect()

    content_hash = get_text_hash(text_content)
    if not content_hash:
        return None

    return await safe_db_operation(
        MongoDB.db[JD_COL].find_one,
        {"content_hash": content_hash}
    )


# -----------------------------
# CACHE: RESUME (EMAIL + HASH)
# -----------------------------
async def get_cached_resume(text_content: str):
    if MongoDB.db is None:
        await MongoDB.connect()

    content_hash = get_text_hash(text_content)
    if not content_hash:
        return None

    # 1️⃣ Try HASH
    result = await safe_db_operation(
        MongoDB.db[RESUME_COL].find_one,
        {"content_hash": content_hash}
    )

    if result:
        return result

    # 2️⃣ EMAIL FALLBACK
    try:
        email_match = re.search(r'[\w\.-]+@[\w\.-]+', text_content)
        if email_match:
            email = email_match.group(0).lower()

            logger.info(f"🔁 Resume hash miss → trying email: {email}")

            result = await safe_db_operation(
                MongoDB.db[RESUME_COL].find_one,
                {"email": email}
            )

            if result:
                logger.info("♻️ Resume Cache Hit via EMAIL")
                return result

    except Exception as e:
        logger.warning(f"Email fallback failed: {e}")

    return None


# -----------------------------
# MATCH CACHE (DISABLED)
# -----------------------------
async def get_match_cache(jd_text: str, resume_text: str):
    return None


# -----------------------------
# SAVE JD
# -----------------------------
async def save_jd_data(jd_json: dict, text_content: str, jd_vector: list = None):
    if MongoDB.db is None:
        await MongoDB.connect()

    content_hash = get_text_hash(text_content)

    title = jd_json.get("job_title", jd_json.get("title", "job"))
    jd_id = f"{re.sub(r'[^a-zA-Z0-9]', '_', title).lower()}_{content_hash[:6]}"

    record = {
        "jd_id": jd_id,
        "content_hash": content_hash,
        "raw_text": text_content,
        "parsed_data": jd_json,
        "updated_at": datetime.now(timezone.utc)
    }

    if jd_vector:
        record["embedding"] = jd_vector

    await safe_db_operation(
        MongoDB.db[JD_COL].update_one,
        {"content_hash": content_hash},
        {"$set": record, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
        upsert=True
    )

    return jd_id


# -----------------------------
# SAVE RESUME (FIXED)
# -----------------------------
async def save_resume_profile(resume_json: dict, text_content: str, resume_vector: list = None):
    if MongoDB.db is None:
        await MongoDB.connect()

    content_hash = get_text_hash(text_content)
    email = resume_json.get("email") or f"anon_{content_hash[:8]}@ats.local"

    record = {
        "email": email,
        "content_hash": content_hash,
        "raw_text": text_content,
        "metadata": resume_json,
        "last_updated": datetime.now(timezone.utc)
    }

    if resume_vector:
        record["embedding"] = resume_vector

    # ✅ FIX: use EMAIL as unique key
    await safe_db_operation(
        MongoDB.db[RESUME_COL].update_one,
        {"email": email},
        {
            "$set": record,
            "$setOnInsert": {"created_at": datetime.now(timezone.utc)}
        },
        upsert=True
    )

    return email


# -----------------------------
# SAVE MATCH RESULT
# -----------------------------
async def save_match_result(jd_id: str, resume_email: str, final_output: dict):
    if MongoDB.db is None:
        await MongoDB.connect()

    try:
        overall_score = final_output.get("overall_score", 0)

        match_record = {
            "jd_id": jd_id,
            "resume_id": resume_email,
            "overall_score": overall_score,
            "full_analysis": final_output,
            "matched_at": datetime.now(timezone.utc)
        }

        await safe_db_operation(
            MongoDB.db[MATCH_COL].update_one,
            {"jd_id": jd_id, "resume_id": resume_email},
            {"$set": match_record},
            upsert=True
        )

    except Exception as e:
        logger.error(f"❌ Match Save Error: {e}")