const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const src=fs.readFileSync('frontend/copy-trading.js','utf8');
const helpers=src.slice(src.indexOf('  const assigned='),src.indexOf('  function render(){'));
function setup(deployments=[]){
 const state={StratixSourcePicker:{mount(){}},perps:{connections:[],assignments:[],copier:{}},data:{deployments,accounts:[]},strategies:[{id:'s1',name:'Algo'}],portfolios:[{id:'p1',name:'Portfolio'}],load:async()=>{},accountLabel:String,select:()=>"<select></select>",esc:String,button:(label,action,id)=>`${label}:${action}:${id}`,FormData:class{get(){return 'p1';}},$:()=>({}),api:async(...args)=>state.request=args,report:()=>{}};
 state.dialog={querySelector:()=>state.form,close(){}};state.form={};
 state.modal=(heading,body,onSave)=>state.modalValue={heading,body,onSave};
 state.executionForm=async origin=>state.origin=origin;
 vm.createContext(state);vm.runInContext(helpers,state);return state;
}
test('active and closing assignments keep MT5 and Ninja accounts occupied',()=>{
 const c=setup([{account_id:'a',state:'CLOSING'},{account_id:'internal',ui_account_id:'nt:c:Sim101',state:'ACTIVE'},{account_id:'b',state:'STOPPED'}]);
 assert.match(c.linkControls('a'),/verificación de cierre pendiente/);assert.match(c.linkControls('nt:c:Sim101'),/Desvincula/);
 assert.match(c.linkControls('b'),/Vincular algoritmo/);assert.match(c.linkControls('b'),/Vincular portafolio/);
});
test('portfolio picker opens a review pinned to the selected account, without starting execution',async()=>{
 const c=setup();await c.linkSource('nt:c:Sim101','portfolio');assert.equal(c.request,undefined);assert.equal(c.origin,undefined);
 await c.form.onsubmit({preventDefault(){},currentTarget:{}});
 assert.equal(c.origin.source_id,'p1');assert.equal(c.origin.source_type,'portfolio');assert.equal(c.origin.account_id,'nt:c:Sim101');assert.equal(c.origin.lock_account,true);
});
test('occupied account cannot open a replacement picker',async()=>{
 const c=setup([{account_id:'a',state:'CLOSING'}]);await assert.rejects(c.linkSource('a','strategy'),/todavía tiene/);assert.equal(c.origin,undefined);
});
test('unlink needs explicit close confirmation and does not delete the saved algorithm',async()=>{
 const c=setup([{id:'d1',name:'Algo',account_id:'a',state:'ACTIVE'}]);c.unlinkAssignment('d1');assert.equal(c.request,undefined);
 assert.match(c.modalValue.body,/cerrarán únicamente/);assert.match(c.modalValue.body,/seguirá guardado/);
 await c.modalValue.onSave();assert.deepEqual(Array.from(c.request),['/api/copy/deployments/d1/close-stop','POST']);
});

// Exercise the real platform-selector handler rather than starting a terminal.
test('general add-account popup routes MT5 to its own form',async()=>{
 const c=setup();let opened=false;c.accountForm=()=>opened=true;
 c.FormData=class{get(){return 'MT5';}};
 vm.runInContext(src.slice(src.indexOf('  function newAccountForm('),src.indexOf('  function accountForm(')),c);
 c.newAccountForm();assert.equal(c.modalValue.heading,'Añadir cuenta');
 await c.form.onsubmit({preventDefault(){},currentTarget:{}});
 assert.equal(opened,true);assert.equal(c.request,undefined);
});

