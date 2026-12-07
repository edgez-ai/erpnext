frappe.pages['contextforge'].on_page_load = function(wrapper) {
  const page = frappe.ui.make_app_page({parent:wrapper,title:__('ContextForge'),single_column:true});
  const note=document.createElement('p');note.className='text-muted';
  note.textContent=__('ContextForge Web UI administration is available to ERP System Managers. Credentials are managed by the server.');
  page.main.get(0).append(note);
  const frame=document.createElement('iframe');frame.title=__('ContextForge administration');
  frame.style.cssText='width:100%;height:calc(100vh - 210px);min-height:600px;border:0;border-radius:8px;';
  frame.referrerPolicy='same-origin';page.main.get(0).append(frame);
  const launch=()=>frappe.call({method:'edgez_control.api.launch_contextforge',type:'POST',freeze:true,
    callback:r=>{if(r.message?.url==='/contextforge/app/')frame.src=r.message.url;}});
  page.add_inner_button(__('Connect'),launch);
  page.add_inner_button(__('Open in new tab'),()=>{if(frame.getAttribute('src'))window.open('/contextforge/app/','_blank','noopener');});
  launch();
};
