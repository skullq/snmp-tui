import asyncio
import os
from textual import work
from textual.screen import Screen
from textual.app import ComposeResult
from textual.widgets import Header, Footer, DataTable, Static, ProgressBar
from textual.containers import Vertical, Horizontal
from rich.text import Text

from redis_bus import RedisBus
from utils import format_bps

class DashboardScreen(Screen):
    """수백 대의 장비 상태와 트래픽을 논블로킹으로 보여주는 글로벌 헬스 대시보드"""
    
    BINDINGS = [("q", "app.quit", "Quit")]

    def compose(self) -> ComposeResult:
        yield Static(id="global-header", classes="header-panel")
        yield Vertical(id="hotspot-panel")
        yield DataTable(id="device-table", cursor_type="row")
        yield Footer()

    def on_mount(self) -> None:
        # 테이블 초기화 설정
        table = self.query_one(DataTable)
        table.add_columns("ID", "Hostname", "IP", "Vendor", "Status", "Traffic(In/Out)", "CPU/MEM")
        
        # 비동기 워커 실행 (Thread=True로 완벽한 논블로킹 UI 유지)
        self.listen_to_telemetry()

    @work(exclusive=True, thread=True)
    def listen_to_telemetry(self):
        """Redis 구독 루프 (독립 스레드)"""
        async def _loop():
            bus = RedisBus(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
            await bus.subscribe("telemetry:dashboard", self._on_redis_message)
        asyncio.run(_loop())

    def _on_redis_message(self, data: dict):
        """스레드 안전(Thread-safe)하게 UI에 데이터 주입"""
        self.app.call_from_thread(self._update_ui, data)

    def _update_ui(self, data: dict):
        devices = data.get("devices", [])
        if not devices: return

        # 1. 헤더 업데이트 로직
        total_devices = len(devices)
        up_count = sum(1 for d in devices if d["labels"]["status"] == "UP")
        down_count = total_devices - up_count
        total_bandwidth = sum(d["metrics"]["in_bps"] + d["metrics"]["out_bps"] for d in devices)
        
        header = self.query_one("#global-header", Static)
        header.update(f"[b]총 장비: {total_devices}대[/b] | [정상 🟢: {up_count}] [장애 🔴: {down_count}] | [전체 네트워크 대역폭: {format_bps(total_bandwidth)}]")

        # 2. Top 5 혼잡 인터페이스 패널 로직
        sorted_hotspots = sorted(devices, key=lambda x: x["metrics"]["in_bps"] + x["metrics"]["out_bps"], reverse=True)[:5]
        hotspot_panel = self.query_one("#hotspot-panel", Vertical)
        
        # 성능 최적화: 자식 위젯을 매번 생성하지 않고 업데이트 처리
        if len(hotspot_panel.children) == 0:
            for _ in range(5):
                hotspot_panel.mount(Static())
        
        for idx, hotspot in enumerate(sorted_hotspots):
            if idx >= len(hotspot_panel.children): break
            widget = hotspot_panel.children[idx]
            host = hotspot["labels"]["hostname"]
            # 시뮬레이션: 10Gbps 포트 기준 점유율 산정
            total_traffic = hotspot["metrics"]["in_bps"] + hotspot["metrics"]["out_bps"]
            utilization = min(100, (total_traffic / 10_000_000_000) * 100)
            
            bar_len = int(utilization / 10)
            bar_str = "█" * bar_len + "▒" * (10 - bar_len)
            
            # 90% 초과 시 경고 스타일 (Blink)
            style = "bold red blink" if utilization > 90 else "green"
            widget.update(Text.from_markup(f"{host:<15} [Eth1/48] [{style}]{bar_str}[/] {utilization:.1f}% ({format_bps(total_traffic)})"))

        # 3. 데이터 테이블 업데이트
        table = self.query_one(DataTable)
        current_row_count = len(table.rows)
        
        for i, d in enumerate(devices):
            lbl = d["labels"]
            met = d["metrics"]
            
            traffic_str = f"In: {format_bps(met['in_bps']):>10} | Out: {format_bps(met['out_bps']):>10}"
            status_text = Text("UP 🟢", style="green") if lbl["status"] == "UP" else Text("DOWN 🔴", style="bold red")
            cpu_mem = f"CPU: {lbl['cpu']}% / MEM: {lbl['mem']}%"
            
            row_data = (
                str(lbl["id"]),
                lbl["hostname"],
                lbl["ip"],
                lbl["vendor"],
                status_text,
                traffic_str,
                cpu_mem
            )
            
            if i < current_row_count:
                # DOWN 상태인 행은 회색 톤 적용
                if lbl["status"] == "DOWN":
                    table.update_cell_at(table._get_cell_coordinate(i, 0).row, 0, Text(str(lbl["id"]), style="dim"))
                table.update_row(str(lbl["id"]), *row_data)
            else:
                table.add_row(*row_data, key=str(lbl["id"]))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter 키 이벤트: 커서가 위치한 장비 상세 화면 전환"""
        hostname = self.query_one(DataTable).get_cell_at(event.cursor_coordinate.with_column(1))
        self.app.push_screen("detail", hostname)