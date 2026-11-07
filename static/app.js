document.addEventListener('DOMContentLoaded',()=>{
 const body=document.body;
 const labels=body.dataset;
 document.querySelector('[data-menu-toggle]')?.setAttribute('aria-expanded',String(innerWidth>980));
 if(window.biteDashboard){const saved=sessionStorage.getItem('bite-dashboard-scroll');if(saved){sessionStorage.removeItem('bite-dashboard-scroll');requestAnimationFrame(()=>scrollTo(0,Number(saved)));}}
 document.querySelector('[data-menu-toggle]')?.addEventListener('click',()=>{if(innerWidth<=980){body.classList.toggle('menu-open');}else{body.classList.toggle('sidebar-collapsed');}document.querySelector('[data-menu-toggle]').setAttribute('aria-expanded',String(innerWidth<=980?body.classList.contains('menu-open'):!body.classList.contains('sidebar-collapsed')));});
 document.querySelector('[data-close-menu]')?.addEventListener('click',()=>body.classList.remove('menu-open'));
 document.addEventListener('keydown',e=>{if(e.key==='Escape')body.classList.remove('menu-open');});
 document.querySelectorAll('[data-confirm]').forEach(form=>form.addEventListener('submit',e=>{if(!confirm(form.dataset.confirm))e.preventDefault();}));
 document.querySelectorAll('form').forEach(form=>form.addEventListener('submit',e=>{if(e.defaultPrevented)return;if(form.dataset.submitting){e.preventDefault();return;}form.dataset.submitting='1';form.querySelectorAll('[data-submit]').forEach(b=>{b.setAttribute('aria-busy','true');b.style.pointerEvents='none';b.textContent=labels.working;});}));
 const catalogueNode=document.querySelector('#product-catalogue');
 const catalogue=catalogueNode?JSON.parse(catalogueNode.textContent):null;
 const taka=v=>'৳ '+Number(v).toLocaleString('en-BD',{minimumFractionDigits:2,maximumFractionDigits:2});
 function refreshRow(row,changed=false){
  if(!catalogue)return;const selector=row.querySelector('select[name$="-product"]');if(!selector)return;const p=catalogue[selector.value];const hint=row.querySelector('.item-cost-hint');if(!p){if(hint)hint.textContent='';return;}
  const price=row.querySelector('input[name$="-price"]'),count=row.querySelector('input[name$="-quantity"]'),discount=row.querySelector('input[name$="-discount"]'),gift=row.querySelector('input[name$="-gift"]');
  if(changed&&price)price.value=gift?.checked?'0':p.price;
  if(gift?.checked&&price)price.value='0';
  if(hint){
   const margin=(Number(price?.value||0)-Number(p.cost))*Number(count?.value||0)-Number(discount?.value||0);
   const values={cost:taka(p.cost),stock:p.stock,unit:p.unit,margin:taka(margin)};
   hint.textContent=p.cost===null?labels.unknownCost:labels.costHint.replace(/\{(cost|stock|unit|margin)\}/g,(_,key)=>values[key]);
  }
 }
 function wireRow(row){row.querySelectorAll('input,select').forEach(input=>input.addEventListener('change',()=>{if(input.name.endsWith('-DELETE'))row.classList.toggle('deleted',input.checked);refreshRow(row,input.tagName==='SELECT'&&input.name.endsWith('-product'));}));row.querySelectorAll('input[type=number]').forEach(input=>input.addEventListener('input',()=>refreshRow(row)));refreshRow(row);}
 document.querySelectorAll('[data-formset]').forEach(section=>{const prefix=section.dataset.formset;const total=section.querySelector(`input[name="${prefix}-TOTAL_FORMS"]`);section.querySelectorAll('[data-rows]>.item-row').forEach(wireRow);section.querySelector('[data-add-row]')?.addEventListener('click',()=>{const html=section.querySelector('[data-empty-row]').innerHTML.replaceAll('__prefix__',total.value);const holder=document.createElement('div');holder.innerHTML=html.trim();const row=holder.firstElementChild;section.querySelector('[data-rows]').appendChild(row);total.value=String(Number(total.value)+1);wireRow(row);row.querySelector('select,input:not([type=hidden])')?.focus();});});
 const chartDataNode=document.querySelector('#chart-data');if(!chartDataNode||typeof Chart==='undefined')return;
 let data=JSON.parse(chartDataNode.textContent);
 Chart.defaults.font.family="Bite, Nirmala UI, sans-serif";Chart.defaults.font.size=10;Chart.defaults.color='#8b9a83';
 const options={responsive:true,maintainAspectRatio:false,interaction:{mode:'index',intersect:false},plugins:{legend:{display:false},tooltip:{backgroundColor:'#193f2c',padding:12,callbacks:{label:ctx=>ctx.dataset.label+': '+taka(ctx.parsed.y)}}},scales:{x:{grid:{display:false},border:{display:false},ticks:{maxTicksLimit:10,maxRotation:0}},y:{grid:{color:'#edf2e7',drawTicks:false},border:{display:false},ticks:{padding:12,maxTicksLimit:5,callback:v=>Math.abs(v)>=1000?'৳ '+(v/1000).toLocaleString('en-BD')+'k':'৳ '+v}}}};
 const salesNode=document.querySelector('#salesChart');let salesChart;
 if(salesNode){salesChart=new Chart(salesNode,{type:'line',data:{labels:data.labels,datasets:[{label:labels.salesLabel,data:data.sales,borderColor:'#377a57',backgroundColor:'#377a570d',borderWidth:2,pointRadius:0,pointHoverRadius:4,tension:.32,fill:true},{label:labels.profitLabel,data:data.profit,borderColor:'#e59860',borderWidth:2,pointRadius:0,pointHoverRadius:4,tension:.32,borderDash:[4,4]}]},options});}
 const adsNode=document.querySelector('#adsChart');if(adsNode)new Chart(adsNode,{type:'bar',data:{labels:data.labels,datasets:[{label:'Ads Run Costing',data:data.ads,backgroundColor:'#de9a60',borderRadius:4,maxBarThickness:28}]},options});
 const ordersNode=document.querySelector('#ordersChart');let ordersChart;if(ordersNode)ordersChart=new Chart(ordersNode,{type:'bar',data:{labels:data.labels,datasets:[{label:labels.ordersLabel,data:data.orders,backgroundColor:'#8aa67c',borderRadius:4,maxBarThickness:28}]},options:{...options,plugins:{legend:{display:false},tooltip:{callbacks:{label:ctx=>labels.ordersLabel+': '+ctx.parsed.y}}},scales:{...options.scales,y:{...options.scales.y,ticks:{precision:0,callback:v=>v}}}}});
 if(window.biteDashboard){setInterval(async()=>{if(document.hidden)return;try{const url=new URL(location.href);url.searchParams.set('format','json');const response=await fetch(url,{headers:{'X-Requested-With':'XMLHttpRequest'}});if(!response.ok||!response.headers.get('content-type')?.includes('application/json'))return;const fresh=await response.json();if(fresh.revision!==window.biteRevision||fresh.chart.labels.join(',')!==data.labels.join(',')){sessionStorage.setItem('bite-dashboard-scroll',String(scrollY));location.reload();return;}document.querySelectorAll('[data-stat]').forEach(el=>{const key=el.dataset.stat;el.textContent=key==='order_count'?fresh.stats[key]:taka(fresh.stats[key]);});if(salesChart){salesChart.data.labels=fresh.chart.labels;salesChart.data.datasets[0].data=fresh.chart.sales;salesChart.data.datasets[1].data=fresh.chart.profit;salesChart.update('none');}document.querySelector('#last-updated').textContent=labels.updatedLabel+' '+new Date().toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Dhaka'});}catch(e){}},60000);}
});
