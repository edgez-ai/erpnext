import {mountMatching} from './matching.js';
const validId=value=>typeof value==='string' && /^ACC-BTN-[A-Za-z0-9._-]{1,120}$/.test(value);
const fields=[['name','Transaction ID'],['date','Date'],['status','Status'],['currency','Currency'],['deposit','Deposit'],['withdrawal','Withdrawal'],['allocated_amount','Allocated'],['unallocated_amount','Unallocated'],['description','Description'],['reference_number','Reference'],['bank_account','Bank account'],['bank_party_name','Counterparty'],['bank_party_account_number','Counterparty account'],['bank_party_iban','Counterparty IBAN'],['transaction_type','Transaction type'],['included_fee','Included fee'],['excluded_fee','Excluded fee']];

export function startViewer(app,document){
  const navigation=document.getElementById('transactions');
  const panel=document.getElementById('details');
  const status=document.getElementById('status');
  let names=[],selected=null,request=0,connected=false,lastLink;
  function node(tag,text){const value=document.createElement(tag);value.textContent=text;return value;}
  function buttons(){
    navigation.replaceChildren();
    for(const name of names){
      const button=node('button',name);button.type='button';
      button.setAttribute('aria-current',String(name===selected));
      button.addEventListener('click',()=>load(name));navigation.append(button);
    }
  }
  async function load(name){
    if(!connected || !validId(name))return;
    selected=name;const current=++request;
    panel.replaceChildren();panel.hidden=true;status.textContent='Loading private ERP details…';buttons();
    try{
      const result=await app.callServerTool({name:'widget-bank-transaction',arguments:{name}});
      if(current!==request)return;
      if(result.isError)throw new Error('denied');
      const value=result._meta?.['edgez/transaction'];
      if(!value || value.name!==name)throw new Error('invalid');
      const heading=node('h2',name);const list=node('dl','');
      for(const [field,label] of fields){
        const text=value[field];if(text===null || text===undefined || text==='')continue;
        if(!['string','number'].includes(typeof text))continue;
        list.append(node('dt',label),node('dd',String(text)));
      }
      const reload=node('button','Refresh details');reload.type='button';reload.addEventListener('click',()=>load(name));
      panel.append(heading,list,reload);
      try{
        const url=new URL(value.erp_url);
        if(url.protocol==='https:' && !url.username && !url.password && !url.search && !url.hash
          && (!url.port || url.port==='443') && url.pathname==='/desk/bank-transaction/'+encodeURIComponent(name)){
          const link=node('a','Open in ERPNext');link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';
          if(app.getHostCapabilities?.()?.openLinks && typeof app.openLink==='function'){
            link.addEventListener('click',async event=>{
              event.preventDefault();
              try{await app.openLink({url:url.href});}
              catch{status.textContent='Unable to open ERPNext. You can copy the link and open it in your browser.';}
            });
          }
          panel.append(node('span',' '),link);
        }
      }catch{/* An absent or invalid navigation URL must never become a link. */}
      mountMatching(panel,app,name,document);
      panel.hidden=false;status.textContent='Read-only • visible only in this widget';
      // Intentionally no ui/message, update-model-context, sampling, analytics,
      // console payload logging, localStorage or network fetch of ERP data.
    }catch{
      if(current!==request)return;
      status.textContent='Details unavailable. Check your Finance connection and ERP access, then try again.';
    }
  }
  function applyLink(){
    const path=app.getHostContext()?.['openai/deepLink']?.url;
    if(typeof path!=='string' || path===lastLink)return;
    lastLink=path;const match=/^\/bank-transactions\/(ACC-BTN-[A-Za-z0-9._-]{1,120})$/.exec(path);
    if(match){if(!names.includes(match[1]))names.push(match[1]);buttons();void load(match[1]);}
  }
  app.ontoolresult=result=>{
    // Only the render tool's IDs are accepted; never send detail data back.
    const ids=result.structuredContent?.transaction_ids;
    if(Array.isArray(ids) && ids.length<=20 && ids.every(validId)){
      names=[...new Set(ids)];buttons();
      if(!selected)status.textContent=names.length?'Click a transaction ID to view its private ERP details.':'Ask EdgeZ Finance to show transactions, then click an ID.';
    }
  };
  app.addEventListener('hostcontextchanged',applyLink);
  // App.connect initializes the bridge before deep-link reads can run.
  const connect=app.connect.bind(app);
  app.connect=async(...args)=>{const result=await connect(...args);connected=true;applyLink();return result;};
  return {load};
}
