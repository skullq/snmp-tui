from textual.app import App
from dashboard import DashboardScreen
from detail import DetailScreen
from manager import DeviceManagerScreen

class SnmpTuiApp(App):
    """SNMP TUI Application Entrypoint"""
    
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
    /* Manager Screen Styles */
    .manager-title {
        text-align: center;
        text-style: bold;
        margin: 1;
    }
    .input-container {
        height: auto;
        align: center middle;
        margin-bottom: 1;
    }
    .manager-input {
        width: 30;
        margin-right: 1;
    }
    .action-container {
        height: auto;
        align: left middle;
        padding: 1;
    }
    """

    def on_mount(self) -> None:
        # Register screens and enter dashboard
        self.install_screen(DashboardScreen(), "dashboard")
        self.install_screen(DetailScreen(), "detail")
        self.install_screen(DeviceManagerScreen(), "manager")
        self.push_screen("dashboard")

if __name__ == "__main__":
    app = SnmpTuiApp()
    app.run()