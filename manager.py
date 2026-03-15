import os
from textual import on
from textual import events
from textual.screen import Screen
from textual.app import ComposeResult
from textual.widgets import Header, Footer, DataTable, Input, Button, Static, Label
from textual.containers import Horizontal, Vertical

class DeviceManagerScreen(Screen):
    """Device Configuration Management Screen"""
    
    BINDINGS = [
        ("escape", "app.pop_screen", "Back to Dashboard"),
    ]

    def compose(self) -> ComposeResult:
        yield Header()
        yield Vertical(
            Label("Manage Devices (devices.conf)", classes="manager-title"),
            Horizontal(
                Input(placeholder="IP Address (e.g., 192.168.1.1)", id="input-ip", classes="manager-input"),
                Input(placeholder="Community (e.g., public)", value="public", id="input-comm", classes="manager-input"),
                Button("Add Device", variant="primary", id="btn-add"),
                classes="input-container"
            ),
            DataTable(id="config-table", cursor_type="row"),
            Horizontal(
                Button("Delete Selected", variant="error", id="btn-delete"),
                Static(" * Changes are saved to devices.conf immediately.", classes="manager-hint"),
                classes="action-container"
            ),
            id="manager-container"
        )
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_columns("IP Address", "SNMP Community")
        self.load_config()

    def on_screen_resume(self, event: events.ScreenResume) -> None:
        """Reload config when returning to this screen"""
        self.load_config()

    def load_config(self):
        """Load devices.conf into the table"""
        table = self.query_one(DataTable)
        table.clear()
        
        if not os.path.exists("devices.conf"):
            return

        with open("devices.conf", "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(",")
                if len(parts) >= 2:
                    table.add_row(parts[0].strip(), parts[1].strip())

    def save_config(self):
        """Write table content back to devices.conf"""
        table = self.query_one(DataTable)
        with open("devices.conf", "w") as f:
            f.write("# IP Address, SNMP Community\n")
            # Iterate over row keys and get row data as a list
            for row_key in table.rows:
                row_data = table.get_row(row_key)
                f.write(f"{row_data[0]}, {row_data[1]}\n")
        
        self.notify("Configuration saved!", severity="information")

    @on(Button.Pressed, "#btn-add")
    def add_device(self):
        ip_input = self.query_one("#input-ip", Input)
        comm_input = self.query_one("#input-comm", Input)
        
        ip = ip_input.value.strip()
        comm = comm_input.value.strip()
        
        if ip and comm:
            table = self.query_one(DataTable)
            # Check for duplicates
            # Iterate over row keys and get row data to check for duplicates
            for row_key in table.rows:
                row_data = table.get_row(row_key)
                if row_data[0] == ip:
                    self.notify(f"Device {ip} already exists!", severity="warning")
                    return

            table.add_row(ip, comm)
            ip_input.value = ""
            self.save_config()

    @on(Button.Pressed, "#btn-delete")
    def delete_device(self):
        table = self.query_one(DataTable)
        try:
            row_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
            table.remove_row(row_key)
            self.save_config()
        except Exception:
            self.notify("Please select a row to delete.", severity="warning")