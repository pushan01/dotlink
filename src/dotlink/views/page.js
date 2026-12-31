const toggle=document.querySelector('#auto');
let auto=['/','/metrics','/turns','/issues','/subscriptions','/traces'].includes(location.pathname),busy=false;
function label(){toggle.textContent=auto?'暂停 · 5s':'启用自动刷新'}
toggle.onclick=()=>{auto=!auto;label()};label();
setInterval(async()=>{
 if(!auto||busy||document.hidden||document.querySelector('details[open], input:focus, select:focus,dialog[open]')||getSelection().toString())return;
 busy=true;
 try{
 const r=await fetch(location.href,{cache:'no-store',signal:AbortSignal.timeout(4500)});
 if(r.redirected || r.status===401){location.replace('/login');return}
 const el=new DOMParser().parseFromString(await r.text(),'text/html').querySelector('#live');
 if(!r.ok||!el)throw Error();
 if(auto&&!document.querySelector('details[open], input:focus,select:focus'))document.querySelector('#live').replaceWith(el);
 label()
 }catch{toggle.textContent='刷新失败 · 重试中'}finally{busy=false}
},5000);
if(location.pathname==="/todos") toggle.hidden=true;
if(location.pathname==="/instructions"){
 toggle.hidden=true;
 document.querySelectorAll('[data-copy]').forEach(button=>{
  const label=button.textContent;
  button.onclick=async()=>{
   const el=document.getElementById(button.dataset.copy);
   try{await navigator.clipboard.writeText(el.textContent);button.textContent='已复制'}
   catch{getSelection().selectAllChildren(el);button.textContent='请手动复制'}
   setTimeout(()=>button.textContent=label,2500);
  };
 });
}

const nav=document.querySelector('nav');
const selected=nav?.querySelector('[aria-current="page"]');
if(selected && matchMedia('(max-width:800px)').matches){
 nav.scrollLeft=selected.offsetLeft-nav.offsetLeft-(nav.clientWidth-selected.offsetWidth)/2;
}
if(location.pathname==='/wechat'){
 toggle.hidden=true;
 const box=document.querySelector('#pair');
 if(box){
  const start=box.querySelector('#startPair'), cancel=box.querySelector('#cancelPair'), qr=box.querySelector('#pairQR'), form=box.querySelector('#pairCode'), msg=box.querySelector('#pairStatus');
  let id='', seq=0,timer,expiry;
  const labels={wait:'等待扫码…',scaned:'已扫码，等待手机确认。',scanned:'已扫码，等待手机确认。',need_verifycode:'请填写手机上显示的配对数字。',different:'与原绑定身份不一致，未替换。',expired:'二维码已过期，请重新生成。',cancelled:'已取消。',confirmed:'绑定成功。',error:'登录未完成，请稍后刷新重试。'};
  function reset(text){
   seq++;clearTimeout(timer);clearTimeout(expiry);id='';start.disabled=false;form.hidden=cancel.hidden=qr.hidden=true;form.reset();qr.removeAttribute('src');msg.textContent=text;
  }
  async function post(op,code=''){
   const r=await fetch('/wechat/pair',{method:'POST',body:new URLSearchParams({op,code,id,csrf:box.dataset.csrf}),cache:'no-store'});
   if(!r.ok)throw new Error(r.status===429?'请等待 5 秒再生成。':r.status===409?'登录状态已变化，或其他设备正在扫码。请稍后刷新。':labels.error);
   return r.json();
  }
  async function step(op,code=''){
   const n=seq;
   try{
    const data=await post(op,code);
    if(n!==seq)return;
    if(data.image){id=data.id;qr.src='data:image/png;base64,'+data.image;qr.hidden=cancel.hidden=false;}
    const state=data.status;
    msg.textContent=labels[state]||labels.error;
    if(state==='need_verifycode'){form.hidden=false;form.querySelector('input').focus();return}
    if(['wait','scanned','scaned'].includes(state)){timer=setTimeout(()=>step('poll'),1500);return}
    reset(msg.textContent);
    if(state==='confirmed')location.reload();
   }catch(e){if(n===seq)reset(e.message||labels.error)}
  }
  start.onclick=()=>{reset('正在获取二维码…');start.disabled=true;expiry=setTimeout(()=>reset(labels.expired),180000);step('start')};
  cancel.onclick=()=>{post('cancel').catch(()=>{});reset(labels.cancelled)};
  form.onsubmit=e=>{e.preventDefault();const code=form.querySelector('input').value;form.hidden=true;form.reset();step('poll',code)};
 }
}
