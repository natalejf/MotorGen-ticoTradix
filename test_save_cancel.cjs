const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const source=fs.readFileSync('frontend/app.js','utf8');
for(const name of ['saveSingleStrategy','saveAllApprovedBatch','savePortfolioCandidateFromEngine','saveAllTopPortfoliosBatch']) {
  for(const answer of [null, '', '   ', 'Mi carpeta']) {
    test(`${name}: ${JSON.stringify(answer)} saves only after accepting a name`,async()=>{
      const start=source.indexOf(`async function ${name}(`);
      const end=source.indexOf(`window.${name} =`,start);
      let requests=[];
      const context={window:{},state:{selectedSymbol:'EURUSD',candidates:[{strategy:{id:'s1'}}]},
        document:{getElementById:()=>({value:'1h',classList:{contains:()=>true}})},
        prompt:()=>answer,alert:()=>{},console,refreshSidebarBadges:()=>{},showSection:()=>{},
        fetch:async(url,options)=>{requests.push({url,body:JSON.parse(options.body)});return {ok:true,json:async()=>({count:1,folder:'Mi carpeta',portfolio:{name:'P'}})};}};
      vm.createContext(context);vm.runInContext(source.slice(start,end),context);
      await context[name]('s1');
      assert.equal(requests.length, answer?.trim() ? 1 : 0);
    });
  }
}
