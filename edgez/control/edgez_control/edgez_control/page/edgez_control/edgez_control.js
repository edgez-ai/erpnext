frappe.pages['edgez-control'].on_page_load = function(wrapper) {
  const page = frappe.ui.make_app_page({parent: wrapper, title: __('EdgeZ Control'), single_column: true});
  const host = page.main.get(0);
  const node = (tag, text, cls) => {const e=document.createElement(tag); if(text)e.textContent=__(text); if(cls)e.className=cls; return e;};
  const call = async (method, args={}, type='GET') => (await frappe.call({method:'edgez_control.api.'+method,args,type})).message;
  const section = (title, help) => {const card=node('section',null,'frappe-card p-4 mb-4');card.append(node('h3',title),node('p',help,'text-muted'));host.append(card);return card;};
  const button = (parent, title, action) => {const b=node('button',title,'btn btn-default btn-sm mr-2 mb-2');b.onclick=async()=>{b.disabled=true;try{await action();}finally{b.disabled=false;}};parent.append(b);return b;};
  const gateway=section('MCP gateway','The gateway runs separately. Only this ERP backend holds its API credential.');
  const gwStatus=node('p','Not checked');gateway.append(gwStatus);
  const gatewayForm=new frappe.ui.FieldGroup({body:gateway,fields:[
    {fieldname:'enabled',fieldtype:'Check',label:__('Enable connection')},
    {fieldname:'token',fieldtype:'Password',label:__('New gateway API credential'),description:__('Leave blank to keep the stored credential. Stored secrets are never displayed.')}
  ]});gatewayForm.make();
  const tools=node('div');gateway.append(tools);
  const gatewayRefresh=async()=>{const r=await call('gateway_status');gwStatus.textContent=r.connected?__('Connected')+' '+r.version:__('Not configured');tools.replaceChildren();for(const tool of r.tools||[])tools.append(node('p',tool.name+' · '+(tool.enabled?__('Enabled'):__('Disabled'))));};
  button(gateway,'Save configuration',async()=>{const v=gatewayForm.get_values();await call('save_gateway',{enabled:v.enabled,token:v.token},'POST');gatewayForm.set_value('token','');await gatewayRefresh();});
  button(gateway,'Test connection',gatewayRefresh);
  const device=section('Edge device','Use your ERP account for daily access. First, unlock the device locally and issue a short-lived pairing code for this project. The administrator token is never stored in ERP.');
  const endpoint=node('p');device.append(endpoint);
  const deviceState=node('p','Not paired');device.append(deviceState);
  const pairForm=new frappe.ui.FieldGroup({body:device,fields:[
    {fieldname:'code',fieldtype:'Password',label:__('One-time pairing code')},
    {fieldname:'certificate',fieldtype:'Code',options:'Plain Text',label:__('Device TLS trust certificate'),description:__('Public certificate only; do not enter a private key.')}
  ]});pairForm.make();
  button(device,'Pair device',async()=>{const v=pairForm.get_values();await call('pair_device',{code:v.code,certificate:v.certificate},'POST');pairForm.set_value('code','');await refresh();});
  let revision=0;
  const bindings=node('div');device.append(bindings);
  const deviceRefresh=async()=>{
    const state=await call('device_status');revision=state.revision;
    deviceState.textContent=(state.remoteEnabled?__('Remote access enabled'):__('Remote access blocked'))+' · '+__('Revision')+' '+revision;
    bindings.replaceChildren();const rows=await call('device_bindings');
    if(!rows.length)bindings.append(node('p','No domain requests for this project.'));
    for(const item of rows){const row=node('div',null,'border rounded p-3 mb-2');row.append(node('h5',item.domain),node('p',item.status+' · '+(item.public?__('Public internet'):__('Organization sign-in'))));
      if(state.canApprove){button(row,item.status==='approved'?'Revoke domain':'Approve domain',()=>new Promise(resolve=>frappe.confirm(__('Change access for {0}?',[item.domain]),async()=>{try{await call('decide_binding',{binding_id:item.id,approve:item.status==='approved'?0:1,revision},'POST');await deviceRefresh();}finally{resolve();}},resolve)));}
      bindings.append(row);
    }
  };
  button(device,'Refresh device status',deviceRefresh);
  async function refresh(){const c=await call('configuration');gatewayForm.set_value('enabled',c.gateway_enabled);pairForm.set_value('certificate',c.device_certificate);endpoint.textContent=c.device_origin;deviceState.textContent=c.device_paired?__('Paired; refresh to read device status'):__('Not paired');if(c.device_paired)await deviceRefresh();}
  page.add_inner_button(__('Refresh'),refresh);refresh();
};
