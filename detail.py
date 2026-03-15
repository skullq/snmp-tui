import asyncio
import os
from collections import deque
from textual import work
from textual.screen import Screen
from textual.app import ComposeResult
from textual.widget import Widget
from textual.widgets import Static, Footer
from textual.containers import Vertical, VerticalScroll
from textual.css.query import NoMatches
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from rich.align import Align
import asciichartpy as acp

from redis_bus import RedisBus
from utils import format_bps

class BpsFormatter:
    """Formatter wrapper class for backward compatibility with older versions of asciichartpy."""
    def __init__(self, func):
        self.func = func

    def format(self, value):
        """The format method called by the library."""
        return self.func(value)

def format_pps(pps: float) -> str:
    """Packets per second formatting"""
    if pps >= 1_000_000:
        return f"{pps/1_000_000:.1f} Mpps"
    elif pps >= 1_000:
        return f"{pps/1_000:.1f} Kpps"
    return f"{pps:.1f} pps"

class InterfaceDetailCard(Widget):
    """Detailed interface information card using Rich Panel"""
    BLOCKS = [" ", "▂", "▃", "▄", "▅", "▆", "▇", "█"]
    
    def __init__(self, interface_name: str, description: str, **kwargs):
        super().__init__(**kwargs)
        self.interface_name = interface_name
        self.description = description
        self.in_bps = 0.0
        self.out_bps = 0.0
        self.status = "UP"
        self.in_history = deque(maxlen=60)
        self.out_history = deque(maxlen=60)
        self.in_pps_history = deque(maxlen=60)
        self.out_pps_history = deque(maxlen=60)
        self.extended = {}
        self.styles.height = "auto"

    def update_data(self, in_bps: float, out_bps: float, status: str, extended: dict):
        self.in_bps = in_bps
        self.out_bps = out_bps
        self.status = status
        self.in_history.append(in_bps)
        self.out_history.append(out_bps)
        
        self.in_pps_history.append(extended.get("in_pps", 0.0))
        self.out_pps_history.append(extended.get("out_pps", 0.0))
        
        self.extended = extended
        self.refresh()

    def _generate_sparkline(self, data: list, color: str, width: int) -> Text:
        """Generate a mini sparkline for PPS data"""
        if not data: return Text(" " * width, style=color)
        max_val = max(data) if data else 1
        max_val = max(max_val, 1)
        chars = []
        for val in data:
            ratio = val / max_val
            idx = min(7, int(ratio * 8))
            chars.append(self.BLOCKS[idx])
        
        spark_str = "".join(chars)
        # If data is narrower than width, pad with spaces on the left to make the graph draw from the right
        padding = " " * max(0, width - len(spark_str))
        return Text(padding + spark_str, style=color)

    def render(self):
        # 1. Header Info
        peak = self.extended.get("peak_bps", 0)
        errors = self.extended.get("errors", 0)
        utilization = (self.in_bps / 10_000_000_000) * 100  # Assume 10G
        
        header_text = Text(f" Current: {format_bps(self.in_bps)} ({utilization:.1f}%) | Peak(1h): {format_bps(peak)} | Errors: {errors}", style="bold white")
        
        # Determine graph color based on status (to avoid overlapping with border color)
        if self.status == "UP":
            in_color = "green"
            out_color = "yellow"
            in_acp_color = acp.green
            out_acp_color = acp.yellow
        else: # DOWN or other states
            in_color = "cyan"
            out_color = "magenta"
            in_acp_color = acp.cyan
            out_acp_color = acp.magenta

        # 2. Traffic Graphs (BPS & PPS)
        # BPS 그래프(좌측)와 PPS 그래프(우측)를 병렬 배치
        graph_panel = Table.grid(expand=True, padding=(0, 2))
        graph_panel.add_column(ratio=2)
        graph_panel.add_column(ratio=1)

        if self.in_history:
            # --- Calculate available widths for responsive layout ---
            # Panel border(2) + Panel padding(2) + Grid padding(8) = 12. Safety margin +2.
            available_width = max(20, self.size.width - 14)
            bps_panel_width = int(available_width * 2 / 3)
            pps_panel_width = available_width - bps_panel_width

            # --- Left: Main BPS Chart (Responsive) ---
            # Y-axis label width (10 for format + 2 for ' ┤')
            y_axis_width = 12
            chart_plot_width = max(10, bps_panel_width - y_axis_width)

            # Slice data to fit the available plot width, just like the PPS graph.
            # This ensures a 1:1 mapping of data points to character width, preventing scaling artifacts.
            recent_in_bps = list(self.in_history)[-chart_plot_width:]
            recent_out_bps = list(self.out_history)[-chart_plot_width:]

            chart_config = {
                # The width is now implicitly handled by the length of the sliced data.
                'height': 4, # Scale reduced
                'colors': [in_acp_color, out_acp_color],
                'format': BpsFormatter(lambda x: f'{format_bps(x):>10s}')
            }
            chart_string = acp.plot([recent_in_bps, recent_out_bps], chart_config)
            
            legend = Text.assemble(("● Inbound", in_color), "  ", ("● Outbound", out_color))
            
            left_panel = Table.grid(expand=True)
            left_panel.add_row(Align.center(legend))
            left_panel.add_row(Text.from_ansi(chart_string))

            # --- Right: PPS Sparklines (Responsive)
            in_pps_val = self.extended.get("in_pps", 0)
            out_pps_val = self.extended.get("out_pps", 0)
            
            # Slice data to fit the available sparkline width
            sparkline_width = max(10, pps_panel_width)
            recent_in_pps = list(self.in_pps_history)[-sparkline_width:]
            recent_out_pps = list(self.out_pps_history)[-sparkline_width:]
            
            right_panel = Table.grid(expand=True)
            right_panel.add_row(Text(f"In PPS ({format_pps(in_pps_val)})", style=f"{in_color} bold"))
            right_panel.add_row(self._generate_sparkline(recent_in_pps, in_color, sparkline_width))
            right_panel.add_row(Text(" "))
            right_panel.add_row(Text(f"Out PPS ({format_pps(out_pps_val)})", style=f"{out_color} bold"))
            right_panel.add_row(self._generate_sparkline(recent_out_pps, out_color, sparkline_width))
            
            graph_panel.add_row(left_panel, right_panel)
            
        else:
            # Before data is loaded, maintain panel height to prevent layout jumping
            graph_panel.add_row(Text("\n\n\nCollecting data...", justify="center", style="dim"))
        

        # 3. Bottom Columns (Stats & Neighbor
        table = Table(box=None, padding=(0, 2), show_header=True, expand=True)
        table.add_column("[STATISTICS]", style="yellow")
        table.add_column("[NEIGHBOR INFO]", style="blue")
        
        m_pps = self.extended.get("multicast_pps", 0)
        b_pps = self.extended.get("broadcast_pps", 0)
        n_id = self.extended.get("neighbor", "N/A")
        n_port = self.extended.get("neighbor_port", "")
        vlans = self.extended.get("vlans", "")

        table.add_row(f"- Multicast: {m_pps:.1f} pps", f"- Neighbor: {n_id} ({n_port})")
        table.add_row(f"- Broadcast: {b_pps:.1f} pps", f"- VLAN: {vlans}")

        # Compose Content
        content = Table.grid(expand=True)
        content.add_row(header_text)
        content.add_row(Text(" "))
        content.add_row(graph_panel)
        content.add_row(Text(" "))
        content.add_row(table)

        return Panel(
            content,
            title=f"[bold]INTERFACE DETAIL: {self.interface_name} ({self.description})[/bold]",
            title_align="left",
            border_style="cyan" if self.status == "UP" else "red",
            padding=(0, 1)
        )

