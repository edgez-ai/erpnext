/* Private-only invoice/customer and posted-voucher review. No model messages. */
export function mountMatching(container,app,name,document){
  const node=(tag,text='')=>{const value=document.createElement(tag);value.textContent=text;return value;};
  const section=node('section');section.setAttribute('aria-label','Invoice matching');
  const heading=node('h3','Invoice and payment matching');
  const status=node('p','Find sales invoices for deposits and purchase invoices for withdrawals.');status.setAttribute('role','status');
  const query=node('input');query.type='search';query.maxLength=120;query.placeholder='Invoice number, customer or supplier';query.setAttribute('aria-label','Search invoices and counterparties');
  const search=node('button','Find invoice matches');search.type='button';
  const results=node('div');section.append(heading,status,query,search,results);container.append(section);
  let generation=0;
  const link=(url,label)=>{
    try{
      const target=new URL(url);
      if(target.protocol!=='https:' || target.username || target.password || target.search || target.hash
        || !/^\/desk\/(?:sales-invoice|purchase-invoice|payment-entry|journal-entry|bank-transaction|customer|supplier)\/[^/]+$/.test(target.pathname))return node('span','');
      const anchor=node('a',label);anchor.href=target.href;anchor.target='_blank';anchor.rel='noopener noreferrer';
      if(app.getHostCapabilities?.()?.openLinks && typeof app.openLink==='function')anchor.addEventListener('click',async event=>{
        event.preventDefault();try{await app.openLink({url:target.href});}catch{status.textContent='Unable to open the ERP link. You can copy it into your browser.';}
      });
      return anchor;
    }catch{return node('span','');}
  };
  async function call(tool,args){
    const value=await app.callServerTool({name:tool,arguments:args});
    if(value.isError){
      if(value._meta?.['mcp/www_authenticate'])throw new Error('Approve matching access in the connection dialog, then refresh and review again.');
      throw new Error(value.content?.find(block=>block.type==='text')?.text || 'Action unavailable. Refresh or review in ERPNext.');
    }
    const result=value._meta?.['edgez/matching'];if(!result)throw new Error('The private matching response is unavailable.');return result;
  }
  function review(row,box){
    const button=node('button',row.action==='reconcile'?'Review reconciliation':'Review payment draft');button.type='button';
    button.disabled=!row.exact_amount;
    button.addEventListener('click',async()=>{
      button.disabled=true;const stamp=generation;
      try{
        const preview=await call('widget-prepare-bank-match',{name,doctype:row.doctype,document_name:row.name,action:row.action});
        if(stamp!==generation)return;
        const panel=node('section');panel.setAttribute('aria-label','Review bank match');
        panel.append(node('h4','Review before saving'),node('p',`${preview.transaction} → ${preview.doctype} ${preview.document_name}`),
          node('p',`${preview.amount} ${preview.currency}`),node('p',preview.effect));
        const label=node('label','I have reviewed this match ');const check=node('input');check.type='checkbox';label.append(check);
        const confirm=node('button',preview.action==='reconcile'?'Confirm reconciliation':'Create payment draft');confirm.type='button';confirm.disabled=true;
        check.addEventListener('change',()=>{confirm.disabled=!check.checked;});
        confirm.addEventListener('click',async()=>{
          if(!check.checked)return;confirm.disabled=true;check.disabled=true;
          try{
            const receipt=await call('widget-apply-bank-match',{preview_id:preview.preview_id,confirmed:true});
            if(stamp!==generation)return;
            panel.replaceChildren(node('h4',receipt.draft?'Payment draft saved':'Bank match saved'),
              node('p',receipt.draft?'This is an unsubmitted draft. Review and submit it in ERPNext, then reconcile the posted payment. No money was sent.':'The existing voucher is allocated to this bank transaction. No money was sent.'),
              link(receipt.erp_url,'Open saved record in ERPNext'));
          }catch(error){status.textContent=error.message;confirm.disabled=false;check.disabled=false;}
        });
        panel.append(label,confirm);box.append(panel);
      }catch(error){status.textContent=error.message;button.disabled=false;}
    });box.append(button);
  }
  search.addEventListener('click',async()=>{
    const current=++generation;results.replaceChildren();search.disabled=true;status.textContent='Loading private invoice and payment matches…';
    try{
      const value=await call('widget-invoice-matches',{name,query:query.value||''});if(current!==generation)return;
      status.textContent=value.notice+(value.may_have_more?' Results are limited; refine the search or use ERPNext.':'');
      if(!value.candidates?.length){results.append(node('p','No readable matching invoices or posted vouchers found. Import or create the invoice in ERPNext first.'));return;}
      for(const row of value.candidates){
        const box=node('article');box.append(node('h4',`${row.doctype} ${row.name}`),
          node('p',`${row.party_name||row.party||''} · ${row.posting_date||''}`),
          node('p',`${row.outstanding_amount??row.paid_amount} ${row.currency} · Difference: ${row.difference}`),
          node('p',(row.evidence||[]).join(' · ')||'No reference or counterparty evidence'),link(row.erp_url,'Open invoice or voucher in ERPNext'));
        if(row.party_url)box.append(node('span',' · '),link(row.party_url,'Open customer or supplier in ERPNext'));
        review(row,box);results.append(box);
      }
    }catch(error){if(current===generation)status.textContent=error.message;}
    finally{if(current===generation)search.disabled=false;}
  });
  return section;
}
