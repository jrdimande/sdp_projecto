const ports={africa:8001,america:8002,europe:8003};
const demoAccounts={africa:'AF-100001',america:'AM-100001',europe:'EU-100001'};
const regionNames={africa:'África',america:'América',europe:'Europa'};
let session=null,region='europe',page='dashboard',monitorTimer=null,recentTransferId=null;

function api(path,options={}){
  options.headers=options.headers||{};
  if(session) options.headers.Authorization='Bearer '+session.token;
  return fetch(`${location.origin}/regional/${region}${path}`,options).then(async r=>{
    const d=await r.json().catch(()=>({}));
    if(!r.ok) throw new Error(d.detail||'Erro na operação');
    return d;
  });
}
function newIdempotencyKey(){
  if(typeof globalThis.crypto?.randomUUID==='function') return `idem-${globalThis.crypto.randomUUID()}`;
  if(typeof globalThis.crypto?.getRandomValues==='function'){
    const bytes=new Uint8Array(16);
    globalThis.crypto.getRandomValues(bytes);
    return `idem-${Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('')}`;
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
function esc(v){return String(v??'').replace(/[&<>"']/g,s=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[s]))}
function loginView(){
  document.body.innerHTML=`<div class="login"><div class="login-card"><div class="brand"><div class="brand-mark">GS</div><div><b>Global Scale Bank</b><br><small>Distributed Banking</small></div></div>
  <form id="login"><label>Região de acesso</label><select id="region"><option value="europe">Europa</option><option value="africa">África</option><option value="america">América</option></select>
  <label>Perfil</label><select id="profile"><option value="client">Cliente</option><option value="super">Administrador Supremo</option><option value="regional">Administrador Regional</option></select>
  <label>Email</label><input id="email" value="eu.client@bank.local" autocomplete="username" required><label>Palavra-passe</label><input id="password" type="password" value="Demo@123" autocomplete="current-password" required>
  <button style="width:100%;margin-top:18px" type="submit">Entrar</button><div id="message"></div></form></div></div>`;
  const setDemoEmail=()=>{
    const selectedRegion=document.querySelector('#region').value;
    const profile=document.querySelector('#profile').value;
    const regionClient={africa:'af.client@bank.local',america:'am.client@bank.local',europe:'eu.client@bank.local'};
    document.querySelector('#email').value=profile==='super'?'admin@bank.local':
      profile==='regional'?`admin.${selectedRegion}@bank.local`:regionClient[selectedRegion];
  };
  document.querySelector('#region').onchange=setDemoEmail;
  document.querySelector('#profile').onchange=setDemoEmail;
  document.querySelector('#login').onsubmit=async e=>{
    e.preventDefault(); region=document.querySelector('#region').value;
    try{session=await fetch(`${location.origin}/regional/${region}/api/auth/login`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:document.querySelector('#email').value,password:document.querySelector('#password').value})}).then(r=>r.json());
      if(!session.token) throw new Error(session.detail||'Credenciais inválidas'); render();
    }catch(err){document.querySelector('#message').innerHTML=`<p class="error">${esc(err.message)}</p>`}
  };
}
async function render(){
  document.body.innerHTML=`<div class="layout"><aside class="sidebar"><div class="brand"><div class="brand-mark">GS</div><div><b>Global Scale</b><br><small>${esc(region.toUpperCase())} NODE</small></div></div><nav class="nav">
  <button data-page="dashboard" class="active">Dashboard</button><button data-page="accounts">Contas</button><button data-page="transfer">Transferência</button><button data-page="history">Histórico</button><button data-page="monitor">Nós</button><button data-page="admin">Administração</button></nav>
  <div class="sidebar-footer"><small>${esc(session.user.name)}</small><br><button id="logout" style="margin-top:8px">Sair</button></div></aside><main class="main"><div id="content"></div></main></div>`;
  document.querySelectorAll('.nav button').forEach(b=>b.onclick=()=>{page=b.dataset.page;document.querySelectorAll('.nav button').forEach(x=>x.classList.remove('active'));b.classList.add('active');loadPage()});
  document.querySelector('#logout').onclick=()=>{session=null;loginView()};
  await loadPage();
}
async function loadPage(){
  const c=document.querySelector('#content');
  c.innerHTML='<p>Carregando...</p>';
  if(page==='dashboard') await dashboard(c);
  if(page==='accounts') await accounts(c);
  if(page==='transfer') await transfer(c);
  if(page==='history') await history(c);
  if(page==='monitor') await monitor(c);
  if(page==='admin') await admin(c);
}
async function dashboard(c){
  c.innerHTML='<div class="topbar"><h1>Dashboard</h1><span class="badge active">SISTEMA OPERACIONAL</span></div><div class="grid" id="metrics"></div><div class="nodes" id="nodes"></div>';
  try{
    const ts=await api('/api/transfers');
    const ac=await api('/api/accounts');
    const counts={COMPLETED:0,REROUTED:0,PENDING:0,FAILED:0};
    ts.forEach(t=>counts[t.state]=(counts[t.state]||0)+1);
    c.querySelector('#metrics').innerHTML=[['Saldo disponível',ac.reduce((s,a)=>s+(a.available_cents||0),0)/100+' USD'],['Contas',ac.length],['Transferências',ts.length],['Em rota alternativa',counts.REROUTED]].map(x=>`<div class="card"><div class="metric-label">${x[0]}</div><div class="metric-value">${esc(x[1])}</div></div>`).join('');
  }catch(e){c.innerHTML+=`<p class="error">${esc(e.message)}</p>`}
  monitorNodes(c.querySelector('#nodes'));
}
async function accounts(c){
  c.innerHTML='<div class="topbar"><h1>Contas bancárias</h1></div>';
  try{const rows=await api('/api/accounts');c.innerHTML+=`<div class="table-wrap"><table class="table"><thead><tr><th>Número</th><th>Moeda</th><th>Saldo</th><th>Disponível</th><th>Estado</th></tr></thead><tbody>${rows.map(a=>`<tr><td>${esc(a.number)}</td><td>${esc(a.currency)}</td><td>${(a.balance_cents/100).toFixed(2)}</td><td>${(a.available_cents/100).toFixed(2)}</td><td><span class="badge active">${esc(a.status)}</span></td></tr>`).join('')}</tbody></table></div>`;}catch(e){c.innerHTML+=`<p class="error">${esc(e.message)}</p>`}
}
async function transfer(c){
  const defaultDestination=region==='europe'?'africa':'europe';
  c.innerHTML=`<div class="topbar"><h1>Nova transferência</h1></div><div class="card transfer-card"><p>Escolhe a região e a conta de destino. As contas de demonstração são apresentadas automaticamente.</p><form id="tf"><div class="form-grid"><div><label>Conta de origem (${esc(regionNames[region])})</label><input name="source_account" required readonly placeholder="A carregar conta..."></div><div><label>Nó de destino</label><select name="destination_region"><option value="africa">África</option><option value="america">América</option><option value="europe">Europa</option></select></div><div><label>Conta de destino</label><input name="destination_account" required></div><div><label>Valor (USD)</label><input name="amount" type="number" step="0.01" min="0.01" inputmode="decimal" placeholder="5.00" required></div></div><label>Descrição</label><input name="description" placeholder="Ex.: teste entre regiões"><button type="submit" style="margin-top:16px" disabled>A carregar conta...</button><div id="result" aria-live="polite"></div></form></div><div class="card howto"><b>Contas para testar</b><p>Europa: EU-100001 · África: AF-100001 · América: AM-100001</p><p>Após enviar, a confirmação aparece aqui. Usa o botão <b>Ver histórico</b> para consultar as operações guardadas.</p></div>`;
  const form=c.querySelector('#tf');
  form.elements.destination_region.value=defaultDestination;
  const setDestination=()=>{form.elements.destination_account.value=demoAccounts[form.elements.destination_region.value]};
  form.elements.destination_region.onchange=setDestination;
  setDestination();
  const submit=form.querySelector('button[type="submit"]');
  try{
    const ac=await api('/api/accounts');
    if(!ac[0]) throw new Error('Não foi encontrada uma conta de origem nesta região.');
    form.elements.source_account.value=ac[0].number;
    submit.disabled=false;
    submit.textContent='Enviar transferência';
  }catch(err){
    c.querySelector('#result').innerHTML=`<div class="error">Não foi possível carregar a conta de origem: ${esc(err.message)}</div>`;
  }
  form.onsubmit=async e=>{
    e.preventDefault();
    submit.disabled=true;
    submit.textContent='A enviar...';
    try{
      const f=new FormData(form),body={source_account:f.get('source_account'),destination_account:f.get('destination_account'),destination_region:f.get('destination_region'),amount:parseFloat(f.get('amount')),description:f.get('description'),idempotency_key:newIdempotencyKey()};
      c.querySelector('#result').innerHTML='<div class="notice">A enviar transferência ao nó regional...</div>';
      const r=await api('/api/transfers',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(25000)});
      const messages={COMPLETED:'Transferência entregue e confirmada na região de destino.',REROUTED:'Destino indisponível. O valor foi protegido numa região ativa e será encaminhado ao destino quando este recuperar.',PROCESSING:'Transferência em processamento.',PENDING:'Transferência pendente.'};
      recentTransferId=r.id;
      c.querySelector('#result').innerHTML=`<div class="${r.state==='COMPLETED'?'success':'notice'}"><b>${esc(r.state)}</b><p>${esc(messages[r.state]||'Estado da operação atualizado.')}</p>${r.failover_region?`<p><b>Região de apoio:</b> ${esc(regionNames[r.failover_region]||r.failover_region)} → destino final: ${esc(regionNames[r.destination_region]||r.destination_region)}.</p>`:''}${r.failure_reason?`<small>${esc(r.failure_reason)}</small><br>`:''}<small>Referência: ${esc(r.id)}</small></div>`;
      const historyButton=document.createElement('button');
      historyButton.type='button';
      historyButton.textContent='Ver histórico';
      historyButton.style.marginTop='12px';
      historyButton.onclick=()=>{page='history';document.querySelectorAll('.nav button').forEach(button=>button.classList.toggle('active',button.dataset.page==='history'));loadPage()};
      c.querySelector('#result').append(historyButton);
    }catch(err){
      const result=c.querySelector('#result');
      const message=err.name==='TimeoutError'?'A resposta demorou demasiado. Verifica o Histórico antes de repetir para evitar enviar outra vez.':err.message;
      if(result) result.innerHTML=`<div class="error"><b>Não foi possível concluir o pedido.</b><p>${esc(message)}</p><p>Confirma a ligação e tenta novamente. Se persistir, abre Estado do sistema.</p></div>`;
    }
    finally{submit.disabled=false;submit.textContent='Enviar transferência'}
  };
}
async function history(c){
  c.innerHTML='<div class="topbar"><h1>Histórico de operações</h1><button id="refresh-history" type="button">Atualizar</button></div><div id="history-result"></div><div id="history-content"><p>Carregando operações...</p></div>';
  if(recentTransferId){
    c.querySelector('#history-result').innerHTML='<div class="notice">Transferência enviada. A operação aparece destacada no início do histórico.</div>';
  }
  c.querySelector('#refresh-history').onclick=()=>history(c);
  try{
    const rows=await api('/api/transfers');
    const ordered=rows.sort((a,b)=>b.created_at.localeCompare(a.created_at));
    const recent=recentTransferId?ordered.find(t=>t.id===recentTransferId):null;
    if(recent){
      c.querySelector('#history-result').innerHTML=`<div class="${recent.state==='COMPLETED'?'success':'notice'}"><b>${esc(recent.state)}</b><p>Transferência de ${esc(regionNames[recent.source_region]||recent.source_region)} para ${esc(regionNames[recent.destination_region]||recent.destination_region)} — ${(recent.amount_cents/100).toFixed(2)} ${esc(recent.currency)}.</p>${recent.failover_region?`<p><b>Região de apoio:</b> ${esc(regionNames[recent.failover_region]||recent.failover_region)} → destino final: ${esc(regionNames[recent.destination_region]||recent.destination_region)}.</p>`:''}<small>Referência: ${esc(recent.id)}</small></div>`;
    }
    const content=c.querySelector('#history-content');
    if(!ordered.length){content.innerHTML='<div class="card empty-state">Ainda não há transferências nesta conta.</div>';return}
    content.innerHTML=`<div class="table-wrap"><table class="table"><thead><tr><th>ID</th><th>Origem</th><th>Destino final</th><th>Região de apoio</th><th>Valor</th><th>Estado</th><th>Data</th></tr></thead><tbody>${ordered.map(t=>`<tr class="${t.id===recentTransferId?'recent-transfer':''}"><td>${esc(t.id.slice(0,12))}${t.id===recentTransferId?' <b>(recente)</b>':''}</td><td>${esc(regionNames[t.source_region]||t.source_region)}</td><td>${esc(regionNames[t.destination_region]||t.destination_region)}</td><td>${t.failover_region?esc(regionNames[t.failover_region]||t.failover_region):'—'}</td><td>${(t.amount_cents/100).toFixed(2)} ${esc(t.currency)}</td><td><span class="badge state-${esc(t.state)}">${esc(t.state)}</span></td><td>${esc(t.created_at?.slice(0,19))}</td></tr>`).join('')}</tbody></table></div>`;
  }catch(e){c.querySelector('#history-content').innerHTML=`<p class="error">Não foi possível carregar o histórico: ${esc(e.message)}</p>`}
}
async function monitorNodes(el){
  try{
    const rows=await api('/api/status/nodes');
    const canControl=session.user.role==='SUPER_ADMIN';
    el.innerHTML=rows.map(n=>`<div class="card node ${n.state==='INACTIVE'?'node-down':''}"><b>${esc(regionNames[n.region])}</b><br><span class="badge ${n.state==='ACTIVE'?'active':'inactive'}">${esc(n.state)}</span><p>Latência: ${n.latency_ms??'—'} ms</p>${canControl?`<div class="node-controls"><button data-node="${esc(n.region)}" data-active="false" ${n.state==='INACTIVE'?'disabled':''}>Derrubar</button><button data-node="${esc(n.region)}" data-active="true" ${n.state==='ACTIVE'?'disabled':''}>Reativar</button></div>`:''}</div>`).join('');
    el.querySelectorAll('button[data-node]').forEach(button=>button.onclick=()=>controlNode(button.dataset.node,button.dataset.active==='true'));
  }catch(e){el.innerHTML=`<p class="error">${esc(e.message)}</p>`}
}
async function monitor(c){
  if(monitorTimer) clearInterval(monitorTimer);
  c.innerHTML=`<div class="topbar"><h1>Estado do sistema</h1></div><p>Verificação real dos serviços regionais; atualização automática a cada 5 segundos.${session.user.role==='SUPER_ADMIN'?' Pode simular a indisponibilidade de cada nó abaixo.':''}</p><div class="nodes" id="nodes"></div><div class="card howto"><b>Como confirmar uma transferência</b><p>Envia uma operação em <b>Transferência</b>, confirma o estado na página <b>Histórico</b> e verifica aqui se os nós de origem e destino estão ativos.</p></div>`;
  const nodes=c.querySelector('#nodes');
  await monitorNodes(nodes);
  monitorTimer=setInterval(()=>{if(document.body.contains(nodes))monitorNodes(nodes)},5000);
}
async function controlNode(target,active){
  try{
    await api(`/api/admin/nodes/${target}/active`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({active})});
    const nodes=document.querySelector('#nodes');
    if(nodes) await monitorNodes(nodes);
  }catch(e){alert(e.message)}
}
async function admin(c){
  c.innerHTML='<div class="topbar"><h1>Administração</h1></div>';
  if(session.user.role!=='SUPER_ADMIN'){c.innerHTML+='<div class="card">Disponível apenas para o Administrador Supremo.</div>';return}
  try{const d=await api('/api/admin/dashboard');c.innerHTML+=`<div class="grid">${d.regions.map(r=>`<div class="card"><div class="metric-label">${esc(r.region.toUpperCase())}</div><div class="metric-value">${r.status==='ACTIVE'?esc(r.transfers):'INACTIVE'}</div><small>${esc(r.users)} utilizadores · ${esc(r.accounts)} contas</small></div>`).join('')}</div>`;const ts=await api('/api/transfers');c.innerHTML+=`<div class="card" style="margin-top:16px"><b>${d.totals.users} utilizadores · ${d.totals.accounts} contas · ${d.totals.transfers} transferências</b></div>`}catch(e){c.innerHTML+=`<p class="error">${esc(e.message)}</p>`}
}
loginView();
