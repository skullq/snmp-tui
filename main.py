from textual.app import App
from screens.dashboard import DashboardScreen
from screens.detail import DetailScreen

class NetVisorApp(App):
    """Net-Visor TUI 애플리케이션 진입점"""
    
    CSS = """
    Screen {
        background: #111111;
    }
    .header-panel {
        background: #001f3f;
        color: white;
        padding: 1 2;
        height: 3;
        text-align: center;
        dock: top;
    }
    #hotspot-panel {
        height: 7;
        border: solid #0074D9;
        padding: 0 1;
        margin: 1 0;
    }
    DataTable {
        height: 1fr;
        border: round #AAAAAA;
    }
    DataTable > .datatable--cursor {
        background: #39CCCC;
        color: black;
    }
    #sparkline-grid {
        padding: 2;
    }
    InterfaceSparkline {
        height: 3;
        margin-bottom: 1;
    }
    """

    def on_mount(self) -> None:
        # 화면(Screen) 등록 및 대시보드 진입
        self.install_screen(DashboardScreen(), "dashboard")
        self.install_screen(DetailScreen(), "detail")
        self.push_screen("dashboard")

if __name__ == "__main__":
    app = NetVisorApp()
    app.run()