test('Ninja copy account aliases also reserve the account',()=>{
 const c=setup([{account_id:'native-db-id',state:'ACTIVE'}]);c.data.accounts=[{id:'native-db-id',platform:'NT8',connection:'bridge',account_name:'Sim101'}];
 assert.match(c.linkControls('nt:bridge:Sim101'),/Desvincula/);
});
test('Perps linking pins the requested API connection without enabling live orders',async()=>{
 const c=setup();c.window={openPerpsAssignment:async origin=>c.origin=origin};
 await c.linkSource('mfp:connection1','portfolio');
 await c.form.onsubmit({preventDefault(){},currentTarget:{}});
 assert.equal(c.origin.connection_id,'connection1');assert.equal(c.origin.lock_connection,true);assert.equal(c.request,undefined);
});
test('account cards combine all three platforms and activity is separate from connection',()=>{
 const c=setup();const nodes={};c.$=id=>nodes[id]??=( {value:id==='accounts-activity'?'all':'',classList:{toggle(){}},replaceChildren(){}} );
 c.data={accounts:[{id:'a',name:'MT5 Demo',server:'Demo',login:123,connected:true,snapshot:{positions:[]}}],deployments:[],masters:[],groups:[],events:[]};
 c.ninja={connections:[{id:'n',connected:true,snapshot:{accounts:[{name:'Sim101',connected:true}]}}],groups:[]};
 c.perps={connections:[{id:'m',name:'MFP Demo',account_id:'mfp-account',verification:{connected:true,checked_at:new Date().toISOString()}}],assignments:[{id:'p',name:'Portfolio',source_type:'portfolio',connection_id:'m',enabled:true,mode:'observe'}]};
 Object.assign(c,{document:{querySelector:()=>null},filter:'all',view:'grid',Option:class{},money:()=>'',badge:a=>a.connected?'Conectada':'Sin conexión',empty:()=>'',modes:{},title:String});
 vm.runInContext(src.slice(src.indexOf('  function render(){'),src.indexOf('  let refreshing=')),c);c.render();
 assert.match(nodes['accounts-counter'].textContent,/3 cuentas · 3 conectadas/);
 assert.match(nodes['accounts-cards'].innerHTML,/MFP Demo/);assert.match(nodes['accounts-cards'].innerHTML,/Sim101/);assert.match(nodes['accounts-cards'].innerHTML,/Eliminar cuenta/);
 nodes['accounts-activity'].value='active';c.render();
 assert.doesNotMatch(nodes['accounts-cards'].innerHTML,/MT5 Demo|Sim101/);assert.match(nodes['accounts-cards'].innerHTML,/MFP Demo/);
 nodes['accounts-activity'].value='inactive';c.render();assert.doesNotMatch(nodes['accounts-cards'].innerHTML,/MFP Demo/);assert.match(nodes['accounts-cards'].innerHTML,/MT5 Demo/);
});


test('legacy CLOSING assignments disappear from the account assignment while cleanup remains reserved',()=>{
 const c=setup([{id:'d',account_id:'a',name:'Removed algo',state:'CLOSING',source_type:'strategy'}]);
 assert.equal(vm.runInContext("visibleAssigned('a').length",c),0);assert.equal(vm.runInContext("pendingAssigned('a').length",c),1);
 assert.doesNotMatch(c.assignments('a'),/Removed algo|CLOSING/);
 assert.match(c.assignments('a'),/Sin estrategia vinculada/);
});

test('connection repair waits for connector stop and runs configuration only once',async()=>{
 const c=setup();const calls=[];const form={querySelectorAll:()=>[]};c.dialog={open:true,querySelector:()=>form};
 c.api=async(url,method)=>{calls.push([url,method]);return {accounts:[{id:'a',connector_active:false}]};};
 vm.runInContext(src.slice(src.indexOf('  async function withStoppedConnection('),src.indexOf('  function connectionInfo(')),c);
 let configured=0;await c.withStoppedConnection('a',async()=>++configured);
 assert.equal(configured,1);assert.deepEqual(calls,[['/api/copy/accounts/a/worker/stop','POST'],['/api/copy/status',undefined]]);
});
test('closing the connection dialog cancels configuration after connector stop',async()=>{
 const c=setup();const form={querySelectorAll:()=>[]};c.dialog={open:true,querySelector:()=>form};
 c.api=async url=>{if(url==='/api/copy/status')c.dialog.open=false;return {accounts:[{id:'a',connector_active:false}]};};
 vm.runInContext(src.slice(src.indexOf('  async function withStoppedConnection('),src.indexOf('  function connectionInfo(')),c);
 let configured=false;await assert.rejects(c.withStoppedConnection('a',async()=>configured=true),/cancelado/);assert.equal(configured,false);
});


test('broker PnL is green for profit, red for loss and neutral at zero',()=>{
 const c=setup();c.money=value=>String(value);
 const account={platform:'MT5',record:{},snapshot:{performance:{realized_pnl:100,floating_pnl:-20}}};
 assert.match(c.accountPerformance(account).badge,/stx-pnl-profit/);assert.match(c.accountPerformance(account).badge,/80/);
 account.snapshot.performance={realized_pnl:-100,floating_pnl:20};assert.match(c.accountPerformance(account).badge,/stx-pnl-loss/);
 account.snapshot.performance={realized_pnl:0,floating_pnl:0};assert.match(c.accountPerformance(account).badge,/stx-pnl-neutral/);
 account.snapshot.performance={};assert.match(c.accountPerformance(account).badge,/pendiente/);
});
