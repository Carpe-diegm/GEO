import redis
import hashlib

class IdempotencyGuard:

    def __init__(self, redis_client):
        self.redis = redis_client

    def is_duplicate(self, intent_id):
        key = f"exec:{intent_id}"
        if self.redis.exists(key):
            return True
        self.redis.set(key, 1, ex=60)
        return False
