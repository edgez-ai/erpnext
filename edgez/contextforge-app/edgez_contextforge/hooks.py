app_name = "edgez_contextforge"
app_title = "ContextForge"
app_publisher = "EdgeZ"
app_description = "ERP administrator entry for ContextForge Web UI"
app_email = "developers@edgez.ai"
app_license = "GPL-3.0"
required_apps = ["edgez_control"]
add_to_apps_screen = [{"name":"edgez_contextforge","logo":"/assets/edgez_contextforge/contextforge.svg","title":"ContextForge","route":"/desk/contextforge","has_permission":"edgez_control.api.check_app_permission"}]
