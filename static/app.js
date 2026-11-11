document.addEventListener('DOMContentLoaded',()=>{
 const body=document.body;
 const labels=body.dataset;

 document.querySelectorAll('.field input[type="password"][id]').forEach(input=>{
  const group=document.createElement('div');
  group.className='password-control';
  const toggle=document.createElement('button');
  toggle.type='button';
  toggle.className='button outline password-toggle';
  toggle.setAttribute('aria-controls',input.id);

  function setVisibility(visible){
   input.type=visible?'text':'password';
   toggle.textContent=visible?labels.hidePassword:labels.showPassword;
  }
  setVisibility(false);
  toggle.addEventListener('click',()=>setVisibility(input.type==='password'));
  input.form?.addEventListener('submit',()=>setVisibility(false));
  window.addEventListener('pageshow',()=>setVisibility(false));
  input.before(group);
  group.append(input,toggle);
 });

 const menuToggle=document.querySelector('[data-menu-toggle]');
 if(menuToggle){
  const navigation=document.getElementById(menuToggle.getAttribute('aria-controls'));
  const workspace=document.querySelector('.workspace');
  const skipLink=document.querySelector('.skip-link');
  const closeButton=navigation.querySelector('[data-close-menu]');
  const compact=window.matchMedia('(max-width: 980px)');

  function syncMenu(){
   const open=compact.matches?body.classList.contains('menu-open'):!body.classList.contains('sidebar-collapsed');
   menuToggle.setAttribute('aria-expanded',String(open));
   navigation.inert=!open;
   workspace.inert=compact.matches&&open;
   skipLink.inert=workspace.inert;
  }
  function closeMenu(){
   if(!body.classList.contains('menu-open'))return;
   body.classList.remove('menu-open');
   syncMenu();
   menuToggle.focus();
  }
  menuToggle.addEventListener('click',()=>{
   if(compact.matches){
    body.classList.add('menu-open');
    syncMenu();
    requestAnimationFrame(()=>{
     if(body.classList.contains('menu-open'))closeButton.focus({preventScroll:true});
    });
   }else{
    body.classList.toggle('sidebar-collapsed');
    syncMenu();
   }
  });
  document.querySelectorAll('[data-close-menu]').forEach(element=>element.addEventListener('click',closeMenu));
  document.addEventListener('keydown',event=>{if(event.key==='Escape')closeMenu();});
  compact.addEventListener('change',()=>{
   const focusWasInMenu=navigation.contains(document.activeElement);
   body.classList.remove('menu-open');
   syncMenu();
   if(focusWasInMenu&&(navigation.inert||document.activeElement===closeButton))menuToggle.focus();
  });
  syncMenu();
 }
 if(window.biteDashboard){const saved=sessionStorage.getItem('bite-dashboard-scroll');if(saved){sessionStorage.removeItem('bite-dashboard-scroll');requestAnimationFrame(()=>scrollTo(0,Number(saved)));}}

 document.querySelectorAll('.table-scroll').forEach(region=>{
  const table=region.querySelector('table');
  if(!table)return;
  const hint=document.createElement('p');
  hint.className='table-hint no-print';
  hint.textContent=labels.tableHint;
  hint.setAttribute('aria-hidden','true');
  region.before(hint);
  const title=region.closest('.panel')?.querySelector('h2')||document.querySelector('main h1');
  function updateScrollAccess(){
   const overflowing=region.scrollWidth>region.clientWidth+1;
   hint.hidden=!overflowing;
   if(overflowing){
    region.tabIndex=0;
    region.setAttribute('role','region');
    region.setAttribute('aria-label',title?.textContent.trim()||labels.tableHint);
   }else{
    region.removeAttribute('tabindex');
    region.removeAttribute('role');
    region.removeAttribute('aria-label');
   }
  }
  updateScrollAccess();
  if('ResizeObserver' in window){
   const observer=new ResizeObserver(updateScrollAccess);
   observer.observe(region);
   observer.observe(table);
  }
 });

 document.querySelectorAll('[data-confirm]').forEach(form=>form.addEventListener('submit',e=>{if(!confirm(form.dataset.confirm))e.preventDefault();}));
 const pendingForms=new Map();
 document.querySelectorAll('form[method="post"]:not([data-download-form])').forEach(form=>{
  form.addEventListener('submit',event=>{
   if(event.defaultPrevented)return;
   if(pendingForms.has(form)){
    event.preventDefault();
    return;
   }
   const buttons=new Map();
   form.querySelectorAll('[data-submit]').forEach(button=>{
    buttons.set(button,[...button.childNodes]);
    button.setAttribute('aria-busy','true');
    button.textContent=labels.working;
   });
   pendingForms.set(form,buttons);
  });
 });
 window.addEventListener('pageshow',()=>{
  for(const buttons of pendingForms.values()){
   for(const [button,children] of buttons){
    button.replaceChildren(...children);
    button.removeAttribute('aria-busy');
   }
  }
  pendingForms.clear();
 });
 document.querySelector('.business-form [aria-invalid="true"]')?.focus();

 const paymentMethod=document.querySelector('#id_payment_method');
 const walletFields=document.querySelector('#wallet-fields');
 if(paymentMethod&&walletFields){
  const syncWallet=()=>{
   const enabled=['bkash','nagad'].includes(paymentMethod.value);
   walletFields.hidden=!enabled&&!walletFields.querySelector('.errorlist');
   walletFields.querySelectorAll('input').forEach(input=>{input.disabled=!enabled;});
  };
  paymentMethod.addEventListener('change',syncWallet);
  syncWallet();
 }
 const catalogueNode=document.querySelector('#product-catalogue');
 const catalogue=catalogueNode?JSON.parse(catalogueNode.textContent):null;
 const taka=v=>'৳ '+Number(v).toLocaleString('en-BD',{minimumFractionDigits:2,maximumFractionDigits:2});
 const previousPrices=new WeakMap();
 function refreshRow(row,changed){
  if(!catalogue)return;const selector=row.querySelector('select[name$="-product"]');if(!selector)return;const p=catalogue[selector.value];const hint=row.querySelector('.item-cost-hint');
  const price=row.querySelector('input[name$="-price"]'),count=row.querySelector('input[name$="-quantity"]'),discount=row.querySelector('input[name$="-discount"]'),gift=row.querySelector('input[name$="-gift"]');
  if(count&&hint?.hasAttribute('data-stock-only')){
   const weighed=p?.unit_code==='g'||p?.unit_code==='kg';
   count.min=weighed?'0.001':'1';
   count.step=weighed?'0.001':'1';
   count.inputMode=weighed?'decimal':'numeric';
  }
  if(!p){
   if(hint)hint.textContent='';
   if(price&&changed===selector){price.value='';previousPrices.delete(row);}
   return;
  }
  if(price&&changed===selector){
   previousPrices.delete(row);
   price.value=gift?.checked?'0':p.price;
  }
  if(price&&gift&&changed===gift){
   if(gift.checked){
    previousPrices.set(row,price.value);
    price.value='0';
   }else{
    price.value=previousPrices.get(row)??p.price;
    previousPrices.delete(row);
   }
  }
  if(hint?.hasAttribute('data-stock-only')){
   const bn=document.documentElement.lang==='bn';
   const qty=Number(p.stock).toLocaleString(bn?'bn-BD':'en-BD',{maximumFractionDigits:3});
   hint.textContent=(bn?'স্টকে আছে: ':'In stock: ')+qty+' '+p.unit;
  }else if(hint){
   const margin=(Number(price?.value||0)-Number(p.cost))*Number(count?.value||0)-Number(discount?.value||0);
   const values={cost:taka(p.cost),stock:p.stock,unit:p.unit,margin:taka(margin)};
   hint.textContent=p.cost===null?labels.unknownCost:labels.costHint.replace(/\{(cost|stock|unit|margin)\}/g,(_,key)=>values[key]);
  }
 }
 function wireRow(row){
  row.querySelectorAll('input,select').forEach(input=>input.addEventListener('change',()=>{
   if(input.name.endsWith('-DELETE'))row.classList.toggle('deleted',input.checked);
   refreshRow(row,input);
  }));
  row.querySelectorAll('input[type=number], input[inputmode=decimal]').forEach(input=>input.addEventListener('input',()=>refreshRow(row)));
  refreshRow(row);
 }
 document.querySelectorAll('[data-formset]').forEach(section=>{const prefix=section.dataset.formset;const total=section.querySelector(`input[name="${prefix}-TOTAL_FORMS"]`);section.querySelectorAll('[data-rows]>.item-row').forEach(wireRow);section.querySelector('[data-add-row]')?.addEventListener('click',()=>{const html=section.querySelector('[data-empty-row]').innerHTML.replaceAll('__prefix__',total.value);const holder=document.createElement('div');holder.innerHTML=html.trim();const row=holder.firstElementChild;section.querySelector('[data-rows]').appendChild(row);total.value=String(Number(total.value)+1);wireRow(row);row.querySelector('select,input:not([type=hidden])')?.focus();});});
 const chartDataNode=document.querySelector('#chart-data');if(!chartDataNode||typeof Chart==='undefined')return;
 let data=JSON.parse(chartDataNode.textContent);
 Chart.defaults.font.family="'Times New Roman', Bite, 'Nirmala UI', serif";Chart.defaults.font.size=11;Chart.defaults.color='#536b60';
 if(window.matchMedia('(prefers-reduced-motion: reduce)').matches)Chart.defaults.animation=false;
 const options={responsive:true,maintainAspectRatio:false,interaction:{mode:'index',intersect:false},plugins:{legend:{display:false},tooltip:{backgroundColor:'#193f2c',padding:12,callbacks:{label:ctx=>ctx.dataset.label+': '+taka(ctx.parsed.y)}}},scales:{x:{grid:{display:false},border:{display:false},ticks:{maxTicksLimit:10,maxRotation:0}},y:{grid:{color:'#edf2e7',drawTicks:false},border:{display:false},ticks:{padding:12,maxTicksLimit:5,callback:v=>Math.abs(v)>=1000?'৳ '+(v/1000).toLocaleString('en-BD')+'k':'৳ '+v}}}};
 const salesNode=document.querySelector('#salesChart');let salesChart;
 if(salesNode){salesChart=new Chart(salesNode,{type:'line',data:{labels:data.labels,datasets:[{label:labels.salesLabel,data:data.sales,borderColor:'#377a57',backgroundColor:'#377a570d',borderWidth:2,pointRadius:0,pointHoverRadius:4,tension:.32,fill:true},{label:labels.profitLabel,data:data.profit,borderColor:'#e59860',borderWidth:2,pointRadius:0,pointHoverRadius:4,tension:.32,borderDash:[4,4]}]},options});}
 const adsNode=document.querySelector('#adsChart');if(adsNode)new Chart(adsNode,{type:'bar',data:{labels:data.labels,datasets:[{label:'Ads Run Costing',data:data.ads,backgroundColor:'#de9a60',borderRadius:4,maxBarThickness:28}]},options});
 const ordersNode=document.querySelector('#ordersChart');let ordersChart;if(ordersNode)ordersChart=new Chart(ordersNode,{type:'bar',data:{labels:data.labels,datasets:[{label:labels.ordersLabel,data:data.orders,backgroundColor:'#8aa67c',borderRadius:4,maxBarThickness:28}]},options:{...options,plugins:{legend:{display:false},tooltip:{callbacks:{label:ctx=>labels.ordersLabel+': '+ctx.parsed.y}}},scales:{...options.scales,y:{...options.scales.y,ticks:{precision:0,callback:v=>v}}}}});
 if(window.biteDashboard){setInterval(async()=>{if(document.hidden)return;try{const url=new URL(location.href);url.searchParams.set('format','json');const response=await fetch(url,{headers:{'X-Requested-With':'XMLHttpRequest'}});if(!response.ok||!response.headers.get('content-type')?.includes('application/json'))return;const fresh=await response.json();if(fresh.revision!==window.biteRevision||fresh.chart.labels.join(',')!==data.labels.join(',')){sessionStorage.setItem('bite-dashboard-scroll',String(scrollY));location.reload();return;}document.querySelectorAll('[data-stat]').forEach(el=>{const key=el.dataset.stat;el.textContent=key==='order_count'?fresh.stats[key]:taka(fresh.stats[key]);});if(salesChart){salesChart.data.labels=fresh.chart.labels;salesChart.data.datasets[0].data=fresh.chart.sales;salesChart.data.datasets[1].data=fresh.chart.profit;salesChart.update('none');}document.querySelector('#last-updated').textContent=labels.updatedLabel+' '+new Date().toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Dhaka'});}catch(e){}},60000);}
});
