import json
import redis.asyncio as redis
import sys
from typing import Callable, Any

class RedisBus:
    """Redis Pub/Sub 연결 관리 클래스"""
    def __init__(self, url: str = "redis://localhost:6379/0"):
        self.url = url
        self.client = redis.from_url(self.url, decode_responses=True)

    async def publish(self, channel: str, message: dict):
        """비동기 채널 발행"""
        payload = json.dumps(message)
        await self.client.publish(channel, payload)

    async def subscribe(self, channel: str, callback: Callable[[dict], Any]):
        """비동기 채널 구독 및 콜백 처리"""
        pubsub = self.client.pubsub()
        await pubsub.subscribe(channel)
        try:
            async for message in pubsub.listen():
                if message["type"] == "message":
                    data = json.loads(message["data"])
                    callback(data)
        except Exception as e:
            print(f"[!] Redis subscription error on channel '{channel}': {e}", file=sys.stderr)
        finally:
            await pubsub.unsubscribe(channel)