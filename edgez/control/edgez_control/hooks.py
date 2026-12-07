app_name = "edgez_control"
app_title = "EdgeZ Control"
app_publisher = "EdgeZ"
app_description = "MCP gateway and locally paired device management"
app_email = "developers@edgez.ai"
app_license = "GPL-3.0"
required_apps = ["erpnext"]
add_to_apps_screen = [{"name": "edgez_control", "logo": "/assets/edgez_control/control.svg", "title": "EdgeZ Control", "route": "/desk/edgez-control", "has_permission": "edgez_control.api.check_app_permission"}, {"name": "contextforge", "logo": "/assets/edgez_control/contextforge.svg", "title": "ContextForge", "route": "/desk/contextforge", "has_permission": "edgez_control.api.check_app_permission"}]

after_request = ["edgez_control.api.set_gateway_cookies"]
