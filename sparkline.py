from collections import deque
from textual.widget import Widget
from rich.text import Text
from utils import format_bps

class InterfaceSparkline(Widget):
    """수학적 비율을 적용한 최적화된 비동기 트래픽 파동 렌더러"""
    BLOCKS = [" ", "▂", "▃", "▄", "▅", "▆", "▇", "█"]

    def __init__(self, interface_name: str, **kwargs):
        super().__init__(**kwargs)
        self.interface_name = interface_name
        self.in_data = deque(maxlen=60)
        self.out_data = deque(maxlen=60)
        self.status = "UP 🟢"

    def update_data(self, in_bps: float, out_bps: float, status: str):
        self.in_data.append(in_bps)
        self.out_data.append(out_bps)
        self.status = "UP 🟢" if status == "UP" else "DOWN 🔴"
        self.refresh()

    def _render_line(self, data: deque, color: str) -> Text:
        max_val = max(data) if data else 1.0
        max_val = max(max_val, 1.0) # Prevent zero division
        
        chars = []
        for val in data:
            ratio = val / max_val
            index = min(7, int(ratio * 8))
            chars.append(self.BLOCKS[index])
        
        return Text("".join(chars), style=color)

    def render(self) -> Text:
        in_line = self._render_line(self.in_data, "cyan")
        out_line = self._render_line(self.out_data, "magenta")
        return Text.assemble(f"[{self.interface_name}] | Status: {self.status}\nIn  [ {format_bps(self.in_data[-1] if self.in_data else 0):>10} ] : ", in_line, "\nOut [ {format_bps(self.out_data[-1] if self.out_data else 0):>10} ] : ", out_line)