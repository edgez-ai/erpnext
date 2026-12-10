app_name = "edgez_control"
app_title = "EdgeZ Control"
app_publisher = "EdgeZ"
app_description = "MCP gateway and locally paired device management"
app_email = "developers@edgez.ai"
app_license = "GPL-3.0"
required_apps = ["erpnext"]

auth_hooks = ["edgez_control.ai.authenticate"]
after_migrate = ["edgez_control.retire_management_ui.remove_entries"]

scheduler_events = {"daily_long": ["edgez_control.cloud_backup.schedule_backup"]}
