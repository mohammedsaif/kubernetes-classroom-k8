import time
import redis

cache = redis.Redis.from_url('redis://redis.cache.svc.cluster.local:6379/0')
while True:
    try:
        cache.incr('worker_heartbeats')
        print('Worker heartbeat saved to Redis', flush=True)
    except redis.RedisError as exc:
        print('Redis not ready:', exc, flush=True)
    time.sleep(10)
