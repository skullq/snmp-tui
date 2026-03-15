import asyncio
import os
from textual import events
from textual import work
from textual.screen import Screen
from textual.app import ComposeResult
from textual.widgets import Header, Footer, DataTable, Static, ProgressBar
from textual.containers import Vertical, Horizontal
from rich.text import Text

from redis_bus import RedisBus
from utils import format_bps
from detail import DetailScreen

class DashboardScreen(Screen):
    """Global health dashboard showing status and traffic for hundreds of devices non-blockingly"""
    
    BINDINGS = [
        ("m", "app.push_screen('manager')", "Manage Devices"),
        ("q", "app.quit", "Quit")
    ]

    def compose(self) -> ComposeResult:
        yield Static(id="global-header", classes="header-panel")
        yield Vertical(id="hotspot-panel")
        yield DataTable(id="device-table", cursor_type="row")
        yield Footer()

    def on_mount(self) -> None:
        # Initialize table columns
        table = self.query_one(DataTable)
        table.add_columns("ID", "Hostname", "IP", "Vendor", "Status", "Traffic(In/Out)", "CPU/MEM")
        
        # Run the async worker (thread=True for a fully non-blocking UI)
        self.listen_to_telemetry()

    @work(exclusive=True, thread=True)
    def listen_to_telemetry(self):
        """Redis subscription loop (independent thread)"""
        async def _loop():
            bus = RedisBus(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
            await bus.subscribe("telemetry:dashboard", self._on_redis_message)
        asyncio.run(_loop())

    def _on_redis_message(self, data: dict):
        """Inject data into the UI thread-safely"""
        self.app.call_from_thread(self._update_ui, data)

    def _update_ui(self, data: dict):
        devices = data.get("devices", [])
        # 1. Header update logic
        total_devices = len(devices)
        up_count = sum(1 for d in devices if d["labels"]["status"] == "UP")
        down_count = total_devices - up_count
        total_bandwidth = sum(d["metrics"]["in_bps"] + d["metrics"]["out_bps"] for d in devices)
        
        header = self.query_one("#global-header", Static)
        header.update(f"[b]Total Devices: {total_devices}[/b] | [Up 🟢: {up_count}] [Down 🔴: {down_count}] | [Total Network Bandwidth: {format_bps(total_bandwidth)}]")

        # 2. Top 5 congested interfaces panel logic
        sorted_hotspots = sorted(devices, key=lambda x: x["metrics"]["in_bps"] + x["metrics"]["out_bps"], reverse=True)[:5]
        hotspot_panel = self.query_one("#hotspot-panel", Vertical)
        
        # Performance optimization: update child widgets instead of recreating them
        if len(hotspot_panel.children) == 0:
            for _ in range(5):
                hotspot_panel.mount(Static())
        
        for idx in range(len(hotspot_panel.children)):
            widget = hotspot_panel.children[idx]
            
            if idx < len(sorted_hotspots):
                hotspot = sorted_hotspots[idx]
                host = hotspot["labels"]["hostname"]
                # Simulation: calculate utilization based on a 10Gbps port
                total_traffic = hotspot["metrics"]["in_bps"] + hotspot["metrics"]["out_bps"]
                utilization = min(100, (total_traffic / 10_000_000_000) * 100)
                
                bar_len = int(utilization / 10)
                bar_str = "█" * bar_len + "▒" * (10 - bar_len)
                
                # Warning style (Blink) for utilization over 90%
                style = "bold red blink" if utilization > 90 else "green"
                widget.update(Text.from_markup(f"{host:<15} [Eth1/48] [{style}]{bar_str}[/] {utilization:.1f}% ({format_bps(total_traffic)})"))
            else:
                # Clear unused widgets to prevent ghosting of deleted devices
                widget.update("")

        # 3. Data table update
        table = self.query_one(DataTable)
        
        # --- Reconciliation Logic ---
        # Get all device IDs from the incoming message to create a set of "live" devices.
        incoming_device_ids = {str(d["labels"]["id"]) for d in devices}
        
        # Identify rows that are in the table but not in the incoming data (Deleted devices)
        # Use list() to create a snapshot of keys, allowing modification during iteration if needed (though we iterate keys)
        rows_to_remove = []
        for row_key in table.rows.keys():
            # In Textual, str(RowKey) returns the key value string. This is safer.
            if str(row_key) not in incoming_device_ids:
                rows_to_remove.append(row_key)
        
        for row_key in rows_to_remove:
            table.remove_row(row_key)

        for d in devices:
            lbl = d["labels"]
            met = d["metrics"]
            row_key = str(lbl["id"])
            
            traffic_str = f"In: {format_bps(met['in_bps']):>10} | Out: {format_bps(met['out_bps']):>10}"
            status_text = Text("UP 🟢", style="green") if lbl["status"] == "UP" else Text("DOWN 🔴", style="bold red")
            cpu_mem = f"CPU: {lbl['cpu']}% / MEM: {lbl['mem']}%"
            
            row_data = (
                row_key,
                lbl["hostname"],
                lbl["ip"],
                lbl["vendor"],
                status_text,
                traffic_str,
                cpu_mem
            )
            
            if row_key in table.rows:
                # Apply a dim style to rows with DOWN status
                if lbl["status"] == "DOWN":
                    table.update_cell(row_key, "ID", Text(row_key, style="dim"))
                table.update_row(row_key, *row_data)
            else:
                table.add_row(*row_data, key=row_key)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter key event: switch to detail screen for the device under the cursor"""
        table = self.query_one(DataTable)
        hostname = table.get_row(event.row_key)[1]
        self.app.push_screen(DetailScreen(hostname=hostname))