class DetailScreen(Screen):
    """Device detail and trend analysis (Sparkline) screen"""
    
    BINDINGS = [
        ("escape", "app.pop_screen", "Back to Dashboard"),
    ]

    def __init__(self, hostname: str = "", **kwargs):
        super().__init__(**kwargs)
        self.hostname = hostname
        self.worker = None

    def compose(self) -> ComposeResult:
        yield Static(id="device-profile", classes="header-panel")
        yield VerticalScroll(id="sparkline-grid")
        yield Footer()

    def on_mount(self) -> None:
        """When the screen is mounted, display host info and start subscription"""
        if self.hostname:
            profile = self.query_one("#device-profile", Static)
            profile.update(f"[b]{self.hostname}[/b]")
            self.worker = self.listen_to_device_traffic()

    def on_screen_suspend(self) -> None:
        """Prevent unnecessary resource consumption when leaving the screen"""
        if self.worker:
            self.worker.cancel()

    @work(exclusive=True, thread=True)
    def listen_to_device_traffic(self):
        """Subscribe to device-specific Redis channel (independent thread)"""
        async def _loop():
            bus = RedisBus(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
            await bus.subscribe(f"device:{self.hostname}:traffic", self._on_redis_message)
        asyncio.run(_loop())

    def _on_redis_message(self, data: dict):
        self.app.call_from_thread(self._update_cards, data)

    async def _update_cards(self, data: dict):
        grid = self.query_one("#sparkline-grid")
        interfaces = data.get("interfaces", [])
        labels = data.get("labels", {})
        
        # Map to directly reference newly created widgets without a DOM query
        new_widgets = {}

        # Create widgets if they don't exist
        if not grid.children:
            profile = self.query_one("#device-profile", Static)
            profile.update(f"[b]{self.hostname}[/b] | CPU: {labels.get('cpu', 'N/A')}% | MEM: {labels.get('mem', 'N/A')}%")

            for interface in interfaces:
                # Replace '/' with '-' to use as a CSS selector
                safe_id = f"if-{interface['name'].replace('/', '-')}"
                widget = InterfaceDetailCard(
                    interface_name=interface['name'],
                    description=interface['description'],
                    id=safe_id
                )
                
                grid.mount(widget)
                new_widgets[safe_id] = widget
        
        # On subsequent data reception, update the data for each widget
        for interface in interfaces:
            safe_id = f"if-{interface['name'].replace('/', '-')}"
            
            # 1. If there is a newly created widget, use it directly (prevents DOM query delay)
            widget = new_widgets.get(safe_id)
            
            # 2. If not, search in the DOM
            if not widget:
                try:
                    widget = self.query_one(f"#{safe_id}")
                except NoMatches:
                    continue

            try:
                met = interface["metrics"]
                status = interface["status"]
                ext = interface.get("extended", {})
                widget.update_data(met["in_bps"], met["out_bps"], status, ext)
            except Exception:
                pass