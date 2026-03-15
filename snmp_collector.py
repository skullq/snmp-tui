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
    next_cmd,
    bulk_cmd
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
    OID_IF_IN = "1.3.6.1.2.1.2.2.1.10"        # ifInOctets (32bit)
    OID_IF_OUT = "1.3.6.1.2.1.2.2.1.16"       # ifOutOctets (32bit)
    OID_CPU_5MIN = "1.3.6.1.4.1.9.9.109.1.1.1.1.8" # cpmCPUTotal5minRev
    OID_MEM_USED = "1.3.6.1.4.1.9.9.48.1.1.1.5"   # ciscoMemoryPoolUsed
    OID_MEM_FREE = "1.3.6.1.4.1.9.9.48.1.1.1.6"   # ciscoMemoryPoolFree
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
        self.config_file = config_file
        self.config_mtime = 0

        # Load config file
        self._load_devices()

    def _load_devices(self):
        """Load device list from devices.conf file if changed"""
        if not os.path.exists(self.config_file):
            print(f"[!] Config file not found: {self.config_file}")
            return

        try:
            mtime = os.path.getmtime(self.config_file)
            if mtime == self.config_mtime:
                return
            self.config_mtime = mtime
        except OSError:
            return

        new_devices = []
        with open(self.config_file, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(",")
                if len(parts) >= 2:
                    ip = parts[0].strip()
                    community = parts[1].strip()
                    new_devices.append({
                        "ip": ip,
                        "community": community,
                "hostname": ip, # Initial value is IP, updated on first successful collection
                        "status": "UNKNOWN",
                        "interfaces": {} # if_index -> meta
                    })
        
        # Merge with existing devices to preserve state/hostname
        existing_map = {d["ip"]: d for d in self.devices}
        final_devices = []
        
        for d in new_devices:
            if d["ip"] in existing_map:
                # Keep existing object to preserve discovered hostname/status
                existing = existing_map[d["ip"]]
                existing["community"] = d["community"] # Update community if changed
                final_devices.append(existing)
            else:
                final_devices.append(d)
        
        self.devices = final_devices
        print(f"[*] Configuration loaded. Monitoring {len(self.devices)} devices.")
        
        # Clean up state for removed devices
        current_ips = {d["ip"] for d in self.devices}
        # self.state keys are (hostname/ip, if_index)
        keys_to_remove = [k for k in self.state.keys() if k[0] not in current_ips]
        for k in keys_to_remove:
            del self.state[k]

    async def _snmp_get(self, ip: str, community: str, oid: str):
        """Single OID Get request"""
        if self.debug:
            print(f"[DEBUG] GET Request -> IP: {ip}, OID: {oid}")

        errorIndication, errorStatus, errorIndex, varBinds = await get_cmd(
            self.snmp_engine,
            CommunityData(community, mpModel=1), # SNMPv2c
            await UdpTransportTarget.create((ip, 161), timeout=5.0, retries=2),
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
        """SNMP Walk request using the more efficient bulk_cmd"""
        results = {}
        if self.debug:
            print(f"[DEBUG] BULK WALK Request -> IP: {ip}, OID: {oid}")

        var_binds = [ObjectType(ObjectIdentity(oid))]
        max_repetitions = 25 # Fetch up to 25 items per request

        while True:
            errorIndication, errorStatus, errorIndex, next_var_binds = await bulk_cmd(
                self.snmp_engine,
                CommunityData(community, mpModel=1),
                await UdpTransportTarget.create((ip, 161), timeout=5.0, retries=2),
                ContextData(),
                0, max_repetitions, # non-repeaters, max-repetitions
                *var_binds
            )

            if errorIndication or errorStatus:
                if self.debug:
                    print(f"[DEBUG] BULK WALK Fail -> {errorIndication or errorStatus}")
                break

            for var_bind in next_var_binds:
                if not str(var_bind[0]).startswith(oid):
                    return results # End of walk for this OID

                if self.debug:
                    print(f"[DEBUG] BULK WALK Item -> {var_bind[0]} = {var_bind[1]}")

                idx = int(str(var_bind[0]).split(".")[-1])
                results[idx] = var_bind[1]
                var_binds = [var_bind] # Set next starting point
        return results

    async def _snmp_walk_raw(self, ip: str, community: str, oid: str):
        """Walk and return raw (OID, Value) list using efficient bulk_cmd"""
        results = []
        if self.debug: print(f"[DEBUG] BULK WALK Raw -> IP: {ip}, OID: {oid}")
        
        var_binds = [ObjectType(ObjectIdentity(oid))]
        max_repetitions = 25

        while True:
            errorIndication, errorStatus, errorIndex, next_var_binds = await bulk_cmd(
                self.snmp_engine,
                CommunityData(community, mpModel=1),
                await UdpTransportTarget.create((ip, 161), timeout=5.0, retries=2),
                ContextData(),
                0, max_repetitions,
                *var_binds
            )
            if errorIndication or errorStatus: break
            for var_bind in next_var_binds:
                if not str(var_bind[0]).startswith(oid):
                    return results # End of walk
                results.append((str(var_bind[0]), str(var_bind[1])))
                var_binds = [var_bind] # Set next starting point
        return results

    async def _collect_device(self, device):
        """Collect data for an individual device"""
        ip = device["ip"]
        comm = device["community"]
        curr_time = time.time()

        try:
            # 1. Collect Hostname (initial or periodic)
            hostname_val = await self._snmp_get(ip, comm, self.OID_HOSTNAME)
            if hostname_val:
                device["hostname"] = str(hostname_val)
            # Do not return if hostname fails. Let the main data collection decide if the device is down.

            # 2. Collect Interface metrics
            tasks = [
                self._snmp_walk(ip, comm, self.OID_IF_DESCR),
                self._snmp_walk(ip, comm, self.OID_IF_STATUS),
                self._snmp_walk(ip, comm, self.OID_IF_HC_IN),
                self._snmp_walk(ip, comm, self.OID_IF_HC_OUT),
                self._snmp_walk(ip, comm, self.OID_IF_IN),
                self._snmp_walk(ip, comm, self.OID_IF_OUT),
                self._snmp_walk(ip, comm, self.OID_CPU_5MIN),
                self._snmp_walk(ip, comm, self.OID_MEM_USED),
                self._snmp_walk(ip, comm, self.OID_MEM_FREE),
            ]
            results = await asyncio.gather(*tasks)
            if_descrs, if_statuses, in_octets_hc, out_octets_hc, in_octets_32, out_octets_32, cpu_data, mem_used_data, mem_free_data = results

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
                # Create a DOWN payload instead of returning None
                return {
                    "labels": {
                        "id": device["ip"],
                        "hostname": device["hostname"],
                        "ip": device["ip"],
                        "vendor": "Unknown",
                        "status": "DOWN",
                        "cpu": 0,
                        "mem": 0
                    },
                    "metrics": {"in_bps": 0, "out_bps": 0}
                }, None

            device["status"] = "UP"
            device_interfaces_payload = []
            total_in_bps = 0.0
            total_out_bps = 0.0

            for idx, descr_val in if_descrs.items():
                if_name = str(descr_val)
                if_status_val = if_statuses.get(idx, 2) # 1=up, 2=down
                status_str = "UP" if if_status_val == 1 else "DOWN"
                
                # Try 64-bit HC counters first, fallback to 32-bit
                curr_in_val = in_octets_hc.get(idx)
                curr_in = int(curr_in_val) if curr_in_val is not None else int(in_octets_32.get(idx, 0))

                curr_out_val = out_octets_hc.get(idx)
                curr_out = int(curr_out_val) if curr_out_val is not None else int(out_octets_32.get(idx, 0))

                # Calculate Delta
                state_key = (device["ip"], idx) # Use immutable IP for state key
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

            # Process CPU & Memory
            cpu_val = 0
            if cpu_data:
                # Use the first available CPU index (e.g., index 1)
                cpu_val = next(iter(cpu_data.values()), 0)

            mem_val = 0
            if mem_used_data and mem_free_data:
                used = next(iter(mem_used_data.values()), 0)
                free = next(iter(mem_free_data.values()), 0)
                if used + free > 0:
                    mem_val = int((used / (used + free)) * 100)

            # Summary data for dashboard
            dashboard_metric = {
                "labels": {
                    "id": device["ip"], # Use IP as ID
                    "hostname": device["hostname"],
                    "ip": device["ip"],
                    "vendor": "Cisco", # Need to parse OID sysDescr, but fixed for now
                    "status": "UP",
                    "cpu": int(cpu_val),
                    "mem": int(mem_val)
                },
                "metrics": {"in_bps": total_in_bps, "out_bps": total_out_bps}
            }
            
            detail_payload = {"labels": dashboard_metric["labels"], "interfaces": device_interfaces_payload}
            
            return dashboard_metric, detail_payload

        except Exception as e:
            print(f"[!] Error collecting {ip}: {e}")
            # Return DOWN payload on exception
            return {
                "labels": {
                    "id": device["ip"],
                    "hostname": device["hostname"], # Keep last known hostname or IP
                    "ip": device["ip"],
                    "vendor": "Unknown",
                    "status": "DOWN",
                    "cpu": 0,
                    "mem": 0
                },
                "metrics": {"in_bps": 0, "out_bps": 0}
            }, None

    async def start_collection(self):
        print(f"[*] Collector Started: Monitoring {len(self.devices)} devices...")
        while True:
            self._load_devices()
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
                    if detail:
                        # Publish to individual device channel only if detail data exists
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