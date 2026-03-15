# SNMP TUI

A high-performance, distributed, and asynchronous Terminal User Interface (TUI) for monitoring large-scale network infrastructure via SNMP.

Built on a modern, decoupled architecture, this tool is designed to provide a real-time, non-blocking view of hundreds of network devices without the need for a heavy web browser.

## Core Philosophy

Traditional network monitoring tools often suffer from UI freezes because they perform data collection (polling) and rendering in the same synchronous process. `snmp-tui` solves this by adopting a fully decoupled **Producer-Consumer** architecture.

-   **Producer (Collector)**: A background worker (`snmp_collector.py`) relentlessly polls SNMP data from devices using `pysnmp`'s asyncio capabilities. It calculates the delta between polls to derive accurate bits-per-second (bps) metrics.
-   **Message Broker (Redis)**: Processed data is immediately published to a Redis Pub/Sub channel. This in-memory, volatile messaging system ensures minimal I/O overhead.
-   **Consumer (TUI)**: The user-facing terminal interface, built with `Textual`, subscribes to the Redis channel. It does not actively fetch data; it simply reacts to incoming messages, updating only the necessary parts of the screen for a fluid, responsive experience.

## Features

-   **Non-Blocking UI**: The UI remains perfectly smooth and responsive, even while polling hundreds of devices, thanks to the separation of data collection and rendering into different threads.
-   **Real-Time Global Dashboard**: Get an at-a-glance overview of your entire network's health, including total bandwidth, device status, and a "Hotspot" panel showing the most congested interfaces.
-   **Detailed Drill-Down View**: Select any device to instantly switch to a detailed view showing real-time traffic and packet-per-second graphs for every interface, along with neighbor information (CDP/LLDP).
-   **Responsive Graphs**: ASCII/Unicode graphs dynamically resize with the terminal window, providing a clean and accurate representation of traffic trends.
-   **Graceful Degradation**: If a device goes offline, the collector marks it as "DOWN" and continues its work without crashing, ensuring the system remains operational.
-   **Device Management**: Add or remove monitored devices directly within the TUI (Press 'm').
-   **Dynamic Reconfiguration**: The collector automatically detects changes in `devices.conf`. New devices are picked up immediately without restarting the service.
-   **Configurable**: Configuration is persisted in a simple `devices.conf` file.

## Screenshots

### Main Dashboard

The main dashboard provides a high-level overview of all monitored devices.

```
 Total Devices: 100 | [Up 🟢: 98] [Down 🔴: 2] | [Total Network Bandwidth: 1.23 Tbps]
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│ Core-Nexus-01 [Eth1/48] [████████▒▒] 82.1% (8.21 Gbps)                                    │
│ Spine-Router-A [Po1]    [███████▒▒▒] 75.4% (754.3 Mbps)                                   │
│ ...                                                                                       │
└───────────────────────────────────────────────────────────────────────────────────────────┘
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│ ID  Hostname         IP             Vendor  Status  Traffic(In/Out)              CPU/MEM  │
├───────────────────────────────────────────────────────────────────────────────────────────┤
│ 11  Core-Nexus-11    192.168.100.11 Cisco   UP 🟢   In:   1.23 Gbps | Out: 432.1 Mbps  ...│
│ 12  Core-Nexus-12    192.168.100.12 Cisco   UP 🟢   In:  876.5 Mbps | Out: 987.6 Mbps  ...│
│ 13  Core-Nexus-13    192.168.100.13 Cisco   DOWN 🔴 In:     0.0 bps | Out:   0.0 bps    ..│
│ ...                                                                                       │
└───────────────────────────────────────────────────────────────────────────────────────────┘
```

### Device Detail View

Drill down into a specific device to see detailed, real-time graphs for each interface.

```
 [b]Core-Nexus-11[/b] | CPU: 34% | MEM: 58%
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│ [bold]INTERFACE DETAIL: GigabitEthernet0/1 (Index: 2)[/bold]                              │
│  Current: 852.3 Mbps (8.5%) | Peak(1h): 1.12 Gbps | Errors: 0                             │
│                                                                                           │
│ ┌───────────────────────────────────────────┬───────────────────────────────────────────┐ │
│ │                ● Inbound   ● Outbound     │ In PPS (101.1 Kpps)                       │ │
│ │ 1.0 Gbps ┤        █                       │ ▇▆▅▄▃▂  ▂▃▄▅▆▇██▇▆▅▄▃▂         │ │
│ │  750 Mbps ┤       ▄█▄                      │                                          │ │
│ │  500 Mbps ┤    ▄█████▄                     │ Out PPS (54.3 Kpps)                      │ │
│ │  250 Mbps ┤ ▄███████████▄                  │  ▂▃▄▅▆▇██▇▆▅▄▃▂  ▂▃▄▅▆▇█      │ │
│ │    0 bps ┤─┴-----------┴------------------┘                                           │ │
│ └───────────────────────────────────────────┴───────────────────────────────────────────┘ │
│                                                                                           │
│ [STATISTICS]                  [NEIGHBOR INFO]                                             │
│ - Multicast: 1.2 Kpps         - Neighbor: Spine-02(SAL2011ABCD) (GigabitEthernet0/1)      │
│ - Broadcast: 123.4 pps        - VLAN: 1                                                   │
└───────────────────────────────────────────────────────────────────────────────────────────┘
```

## Getting Started

### Prerequisites

-   Python 3.10+
-   Redis Server
-   `uv` (recommended for package management)

### Installation

1.  **Clone the repository:**
    ```bash
    git clone <repository_url>
    cd snmp-tui
    ```

2.  **Create a virtual environment and install dependencies:**
    ```bash
    uv venv
    source .venv/bin/activate
    ```
    
    Then, sync the environment with the dependencies defined in `pyproject.toml`. This is the recommended and most efficient method.
    ```bash
    # This command reads the dependencies from pyproject.toml and installs them
    uv sync
    ```

3.  **Configure your devices:**
    Create a `devices.conf` file in the root directory with the format `IP_ADDRESS,SNMP_COMMUNITY`:
    ```
    # IP Address, SNMP Community
    192.168.100.11, public
    192.168.100.12, public
    ```

### Running the Application

You need to run the collector and the TUI in two separate terminals.

1.  **Terminal 1: Start the Collector**
    ```bash
    python snmp_collector.py
    ```

2.  **Terminal 2: Start the TUI (Management UI included)**
    ```bash
    python main.py
    ```

*   Press `m` to open the **Device Manager** to add/remove devices.
*   Press `q` to quit the application.
