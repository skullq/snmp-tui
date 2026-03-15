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
            interfaces = []
            num_interfaces = random.randint(4, 8)
            for j in range(1, num_interfaces + 1):
                if_status = "UP" if random.random() > 0.1 else "DOWN"
                interfaces.append({
                    "name": f"Eth1/{j}",
                    "description": f"Port-for-vlan-{10+j}",
                    "status": if_status
                })
            self.devices.append({
                "id": i,
                "hostname": f"Core-Nexus-{i:03d}",
                "ip": f"10.0.0.{i}",
                "vendor": "Cisco",
                "status": status,
                "cpu": random.randint(10, 80),
                "mem": random.randint(20, 90),
                "interfaces": interfaces
            })
        
        # SNMP 누적 Octet 카운터 상태 (이전 상태 저장용)
        self.state = {
            (d["hostname"], interface["name"]): {
                "in_octets": random.randint(1000000, 5000000),
                "out_octets": random.randint(1000000, 5000000),
                "timestamp": time.time()
            } for d in self.devices for interface in d["interfaces"]
        }

    async def start_collection(self):
        print(f"[*] Collector Started: Monitoring {self.num_devices} simulated devices...")
        while True:
            start_time = time.time()
            dashboard_metrics = []
            
            for d in self.devices:
                host = d["hostname"]
                curr_time = time.time()
                
                device_interfaces_payload = []
                total_in_bps = 0.0
                total_out_bps = 0.0
                
                # Graceful Degradation (Device Level)
                if d["status"] == "DOWN":
                    for interface in d["interfaces"]:
                        device_interfaces_payload.append({
                            "name": interface["name"],
                            "description": interface["description"],
                            "status": "DOWN",
                            "metrics": {"in_bps": 0.0, "out_bps": 0.0}
                        })
                else:
                    for interface in d["interfaces"]:
                        state_key = (host, interface["name"])
                        prev = self.state[state_key]
                        
                        # Graceful Degradation (Interface Level)
                        if interface["status"] == "DOWN":
                            in_bps, out_bps = 0.0, 0.0
                        else:
                            # 무작위 트래픽 증분
                            in_inc = random.randint(10_000_000, 100_000_000)
                            out_inc = random.randint(10_000_000, 100_000_000)
                            
                            curr_in_octets = prev["in_octets"] + in_inc
                            curr_out_octets = prev["out_octets"] + out_inc
                            
                            in_bps = calculate_bps(prev["in_octets"], curr_in_octets, prev["timestamp"], curr_time)
                            out_bps = calculate_bps(prev["out_octets"], curr_out_octets, prev["timestamp"], curr_time)
                            
                            # 상태 업데이트
                            self.state[state_key] = {"in_octets": curr_in_octets, "out_octets": curr_out_octets, "timestamp": curr_time}
                        
                        # PPS Simulation (Approx. assuming avg packet size 500-1000 bytes)
                        # 1 bps approx 0.000125 pps (very rough, just for visualization)
                        in_pps = in_bps / random.randint(4000, 8000)
                        out_pps = out_bps / random.randint(4000, 8000)

                        # [Future SNMP Implementation]
                        # OID references for future expansion:
                        # ifInErrors: .1.3.6.1.2.1.2.2.1.14
                        # ifInMulticastPkts: .1.3.6.1.2.1.31.1.1.1.2
                        # ifInBroadcastPkts: .1.3.6.1.2.1.31.1.1.1.3
                        # lldpRemSysName: .1.0.8802.1.1.2.1.4.1.1.9
                        # lldpRemPortId: .1.0.8802.1.1.2.1.4.1.1.7
                        
                        # Simulating extended metrics for Detail View
                        ext_metrics = {
                            "peak_bps": max(in_bps, out_bps) * random.uniform(1.1, 1.5),
                            "errors": 0 if random.random() > 0.95 else random.randint(1, 50),
                            "in_pps": in_pps,
                            "out_pps": out_pps,
                            "multicast_pps": in_pps * 0.05, # Assume 5% mcast
                            "broadcast_pps": in_pps * 0.01, # Assume 1% bcast
                            "neighbor": "Spine-01" if "Uplink" in interface["description"] else "Access-SW",
                            "neighbor_port": "Eth1/48",
                            "vlans": "10, 20, 30, 100-200"
                        }
                        device_interfaces_payload.append({
                            "name": interface["name"],
                            "description": interface["description"],
                            "status": interface["status"],
                            "metrics": {"in_bps": in_bps, "out_bps": out_bps},
                            "extended": ext_metrics
                        })
                        total_in_bps += in_bps
                        total_out_bps += out_bps
                
                dashboard_metrics.append({"labels": d, "metrics": {"in_bps": total_in_bps, "out_bps": total_out_bps}})
                detail_payload = {"labels": d, "interfaces": device_interfaces_payload}
                
                # 1. 개별 장비 채널로 Publish (Drill-down 화면용)
                await self.redis_bus.publish(f"device:{host}:traffic", detail_payload)
            
            # 2. 글로벌 대시보드 채널로 전체 스냅샷 Publish
            await self.redis_bus.publish("telemetry:dashboard", {"devices": dashboard_metrics})
            
            elapsed = time.time() - start_time
            await asyncio.sleep(max(0, self.poll_interval - elapsed))

if __name__ == "__main__":
    collector = MockSNMPCollector()
    asyncio.run(collector.start_collection())