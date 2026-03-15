import asyncio
import time
import random
import os
from abc import ABC, abstractmethod
from dotenv import load_dotenv
from redis_bus import RedisBus
from utils import calculate_bps

load_dotenv()

class BaseCollector(ABC):
    """추후 gNMI 등 확장을 대비한 추상 클래스"""
    @abstractmethod
    async def start_collection(self):
        pass

class MockSNMPCollector(BaseCollector):
    """100대의 장비를 완벽히 시뮬레이션하는 비동기 데몬"""
    def __init__(self, num_devices: int = 100):
        self.redis_bus = RedisBus(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
        self.num_devices = num_devices
        self.poll_interval = float(os.getenv("POLL_INTERVAL", "1.0"))
        
        # 장비 초기 메타데이터 (Graceful Degradation 테스트를 위해 일부 DOWN 처리)
        self.devices = []
        for i in range(1, self.num_devices + 1):
            status = "UP" if random.random() > 0.02 else "DOWN"
            self.devices.append({
                "id": i,
                "hostname": f"Core-Nexus-{i:03d}",
                "ip": f"10.0.0.{i}",
                "vendor": "Cisco",
                "status": status,
                "cpu": random.randint(10, 80),
                "mem": random.randint(20, 90)
            })
        
        # SNMP 누적 Octet 카운터 상태 (이전 상태 저장용)
        self.state = {
            d["hostname"]: {
                "in_octets": random.randint(1000000, 5000000),
                "out_octets": random.randint(1000000, 5000000),
                "timestamp": time.time()
            } for d in self.devices
        }

    async def start_collection(self):
        print(f"[*] Collector Started: Monitoring {self.num_devices} simulated devices...")
        while True:
            start_time = time.time()
            dashboard_metrics = []
            
            for d in self.devices:
                host = d["hostname"]
                prev = self.state[host]
                curr_time = time.time()
                
                # Graceful Degradation 시뮬레이션
                if d["status"] == "DOWN":
                    in_bps, out_bps = 0.0, 0.0
                else:
                    # 무작위 트래픽 증분 (100MB ~ 1GB per sec equivalent)
                    in_inc = random.randint(10_000_000, 100_000_000)
                    out_inc = random.randint(10_000_000, 100_000_000)
                    
                    curr_in_octets = prev["in_octets"] + in_inc
                    curr_out_octets = prev["out_octets"] + out_inc
                    
                    in_bps = calculate_bps(prev["in_octets"], curr_in_octets, prev["timestamp"], curr_time)
                    out_bps = calculate_bps(prev["out_octets"], curr_out_octets, prev["timestamp"], curr_time)
                    
                    # 상태 업데이트
                    self.state[host] = {"in_octets": curr_in_octets, "out_octets": curr_out_octets, "timestamp": curr_time}
                
                payload = {"labels": d, "metrics": {"in_bps": in_bps, "out_bps": out_bps}}
                dashboard_metrics.append(payload)
                
                # 1. 개별 장비 채널로 Publish (Drill-down 화면용)
                await self.redis_bus.publish(f"device:{host}:traffic", payload)
            
            # 2. 글로벌 대시보드 채널로 전체 스냅샷 Publish
            await self.redis_bus.publish("telemetry:dashboard", {"devices": dashboard_metrics})
            
            elapsed = time.time() - start_time
            await asyncio.sleep(max(0, self.poll_interval - elapsed))

if __name__ == "__main__":
    collector = MockSNMPCollector()
    asyncio.run(collector.start_collection())