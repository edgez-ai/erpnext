frappe.pages['contextforge'].on_page_load = function(wrapper) {
  const page = frappe.ui.make_app_page({parent:wrapper,title:__('ContextForge'),single_column:true});
  const note=document.createElement('p');note.className='text-muted';
  note.textContent=__('Native gateway administration. ERP System Manager access and your ContextForge login are required.');
  page.main.get(0).append(note);
  const frame=document.createElement('iframe');frame.title=__('ContextForge administration');frame.src='/contextforge/admin';
  frame.style.cssText='width:100%;height:calc(100vh - 210px);min-height:600px;border:0;border-radius:8px;';
  frame.referrerPolicy='same-origin';page.main.get(0).append(frame);
  page.add_inner_button(__('Open in new tab'),()=>window.open('/contextforge/admin','_blank','noopener'));
};
