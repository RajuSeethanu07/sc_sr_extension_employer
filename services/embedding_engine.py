import os
import asyncio
import logging
import numpy as np
from openai import AsyncOpenAI
from dotenv import load_dotenv
from functools import lru_cache

load_dotenv()

# -----------------------------
# CONFIG & LIMITS
# -----------------------------
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
# 1536 is default for 'small'; reducing to 768 or 1024 saves DB space 
# with negligible impact on ATS matching accuracy.
EMBEDDING_DIMENSIONS = 1536 
BATCH_SIZE = 100
MAX_CONCURRENT_REQUESTS = 5 

logger = logging.getLogger("EMBEDDING")

# Initialize Async client
client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# Semaphore to prevent hitting Rate Limits (TPM/RPM)
sem = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)

@lru_cache(maxsize=1024)
def _clean_text(text: str) -> str:
    """Standardized cleaning to ensure cache hits."""
    if not text: return ""
    return str(text).lower().strip()

# -----------------------------
# 1. SINGLE EMBEDDING
# -----------------------------
async def get_embedding(text: str):
    """Fetches a single vector with rate-limit protection and dimensions control."""
    cleaned = _clean_text(text)
    if not cleaned:
        return None

    async with sem:
        try:
            # We explicitly pass dimensions to keep DB schema consistent
            response = await client.embeddings.create(
                input=[cleaned],
                model=EMBEDDING_MODEL,
                dimensions=EMBEDDING_DIMENSIONS
            )
            return response.data[0].embedding
        except Exception as e:
            logger.error(f"❌ Embedding API Error: {e}")
            return None

# -----------------------------
# 2. BATCH EMBEDDINGS (THE "POWERHOUSE")
# -----------------------------
async def get_embeddings_batch(texts: list):
    """
    Production batcher: 
    - Handles empty strings
    - Manages chunks automatically
    - Preserves original list order
    """
    if not texts:
        return []

    # Map original index to cleaned text
    valid_items = []
    results = [None] * len(texts)
    
    for i, t in enumerate(texts):
        cleaned = _clean_text(t)
        if cleaned:
            valid_items.append((cleaned, i))
    
    if not valid_items:
        return results

    # Split into chunks of BATCH_SIZE
    chunks = [valid_items[i : i + BATCH_SIZE] for i in range(0, len(valid_items), BATCH_SIZE)]

    async def process_chunk(chunk):
        chunk_texts = [item[0] for item in chunk]
        chunk_indices = [item[1] for item in chunk]
        
        async with sem:
            try:
                response = await client.embeddings.create(
                    input=chunk_texts,
                    model=EMBEDDING_MODEL,
                    dimensions=EMBEDDING_DIMENSIONS
                )
                
                # OpenAI returns response.data in the same order as input
                for idx, data_item in enumerate(response.data):
                    original_pos = chunk_indices[idx]
                    results[original_pos] = data_item.embedding
                    
            except Exception as e:
                logger.error(f"❌ Batch Chunk Error: {e}")

    # Run all chunks concurrently (respecting the semaphore)
    await asyncio.gather(*(process_chunk(c) for c in chunks))
    
    return results

# -----------------------------
# 3. FAST SIMILARITY (NUMPY OPTIMIZED)
# -----------------------------
def calculate_cosine_similarity(vec1, vec2):
    """
    High-performance cosine similarity calculation.
    Used for local semantic verification before DB writes.
    """
    if vec1 is None or vec2 is None:
        return 0.0
    
    try:
        # Use float32 for speed/memory efficiency
        v1 = np.array(vec1, dtype=np.float32)
        v2 = np.array(vec2, dtype=np.float32)
        
        # Flatten in case of nested arrays
        v1 = v1.flatten()
        v2 = v2.flatten()
        
        dot_product = np.dot(v1, v2)
        norm_v1 = np.linalg.norm(v1)
        norm_v2 = np.linalg.norm(v2)
        
        # 1e-9 avoids division by zero errors
        similarity = dot_product / (norm_v1 * norm_v2 + 1e-9)
        return float(np.clip(similarity, -1.0, 1.0))
    except Exception as e:
        logger.error(f"❌ Similarity Calculation Error: {e}")
        return 0.0