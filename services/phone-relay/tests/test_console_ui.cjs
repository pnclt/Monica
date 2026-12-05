/* Production UI functions in an isolated DOM fixture. No browser or network. */
"use strict";
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm"),assert=require("node:assert/strict");
const source=fs.readFileSync(path.join(__dirname,"../monica_relay/web/app.js"),"utf8").replace(/\r\n/g,"\n");
function section(from,to){const a=source.indexOf(from),b=source.indexOf(to,a);assert.ok(a>=0&&b>a,"Production function boundary missing");return source.slice(a,b);}
function failure(message,code,status){return Object.assign(new Error(message),{code,status});}
function fixture({existing=null,agents=null,api=null}={}){
  const ids={},nodes=[],calls=[],toasts=[];let closed=false,loaded=0;
  class Element{
    constructor(tag,props,...children){this.tag=tag;Object.assign(this,props);this.listeners={};this.children=children.flat(Infinity).filter(x=>x!=null);if(props.id)ids[props.id]=this;this.value=props.value??(tag==="select"?this.children[0]?.value||"":"");this.disabled=!!props.disabled;nodes.push(this);}
    addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
    append(...xs){this.children.push(...xs.flat(Infinity).filter(x=>x!=null));}
    replaceChildren(...xs){this.children=xs.flat(Infinity).filter(x=>x!=null);}
    querySelectorAll(selector){const names=selector.split(","),result=[];function walk(n){for(const child of n.children||[]){if(child instanceof Element){if(names.includes(child.tag))result.push(child);walk(child);}}}walk(this);return result;}
    get textContent(){return this.children.map(x=>x instanceof Element?x.textContent:String(x)).join(" ");}
    set textContent(value){this.children=[value];}
    async emit(name,event={}){for(const fn of this.listeners[name]||[])await fn({preventDefault(){},...event});}
  }
  const bot={identity_id:"synthetic-bot",name:"Synthetic Bot",managed:false,revoked:false,grants:[{device_id:"synthetic-phone",allowed_packages:["com.tencent.mm","other.app"],capabilities:["device.read","events.read","screen.read"],revoked:false}]};
  const state={devices:[{device_id:"synthetic-phone",name:"Synthetic Phone",allowed_packages:["com.tencent.mm","other.app","com.monica.agent"]}],agents:agents||[bot],managedAgents:[],agentRuns:[]};
  const context={state,providerNames:{openai_compatible:"OpenAI",qwen_native:"Qwen",codex_bot:"Codex"},
    capabilityChoices:[["events.read","通知",""],["screen.read","屏幕",""],["ui.control","操作",""]],
    el:(tag,props={},...children)=>new Element(tag,props,...children),
    field:(label,node,hint)=>new Element("field",{},label,node,hint),
    btn:(label,fn,kind="",props={})=>{const button=new Element("button",{class:kind,...props},label);button.addEventListener("click",fn);return button;},
    currentPhones:()=>state.devices,appName:p=>p,agentId:a=>a?.agent_id||a?.id,
    modal:(_,body)=>{context.form=body;},closeModal:()=>{closed=true;},load:async()=>{loaded++;},toast:s=>toasts.push(s),
    errorBox:e=>new Element("error",{},e.message),badge:(label,tone)=>new Element("badge",{tone},label),runLabel:s=>s||"waiting",runTone:s=>s==="failed"?"bad":"",date:value=>"TIME "+value,notificationSummary:()=>"Synthetic notifications",
    api:async(url,body,method)=>{calls.push({url,body:body===undefined?undefined:JSON.parse(JSON.stringify(body)),method:method||(body===undefined?"GET":"POST")});if(api)return api(url,body,method,calls);if(url.endsWith("/enabled"))return {agent:{agent_id:existing?.agent_id||"created-agent",enabled:body.enabled}};return {agent_id:existing?.agent_id||"created-agent",enabled:false};}
  };
  vm.createContext(context);
  vm.runInContext(section("  const errors =","  function el(")+section("  function codexBotCandidates(","  function reasonText(")+section("  function reasonText(","  function notificationSummary(")+section("  function triggerSummary(","  function feedbackStatus(")+section("  function feedbackStatus(","  const agentId=")+section("  function managedCard(","  function managedEditor(")+section("  function managedEditor(","  function agentRunsPanel(")+section("  function runDetail(","  function inputUuid("),context);
  context.managedEditor(existing);
  if(!existing){ids["managed-name"].value="Synthetic Assistant";ids["managed-role"].value="Only synthetic tests";}
  const primary=()=>nodes.find(n=>n.tag==="button"&&n.type==="submit"&&n.class==="primary");
  const only=()=>nodes.find(n=>n.tag==="button"&&n.type==="submit"&&n.class!=="primary");
  return {context,ids,nodes,calls,toasts,state,primary,only,get closed(){return closed;},get loaded(){return loaded;},
    submit:async saveOnly=>context.form.emit("submit",{submitter:saveOnly?only():primary()}),
    change:async id=>{await ids[id].emit("change");await context.form.emit("change");},
    text:()=>context.form.textContent};
}
const draft={agent_id:"existing-agent",name:"Existing",role_prompt:"Synthetic role",device_id:"synthetic-phone",packages:["com.tencent.mm"],capabilities:["device.read","events.read"],trigger:{private_messages:true,assistant_name:"Synthetic"},model:{provider:"openai_compatible",base_url:"https://synthetic.invalid/v1",model:"synthetic"}};
let passed=0;async function check(name,fn){await fn();passed++;console.log("PASS "+name);}
(async()=>{
  await check("new primary saves once then explicitly enables",async()=>{const f=fixture();assert.equal(f.primary().textContent,"保存并启用");assert.equal(f.calls.length,0);await f.submit();assert.deepEqual(f.calls.map(c=>[c.method,c.url]),[["POST","/managed-agents"],["POST","/managed-agents/created-agent/enabled"]]);assert.equal(f.closed,true);assert.equal(f.calls[1].body.enabled,true);});
  await check("save only creates a closed draft without enabling",async()=>{const f=fixture();await f.submit(true);assert.equal(f.calls.length,1);assert.equal(f.closed,true);assert.match(f.toasts[0],/助手已关闭/);});
  await check("editing an enabled Agent requires explicit save and resume",async()=>{const f=fixture({existing:{...draft,enabled:true}});assert.equal(f.primary().textContent,"保存并恢复运行");assert.equal(f.calls.length,0);await f.submit();assert.deepEqual(f.calls.map(c=>[c.method,c.url]),[["PUT","/managed-agents/existing-agent"],["POST","/managed-agents/existing-agent/enabled"]]);});
  await check("enable failure retries same ID without another create or update",async()=>{let attempts=0;const f=fixture({api:async(url)=>{if(url.endsWith("/enabled")){if(++attempts===1)throw failure("模型未连接","model_not_configured",422);return {agent:{agent_id:"created-agent",enabled:true}};}return {agent_id:"created-agent",enabled:false};}});await f.submit();assert.equal(f.closed,false);assert.match(f.text(),/配置已保存.*尚未运行/);assert.match(f.text(),/模型未连接/);assert.equal(f.primary().textContent,"重试启用");await f.submit();assert.deepEqual(f.calls.map(c=>c.url),["/managed-agents","/managed-agents/created-agent/enabled","/managed-agents/created-agent/enabled"]);assert.equal(f.closed,true);});
  await check("unknown enable result queries status before any retry",async()=>{const f=fixture({api:async(url,body,method)=>{if(url.endsWith("/enabled"))throw new Error("synthetic connection lost");if(body===undefined)return {agents:[{agent_id:"created-agent",enabled:true}]};return {agent_id:"created-agent",enabled:false};}});await f.submit();await f.submit();assert.equal(f.calls.filter(c=>c.url.endsWith("/enabled")).length,1);assert.equal(f.calls.at(-1).method,"GET");assert.equal(f.closed,true);});
  await check("saving modified retry updates the saved Agent and retains same-provider key",async()=>{let attempts=0;const f=fixture({api:async(url)=>{if(url.endsWith("/enabled")){if(++attempts===1)throw failure("not ready","model_not_configured",422);return {agent:{agent_id:"created-agent",enabled:true}};}return {agent_id:"created-agent",enabled:false};}});f.ids["model-provider"].value="codex_bot";await f.change("model-provider");f.ids["codex-transport"].value="http";await f.change("codex-transport");f.ids["model-key"].value="SYNTHETIC_KEY";await f.submit();f.ids["managed-role"].value="Updated role";await f.context.form.emit("input");await f.submit();const update=f.calls.find(c=>c.method==="PUT");assert.equal(update.url,"/managed-agents/created-agent");assert.equal("api_key" in update.body.model,false);assert.equal(f.calls.filter(c=>c.url==="/managed-agents"&&c.method==="POST").length,1);});
  await check("ambiguous creation blocks repeated POST",async()=>{const f=fixture({api:async()=>{throw new Error("synthetic response lost");}});await f.submit();await f.submit();assert.equal(f.calls.length,1);assert.equal(f.primary().disabled,true);assert.equal(f.only().disabled,true);assert.match(f.text(),/保存结果待核实/);});
  await check("save only after failed enable persists a disabled same-ID draft",async()=>{const f=fixture({api:async(url)=>{if(url.endsWith("/enabled"))throw failure("not ready","model_not_configured",422);return {agent_id:"created-agent",enabled:false};}});await f.submit();await f.submit(true);assert.deepEqual(f.calls.map(c=>c.method),["POST","POST","PUT"]);assert.equal(f.calls.at(-1).url,"/managed-agents/created-agent");assert.equal(f.closed,true);});
  await check("provider transition and relay mode cannot forward old secrets",async()=>{const f=fixture({existing:{...draft,model:{...draft.model,api_key_configured:true}}});f.ids["model-key"].value="SYNTHETIC_TYPED_KEY";f.ids["model-provider"].value="codex_bot";await f.change("model-provider");await f.submit(true);const model=f.calls[0].body.model;assert.equal(model.transport,"relay");assert.equal(model.api_key,null);assert.equal("base_url" in model,false);assert.equal(f.ids["model-key"].value,"");});
  await check("Bot grants enforce phone, package and optional screen boundaries",()=>{const f=fixture({agents:[{identity_id:"reader",managed:false,grants:[{device_id:"synthetic-phone",packages:["com.tencent.mm"],capabilities:["events.read"]}]},{identity_id:"managed",managed:true,grants:[{device_id:"synthetic-phone",packages:["com.tencent.mm"],capabilities:["events.read","screen.read"]}]}]});assert.equal(f.context.codexBotCandidates("synthetic-phone",["com.tencent.mm"],false).length,1);assert.equal(f.context.codexBotCandidates("synthetic-phone",["com.tencent.mm"],true).length,0);assert.equal(f.context.codexBotCandidates("synthetic-phone",["other.app"],false).length,0);});
  await check("only sent and verified feedback can claim a verified reply",()=>{const f=fixture();assert.equal(f.context.feedbackStatus({sent:true,verified:true}).label,"回复已发送并核实");assert.equal(f.context.feedbackStatus({sent:true}).label,"发送结果待核实");assert.equal(f.context.feedbackStatus({sent:false,verified:true}).label,"仅保存反馈，未发送");const text=f.context.feedbackPanel({source:"model",text:"Synthetic answer",sent:false}).textContent;assert.match(text,/未发送/);assert.doesNotMatch(text,/回复已发送/);assert.equal(f.context.runOutcome({state:"failed",feedback:{source:"model",sent:true,verified:true}}),"failed");});
  await check("ordinary capture hints retain old advanced OS-consent compatibility",()=>{assert.match(source,/普通画面无需每次确认投屏/);assert.match(source,/旧版手机或高级投屏/);assert.match(source,/权限被撤回时需在手机重新开启/);assert.doesNotMatch(source,/请在手机上开启投屏权限。/);});
  await check("legacy and granular chat failures show Chinese reasons and searchable codes on cards and run details",()=>{const cases=[
    ["notification_chat_unverified",/聊天页面、聊天对象或通知正文/],
    ["chat_wrong_app",/当前前台不是微信/],
    ["chat_page_unrecognized",/未识别为微信聊天页/],
    ["chat_page_untrusted",/页面识别结果不够可靠/],
    ["chat_title_missing",/没有读到聊天页顶部的名称/],
    ["chat_title_mismatch",/聊天页名称与通知中的聊天对象不一致/],
    ["notification_message_not_visible",/没有核实到这条通知的正文/]
  ];for(const [code,meaning] of cases){const f=fixture();const last={state:"failed",reason_code:code,started_at_ms:123};const card=f.context.managedCard({...draft,enabled:true,model_configured:true,last_error:code,last_run:last}).textContent;assert.match(card,meaning);assert.ok(card.includes(code));f.context.runDetail({...last,stages:[{stage:"observe",reason_code:code,status:"failed"}],error:{code}});const details=f.text();assert.match(details,meaning);assert.ok(details.split(code).length>=4,"Run, stage and error retain the technical code");}});
  await check("existing draft explanation is clear and remains traceable",()=>{const f=fixture();const message=f.context.reasonWithCode("existing_draft");assert.match(message,/已有未发送的草稿/);assert.match(message,/未覆盖，也未发送回复/);assert.match(message,/existing_draft/);assert.equal(f.context.reasonWithCode("future_failure_code"),"future_failure_code");});
  await check("chat verification stage shows only bounded diagnostic metadata",()=>{const f=fixture();f.context.runDetail({state:"failed",reason_code:"chat_wrong_app",stages:[{stage:"notification_chat_check_failed",reason_code:"chat_wrong_app",chat_verified:false,perception_trustworthy:false,chat_title_present:false,visible_line_count:3,text:"SYNTHETIC_PRIVATE_CONTENT_NOT_TO_RENDER"}]});const details=f.text();assert.match(details,/通知与聊天页面核验未通过/);assert.match(details,/当前前台不是微信/);assert.match(details,/chat_wrong_app/);assert.match(details,/聊天页核对 · 未通过/);assert.match(details,/页面识别可信 · 否/);assert.match(details,/聊天页名称 · 未读到/);assert.match(details,/可见文字行数 · 3/);assert.doesNotMatch(details,/SYNTHETIC_PRIVATE_CONTENT_NOT_TO_RENDER/);});
  await check("chat readiness wait remains a waiting stage rather than a verified reply",()=>{const f=fixture();f.context.runDetail({state:"running",stages:[{stage:"notification_chat_waiting",reason_code:"chat_page_unrecognized",chat_verified:false}]});const details=f.text();assert.match(details,/等待聊天页就绪并核验/);assert.match(details,/chat_page_unrecognized/);assert.match(details,/聊天页核对 · 未通过/);assert.doesNotMatch(details,/回复已发送并核实/);assert.doesNotMatch(details,/横幅一定/);});
  console.log("Console UI regressions "+passed+" passed.");
})().catch(error=>{console.error(error);process.exitCode=1;});
