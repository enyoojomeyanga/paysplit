// Same-origin API client. Session token is memory-only, never persisted.
const view=document.querySelector('#view'), nav=document.querySelector('#nav'), notice=document.querySelector('#notice'), heading=document.querySelector('h1'), intro=document.querySelector('main > p'), logout=document.querySelector('#logout');
let token='', identity=null, page='Sign in', generation=0, authEmail='', ruleFor='';
const el=(tag,text,attrs={})=>{const n=document.createElement(tag);if(text!==null)n.textContent=String(text);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));return n};
const money=v=>Number.isSafeInteger(v)?new Intl.NumberFormat('en-NG',{style:'currency',currency:'NGN'}).format(v/100):'Unavailable';
const human=v=>String(v??'Unavailable').replaceAll('_',' ');
function say(text='',error=false){notice.textContent=text;notice.classList.toggle('error',error)}
async function api(path,method='GET',body,requestToken=token){const headers={Accept:'application/json'};if(requestToken)headers.Authorization='Bearer '+requestToken;if(body!==undefined)headers['Content-Type']='application/json';let r;
try{r=await fetch('/v1'+path,{method,headers,body:body===undefined?undefined:JSON.stringify(body),cache:'no-store',credentials:'same-origin',redirect:'error'})}catch{throw Error('Network unavailable. Please try again.')}
if(!r.ok){let d;try{d=await r.json()}catch{}if(r.status===401&&requestToken&&requestToken===token){token='';identity=null;show('Sign in')}const error=Error(r.status===404?'This feature or record is unavailable.':human(d?.error?.code||'Request failed')+'.');error.code=d?.error?.code;throw error}return r.json()}
function button(text,fn,secondary=false){const b=el('button',text,{type:'button'});if(secondary)b.className='secondary';b.addEventListener('click',async()=>{b.disabled=true;say();try{await fn()}catch(e){say(e.message,true)}finally{b.disabled=false}});return b}
function card(title,...children){const n=el('section',null,{class:'card'});n.append(el('h2',title),...children);return n}
function table(headers,rows){if(!rows.length)return el('p','No records yet.',{class:'muted'});const wrap=el('div',null,{class:'table-wrap',tabindex:'0',role:'region','aria-label':headers.join(', ')}),t=el('table',null),head=el('thead',null),tr=el('tr',null);headers.forEach(h=>tr.append(el('th',h,{scope:'col'})));head.append(tr);t.append(head);const body=el('tbody',null);rows.forEach(row=>{const r=el('tr',null);row.forEach(v=>{const cell=el('td',null);cell.append(v instanceof Node?v:document.createTextNode(String(v??'—')));r.append(cell)});body.append(r)});t.append(body);wrap.append(t);return wrap}
function form(fields,submit,action){const f=el('form',null);for(const field of fields){const [name,label,type='text',options,optional=false,initial='']=field;const id='field-'+name+'-'+Math.random().toString(36).slice(2);f.append(el('label',label,{for:id}));let input;if(type==='select'){input=el('select',null,{id,name,required:''});options.forEach(([v,l])=>input.append(el('option',l,{value:v})));}else{input=el('input',null,{id,name,type,required:'',maxlength:128});if(type==='number'){input.min='0';input.step='1'}if(type==='password')input.autocomplete=name==='current_password'||(name==='password'&&page==='Sign in')?'current-password':'new-password';if(type==='email')input.autocomplete='email'}if(optional)input.removeAttribute('required');input.value=initial||input.value;f.append(input)}const b=el('button',submit,{type:'submit'});f.append(b);let busy=false;f.addEventListener('submit',async e=>{e.preventDefault();if(busy)return;busy=true;const version=generation,values=Object.fromEntries(new FormData(f)),controls=[...f.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled)')];controls.forEach(x=>x.disabled=true);say();try{await action(values,e.submitter)}catch(e){if(version===generation)say(e.message,true)}finally{busy=false;controls.forEach(x=>x.disabled=false)}});return f}
function actions(...nodes){const d=el('div',null,{class:'actions'});d.append(...nodes);return d}
function amount(v){if(!/^[0-9]+$/.test(v)||!Number.isSafeInteger(Number(v)))throw Error('Enter a whole number.');return Number(v)}
function hundredths(v,label){const m=/^([0-9]{1,12})(?:\.([0-9]{1,2}))?$/.exec(String(v).trim());if(!m)throw Error('Enter '+label+' with at most two decimal places.');return Number(m[1])*100+Number((m[2]||'').padEnd(2,'0'))}
const naira=v=>hundredths(v,'an amount in naira');
const personName=r=>[r.first_name,r.last_name].filter(Boolean).join(' ')||r.id;
const customerPages=['Overview','Onboarding','Wallets','Beneficiaries','Split rules','Run now','Transactions','Notifications','Settings'];
const adminPages=['Admin overview','Users','Salary receipts','Test pay-ins','Events','Reservations','Outbound','Mail queue','Settings'];
const navTitles={'Overview':'Dashboard','Wallets':'My wallet','Split rules':'Split rules','Transactions':'Transactions','Admin overview':'Overview','Users':'Manage users'};
const navIcons={'Overview':'⌂','Transactions':'↔','Wallets':'▤','Split rules':'◫','Admin overview':'⌂','Users':'♙','Settings':'⚙'};
function navigation(){
 nav.replaceChildren();nav.hidden=!identity;logout.hidden=!identity;if(!identity)return;
 const admin=identity.role==='admin',all=admin?adminPages:customerPages;
 const primary=admin?['Admin overview','Users','Settings']:['Overview','Transactions','Wallets','Split rules'];
 const primaryGroup=el('div',null,{class:'nav-primary'}),more=el('details',null,{class:'nav-more'}),extra=el('div',null,{class:'nav-extra'});
 function navButton(p){const b=button('',()=>show(p),true);b.setAttribute('aria-label',p);b.append(el('span',navIcons[p]||'·',{class:'nav-icon','aria-hidden':'true'}),el('span',navTitles[p]||p,{class:'nav-name'}));if(p===page)b.setAttribute('aria-current','page');return b}
 for(const p of primary)primaryGroup.append(navButton(p));
 for(const p of all.filter(x=>!primary.includes(x)))extra.append(navButton(p));
 more.append(el('summary','More'),extra);nav.append(primaryGroup,more);
}
const authMark=el('div',null,{class:'auth-mark','aria-hidden':'true'});
heading.before(authMark);
// Public screens have independent history entries. Neither codes, email addresses
// nor passwords appear in URLs or persistent browser storage.
const authRoutes={'Sign in':'sign-in','Register':'create-account','Verify email':'verify-email','Resend verification':'resend-verification','Forgot password':'forgot-password','Reset password':'reset-password'};
const authCopy={
 'Sign in':['Sign in','Welcome back. Enter your details to access PaySplit.'],
 'Register':['Create your account','Enter your details to get started with PaySplit.'],
 'Verify email':['Verify your email','Enter the one-time verification code from your email to activate your account.'],
 'Resend verification':['Resend verification code','Enter your email address to request a new verification code.'],
 'Forgot password':['Forgot password?','Enter your email address and we’ll send reset instructions if the account is eligible.'],
 'Reset password':['Reset your password','Enter the code from your email and choose a new password.'],
 'Email verified':['Email verified','Your email is verified. Sign in to continue to your account.'],
 'Password reset':['Password reset','Your password has been updated. Sign in using your new password.']
};
function authFromURL(){return Object.keys(authRoutes).find(p=>'#'+authRoutes[p]===location.hash)||'Sign in'}
function show(next,{historyMode='push',message='',error=false}={}){
 if(next!=='Split rules'||!identity)ruleFor='';
 page=next;const version=++generation,guest=!identity;
 if(guest&&historyMode!=='none'){
  const destination='#'+(authRoutes[next]||authRoutes['Sign in']);
  if(location.hash!==destination)history[historyMode==='replace'?'replaceState':'pushState'](null,'',destination);
 }else if(!guest&&location.hash)history.replaceState(null,'',location.pathname+location.search);
 view.replaceChildren(el('p','Loading…',{role:'status'}));say(message,error);
 document.body.dataset.mode=guest?'guest':'member';document.body.dataset.page=next;authMark.hidden=!guest;
 heading.textContent=guest?(authCopy[next]?.[0]||next):next;
 intro.textContent=guest?(authCopy[next]?.[1]||''):('Dashboard / '+(navTitles[next]||next));
 document.title=guest?'PaySplit | '+(authCopy[next]?.[0]||next):'PaySplit | '+next;
 navigation();document.querySelector('main').focus();
 render(next).then(node=>{if(version===generation&&node)view.replaceChildren(node)}).catch(e=>{if(version===generation){view.replaceChildren();say(e.message,true)}});
}
function syncAuthRoute(){if(!identity){const next=authFromURL();if(next!==page){show(next,{historyMode:'none'});}}}
window.addEventListener('popstate',syncAuthRoute);
window.addEventListener('hashchange',syncAuthRoute);
function authLink(label,destination){
 const a=el('a',label,{href:'#'+authRoutes[destination],class:'auth-link'});
 a.addEventListener('click',e=>{if(e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;e.preventDefault();show(destination)});
 return a;
}
function authPrompt(text,label,destination){
 const p=el('p',null,{class:'auth-prompt'});p.append(document.createTextNode(text+' '),authLink(label,destination));return p;
}
function authError(e){
 const messages={INVALID_CREDENTIALS:'The email address or password is incorrect.',PASSWORD_LENGTH:'Choose a password with at least 15 characters.',PASSWORD_MISMATCH:'The passwords do not match.',INVALID_OR_EXPIRED_TOKEN:'This code is invalid or expired. Request a new code and try again.',RATE_LIMITED:'Too many attempts. Please wait before trying again.',SANDBOX_INVITE_REQUIRED:'This test environment requires an invitation.',EMAIL_VERIFICATION_REQUIRED:'Verify your email before signing in.'};
 return messages[e.code]||e.message;
}
function authForm(fields,label,action){
 const f=form(fields,label,async d=>{
  const version=generation;
  try{await action(d,version)}catch(e){if(version===generation)say(authError(e),true)}
 });
 f.classList.add('auth-form');
 for(const input of f.querySelectorAll('input')){
  if(input.name==='email'){input.placeholder='you@example.com';input.maxLength=254}
  if(['first_name','last_name'].includes(input.name)){input.maxLength=80;input.autocomplete=input.name==='first_name'?'given-name':'family-name'}
  if(input.name==='token'){input.placeholder='Paste the code from your email';input.minLength=32;input.autocomplete='one-time-code';input.spellcheck=false;input.autocapitalize='none'}
  if(input.type==='password'){
   const isNew=page==='Register'||page==='Reset password';
   if(isNew)input.minLength=15;
   input.autocomplete=isNew?'new-password':'current-password';
   const wrap=el('div',null,{class:'auth-password'});
   input.before(wrap);wrap.append(input);
   const toggle=el('button','Show',{type:'button',class:'auth-password-toggle','aria-label':'Show '+(input.name==='confirm_password'?'confirmation password':'password'),'aria-pressed':'false'});
   toggle.addEventListener('click',()=>{const reveal=input.type==='password';input.type=reveal?'text':'password';toggle.textContent=reveal?'Hide':'Show';toggle.setAttribute('aria-pressed',String(reveal));toggle.setAttribute('aria-label',(reveal?'Hide':'Show')+' '+(input.name==='confirm_password'?'confirmation password':'password'))});
   wrap.append(toggle);
  }
 }
 return f;
}
function renderAuth(p){
 const n=el('section',null,{class:'auth-card','aria-label':authCopy[p]?.[0]||p});
 const email=['email','Email address','email',null,false,authEmail],pass=['password','Password','password'],confirm=['confirm_password','Confirm password','password'],code=['token',p==='Reset password'?'Password reset code':'Email verification code'];
 const add=(fields,label,fn)=>{const f=authForm(fields,label,fn);n.append(f);return f};
 if(p==='Sign in'){
  const f=add([email,pass],'Sign in',async(d,version)=>{
   authEmail=d.email;
   let r;
   try{r=await api('/auth/login','POST',d)}catch(e){
    if(version===generation&&e.code==='EMAIL_VERIFICATION_REQUIRED'){show('Verify email',{message:'Verify your email to finish signing in. If you need another code, request one below.'});return}
    throw e;
   }
   if(version!==generation){await api('/auth/logout','POST',undefined,r.access_token).catch(()=>{});return}
   const me=await api('/auth/me','GET',undefined,r.access_token);
   if(version!==generation){await api('/auth/logout','POST',undefined,r.access_token).catch(()=>{});return}
   token=r.access_token;identity=me;authEmail='';show(identity.role==='admin'?'Admin overview':'Overview');
  });
  const recovery=el('div',null,{class:'auth-recovery'});recovery.append(authLink('Forgot password?','Forgot password'));f.querySelector('button[type=submit]').before(recovery);
  n.append(authPrompt('Don’t have an account?','Create an account','Register'));
 }else if(p==='Register'){
  const f=add([['first_name','First name'],['last_name','Last name'],email,pass,confirm],'Create account',async(d,version)=>{
   if(d.password!==d.confirm_password)throw Error('The passwords do not match.');
   await api('/auth/register','POST',d);
   if(version!==generation)return;
   authEmail=d.email;show('Verify email',{message:'If your registration is eligible, check your inbox or spam folder for the verification code.'});
  });
  f.querySelector('input[name=password]').closest('.auth-password').after(el('small','At least 15 characters.',{class:'auth-hint'}));
  n.append(authPrompt('Already have an account?','Sign in','Sign in'));
 }else if(p==='Verify email'){
  add([code],'Verify email',async(d,version)=>{
   await api('/auth/verify-email','POST',{token:d.token.trim()});
   if(version===generation)show('Email verified',{historyMode:'replace'});
  });
  n.append(authPrompt('Didn’t receive the code?','Resend verification code','Resend verification'),authPrompt('','Back to sign in','Sign in'));
 }else if(p==='Resend verification'){
  add([email],'Send verification code',async(d,version)=>{
   await api('/auth/resend-verification','POST',d);
   if(version!==generation)return;
   authEmail=d.email;show('Verify email',{historyMode:'replace',message:'If your account is eligible, a new verification code has been requested.'});
  });
  n.append(authPrompt('','Back to email verification','Verify email'),authPrompt('','Back to sign in','Sign in'));
 }else if(p==='Forgot password'){
  add([email],'Send reset code',async(d,version)=>{
   await api('/auth/forgot-password','POST',d);
   if(version!==generation)return;
   authEmail=d.email;show('Reset password',{message:'If the account is eligible, check your inbox or spam folder for a reset code.'});
  });
  n.append(authPrompt('Already have a reset code?','Reset password','Reset password'),authPrompt('','Back to sign in','Sign in'));
 }else if(p==='Reset password'){
  const f=add([code,['password','New password','password'],confirm],'Reset password',async(d,version)=>{
   if(d.password!==d.confirm_password)throw Error('The passwords do not match.');
   await api('/auth/reset-password','POST',{...d,token:d.token.trim()});
   if(version===generation)show('Password reset',{historyMode:'replace'});
  });
  f.querySelector('input[name=password]').closest('.auth-password').after(el('small','At least 15 characters.',{class:'auth-hint'}));
  n.append(authPrompt('Need another code?','Request a new code','Forgot password'),authPrompt('','Back to sign in','Sign in'));
 }else{
  const complete=button('Continue to sign in',()=>show('Sign in',{historyMode:'replace'}));complete.className='auth-complete';n.append(complete);
 }
 return n;
}
function svgNode(tag,attrs={},text=null){const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));if(text!==null)n.textContent=text;return n}
function panel(title,action,...children){const n=el('section',null,{class:'card'}),h=el('div',null,{class:'panel-heading'});h.append(el('h2',title));if(action)h.append(action);n.append(h,...children);return n}
function moneySafe(v){return Number.isSafeInteger(v)&&v>=0?v:0}
function greeting(){const hour=Number(new Intl.DateTimeFormat('en-GB',{hour:'2-digit',hourCycle:'h23',timeZone:'Africa/Lagos'}).format(new Date()));return hour<12?'Good morning':hour<18?'Good afternoon':'Good evening'}
function nameOf(){return identity?.first_name||identity?.email?.split('@')[0]||'there'}
function dateLabel(v,withTime=false){if(!v)return 'Not set';const t=new Date(v);return Number.isNaN(t.valueOf())?'Not recorded':new Intl.DateTimeFormat('en-NG',{day:'numeric',month:'short',year:'numeric',...(withTime?{hour:'2-digit',minute:'2-digit',timeZoneName:'short'}:{}),timeZone:'Africa/Lagos'}).format(t)}
function statusPill(v){const status=human(v),cls=['successful','succeeded','active','eligible'].includes(String(v).toLowerCase())?'good':['failed','reversed','rejected'].includes(String(v).toLowerCase())?'bad':'';return el('span',status,{class:'status-pill '+cls})}
function partitionGraph(d){
 const n=el('div',null,{class:'partition'}),svg=svgNode('svg',{viewBox:'0 0 220 220','aria-hidden':'true',focusable:'false'}),r=83,c=2*Math.PI*r;
 const data=[moneySafe(d.wallet_balance_minor),moneySafe(d.beneficiary_settled_minor),moneySafe(d.salary_available_minor),moneySafe(d.reserved_minor)];
 const total=data.reduce((a,b)=>a+b,0);
 svg.append(svgNode('circle',{cx:110,cy:110,r,fill:'none',stroke:'#ebebeb','stroke-width':13}));
 let offset=0;for(let i=0;i<data.length;i++){const len=total?data[i]/total*c:0;if(len>0)svg.append(svgNode('circle',{cx:110,cy:110,r,fill:'none',stroke:['#33a7f5','#17191c','#b7ddf8','#7c7c7c'][i],'stroke-width':13,'stroke-dasharray':len+' '+c,'stroke-dashoffset':-offset,transform:'rotate(-90 110 110)'}));offset+=len}
 const center=el('div',null,{class:'partition-center'});center.append(el('small','Salary account remainder'),el('strong',money(d.salary_available_minor)),el('small',total?Math.round(data[2]*100/total)+'% of represented funds':'No recorded funds'));
 n.append(svg,center);return n
}
function cashGraph(rows){
 // Bounded view of recorded transactions, not an invented monthly total.
 const cycles=new Map();
 for(const x of rows){if(x.status!=='successful'||!/^\d{4}-\d{2}$/.test(x.cycle||''))continue;const v=cycles.get(x.cycle)||{incoming:0,outgoing:0};if(x.kind==='salary')v.incoming+=moneySafe(x.actual_minor);else v.outgoing+=moneySafe(x.actual_minor);cycles.set(x.cycle,v)}
 const values=[...cycles].sort((a,b)=>a[0].localeCompare(b[0])).slice(-6);
 if(!values.length){const n=el('div',null,{class:'chart-empty'});n.append(el('strong','No activity yet'),el('small','Confirmed salary and allocations will appear here.'));return n}
 const svg=svgNode('svg',{class:'cash-chart',viewBox:'0 0 600 230',role:'img','aria-label':values.map(([k,v])=>k+': net inflow '+money(v.incoming)+', allocations '+money(v.outgoing)).join('; ')});
 const max=Math.max(1,...values.flatMap(([,v])=>[v.incoming,v.outgoing])),step=520/values.length;
 for(const y of [25,65,105,145,185])svg.append(svgNode('line',{x1:44,x2:584,y1:y,y2:y,class:y===105?'chart-zero':'chart-grid'}));
 for(let i=0;i<values.length;i++){const [cycle,v]=values[i],x=44+step*(i+.5),w=Math.min(38,step*.35),h1=80*v.incoming/max,h2=80*v.outgoing/max;
 if(h1)svg.append(svgNode('rect',{x:x-w/2,y:105-h1,width:w,height:h1,rx:4,class:'chart-in'}));
 if(h2)svg.append(svgNode('rect',{x:x-w/2,y:105,width:w,height:h2,rx:4,class:'chart-out'}));
 svg.append(svgNode('text',{x,y:212,'text-anchor':'middle',class:'chart-label'},cycle))}
 svg.append(svgNode('text',{x:39,y:109,'text-anchor':'end',class:'chart-label'},'0'));
 return svg
}
async function namesById(){const [w,b]=await Promise.all(['wallet','beneficiary'].map(k=>api('/wallet-ledger/destinations?kind='+k)));return Object.fromEntries([...w,...b].map(d=>[d.id,d.name]))}
function splitReport(run,names){
 const rows=run.allocations;
 const total=kind=>rows.filter(a=>a.kind===kind&&a.status==='successful').reduce((sum,a)=>sum+a.requested,0);
 const recorded=rows.find(a=>a.recorded_at)?.recorded_at;
 const reasons={skipped_zero:'Skipped · zero amount',skipped_insufficient:'Skipped · insufficient funds',skipped_fee_unapproved:'Skipped · fee cap missing',reserved:'Pending · reserved',waiting:'Pending · waiting'};
 return card('Split result · '+run.cycle,
  el('p','Status: '+human(run.status)+' · '+(recorded?dateLabel(recorded,true):'Date not recorded')),
  el('p','Gross salary: '+money(run.gross)+' · Net salary: '+money(run.net)),
  el('p','Allocated to wallets: '+money(total('wallet'))+' · Transferred to beneficiaries: '+money(total('beneficiary'))),
  table(['Priority','Rule','Destination','Requested','Actual principal','Status'],rows.map(a=>[
   a.priority??'Not recorded',a.rule_id??'Not recorded',names[a.destination_id]||a.destination_id,
   money(a.requested),a.status==='successful'?money(a.requested):money(0),reasons[a.status]||human(a.status)
  ])),el('small','Destination names are current. Only successful allocations count toward totals.'));
}
async function render(p){
if(!identity)return renderAuth(p);
if(p==='Overview'){
 const [d,prefs,rows,wallets,notifications]=await Promise.all([api('/wallet-ledger/summary'),api('/wallet-ledger/preferences'),api('/wallet-ledger/transactions?limit=100'),api('/wallet-ledger/destinations?kind=wallet'),api('/notifications')]);
 const n=el('div',null,{class:'dashboard'});
 const hero=el('section',null,{class:'hero'}),hello=el('div',null);
 hello.append(el('div',greeting()+', '+nameOf()+'!',{class:'hero-title'}),el('p',new Intl.DateTimeFormat('en-NG',{weekday:'long',day:'numeric',month:'long',year:'numeric',timeZone:'Africa/Lagos'}).format(new Date()),{class:'hero-date'}));
 const note=el('div',null,{class:'hero-notice'});note.append(el('small','Notification'),el('p',!d.eligible?'Complete identity verification to unlock salary allocations.':notifications.length?human(notifications[0].event):'You are up to date.'),button('View notifications ›',()=>show('Notifications'),true));
 hero.append(hello,note,actions(button('Transactions',()=>show('Transactions'),true),button('+ Create wallet',()=>show('Wallets'))));n.append(hero);
 const access=el('section',null,{class:'access-banner'}),msg=el('div',null),controls=actions();
 msg.append(el('strong',d.eligible?'Verification approved.':'Verification required before financial actions.'),el('small',d.funding_account_bound?'Salary account bound.':'Complete onboarding to get your salary funding account.'));
 controls.append(button(d.eligible?'Manage onboarding':'Complete onboarding →',()=>show('Onboarding'),d.eligible));
 if(d.eligible&&d.funding_account_bound&&d.salary_available_minor>0)controls.append(button('Review available salary',()=>show('Run now')));
 access.append(msg,controls);n.append(access);
 const grid=el('div',null,{class:'grid dashboard-metrics'});
 const available=card('Salary account balance',el('div',money(d.salary_available_minor),{class:'metric'}),el('small','Available salary · NGN'));
 if(d.funding_account_bound)available.append(button('View account details ›',async()=>{
  const r=await api('/onboarding/salary-account');const detail=card('Salary funding account',table(['Bank','Account name','Account number'],r.accounts.map(a=>[a.bankName,a.accountName,a.accountNumber])));available.append(detail);
 },true));else available.append(button('Configure account ›',()=>show('Onboarding'),true));
 const allocated=moneySafe(d.wallet_allocated_minor)+moneySafe(d.beneficiary_settled_minor);
 grid.append(available,card('Split allocation',el('div',money(allocated),{class:'metric'}),el('small','Successful allocations · all history')),card('Savings balance',el('div',money(d.wallet_balance_minor),{class:'metric'}),el('small','Total in wallets')),card('Expected next split run',el('small','Expected salary: '+dateLabel(prefs.next_expected_salary_date)),el('div',dateLabel(prefs.next_expected_split_date),{class:'metric'}),el('small','Estimate only · confirmed salary required'),button('Manage salary date ›',()=>show('Settings'),true)));n.append(grid);
 const left=el('div',null,{class:'dashboard-column'}),right=el('div',null,{class:'dashboard-column'}),lower=el('div',null,{class:'dashboard-lower'});
 const legend=el('div',null,{class:'chart-legend'});legend.append(el('span','Net salary received',{class:'legend-item'}),el('span','Successful allocations',{class:'legend-item out'}));
 const cash=panel('Salary allocation & split cash flow',null,el('div',money(d.gross_received_minor),{class:'metric'}),el('small','Gross salary received · all history'),legend,cashGraph(rows),el('small','Chart uses up to 100 most recent recorded transactions.'));cash.classList.add('cash-panel');
 const recent=panel('Recent activity & splits',button('View full history ›',()=>show('Transactions'),true),table(['Destination / activity','Date','Status','Amount'],rows.slice(0,5).map(x=>[wallets.find(w=>w.id===x.destination_id)?.name||x.description,dateLabel(x.recorded_at,true),statusPill(x.status),money(x.actual_minor)])));recent.classList.add('recent-panel');
 const parts=el('div',null,{class:'partition-legend'});
 for(const [label,value] of [['Savings wallets',d.wallet_balance_minor],['Transfers & bills',d.beneficiary_settled_minor]]){const k=el('div',null);k.append(el('strong',money(value)),el('small',label));parts.append(k)}
 const partition=panel('Salary partition',button('See rules ›',()=>show('Split rules'),true),partitionGraph(d),parts,el('small','Current balances and completed payouts · all history.'));partition.classList.add('partition-panel');
 const walletList=el('div',null,{class:'wallet-list'});
 for(const w of wallets.slice(0,4)){const item=el('div',null,{class:'wallet-item'}),label=el('div',null,{class:'wallet-name'}),text=el('div',null);text.append(el('strong',w.name),el('small',w.category||'Savings'));label.append(el('span',null,{class:'wallet-color','aria-hidden':'true'}),text);item.append(label,el('span',money(w.balance_minor)));walletList.append(item)}
 if(!wallets.length)walletList.append(el('p','No wallets yet.',{class:'muted'}),button('Create wallet',()=>show('Wallets')));
 const walletPanel=panel('Wallets',button('View all ›',()=>show('Wallets'),true),walletList);walletPanel.classList.add('wallet-panel');
 const feePanel=panel('Fees & reserved funds',null,...[['Incoming fees',d.incoming_fees_minor],['Transfer fees',d.payout_fees_minor],['Reserved funds',d.reserved_minor]].map(([k,v])=>el('p',k+': '+money(v))));feePanel.classList.add('fee-panel');
 left.append(cash,recent);right.append(partition,walletPanel,feePanel);lower.append(left,right);n.append(lower);return n
}
if(p==='Onboarding'){
 const d=await api('/onboarding'),n=card('Identity and salary account',el('p','Status: '+human(d.status)),form([['country','Country','select',[['NG','Nigeria']]],['phone','Nigerian mobile number','tel',null,false,d.phone||'']],'Save profile',async x=>{await api('/onboarding/profile','PUT',x);show(p)}));
 if(d.profile_complete&&!d.eligible){
  const methods=(d.direct_methods||[]).filter(m=>!d.direct_attempt||m===d.method);
  if(methods.length){
   const labels={NIN:'NIN',BVN:'BVN'},testIds={NIN:'70123456789',BVN:'22222222222'};
   const direct=card('Direct sandbox verification',el('p','Test identities only. Do not enter personal NIN, BVN or upload a real selfie. A provider-authorized test image is configured by the operator.'));
   const f=form([['method','Test identity method','select',methods.map(m=>[m,labels[m]])],['number','Sandbox test identifier','text']],'Verify and create salary account',async (x,b)=>{
    if(x.number!==testIds[x.method])throw Error('Use the documented sandbox test identifier.');
    const version=generation;b.textContent='Verifying…';
    try{await api('/onboarding/direct-verification','POST',x);if(version===generation)show(p,{message:'Sandbox verification and salary account creation complete.'});}
    catch(e){if(version===generation)show(p,{message:e.message,error:true})}
    finally{b.textContent='Verify and create salary account';}
   });
   const number=f.querySelector('[name=number]'),method=f.querySelector('[name=method]');
   number.maxLength=11;number.inputMode='numeric';number.pattern='[0-9]{11}';number.autocomplete='off';
   const hint=el('small','Use the documented test identifier: '+testIds[method.value],{class:'muted'});number.after(hint);
   method.addEventListener('change',()=>{number.value='';hint.textContent='Use the documented test identifier: '+testIds[method.value]});
   direct.append(f);n.append(direct);
  }
  if(!d.direct_attempt)n.append(form([['method','Identity method','select',[['BVN','BVN'],['NIN','NIN']]]],'Start verification',async x=>{await api('/onboarding/verification','POST',x);show(p)}));
  else if(!methods.length)n.append(el('p','Direct verification is not configured. Contact the sandbox operator.'));
  if(!d.direct_attempt&&d.verification_url){const url=new URL(d.verification_url);if(url.origin==='https://identity.dojah.io'&&url.pathname.startsWith('/verify/'))n.append(el('a','Open hosted identity verification',{href:url.href,target:'_blank',rel:'noopener noreferrer'}));n.append(actions(button('Refresh verification',async()=>{await api('/onboarding/refresh','POST');show(p)})))}
 }
 if(d.eligible)n.append(button('Get salary account',async()=>{const r=await api('/onboarding/salary-account','POST');n.append(card('Confirmed funding details',table(['Bank','Account name','Account number'],r.accounts.map(a=>[a.bankName,a.accountName,a.accountNumber]))))}));
 return n
}
if(p==='Wallets'||p==='Beneficiaries'){
 const kind=p==='Wallets'?'wallet':'beneficiary';
 const ds=await api('/wallet-ledger/destinations?kind='+kind);
 const categories=kind==='wallet'?['Savings','Emergency','Rent','Bills','Education','Travel','Investment','Other']:['Family','Personal','Rent','Utilities','Education','Bills','Other'];
 const n=card(p,actions(button('Wallets',()=>show('Wallets'),kind!=='wallet'),button('Beneficiaries',()=>show('Beneficiaries'),kind!=='beneficiary')),el('p',kind==='wallet'?'Organize savings without locking funds.':'Create a draft, then confirm independently resolved bank details.'));
 function fields(d={}){return [['name','Name','text',null,false,d.name||''],['category','Category','select',categories.map(x=>[x,x]),false,d.category||categories[0]],...(kind==='wallet'?[['target','Optional target (naira)','text',null,true,d.target==null?'':String(d.target/100)],['description','Optional description','text',null,true,d.description||'']]:[['narration','Optional payment narration','text',null,true,d.narration||'']])]}
 function payload(d){let target=null;if(d.target){if(!/^[0-9]{1,12}(?:\.[0-9]{1,2})?$/.test(d.target))throw Error('Enter a valid naira amount.');const [whole,frac='']=d.target.split('.');target=Number(whole)*100+Number(frac.padEnd(2,'0'));if(!Number.isSafeInteger(target)||target<=0)throw Error('Target must be positive.')}return {name:d.name,category:d.category,target,description:d.description||'',narration:d.narration||''}}
 function showDetails(d){
  const item=card(d.name,el('p',d.category||'Uncategorized'));
  if(kind==='wallet'){
   item.append(el('p','Balance: '+money(d.balance_minor)),el('p','Total allocated: '+money(d.allocated_minor)),el('p','Waiting allocations: '+money(d.pending_minor)));
   if(d.target!=null){item.append(el('p','Target: '+money(d.target)+' · '+(d.progress_basis_points/100).toFixed(1)+'% achieved'));const progress=el('progress',null,{max:10000,value:Math.min(10000,d.progress_basis_points),'aria-label':'Savings target progress'});item.append(progress)}
  }else{
   item.append(el('p',d.recipient?d.recipient.bank_code+' · '+d.recipient.account_number_masked+' · '+d.recipient.account_name:'Draft: bank details not yet resolved.'));
   if(d.recipient)item.append(button('Review and confirm bank details',async()=>{const r=await api('/wallet-ledger/beneficiaries/'+d.id+'/recipient');item.append(card('Confirm recipient',el('p',r.bankCode+' · '+r.accountNumber+' · '+r.accountName),actions(button('Approve',async()=>{await api('/wallet-ledger/beneficiaries/'+d.id+'/consent','PUT',{bank_code:r.bankCode,account_number:r.accountNumber,account_name:r.accountName});show(p)}),button('Revoke',async()=>{await api('/wallet-ledger/beneficiaries/'+d.id+'/consent','DELETE');show(p)},true))))}));
  }
  item.append(el('p',d.rule?'Linked rule: '+(d.rule.active?'active':'draft'):'No linked rule'),table(['Cycle','Requested','Status'],d.activity.map(x=>[x.cycle,money(x.requested),human(x.status)])),button('Edit details',()=>{item.append(form(fields(d),'Save changes',async x=>{await api('/wallet-ledger/destinations/'+d.id,'PUT',payload(x));show(p)}))},true),button('Remove destination',()=>{item.append(card('Confirm removal',el('p','History is retained. Removal is blocked if funds or pending allocations remain.'),button('Confirm removal',async()=>{await api('/wallet-ledger/destinations/'+d.id,'DELETE');show(p)})))},true));
  return item;
 }
 ds.forEach(d=>n.append(showDetails(d)));
 const creator=form(fields(),'Save',async(d,submitter)=>{const version=generation;const made=await api('/wallet-ledger/destinations','POST',{kind,...payload(d)});if(version!==generation)return;if(submitter?.value==='with-rule'){ruleFor=made.id;show('Split rules')}else show(p)});
 creator.append(el('button','Save and create rule',{type:'submit',class:'secondary',value:'with-rule'}));
 n.append(card(kind==='wallet'?'Create wallet':'Create beneficiary draft',creator));
 return n;
}
if(p==='Split rules'){
 const requestedDestination=ruleFor;ruleFor='';
 const [wallets,beneficiaries,rs]=await Promise.all([api('/wallet-ledger/destinations?kind=wallet'),api('/wallet-ledger/destinations?kind=beneficiary'),api('/rules')]);
 const ds=[...wallets,...beneficiaries];
 if(requestedDestination&&!ds.some(x=>x.id===requestedDestination))ds.push(await api('/wallet-ledger/destinations/'+requestedDestination));
 const prefs=await api('/wallet-ledger/preferences');
 const n=card('Allocation rules',el('p','Next expected split: '+dateLabel(prefs.next_expected_split_date)+' · Requires confirmed salary.'),el('p','Review rule changes before saving. Changing a rule disables automatic consent until you authorize the updated set.'));
 const list=el('div',null),editor=el('div',null);
 function edit(initial={}){
  editor.replaceChildren();
  const review=el('div',null);
  const selected=initial.destination_id||ds[0]?.id||'';
  const existing=ds.find(d=>d.id===selected)?.rule;
  initial=existing||{};
  const controls=form([['name','Rule name','text',null,false,existing?.name||''],['destination','Destination','select',ds.map(x=>[x.id,x.name+' · '+x.kind]),false,selected],['method','Allocation method','select',[['fixed','Fixed amount (₦)'],['percentage','Percentage (%)']],false,initial.method||'fixed'],['value','Amount (₦) or percentage (%)','text',null,false,initial.value==null?'':String(initial.value/100)],['priority','Priority (1–10)','number',null,false,String(initial.priority??1)],['active','Rule state','select',[['false','Draft or inactive'],['true','Active']],false,initial.active?'true':'false']],'Review rule',async d=>{
   const name=d.name.trim();if(!name||name.length>80)throw Error('Enter a rule name of 1–80 characters.');
   const value=hundredths(d.value,d.method==='fixed'?'an amount in naira':'a percentage');
   if(value===0||d.method==='percentage'&&value>10000)throw Error(d.method==='fixed'?'Enter an amount greater than zero.':'Enter a percentage greater than 0 and no more than 100.');
   const proposed={name,method:d.method,value,priority:amount(d.priority),active:d.active==='true'};
   const path='/wallet-ledger/destinations/'+d.destination+'/rule';
   const r=await api(path+'/review','POST',proposed);
   review.replaceChildren(card('Confirm rule details',el('p','Rule: '+r.name),el('p','Destination: '+r.destination_name),el('p','Category: '+(ds.find(x=>x.id===d.destination)?.category||'Uncategorized')),el('p','Allocation: '+(proposed.method==='fixed'?money(proposed.value):(proposed.value/100)+'% of original gross salary')),el('p','Priority: '+proposed.priority),el('p','State: '+(proposed.active?'Active':'Inactive')),el('p',r.changes_automatic_consent?'Automatic allocation consent will be disabled.':'No material rule change.'),actions(button('Confirm rule change',async()=>{await api(path+'/reviewed','PUT',{...proposed,revision:r.revision});show(p)}),button('Cancel review',()=>review.replaceChildren(),true))));
  });
  controls.querySelector('[name=name]').maxLength=80;
  controls.querySelector('[name=destination]').addEventListener('change',e=>edit({destination_id:e.target.value}));
  controls.querySelector('[name=priority]').min='1';controls.querySelector('[name=priority]').max='10';
  controls.addEventListener('input',()=>review.replaceChildren());
  editor.append(controls,review);
 }
 function renderList(filter='all'){
  const visible=rs.filter(r=>filter==='all'||(filter==='active'?r.active:!r.active));
  list.replaceChildren(table(['Rule','Destination','Method','Value','Priority','State','Edit'],visible.map(r=>[ds.find(d=>d.id===r.destination_id)?.rule?.name||'Unnamed',ds.find(d=>d.id===r.destination_id)?.name||r.destination_id,r.method,r.method==='fixed'?money(r.value):r.value/100+'%',r.priority,r.active?'Active':'Inactive',button('Edit',()=>edit(r),true)])));
 }
 n.append(actions(button('All rules',()=>renderList(),true),button('Active rules',()=>renderList('active'),true),button('Inactive rules',()=>renderList('inactive'),true)),list);
 renderList();
 if(ds.length){n.append(card('Create or edit a rule',editor));edit(requestedDestination?{destination_id:requestedDestination}:{})}else n.append(el('p','Create a wallet or beneficiary first.'));
 return n;
}
if(p==='Run now'){
 const [receipts,rules,policy,destinations,destinationNames]=await Promise.all([
  api('/wallet-ledger/receipts'),api('/rules'),api('/wallet-ledger/automation'),api('/destinations'),namesById()
 ]);
 const beneficiaries=rules.filter(r=>r.active&&destinations.some(d=>d.id===r.destination_id&&d.kind==='beneficiary'));
 const caps=beneficiaries.map(r=>['cap_'+r.destination_id,'Maximum fee (₦) · '+(destinationNames[r.destination_id]||'Beneficiary'),'text']);
 function capValues(d){return Object.fromEntries(beneficiaries.map(r=>[r.destination_id,naira(d['cap_'+r.destination_id])]))}
 const n=card('Automatic allocation',el('p',policy.enabled?'Enabled':'Disabled'),
  form(caps,'Authorize current rules',async d=>{await api('/wallet-ledger/automation','PUT',{fee_caps:capValues(d)});show(p)}),
  button('Disable automatic allocation',async()=>{await api('/wallet-ledger/automation','DELETE');show(p)},true));
 const history=card('Split history'),historyList=el('div',null),detail=el('div',null,{'aria-live':'polite'});
 history.append(historyList,detail);
 let historyVersion=0;
 async function loadHistory(offset=0){
  const version=++historyVersion;
  const rows=await api('/wallet-ledger/runs?limit=11&offset='+offset);
  if(version!==historyVersion)return;
  detail.replaceChildren();
  const pager=actions();
  if(offset)pager.append(button('Previous splits',()=>loadHistory(offset-10),true));
  if(rows.length>10)pager.append(button('Next splits',()=>loadHistory(offset+10),true));
  historyList.replaceChildren(table(['Pay cycle','Details'],rows.slice(0,10).map(row=>[
   row.cycle,button('View split '+row.cycle,async()=>{
    const request=++historyVersion;
    const report=await api('/wallet-ledger/runs/'+encodeURIComponent(row.id));
    if(request===historyVersion)detail.replaceChildren(splitReport(report,destinationNames));
   },true)
  ])),pager);
 }
 if(receipts.length){
  const review=el('div',null,{'aria-live':'polite'}),manual=card('Manual run');
  let revision=0;
  function invalidate(){revision++;review.replaceChildren()}
  const controls=form([['receipt_id','Confirmed salary','select',receipts.map(r=>[r.id,r.cycle+' · '+money(r.gross_minor)])],...caps],
   'Preview allocation',async d=>{
    invalidate();
    const current=revision,version=generation;
    const body={receipt_id:d.receipt_id,fee_caps:capValues(d)};
    const preview=await api('/wallet-ledger/preview','POST',body);
    if(current!==revision||generation!==version)return;
    const receipt=receipts.find(r=>r.id===body.receipt_id);
    const confirm=button('Confirm this allocation',async()=>{
     if(current!==revision||generation!==version)return;
     invalidate();
     const fields=[...controls.elements];
     fields.forEach(x=>x.disabled=true);
     let run;
     try{
      run=await api('/wallet-ledger/runs','POST',{...body,revision:preview.revision});
     }catch(error){
      fields.forEach(x=>x.disabled=false);
      if(version===generation)review.replaceChildren(el('p','Check split history before retrying. A new preview is required.'),button('Refresh split history',()=>loadHistory(),true));
      throw error;
     }
     if(version!==generation)return;
     manual.replaceChildren(splitReport(run,destinationNames),actions(button('View transactions',()=>show('Transactions')),button('Return to Run now',()=>show(p),true)));
     try{await loadHistory()}catch{if(version===generation)say('Split recorded. Reopen Run now to refresh history.',true)}
    });
    review.replaceChildren(card('Review before confirmation',
     el('p','Pay cycle: '+receipt.cycle+' · Gross salary: '+money(preview.gross_minor)),
     el('p','Available: '+money(preview.available_minor)+' · Remaining after planned allocations: '+money(preview.remaining_minor)),
     table(['Destination','Requested','Fee cap','Status'],preview.rows.map(x=>[destinationNames[x.destination_id]||x.destination_id,money(x.requested_minor),money(x.fee_cap_minor),human(x.status)])),
     actions(confirm,button('Cancel preview',invalidate,true))));
   });
  controls.addEventListener('input',invalidate);
  controls.addEventListener('change',invalidate);
  manual.append(controls,review);n.append(manual);
 }else n.append(el('p','No confirmed salary receipts yet.'));
 n.append(history);
 try{await loadHistory()}catch{historyList.replaceChildren(el('p','Split history unavailable.'),button('Retry history',()=>loadHistory(),true))}
 return n
}
if(p==='Transactions'){
 const n=card('Transaction history',el('p','Times are displayed in WAT. Date filters use UTC recording dates. Pending and reversed activity remains visible.'));
 const result=el('div',null);let filters={},offset=0;
 const download=async(path,name)=>{
  const r=await fetch('/v1'+path,{headers:{Authorization:'Bearer '+token},cache:'no-store',redirect:'error'});
  if(!r.ok)throw Error('Download unavailable.');
  const url=URL.createObjectURL(await r.blob());
  const link=el('a',null,{href:url,download:name});document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
 };
 async function load(){
  const q=new URLSearchParams({...filters,limit:20,offset});
  const rows=await api('/wallet-ledger/transactions?'+q);
  result.replaceChildren(table(['Transaction','Date recorded','Requested','Actual','Fee','Status'],rows.map(x=>[
   button(x.description,async()=>{
    const d=await api('/wallet-ledger/transactions/'+x.kind+'/'+x.reference);
    const detail=card('Transaction details',...[
      ['Reference',d.reference],['Source',d.source],['Destination',d.destination],['Recorded UTC',d.recorded_at],
      ['Provider payment time',dateLabel(d.provider_paid_at,true)],['Provider reference',d.provider_reference],
      ['Requested',money(d.requested_minor)],['Actual',money(d.actual_minor)],['Charged fee',money(d.charged_fee_minor)],
      ['Reversed principal',money(d.reversed_minor)],['Status',human(d.status)],['Reason',d.reason],
      ['Split execution',d.run_id],['Rule',d.rule_id]
    ].map(([k,v])=>el('p',k+': '+(v??'Not recorded'))));
    if(d.receipt_available)detail.append(button('Download receipt (PDF)',()=>download('/wallet-ledger/transactions/'+d.kind+'/'+d.reference+'/receipt.pdf','paysplit-receipt.pdf')));
    if(d.run_id)detail.append(button('Inspect split execution',async()=>{const r=await api('/wallet-ledger/runs/'+d.run_id);detail.append(card('Split breakdown',el('p','Status: '+human(r.status)),table(['Priority','Destination','Requested','Status'],r.allocations.map(a=>[a.priority??'Not recorded',a.destination_id,money(a.requested),human(a.status)]))))},true));
    n.append(detail);
   },true),dateLabel(x.recorded_at,true),money(x.requested_minor),money(x.actual_minor),money(x.charged_fee_minor),human(x.status)])));
  const prev=button('Previous',async()=>{offset=Math.max(0,offset-20);await load()},true),next=button('Next',async()=>{offset+=20;await load()},true);
  prev.disabled=offset===0;next.disabled=rows.length<20;result.append(actions(prev,next));
 }
 const destinations=await api('/destinations'),names=await namesById();
 n.append(form([['kind','Transaction type','select',[['','All'],['salary','Salary'],['wallet','Savings allocation'],['beneficiary','Beneficiary transfer']],true],['status','Status','select',[['','All'],...['successful','reserved','waiting','failed','reversed','skipped_zero','skipped_insufficient','skipped_fee_unapproved'].map(v=>[v,human(v)])],true],['destination','Destination','select',[['','All'],...destinations.map(x=>[x.id,names[x.id]||x.id])],true],['search','Search reference or description','text',null,true],['start','From date (UTC)','date',null,true],['end','To date (UTC)','date',null,true]],'Apply filters',async d=>{filters=Object.fromEntries(Object.entries(d).filter(([,v])=>v));offset=0;await load()}),result);
 n.append(card('Account statement',el('p','Statements use posted journal entries, not the filtered activity list. Opening and closing balances include the selected period.'),form([['start','From date (UTC)','date',null,true],['end','To date (UTC)','date',null,true],['format','Format','select',[['csv','CSV'],['pdf','PDF']]]],'Download statement',async d=>{const q=new URLSearchParams(Object.fromEntries(Object.entries(d).filter(([k,v])=>k!=='format'&&v)));await download('/statements/'+d.format+'?'+q,'paysplit-statement.'+d.format)})));
 await load();return n;
}
if(p==='Notifications'){const r=await api('/notifications');return card('Notifications',table(['Event','Time','State'],r.map(x=>[human(x.event),dateLabel(x.recorded_at,true),x.read_at?'Read':button('Mark read',async()=>{await api('/notifications/'+x.id+'/read','PUT');show(p)})])))}
if(p==='Settings'){
 const n=card('Account',el('p',identity.email||identity.id),el('p','Role: '+identity.role),button('Request password reset',async()=>{if(!identity.email)throw Error('Email unavailable. Sign out and use forgot password.');await api('/auth/forgot-password','POST',{email:identity.email});say('Reset request accepted. Check your email.')}));
 n.append(card('Change password',el('p','Changing your password signs you out of every session.'),form([['current_password','Current password','password'],['new_password','New password (minimum 15 characters)','password'],['confirm_password','Confirm new password','password']],'Change password',async d=>{
  await api('/settings/password','PUT',d);token='';identity=null;show('Sign in');say('Password changed. Sign in again.');
 })));
 if(identity.role==='admin'){
  const profile=await api('/admin/profile');
  n.append(card('Administrator profile',form([['first_name','First name','text',null,false,profile.first_name],['last_name','Last name','text',null,false,profile.last_name],['phone','Nigerian mobile number','tel',null,false,profile.phone||''],['current_password','Confirm current password','password']],'Save profile',async d=>{
   await api('/admin/profile','PUT',d);identity=await api('/auth/me');show(p);say('Profile updated.');
  })));
 }else{
  const prefs=await api('/wallet-ledger/preferences');
  n.append(card('Salary date and notification preferences',el('p',prefs.next_expected_salary_date?'Next expected salary: '+prefs.next_expected_salary_date:'Salary day not set.'),el('p','Estimate only. Actual allocations require a confirmed salary receipt.'),form([['salary_day','Expected monthly salary day (1–31)','number',null,false,String(prefs.salary_day||'')],['optional_reminders','Optional reminder preference','select',[['true','On'],['false','Off']],false,String(prefs.optional_reminders)]],'Save preferences',async x=>{await api('/wallet-ledger/preferences','PUT',{salary_day:amount(x.salary_day),optional_reminders:x.optional_reminders==='true'});show(p)}),el('p','Mandatory notices remain enabled. Optional reminder delivery is not yet configured.',{class:'muted'})));
 }
 return n;
}
if(p==='Admin overview'||p==='Users'){
 const n=el('div',null);
 if(p==='Admin overview'){
  n.append(el('h2',greeting()+', '+nameOf()+'!'));
  const totals=await api('/admin/wallet-ledger/overview');
  const grid=el('div',null,{class:'grid'});
  for(const [label,value] of [['Registered customers',totals.registered],['Verified customers',totals.verified],['Unverified customers',totals.unverified],['Confirmed gross salary',money(totals.gross_received_minor)]])grid.append(card(label,el('div',value,{class:'metric'})));
  n.append(grid);
 }
 const result=card('Registered customers');
 const list=el('div',null);
 let offset=0,search='';
 async function load(){
  const rows=await api('/admin/wallet-ledger/users?limit=20&offset='+offset+'&search='+encodeURIComponent(search));
  list.replaceChildren(table(['User','Email','Eligibility','Funding account','Gross received'],rows.map(x=>[button(personName(x),async()=>{
   const d=await api('/admin/wallet-ledger/users/'+x.id);
   const [history,configuration]=await Promise.all([api('/admin/wallet-ledger/users/'+x.id+'/transactions'),api('/admin/wallet-ledger/users/'+x.id+'/configuration')]);
   const names=Object.fromEntries(configuration.map(d=>[d.id,d.name]));
   const details=card('Customer summary',...Object.entries(d).filter(([k])=>k.endsWith('_minor')).map(([k,v])=>el('p',human(k.replace('_minor',''))+': '+money(v))));
   const executions=history.map(r=>{
    const inspect=r.run_id?button('Inspect',async()=>{
     const run=await api('/admin/wallet-ledger/runs/'+r.run_id);
     details.append(card('Execution '+human(run.status),table(['Priority','Destination','Requested','Status'],run.allocations.map(a=>[a.priority??'Not recorded',names[a.destination_id]||a.destination_id,money(a.requested),human(a.status)]))));
    },true):'—';
    return [human(r.kind),money(r.actual_minor),human(r.status),inspect];
   });
   details.append(card('Destinations and rules',table(['Name','Category','Rule','Priority'],configuration.map(d=>[d.name,d.category,d.rule?(d.rule.name||human(d.rule.method)):'None',d.rule?.priority]))));
   details.append(card('Recent activity',table(['Type','Actual','Status','Execution'],executions)));
   result.append(details);
  },true),x.email||'—',x.eligible?'Eligible':'Restricted',x.funding_account_bound?'Bound':'Not bound',money(x.gross_received_minor)])));
  const prev=button('Previous',async()=>{offset=Math.max(0,offset-20);await load()},true);
  const next=button('Next',async()=>{offset+=20;await load()},true);
  prev.disabled=offset===0;next.disabled=rows.length<20;
  list.append(actions(prev,next));
 }
 result.append(form([['search','Search name, email or user reference','text',null,true]],'Search',async d=>{offset=0;search=d.search;await load()}),list,el('p','Eligible users with a bound salary account can be selected under Test pay-ins. No direct balance injection is available.',{class:'muted'}));await load();n.append(result);return n;
}
if(p==='Salary receipts'){
 const n=card('Confirmed salary receipts'),list=el('div',null);let offset=0,filter={};
 async function load(){const q=new URLSearchParams({...filter,limit:20,offset});const rows=await api('/admin/wallet-ledger/salary-receipts?'+q);list.replaceChildren(table(['User','Cycle','Gross','Net','Fee','Paid at'],rows.map(r=>[r.user_id,r.cycle,money(r.gross_minor),money(r.net_minor),money(r.fee_minor),dateLabel(r.paid_at,true)])));const prev=button('Previous',async()=>{offset=Math.max(0,offset-20);await load()},true),next=button('Next',async()=>{offset+=20;await load()},true);prev.disabled=offset===0;next.disabled=rows.length<20;list.append(actions(prev,next))}
 n.append(form([['user_id','User reference','text',null,true],['cycle','Salary cycle (YYYY-MM)','text',null,true]],'Filter',async d=>{filter=Object.fromEntries(Object.entries(d).filter(([,v])=>v));offset=0;await load()}),list);await load();return n
}
if(p==='Test pay-ins'){
 const n=card('Prepare sandbox pay-in',el('p','Use Monnify Bank Simulator only. Preparation does not transfer or credit funds. Never use a real banking app.'));
 const listing=card('Your prepared requests');
 const result=el('div',null);
 let pendingKey=null,pendingBody=null,offset=0;
 async function load(){
  const rows=await api('/admin/wallet-ledger/payins?limit=20&offset='+offset);
  const data=rows.map(r=>{
   const link=r.receipt_id?el('span','Provider credit linked'):form([['provider_reference','Confirmed provider reference']],'Link verified receipt',async d=>{
    await api('/admin/wallet-ledger/payins/'+r.id+'/receipt','PUT',d);await load();
   });
   return [r.id,r.user_id,money(r.amount),human(r.status),dateLabel(r.created_at,true),link];
  });
  listing.replaceChildren(el('h2','Your prepared requests'),table(['Request','Customer','Amount','Status','Created','Receipt evidence'],data));
  const previous=button('Previous',async()=>{offset=Math.max(0,offset-20);await load()},true);
  const next=button('Next',async()=>{offset+=20;await load()},true);
  previous.disabled=offset===0;next.disabled=rows.length<20;listing.append(actions(previous,next));
 }
 const options=el('div',null);let customerOffset=0,customerSearch='';
 async function customers(){
  const query=new URLSearchParams({limit:20,offset:customerOffset,search:customerSearch});
  const all=await api('/admin/wallet-ledger/users?'+query);
  const eligible=all.filter(r=>r.eligible&&r.funding_account_bound);
  options.replaceChildren(table(['Customer','Availability'],all.map(r=>[personName(r),r.eligible&&r.funding_account_bound?'Eligible and bound':r.eligible?'Funding account not bound':'Verification required'])));
  if(eligible.length)options.append(form([['user_id','Eligible customer','select',eligible.map(r=>[r.id,personName(r)+(r.email?' · '+r.email:'')])],['amount','Test amount (₦)','text']],'Prepare instructions',async d=>{
   const body={user_id:d.user_id,amount_minor:naira(d.amount)};
   const encoded=JSON.stringify(body);
   if(encoded!==pendingBody){pendingKey=crypto.randomUUID();pendingBody=encoded}
   const r=await api('/admin/wallet-ledger/payins','POST',{...body,request_id:pendingKey});
   const account=r.funding_account;
   result.replaceChildren(card('Prepared request',el('p','Request: '+r.id),el('p',human(r.status)),el('p',r.instructions),el('p','Test bank code: '+account.bankCode),el('p','Test account: '+account.accountNumber+' · '+account.accountName),el('p','Expected gross: '+money(r.amount)),table(['Destination','Priority','Estimated allocation'],r.rules.map(x=>[x.destination_id,x.priority,money(x.requested_minor)])),button('Copy test account number',async()=>{await navigator.clipboard.writeText(account.accountNumber);say('Copied test account number. Use simulator only.')},true)));
   offset=0;await load();
  }));
  const prev=button('Previous customers',async()=>{customerOffset=Math.max(0,customerOffset-20);await customers()},true);
  const next=button('Next customers',async()=>{customerOffset+=20;await customers()},true);
  prev.disabled=customerOffset===0;next.disabled=all.length<20;options.append(actions(prev,next));
 }
 n.append(form([['search','Search name, email or customer reference','text',null,true]],'Search',async d=>{customerSearch=d.search;customerOffset=0;await customers()}),options,result,listing);
 await customers();await load();return n;
}
const route={Events:'events',Reservations:'reservations',Outbound:'outbound','Mail queue':'mail-queue'}[p];if(route){const r=await api('/admin/wallet-ledger/'+route);const cols=r.length?Object.keys(r[0]):['state'];return card(p,table(cols.map(human),r.map(x=>cols.map(k=>x[k]===null?'—':human(x[k])))))}return card('Unavailable',el('p','This view is not implemented.'))}
logout.addEventListener('click',async()=>{try{await api('/auth/logout','POST')}catch{}finally{token='';identity=null;authEmail='';show('Sign in',{historyMode:'replace'})}});
show(authFromURL(),{historyMode:'replace'});
