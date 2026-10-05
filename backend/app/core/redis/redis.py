import os

import redis.asyncio as aioredis
import redis as syncredis

from ..config import settings

async_redis_client: aioredis.Redis = None

async def get_async_redis() -> aioredis.Redis: 
    global async_redis_client
    if async_redis_client is None: 
        async_redis_client = aioredis.from_url(
            settings.redis_url,
            max_connections=settings.redis_max_connections,
            decode_responses=True, 
        )
        
    return async_redis_client

async def close_async_redis():
    global async_redis_client
    if async_redis_client: 
        await async_redis_client.close()
        async_redis_client = None

sync_redis_client: syncredis.Redis = None

def get_sync_redis() -> syncredis.Redis:
    """
    Get senc Redis client (for celery)
    """
    global sync_redis_client
    if sync_redis_client is None: 
        sync_redis_client = syncredis.from_url(
            os.getenv("REDIS_URL", settings.redis_url),
            decode_responses=True,
            max_connections=settings.redis_max_connections,
        )
    return sync_redis_client

def close_sync_redis(): 
    global sync_redis_client
    if sync_redis_client: 
        sync_redis_client.close()
        sync_redis_client = None
