frappe.pages['contextforge'].on_page_load = function(wrapper) {
  const page = frappe.ui.make_app_page({parent:wrapper,title:__('ContextForge'),single_column:true});
  // This page is only the authenticated launch bridge. Navigate the whole tab
  // so the gateway's own sidebar is the only navigation shell on screen.
  const launch=()=>frappe.call({method:'edgez_control.api.launch_contextforge',type:'POST',freeze:true,
    callback:r=>{if(r.message?.url==='/contextforge/app/')window.location.replace(r.message.url);}});
  page.add_inner_button(__('Connect'),launch);
  launch();
};
