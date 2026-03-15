import asyncio
import os
from textual import work
from textual.screen import Screen
from textual.app import ComposeResult
from textual.widgets import Static
from textual.containers import Vertical

from widgets.sparkline import InterfaceSparkline
from redis_bus import RedisBus

class DetailScreen(Screen):
    """장비 상세 및 추세 분석(Sparkline) 화면"""
    
    BINDINGS = [("escape", "app.pop_screen", "Back to Dashboard")]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.hostname = ""

    def compose(self) -> ComposeResult:
        yield Static(id="device-profile", classes="header-panel")
        yield Vertical(id="sparkline-grid")

    def on_screen_resume(self) -> None:
        # 화면이 전환되어 활성화될 때 파라미터를 받아 구독 시작
        if hasattr(self, 'action_param_hostname'):
            self.hostname = self.action_param_hostname
            profile = self.query_one("#device-profile", Static)
            profile.update(f"[b]{self.hostname}[/b] | Uptime: 245 Days | OSPF: Full | BGP: Established")
            
            grid = self.query_one("#sparkline-grid", Vertical)
            grid.mount(InterfaceSparkline(interface_name="Eth1/1 (Uplink to Spine)", id="if-eth1-1"))
            
            self.listen_to_device_traffic()

    @work(exclusive=True, thread=True)
    def listen_to_device_traffic(self):
        """장비 전용 채널 Redis 구독 (독립 스레드)"""
        async def _loop():
            bus = RedisBus(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
            await bus.subscribe(f"device:{self.hostname}:traffic", self._on_redis_message)
        asyncio.run(_loop())

    def _on_redis_message(self, data: dict):
        self.app.call_from_thread(self._update_sparkline, data)

    def _update_sparkline(self, data: dict):
        spark = self.query_one("#if-eth1-1", InterfaceSparkline)
        met = data["metrics"]
        status = data["labels"]["status"]
        spark.update_data(met["in_bps"], met["out_bps"], status)