import asyncio
import time
import os
import argparse
from abc import ABC, abstractmethod
from dotenv import load_dotenv
from redis_bus import RedisBus
from utils import calculate_bps
from pysnmp.hlapi.asyncio import (
    SnmpEngine,
    CommunityData,
    UdpTransportTarget,
    ContextData,
    ObjectType,
    ObjectIdentity,
    get_cmd,
    next_cmd
)

load_dotenv()

class BaseCollector(ABC):
    """Abstract class for future expansion to gNMI, etc."""
    @abstractmethod
    async def start_collection(self):
        pass

class RealSNMPCollector(BaseCollector):
    """Asynchronous collector that gathers data from actual SNMP devices"""
    
    # Cisco Standard OIDs
    OID_HOSTNAME = "1.3.6.1.2.1.1.5.0"
    OID_IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
    OID_IF_STATUS = "1.3.6.1.2.1.2.2.1.8"
    OID_IF_HC_IN = "1.3.6.1.2.1.31.1.1.1.6"   # ifHCInOctets (64bit)
    OID_IF_HC_OUT = "1.3.6.1.2.1.31.1.1.1.10" # ifHCOutOctets (64bit)
    # Cisco CDP & LLDP OIDs
    OID_CDP_IF_INDEX = "1.3.6.1.4.1.9.9.23.1.2.1.1.1"
    OID_CDP_REM_DEVICE_ID = "1.3.6.1.4.1.9.9.23.1.2.1.1.6"
    OID_CDP_REM_PORT_ID = "1.3.6.1.4.1.9.9.23.1.2.1.1.7"
    OID_LLDP_LOC_PORT_ID = "1.0.8802.1.1.2.1.3.7.1.3"
    OID_LLDP_REM_SYS_NAME = "1.0.8802.1.1.2.1.4.1.1.9"
    OID_LLDP_REM_PORT_ID = "1.0.8802.1.1.2.1.4.1.1.7"
    
    def __init__(self, config_file: str = "devices.conf", debug: bool = False, interval: float = 1.0):
        self.redis_bus = RedisBus(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
        self.poll_interval = interval
        self.snmp_engine = SnmpEngine()
        self.devices = []
        self.state = {} # (hostname, if_index) -> {in_octets, out_octets, timestamp}
        self.debug = debug

        # Load config file
        self._load_devices(config_file)

    def _load_devices(self, config_file: str):
        """Load device list from devices.conf file"""
        if not os.path.exists(config_file):
            print(f"[!] Config file not found: {config_file}")
            return

        with open(config_file, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(",")
                if len(parts) >= 2:
                    ip = parts[0].strip()
                    community = parts[1].strip()
                    self.devices.append({
                        "ip": ip,
                        "community": community,
                        "hostname": ip, # Initial value is IP, updated on first collection
                        "status": "UNKNOWN",
                        "interfaces": {} # if_index -> meta
                    })
        print(f"[*] Loaded {len(self.devices)} devices from {config_file}")

    async def _snmp_get(self, ip: str, community: str, oid: str):
        """Single OID Get request"""
        if self.debug:
            print(f"[DEBUG] GET Request -> IP: {ip}, OID: {oid}")

        errorIndication, errorStatus, errorIndex, varBinds = await get_cmd(
            self.snmp_engine,
            CommunityData(community, mpModel=1), # SNMPv2c
            await UdpTransportTarget.create((ip, 161)),
            ContextData(),
            ObjectType(ObjectIdentity(oid))
        )
        if errorIndication or errorStatus:
            if self.debug:
                print(f"[DEBUG] GET Fail -> {errorIndication or errorStatus}")
            return None
        
        if self.debug:
            print(f"[DEBUG] GET Response -> {varBinds[0][1]}")
        return varBinds[0][1]

    async def _snmp_walk(self, ip: str, community: str, oid: str):
        """SNMP Walk request using next_cmd"""
        results = {}
        if self.debug:
            print(f"[DEBUG] WALK Request -> IP: {ip}, OID: {oid}")

        var_binds = [ObjectType(ObjectIdentity(oid))] # Start walk from this OID

        while True:
            errorIndication, errorStatus, errorIndex, next_var_binds = await next_cmd(
                self.snmp_engine,
                CommunityData(community, mpModel=1),
                await UdpTransportTarget.create((ip, 161)),
                ContextData(),
                *var_binds
            )

            if errorIndication or errorStatus:
                if self.debug:
                    print(f"[DEBUG] WALK Fail -> {errorIndication or errorStatus}")
                break

            var_bind = next_var_binds[0]

            # Check if the response OID is still within the requested sub-tree
            if not str(var_bind[0]).startswith(oid):
                break

            if self.debug:
                print(f"[DEBUG] WALK Item -> {var_bind[0]} = {var_bind[1]}")

            # Extract Index (the last number in the OID)
            idx = int(str(var_bind[0]).split(".")[-1])
            results[idx] = var_bind[1]

            # Set the var_bind for the next loop iteration
            var_binds = [var_bind]
        return results

    async def _snmp_walk_raw(self, ip: str, community: str, oid: str):
        """Walk and return raw (OID, Value) list to handle complex indices"""
        results = []
        if self.debug: print(f"[DEBUG] WALK Raw -> IP: {ip}, OID: {oid}")
        
        var_binds = [ObjectType(ObjectIdentity(oid))]
        
        while True:
            errorIndication, errorStatus, errorIndex, next_var_binds = await next_cmd(
                self.snmp_engine,
                CommunityData(community, mpModel=1),
                await UdpTransportTarget.create((ip, 161)),
                ContextData(),
                *var_binds
            )
            if errorIndication or errorStatus: break
            var_bind = next_var_binds[0]
            if not str(var_bind[0]).startswith(oid): break
            results.append((str(var_bind[0]), str(var_bind[1])))
            var_binds = [var_bind]
        return results

    async def _collect_device(self, device):
        """Collect data for an individual device"""
        ip = device["ip"]
        comm = device["community"]
        curr_time = time.time()

        try:
            # 1. Collect Hostname (initial or periodic)
            if device["hostname"] == ip:
                hostname_val = await self._snmp_get(ip, comm, self.OID_HOSTNAME)
                if hostname_val:
                    device["hostname"] = str(hostname_val)
                    device["status"] = "UP"
                else:
                    device["status"] = "DOWN"
                    return None

            # 2. Collect Interface metrics
            tasks = [
                self._snmp_walk(ip, comm, self.OID_IF_DESCR),
                self._snmp_walk(ip, comm, self.OID_IF_STATUS),
                self._snmp_walk(ip, comm, self.OID_IF_HC_IN),
                self._snmp_walk(ip, comm, self.OID_IF_HC_OUT),
            ]
            results = await asyncio.gather(*tasks)
            if_descrs, if_statuses, in_octets, out_octets = results

            # 3. Collect Neighbor info (CDP & LLDP) using raw walk
            neigh_tasks = [
                self._snmp_walk_raw(ip, comm, self.OID_CDP_IF_INDEX),
                self._snmp_walk_raw(ip, comm, self.OID_CDP_REM_DEVICE_ID),
                self._snmp_walk_raw(ip, comm, self.OID_CDP_REM_PORT_ID),
                self._snmp_walk_raw(ip, comm, self.OID_LLDP_LOC_PORT_ID),
                self._snmp_walk_raw(ip, comm, self.OID_LLDP_REM_SYS_NAME),
                self._snmp_walk_raw(ip, comm, self.OID_LLDP_REM_PORT_ID),
            ]
            neigh_results = await asyncio.gather(*neigh_tasks)
            cdp_if, cdp_dev, cdp_port, lldp_loc, lldp_sys, lldp_port = neigh_results

            neighbor_map = {}
            
            # Process CDP
            cdp_indices = {} # suffix -> ifIndex
            for oid, val in cdp_if:
                # OID suffix: <ifIndex>.<deviceIndex>
                suffix = oid[len(self.OID_CDP_IF_INDEX)+1:]
                if val.isdigit():
                    cdp_indices[suffix] = int(val)
            
            cdp_rem_ids = {o[len(self.OID_CDP_REM_DEVICE_ID)+1:]: v for o, v in cdp_dev}
            cdp_rem_ports = {o[len(self.OID_CDP_REM_PORT_ID)+1:]: v for o, v in cdp_port}

            for suffix, if_idx in cdp_indices.items():
                neighbor_map[if_idx] = {
                    "id": cdp_rem_ids.get(suffix, "N/A"),
                    "port": cdp_rem_ports.get(suffix, "N/A")
                }

            # Process LLDP (Augment or Fill missing)
            loc_port_to_name = {o.split(".")[-1]: v for o, v in lldp_loc}
            lldp_sys_names = {o[len(self.OID_LLDP_REM_SYS_NAME)+1:]: v for o, v in lldp_sys}
            lldp_rem_ports = {o[len(self.OID_LLDP_REM_PORT_ID)+1:]: v for o, v in lldp_port}
            
            name_to_ifindex = {str(v): k for k, v in if_descrs.items()}

            for suffix, sys_name in lldp_sys_names.items():
                # Suffix: TimeMark.LocPortNum.RemIdx
                parts = suffix.split(".")
                if len(parts) >= 2:
                    loc_port_num = parts[-2]
                    loc_name = loc_port_to_name.get(loc_port_num, "")
                    if_idx = name_to_ifindex.get(loc_name)
                    
                    if if_idx and if_idx not in neighbor_map:
                        neighbor_map[if_idx] = {
                            "id": sys_name,
                            "port": lldp_rem_ports.get(suffix, "N/A")
                        }

            if not if_descrs:
                device["status"] = "DOWN"
                return None

            device["status"] = "UP"
            device_interfaces_payload = []
            total_in_bps = 0.0
            total_out_bps = 0.0

            for idx, descr_val in if_descrs.items():
                if_name = str(descr_val)
                if_status_val = if_statuses.get(idx, 2) # 1=up, 2=down
                status_str = "UP" if if_status_val == 1 else "DOWN"
                
                curr_in = int(in_octets.get(idx, 0))
                curr_out = int(out_octets.get(idx, 0))

                # Calculate Delta
                state_key = (device["hostname"], idx)
                prev = self.state.get(state_key)
                
                in_bps, out_bps = 0.0, 0.0
                if prev and status_str == "UP":
                    in_bps = calculate_bps(prev["in_octets"], curr_in, prev["timestamp"], curr_time)
                    out_bps = calculate_bps(prev["out_octets"], curr_out, prev["timestamp"], curr_time)
                
                # Update state for next poll
                self.state[state_key] = {
                    "in_octets": curr_in,
                    "out_octets": curr_out,
                    "timestamp": curr_time
                }

                # Configure metadata and extended metrics
                neighbor_info = neighbor_map.get(idx, {})
                ext_metrics = {
                    "peak_bps": max(in_bps, out_bps), # Actual peak logic is needed separately
                    "errors": 0, # Need to add ifInErrors OID
                    "in_pps": in_bps / 8000 if in_bps > 0 else 0, # Virtual calculation
                    "out_pps": out_bps / 8000 if out_bps > 0 else 0,
                    "neighbor": neighbor_info.get("id", "Unknown"),
                    "neighbor_port": neighbor_info.get("port", "-"),
                    "vlans": "1"
                }

                device_interfaces_payload.append({
                    "name": if_name,
                    "description": f"Index: {idx}",
                    "status": status_str,
                    "metrics": {"in_bps": in_bps, "out_bps": out_bps},
                    "extended": ext_metrics
                })
                total_in_bps += in_bps
                total_out_bps += out_bps

            # Summary data for dashboard
            dashboard_metric = {
                "labels": {
                    "id": device["ip"], # Use IP as ID
                    "hostname": device["hostname"],
                    "ip": device["ip"],
                    "vendor": "Cisco", # Need to parse OID sysDescr, but fixed for now
                    "status": "UP",
                    "cpu": 0, # Separate OID needed
                    "mem": 0
                },
                "metrics": {"in_bps": total_in_bps, "out_bps": total_out_bps}
            }
            
            detail_payload = {"labels": dashboard_metric["labels"], "interfaces": device_interfaces_payload}
            
            return dashboard_metric, detail_payload

        except Exception as e:
            print(f"[!] Error collecting {ip}: {e}")
            device["status"] = "DOWN"
            return None

    async def start_collection(self):
        print(f"[*] Collector Started: Monitoring {len(self.devices)} devices...")
        while True:
            start_time = time.time()
            dashboard_metrics = []
            tasks = []
            
            for d in self.devices:
                tasks.append(self._collect_device(d))
            
            # Collect from all devices in parallel
            results = await asyncio.gather(*tasks)
            
            for res in results:
                if res:
                    dash, detail = res
                    dashboard_metrics.append(dash)
                    # Publish to individual device channel
                    host = dash["labels"]["hostname"]
                    await self.redis_bus.publish(f"device:{host}:traffic", detail)
            
            # Publish entire snapshot to global dashboard channel
            await self.redis_bus.publish("telemetry:dashboard", {"devices": dashboard_metrics})
            
            elapsed = time.time() - start_time
            await asyncio.sleep(max(0, self.poll_interval - elapsed))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SNMP Collector")
    parser.add_argument("--debug", action="store_true", help="Enable debug output")
    parser.add_argument("--interval", type=float, default=float(os.getenv("POLL_INTERVAL", "1.0")), help="Polling interval in seconds")
    args = parser.parse_args()

    # Run as actual SNMP collector, using default config file
    collector = RealSNMPCollector(debug=args.debug, interval=args.interval)
    asyncio.run(collector.start_collection())