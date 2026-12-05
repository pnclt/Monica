/* Monica's owner workbench. Credentials and invitations stay in memory. */
"use strict";
(() => {
  const root = document.getElementById("root"), modalRoot = document.getElementById("modal-root");
  const state = {session:null, boot:null, devices:[], agents:[], logs:[], next:null, route:"overview", loading:false, modal:false, pageError:null, managedAgents:[], agentRuns:[], bots:[], worker:null, notificationActivity:null, diagnosticsAt:null, featureErrors:{}};
  const hash = new URLSearchParams(location.hash.slice(1));
  let setupToken = hash.get("setup") || hash.get("setup_token") || "";
  if (setupToken) history.replaceState(null,"",location.pathname + location.search);
  const resources = new Set();
  let activeRemote = null;
  const titles = {overview:["工作台","查看手机的连接与执行情况"],phones:["我的手机","连接手机，管理权限与远程操作"],logs:["执行记录","每一次请求，都有可追溯的结果"],agents:["Agent 接入","把手机能力交给你选择的云端 Agent"],settings:["设置与帮助","账号、连接方式与使用边界"]};
  const paths = {overview:"M3 10l9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z",phones:"M7 2h10v20H7z M11 18h2",logs:"M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h5",agents:"M12 3v3 M8 3h8 M5 8h14v12H5z M9 12h.01 M15 12h.01 M9 16h6 M2 11v6 M22 11v6",settings:"M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z"};
  const commandNames = {"capture":"查看屏幕","observe":"识别页面","tap":"点击","swipe":"滑动","back":"返回","input_text":"输入文字","app.open":"打开应用","notification.open":"打开通知"};
  const errors = {invalid_login:"用户名或密码不正确。",unauthenticated:"登录已过期，请重新登录。",csrf_required:"页面验证已过期，请刷新后重试。",invalid_origin:"当前网页地址与工作台配置不一致，请从正确入口打开。",wrong_foreground:"请先在手机上打开已授权的目标应用，再重新获取屏幕。",forbidden:"此操作不在当前授权范围内。",invalid_password:"当前密码不正确。",invalid_request:"输入内容不符合要求，请检查后重试。",unauthorized:"登录已过期，请重新登录。",invalid_credentials:"用户名或密码不正确。",invalid_setup:"初始化链接无效或已过期，请联系服务器管理员重新生成。",setup_expired:"初始化链接已过期，请联系服务器管理员重新生成。",device_offline:"手机当前离线，请在手机上检查连接。",busy:"手机正被 Agent 使用，请稍后重试。",lease_conflict:"手机正被 Agent 使用，请等待当前操作结束。",control_paused:"远程控制已暂停，请先恢复。",scope_denied:"当前页面不在授权的应用范围内，请在手机上打开目标应用后重试。",page_changed:"手机页面已变化，请重新获取屏幕。",permission_denied:"手机权限尚未开启，请在手机上完成授权。",csrf_failed:"页面验证已过期，请刷新后重试。",rate_limited:"操作过于频繁，请稍后重试。"};
  Object.assign(errors,{
    permission_required:"请检查手机首次设置的无障碍、通知与输入权限。普通截图复用已有授权；旧版或高级投屏可能仍需系统确认。",
    screen_permission_required:"请检查手机无障碍截图权限；旧版或高级投屏请按手机上的系统提示确认。",
    screen_locked:"手机已锁屏，请先在手机上解锁；已有授权会保留，无需重新配对。",
    agent_config_changed:"助手配置已更新，原任务已停止，请等待新消息触发。",
    frame_stale:"画面已过期，请等待最新画面后操作。",
    frame_unverified:"尚未核实操作前画面，未提交本次操作。请查看最新实时画面后再决定下一步。",
    model_not_configured:"模型尚未就绪。请选择已授权的 Codex Bot，或补全所用模型接口的配置后保存。",
    model_request_failed:"模型请求失败，请检查接口、模型和密钥。",
    agent_stopped:"Agent 已停止，不会继续提交操作。",
    effect_unknown:"操作可能已提交，请核对手机画面，不要盲目重复。",
    stale_fence:"本次控制会话已失效，请退出后重新开始。",
    not_found:"记录或连接已结束，请刷新查看当前状态。",
    existing_draft:"手机输入框已有未发送的草稿，本次未覆盖，也未发送回复。请先在手机处理草稿后再继续。",
    notification_chat_unverified:"未能核实聊天页面、聊天对象或通知正文，本次未自动回复。请查看任务阶段和手机当前页面。",
    chat_wrong_app:"手机当前前台不是微信，本次未自动回复。请检查通知是否正确打开了微信。",
    chat_page_unrecognized:"当前页面未识别为微信聊天页，本次未自动回复。请检查通知是否打开了正确页面。",
    chat_page_untrusted:"已识别聊天页，但页面识别结果不够可靠，本次未自动回复。请检查页面是否清晰、完整。",
    chat_title_missing:"没有读到聊天页顶部的名称，无法确认正在与谁聊天，本次未自动回复。",
    chat_title_mismatch:"聊天页名称与通知中的聊天对象不一致，为避免发错人，本次未自动回复。",
    notification_message_not_visible:"在当前聊天页中没有核实到这条通知的正文，本次未自动回复。可能是消息尚未显示、已滚出画面或识别未匹配。",
    model_endpoint_blocked:"模型接口地址被服务器访问策略阻止，请核对地址和部署允许范围。",
    model_dns_failed:"服务器无法解析模型服务地址。",
    model_transport_failed:"服务器无法连接模型服务，请检查地址与网络。",
    model_invalid_response:"模型服务返回的数据格式不符合要求。",
    model_redirect_blocked:"模型服务返回了跳转，请填写最终接口地址。",
    worker_restarted_no_replay:"工作进程已重启，原任务结果待核实，未自动重放。",
    bot_model_timeout:"Codex Bot 尚未在期限内返回结果，请检查是否已启动、联网并登录 Codex。",
    bot_model_cancelled:"本次 Codex Bot 请求已停止，不会自动重发手机动作。",
    bot_interrupted_no_replay:"Codex Bot 的处理已中断，原请求未自动重放，请核对实际状态。",
    bot_model_failed:"Codex Bot 未能完成模型请求，请检查其运行环境与登录状态。",
    service_unavailable:"服务器功能暂不可用，请稍后刷新或联系管理员。"
  });
  function el(tag, props={}, ...children) {
    const n=document.createElement(tag);
    for(const [k,v] of Object.entries(props)) {
      if(v===undefined||v===null) continue;
      if(k==="class") n.className=v;
      else if(k==="text") n.textContent=v;
      else if(k.startsWith("on")) n.addEventListener(k.slice(2),v);
      else if(k==="checked"||k==="disabled"||k==="required") n[k]=v;
      else n.setAttribute(k,String(v));
    }
    for(const c of children.flat(Infinity)) if(c!==null&&c!==undefined) n.append(c instanceof Node?c:document.createTextNode(String(c)));
    return n;
  }
  function icon(name) {const s=document.createElementNS("http://www.w3.org/2000/svg","svg");s.setAttribute("viewBox","0 0 24 24");s.setAttribute("aria-hidden","true");const p=document.createElementNS(s.namespaceURI,"path");p.setAttribute("d",paths[name]);s.append(p);return s;}
  function btn(text, onClick, kind="", props={}) {return el("button",{type:"button",class:kind,onclick:onClick,...props},text);}
  const muted=(t,cls="")=>el("span",{class:"muted "+cls},t);
  const badge=(t,kind="")=>el("span",{class:"badge "+kind},t);
  const date=(v)=>v?new Date(Number(v)).toLocaleString("zh-CN",{hour12:false}):"暂无记录";
  function ago(v){if(!v)return"尚未连接";const s=Math.max(0,Math.floor((Date.now()-v)/1000));return s<60?"刚刚":s<3600?`${Math.floor(s/60)} 分钟前`:s<86400?`${Math.floor(s/3600)} 小时前`:date(v);}
  const appName=p=>p==="com.tencent.mm"?"微信":p==="com.monica.agent"?"Monica":p||"—";
  function toast(t){const n=document.getElementById("toast");n.textContent=t;n.classList.add("visible");clearTimeout(toast.timer);toast.timer=setTimeout(()=>n.classList.remove("visible"),4000);}
  async function api(path, data, method, extra={}) {
    const headers={Accept:"application/json"};
    const opts={method:method||(data===undefined?"GET":"POST"),credentials:"same-origin",headers,cache:"no-store"};
    if(extra.signal)opts.signal=extra.signal;
    if(extra.keepalive)opts.keepalive=true;
    if(data!==undefined){headers["Content-Type"]="application/json";opts.body=JSON.stringify(data);}
    if(opts.method!=="GET"&&state.session) headers["X-Monica-CSRF"]=state.session.csrf_token;
    let response;
    try{response=await fetch("./api/console"+path,opts);}catch(_){throw new Error("无法连接工作台，请检查网络后重试。");}
    const value=await response.json().catch(()=>({}));
    if(!response.ok){const code=value.error?.code;const e=new Error(errors[code]||(response.status===401?"登录已过期，请重新登录。":value.error?.message||`请求未完成（${response.status}）`));e.code=code;e.status=response.status;throw e;}
    return value;
  }
  function boundary(compact=false){if(state.boot?.public_base_url?.startsWith("https://"))return el("div",{class:"boundary"},el("strong",{},"当前使用 HTTPS"),"。传输通过 TLS 加密，手机与 Agent 同时通过 RSA 验证身份和消息完整性。");return el("div",{class:"boundary"},el("strong",{},"当前使用 HTTP"),compact?" · 数据以明文传输。":"。手机和 Agent 通过 RSA 验证身份与消息完整性；截图、通知、网页登录与会话仍以明文传输。RSA 不保护 HTTP 网页免受中间人替换。请在信任的网络中使用。升级 HTTPS 后可保护传输内容。");}
  function brand(){return el("div",{class:"brand"},el("span",{class:"brand-icon","aria-hidden":"true"},"m"),el("div",{},"Monica",el("span",{class:"tiny"},"手机工作台")));}
  function field(label,input,hint){return el("div",{class:"form-field"},el("label",{for:input.id},label),input,hint?el("small",{},hint):null);}
  function closeModal(){const remote=activeRemote;activeRemote=null;if(remote)remote.dispose();modalRoot.replaceChildren();state.modal=false;for(const u of resources) URL.revokeObjectURL(u);resources.clear();}
  function modal(title,body,wide=false){if(activeRemote)closeModal();state.modal=true;const box=el("section",{class:"modal"+(wide?" wide":""),role:"dialog","aria-modal":"true","aria-label":title},el("div",{class:"modal-head"},el("h2",{},title),btn("×",closeModal,"quiet",{"aria-label":"关闭"})),body);modalRoot.replaceChildren(el("div",{class:"modal-backdrop",onclick:e=>{if(e.target===e.currentTarget)closeModal();}},box));setTimeout(()=>box.querySelector("input,button")?.focus(),0);return box;}
  function errorBox(e){return el("div",{class:"inline-error",role:"alert"},e.message||String(e));}
  async function busy(button,fn){const text=button.textContent;button.disabled=true;button.textContent="处理中…";try{await fn();}catch(e){toast(e.message);}finally{button.disabled=false;button.textContent=text;}}
  function saveFile(name,content,type="application/json"){const u=URL.createObjectURL(new Blob([content],{type}));const a=el("a",{href:u,download:name});document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),1000);}
  async function copy(text){try{if(navigator.clipboard&&window.isSecureContext)await navigator.clipboard.writeText(text);else{const t=el("textarea",{readonly:"",class:"copy-buffer"},text);document.body.append(t);t.select();const ok=document.execCommand("copy");t.remove();if(!ok)throw Error();}toast("已复制，请妥善保管连接码。");}catch(_){toast("浏览器未允许复制，请在连接码区域长按或全选复制。");}}
  function loginScreen(){
    const setup=!!state.boot.setup_required, title=setup?"创建你的工作台":"欢迎回来";
    const username=el("input",{id:"username",name:"username",type:"text",autocomplete:"username",required:true,maxlength:80,placeholder:"用户名"});
    const password=el("input",{id:"password",name:"password",type:"password",autocomplete:setup?"new-password":"current-password",required:true,minlength:setup?10:1,maxlength:128,placeholder:setup?"至少 10 个字符":"请输入密码"});
    const form=el("form",{class:"login-form"},el("h2",{},title),el("p",{class:"muted"},setup?"先设置账号，再连接你的手机与 Agent。":"登录后，查看你的手机与执行记录。"));
    if(setup&&!setupToken){form.append(errorBox(new Error("首次使用需要服务器管理员提供的初始化链接。请从该链接打开本页，无需填写服务器密钥。")));}
    const inline=el("div",{"aria-live":"polite"});
    form.append(inline,field("用户名",username),field("密码",password,setup?"建议使用与其他服务不同的密码，10–128 个字符。":null));
    let confirm;
    if(setup){confirm=el("input",{id:"confirm-password",type:"password",autocomplete:"new-password",required:true,minlength:10,maxlength:128,placeholder:"再次输入密码"});form.append(field("确认密码",confirm));}
    const submit=el("button",{type:"submit",class:"primary",disabled:setup&&!setupToken},setup?"创建账号并进入":"登录工作台");form.append(submit,boundary());
    form.addEventListener("submit",async e=>{e.preventDefault();inline.replaceChildren();if(setup&&password.value!==confirm.value){inline.append(errorBox(new Error("两次输入的密码不一致。")));return;}submit.disabled=true;try{state.session=await api(setup?"/setup":"/login",setup?{setup_token:setupToken,username:username.value.trim(),password:password.value}:{username:username.value.trim(),password:password.value});setupToken="";password.value="";state.boot.setup_required=false;await load();}catch(err){inline.append(errorBox(err));}finally{submit.disabled=false;}});
    root.replaceChildren(el("div",{class:"login-layout"},el("aside",{class:"login-story"},brand(),el("div",{},el("h1",{},"让你的 Agent，",el("br"),"用上你的手机。"),el("p",{class:"lead"},"在一处连接与管理手机。让云端 Agent 获取信息、操作应用，每一步都看得见。"),el("div",{class:"connection-illustration"},el("b",{},"云端 Agent"),"→",el("b",{},"私有工作台"),"→",el("b",{},"你的手机"))),el("footer",{},"手机负责感知与执行 · Agent 负责思考与规划")),el("main",{class:"login-main"},form)));
  }
  function nav(){return el("nav",{class:"nav","aria-label":"主导航"},Object.entries(titles).map(([r,[t]])=>el("a",{href:"#"+r,class:r===state.route?"active":"",...(r===state.route?{"aria-current":"page"}:{})},icon(r),t)));}
  function shell(){const [title,sub]=titles[state.route];const account=state.session.user?.username||"管理员";
    const side=el("aside",{class:"sidebar"},brand(),nav(),el("div",{class:"sidebar-footer"},el("p",{},"手机主动连接工作台",el("br"),"电脑关机后，手机仍可联网待命。"),el("div",{class:"account"},el("span",{class:"avatar"},account[0]?.toUpperCase()),el("div",{},account,el("div",{class:"tiny muted"},"工作台管理员")),btn("退出",async()=>{try{await api("/logout",{});}catch(e){toast(e.message);return;}state.session=null;closeModal();loginScreen();},"quiet small"))));
    const refresh=btn("↻ 刷新",e=>busy(e.currentTarget,()=>load()),"",{"aria-label":"刷新状态"});
    const header=el("header",{class:"topbar"},el("div",{},el("div",{class:"eyebrow"},"YOUR PHONE, CONNECTED"),el("h1",{},title),el("p",{},sub)),el("div",{class:"actions"},refresh, state.route==="phones"||state.route==="overview"?btn("＋ 添加手机",addPhone,"primary"):state.route==="agents"?btn("＋ 新建托管 Agent",()=>managedEditor(),"primary"):null));
    const page=el("div",{class:"page",id:"page"});root.replaceChildren(el("div",{class:"shell"},side,el("main",{class:"content"},header,page)));
    if(state.pageError)page.append(errorBox(state.pageError));
    ({overview,phones,logs,agents,settings}[state.route])(page);
  }
  function status(d){return d.control_paused?badge("已暂停","warn"):d.online?badge("● 在线","good"):badge("离线");}
  function perms(d){const p=d.permissions||{};return p.accessibility===true||p.accessibility_service===true?"已开启":"待开启";}
  function currentPhones(){return state.devices.filter(d=>d.connection_type!=="legacy");}
  function phoneCard(d){const p=d.permissions||{};return el("article",{class:"phone-card"},el("div",{class:"phone-top"},el("div",{class:"phone-symbol","aria-hidden":"true"},"▯"),el("div",{},el("h3",{},d.name||"我的手机"),muted(d.connection_type==="rsa"?"Android 手机 · RSA 身份":d.device_id)),status(d)),el("div",{class:"facts"},el("div",{},el("label",{},"屏幕与操作"),perms(d)),el("div",{},el("label",{},"通知读取"),p.notification_access===true||p.notification===true||p.notifications===true||p.notification_listener===true?"已开启":"待开启"),el("div",{},el("label",{},"授权应用"),(d.allowed_packages||[]).map(appName).join("、")||"尚未授权"),el("div",{},el("label",{},"当前占用"),d.active_lease?"Agent 使用中":"空闲")),el("p",{class:"phone-notification tiny muted"},"最近微信通知 · "+((d.allowed_packages||[]).includes("com.tencent.mm")?notificationSummary(d.device_id,["com.tencent.mm"]):"未授权微信")),el("div",{class:"phone-bottom"},el("span",{class:"tiny muted"},"最近连接 · "+ago(d.last_seen_ms)),el("div",{class:"actions"},btn(d.control_paused?"恢复":"暂停",e=>busy(e.currentTarget,()=>pause(d)),"small"),btn("实时接管",()=>remoteControl(d),"small primary",{disabled:!d.online||d.control_paused}),btn("截图",()=>capture(d),"small",{disabled:!d.online||d.control_paused}))));}
  function emptyPhones(){return el("div",{class:"panel empty"},el("div",{class:"empty-icon"},"▯"),el("h3",{},"连接第一台手机"),el("p",{},"安装 Monica，扫描工作台中的连接码，再按手机提示开启权限。之后就可以在这里看到状态与执行记录。"),btn("添加手机",addPhone,"primary"));}
  function stat(label,value,hint,online=false){return el("div",{class:"stat"},el("div",{class:"label"},label,el("span",{class:"dot"+(online?" online":"")})),el("strong",{},value),el("div",{class:"tiny"},hint));}
  function overview(page){page.append(el("section",{class:"welcome"},el("div",{},el("h2",{},!currentPhones().length?"从连接你的手机开始。":!currentPhones().some(d=>d.online)?"手机暂时离线，检查连接后继续。":(state.agents.some(a=>!a.managed&&!a.revoked)||state.managedAgents.some(a=>a.enabled))?"手机已在线，随时查看执行情况。":"手机已在线，下一步连接你的 Agent。"),el("p",{},"工作台连接云端 Agent 与手机，转发通知和执行请求。你可以随时暂停远程操作，查看每一次执行的结果。"),el("div",{class:"steps-line"},"① 连接手机　→　② 开启权限　→　③ 授权 Agent")),el("div",{class:"actions"},btn(currentPhones().length?"接入 Agent":"连接手机",currentPhones().length?addAgent:addPhone,"primary"))));const online=currentPhones().filter(d=>d.online).length;const agentsActive=state.agents.filter(a=>!a.managed&&!a.revoked).length;
    page.append(el("div",{class:"stats"},stat("在线手机",online,`共 ${currentPhones().length} 台手机`,!!online),stat("已授权 Agent",agentsActive,"授权不代表 Agent 正在运行"),stat("最近执行",state.logs.length,"下方显示最近一次请求的结果")));
    page.append(el("div",{class:"section-heading"},el("h2",{},"我的手机"),el("a",{href:"#phones",class:"subtle-link"},"查看全部 →")));
    page.append(currentPhones().length?el("div",{class:"phone-grid"},currentPhones().slice(0,3).map(phoneCard)):emptyPhones());
    page.append(logTable(state.logs.slice(0,6),true),el("p",{class:"status-note"},"设备在线表示手机已连上工作台。托管 Agent 需配置模型并明确启用；外部 Skill Agent 由它自己的运行环境发起任务。"));
  }
  function phones(page){page.append(el("p",{class:"status-note"},"完成手机首次设置后，保持联网即可自动连接，无需 USB 或 ADB。普通截图和操作沿用已开启的无障碍、通知及中文输入权限；权限被撤回时需在手机重新开启。操作页面前请解锁，暂停后不接受新控制。"),currentPhones().length?el("div",{class:"phone-grid"},currentPhones().map(phoneCard)):emptyPhones());page.append(historyConnections(),downloadPanel());}
  function historyConnections(){const old=state.devices.filter(d=>d.connection_type==="legacy");if(!old.length)return document.createDocumentFragment();return el("details",{class:"panel panel-pad history-connections"},el("summary",{},`历史连接（${old.length}）`),el("p",{class:"tiny muted"},"来自旧版执行器的连接，已保留原有记录。当前控制请使用上方的 RSA 手机连接。"),old.map(d=>el("div",{class:"key-value"},el("span",{},d.name||"旧版手机"),el("a",{href:"#logs"},"查看历史执行记录 →"))));}
  function logStatus(l){const s=l.execution_status;return s==="unknown"?badge("结果待核实","warn"):s==="dispatched"?badge("已交给系统","warn"):s==="prepared"?badge("已准备"):s==="executed"?badge("已执行","good"):s==="failed"?badge("失败","bad"):s==="cancelled"?badge("已取消","warn"):s==="expired"?badge("已过期","warn"):s==="submitted_native"?badge("系统处理中","warn"):s==="executing"?badge("执行中","warn"):s==="accepted"?badge("已接收"):badge(l.delivery_status==="queued"?"等待送达":l.delivery_status||s||"等待结果");}
  function logTable(items,summary=false){const table=el("table",{},el("thead",{},el("tr",{},["操作","手机 / Agent","时间","结果",""].map(t=>el("th",{},t)))),el("tbody",{},items.map(l=>el("tr",{},el("td",{},el("span",{class:"log-name"},commandNames[l.name]||l.name||"请求"),el("span",{class:"tiny"},appName(l.target_package))),el("td",{},l.device_name||l.device_id||"—",el("span",{class:"tiny"},l.agent_name||"工作台")),el("td",{},date(l.issued_at_ms)),el("td",{},logStatus(l)),el("td",{},btn("详情",()=>logDetail(l),"quiet small"))))));return el("section",{class:"panel"},el("div",{class:"table-title"},el("h3",{},summary?"最近执行":"执行记录"),summary?el("a",{href:"#logs",class:"subtle-link"},"全部记录 →"):muted(`${items.length} 条`,"tiny")),items.length?el("div",{class:"table-wrap"},table):el("div",{class:"empty"},el("h3",{},"还没有执行记录"),el("p",{},"连接 Agent 发起操作，或在手机卡片中点击“截图”，结果会显示在这里。")));}
  function logs(page){const device=el("select",{"aria-label":"筛选手机"},el("option",{value:""},"全部手机"),state.devices.map(d=>el("option",{value:d.device_id},(d.name||d.device_id)+(d.connection_type==="legacy"?"（历史）":""))));const status=el("select",{"aria-label":"筛选执行结果"},el("option",{value:""},"全部结果"),["executed","failed","cancelled","expired"].map(s=>el("option",{value:s},({executed:"已执行",failed:"失败",cancelled:"已取消",expired:"已过期"})[s])));const list=el("div",{},logTable(state.logs));const more=btn("加载更早记录",e=>busy(e.currentTarget,()=>query(true)),"small");more.hidden=!state.next;
    async function query(append=false){try{const q=new URLSearchParams({limit:"30"});if(device.value)q.set("device_id",device.value);if(status.value)q.set("status",status.value);if(append&&state.next)q.set("before",state.next);const v=await api("/logs?"+q);state.logs=append?state.logs.concat(v.items||[]):v.items||[];state.next=v.next_cursor;list.replaceChildren(logTable(state.logs));more.hidden=!state.next;}catch(e){toast(e.message);}}
    device.addEventListener("change",()=>query());status.addEventListener("change",()=>query());page.append(el("div",{class:"toolbar"},device,status),list,el("div",{class:"logs-tail"},more));agentRunsPanel(page);}
  function externalAgents(page){page.append(el("div",{class:"flow"},[["下载 Skill","把接入包交给 Codex 或其他支持 Skill 的 Agent。"],["创建授权","选择能使用的手机，以及只读或控制权限。"],["连接并使用","Agent 完成初始化后，通过工作台调用手机。"]].map(([t,p],i)=>el("div",{class:"flow-card"},el("div",{class:"step"},i+1),el("h3",{},t),el("p",{},p)))));
    page.append(el("div",{class:"panel panel-pad"},el("div",{class:"section-heading"},el("div",{},el("h3",{},"手机执行器 Skill"),el("p",{},"包含使用说明、RSA 客户端与命令行工具。支持获取通知、查看页面与受限操作。")),el("a",{class:"button-link",href:"./api/console/skill.zip",download:"monica-phone-executor.zip"},"下载 Skill")),el("p",{class:"tiny muted"},"安装包不包含任何账号或设备密钥。连接授权由下方单独创建。")));
    page.append(el("div",{class:"panel panel-pad"},el("div",{class:"section-heading"},el("div",{},el("h3",{},"Codex Bot 运行包"),el("p",{},"让已授权的 Bot 主动领取模型任务；解压后按包内说明启动，无需克隆工程。")),el("a",{class:"button-link",href:"./api/console/codex-bot.zip",download:"monica-codex-bot.zip"},"下载 Codex Bot")),el("p",{class:"tiny muted"},"运行环境需安装官方 Codex CLI 并完成登录，保持主动联网。无需开放公网入站端口或复制登录凭据；运行包不包含账号或私钥。")));
    const agents=state.agents.filter(a=>!a.managed);page.append(el("div",{class:"section-heading"},el("h2",{},"外部 Skill Agent"),btn("＋ 创建授权",addAgent,"small")));
    if(!agents.length){page.append(el("div",{class:"panel empty"},el("h3",{},"还没有 Agent 接入"),el("p",{},"授权后，Agent 会拥有自己独立的身份。你可以随时撤销，不影响其他 Agent。")));return;}
    page.append(el("section",{class:"panel table-wrap"},el("table",{},el("thead",{},el("tr",{},["Agent","授权范围","最近请求","状态",""].map(t=>el("th",{},t)))),el("tbody",{},agents.map(a=>el("tr",{},el("td",{},a.name||"Agent",el("span",{class:"tiny mono"},a.identity_id)),el("td",{},formatGrants(a.grants)),el("td",{},ago(a.last_seen_ms)),el("td",{},a.revoked?badge("已撤销"):badge("已授权","good")),el("td",{},a.revoked?null:el("div",{class:"actions"},btn("编辑权限",()=>externalPolicyEditor(a),"small"),btn("撤销",()=>revoke(a),"small danger")))))))));
    page.append(el("p",{class:"status-note"},"“已授权”表示此 Agent 持有调用权限。是否持续工作，由该 Agent 的运行环境决定；这里不把授权状态当作在线状态。"));}
  function formatGrants(grants){if(!grants)return"—";if(Array.isArray(grants))return grants.map(g=>state.devices.find(d=>d.device_id===g.device_id)?.name||g.device_id||g.name||"限定手机").join("、")||"无有效授权";return Object.keys(grants).map(id=>state.devices.find(d=>d.device_id===id)?.name||id).join("、")||"限定手机";}
  function downloadPanel(){const a=state.boot.android||{};return el("section",{class:"panel panel-pad"},el("h3",{},"手机端安装"),el("div",{class:"download-row"},el("div",{},el("p",{},"在 Android 手机上安装 Monica，再扫描“添加手机”中的二维码。"),a.available?el("div",{class:"apk-info"},`版本 ${a.version||"—"} · ${a.size_bytes?(a.size_bytes/1048576).toFixed(1)+" MB":""}`):el("p",{class:"muted tiny"},"安装包尚未部署，请联系管理员。")),a.available?el("a",{href:"./download/android",class:"button-link",download:"monica.apk"},"下载 Android 安装包"):null),a.sha256?el("div",{class:"apk-info"},"SHA-256："+a.sha256):null);}
  function settings(page){page.append(el("div",{class:"settings-grid"},el("section",{class:"panel panel-pad"},el("h3",{},"连接信息"),el("div",{class:"key-value"},el("span",{},"工作台地址"),el("code",{},state.boot.public_base_url||location.origin+location.pathname)),el("div",{class:"key-value"},el("span",{},"传输协议"),state.boot.public_base_url?.startsWith("https://")?"HTTPS · 加密":"HTTP · 明文"),el("div",{class:"key-value"},el("span",{},"客户端身份"),"RSA 签名"),el("div",{class:"key-value"},el("span",{},"服务器指纹"),el("code",{},state.boot.server_key_id||"—"))),el("section",{class:"panel panel-pad"},el("h3",{},"账号"),el("div",{class:"key-value"},el("span",{},"用户名"),state.session.user.username),el("p",{class:"tiny muted"},"修改密码会让其他浏览器中的登录失效。"),btn("修改密码",changePassword,"small"),btn("退出登录",e=>busy(e.currentTarget,async()=>{await api("/logout",{});state.session=null;loginScreen();}),"small settings-logout"))));page.append(boundary(),el("div",{class:"divider"}),downloadPanel(),el("section",{class:"panel panel-pad"},el("h3",{},"开始使用"),el("ol",{class:"help-list"},el("li",{},"添加手机：下载安装包，扫码或粘贴连接码。连接码 5 分钟有效，只能用于一次初始化。"),el("li",{},"手机授权：按提示开启通知读取、无障碍和输入法。需要操作页面时，手机应保持解锁。"),el("li",{},"接入 Agent：下载 Skill，创建专属授权，按 Skill 的说明初始化。"),el("li",{},"检查结果：在工作台查看手机在线状态、真实截图与执行记录；在手机或工作台随时暂停。")),el("p",{class:"tiny muted"},"托管 Agent 在服务器调用已配置模型；外部 Skill Agent 由你自己的环境运行。工作台管理授权、转发并记录执行，手机负责感知和操作。手机与工作台通过网络连接，日常使用不依赖电脑开机。")));}
  function addPhone(){const name=el("input",{id:"phone-name",type:"text",required:true,maxlength:80,value:"我的手机",placeholder:"例如：Pixel 6"});const check=el("input",{type:"checkbox",checked:true});const err=el("div");const form=el("form",{},field("手机名称",name),el("div",{class:"form-field"},el("label",{},"允许远程访问的应用"),el("label",{class:"checkbox"},check,el("span",{},"微信",el("div",{class:"tiny muted"},"允许读取页面、通知，并执行你授权的操作。")))),el("p",{class:"tiny muted"},"手机仍会单独请求系统权限。连接码只用于绑定此手机，不是 Agent 的操作授权。"),err);const submit=el("button",{type:"submit",class:"primary"},"生成连接码");form.append(el("div",{class:"modal-footer"},btn("取消",closeModal),submit));modal("添加手机",form);
    form.addEventListener("submit",async e=>{e.preventDefault();err.replaceChildren();if(!check.checked){err.append(errorBox(new Error("请至少选择一个应用。")));return;}submit.disabled=true;try{const v=await api("/device-invitations",{name:name.value.trim(),allowed_packages:["com.tencent.mm","com.monica.agent"]});showInvitation(v,"device");}catch(e){err.append(errorBox(e));}finally{submit.disabled=false;}});}
  function addAgent(){externalPolicyEditor();}
  function externalPolicyEditor(existing=null){
    const phones=currentPhones(),edit=!!existing;
    if(!phones.length){modal("先连接一台手机",el("div",{},el("p",{},"外部 Agent 需要至少一台已授权手机。"),btn("添加手机",addPhone,"primary")));return;}
    const name=el("input",{id:"external-agent-name",type:"text",required:true,maxlength:80,value:existing?.name||""});
    const role=el("textarea",{id:"external-agent-role",rows:4,maxlength:8000,placeholder:"此角色说明将提供给外部 Agent；它不能扩大实际权限。"},existing?.role_prompt||"");
    const grants=phones.map((d,index)=>{
      const prior=(existing?.grants||[]).find(g=>g.device_id===d.device_id&&!g.revoked);
      const selected=el("input",{type:"checkbox",checked:edit?!!prior:index===0});
      const packages=(d.allowed_packages||[]).filter(p=>p!=="com.monica.agent").map(pkg=>({pkg,input:el("input",{type:"checkbox",checked:edit?(prior?.allowed_packages||prior?.packages||[]).includes(pkg):true})}));
      const capabilities=capabilityChoices.map(([id,label,hint])=>({id,label,hint,input:el("input",{type:"checkbox",checked:edit?(prior?.capabilities||[]).includes(id):id!=="ui.control"})}));
      const rules=el("input",{type:"checkbox",checked:(prior?.capabilities||[]).includes("rules.manage")});
      const content=el("div",{class:"external-grant-body"},el("div",{class:"choice-grid"},packages.map(c=>el("label",{class:"choice-card"},c.input,appName(c.pkg)))),el("div",{class:"choice-grid"},capabilities.map(c=>el("label",{class:"choice-card"},c.input,el("span",{},c.label,el("small",{},c.hint))))),el("details",{class:"advanced-grants"},el("summary",{},"高级能力"),el("label",{class:"checkbox"},rules,"管理页面规则（仅实际支持的设备可执行）")));
      function toggle(){for(const c of [...packages,...capabilities])c.input.disabled=!selected.checked;rules.disabled=!selected.checked;content.classList.toggle("unselected",!selected.checked);}
      selected.addEventListener("change",toggle);toggle();
      const card=el("section",{class:"external-grant"},el("label",{class:"checkbox grant-phone"},selected,el("strong",{},d.name||d.device_id)),packages.length?content:el("p",{class:"status-note"},"该手机还没有可授予 Agent 的应用，请先调整手机应用授权。"));
      return {device:d,selected,packages,capabilities,rules,card};
    });
    const error=el("div",{"aria-live":"polite"}),form=el("form",{},field("Agent 名称",name),field("角色说明",role,"外部进程通过 Skill 读取；不会在工作台中自动启动 Codex。"),el("h3",{},"手机与细分权限"),grants.map(g=>g.card),error);
    const save=el("button",{type:"submit",class:"primary"},edit?"保存权限":"创建连接授权");form.append(el("div",{class:"modal-footer"},btn("取消",closeModal),save));modal(edit?"编辑外部 Agent 权限":"连接外部 Agent",form,true);
    form.addEventListener("submit",async e=>{
      e.preventDefault();error.replaceChildren();const chosen=grants.filter(g=>g.selected.checked);
      if(!chosen.length||chosen.some(g=>!g.packages.some(c=>c.input.checked))){error.append(errorBox(new Error("请为至少一台手机选择可访问的应用。")));return;}
      const body={name:name.value.trim(),role_prompt:role.value,grants:chosen.map(g=>({device_id:g.device.device_id,packages:g.packages.filter(c=>c.input.checked).map(c=>c.pkg),capabilities:["device.read",...g.capabilities.filter(c=>c.input.checked).map(c=>c.id),...(g.rules.checked?["rules.manage"]:[])]}))};
      save.disabled=true;
      try{const value=await api(edit?`/agents/${encodeURIComponent(existing.identity_id)}/policy`:"/agent-invitations",body,edit?"PUT":"POST");if(edit){closeModal();toast("角色与权限已更新，旧租约将按新策略失效。");await load();}else showInvitation(value,"agent");}
      catch(err){error.append(errorBox(err));}finally{save.disabled=false;}
    });
  }
  function showInvitation(v,role){const content=el("div",{},el("p",{class:"muted"},role==="device"?"在手机上打开 Monica，扫描二维码。也可以复制连接码，在手机上粘贴。":"下载此授权文件，交给已经安装 Skill 的 Agent 完成初始化。请仅交给你信任的 Agent。"));if(role==="device"&&v.qr_svg){const u=URL.createObjectURL(new Blob([v.qr_svg],{type:"image/svg+xml"}));resources.add(u);content.append(el("img",{src:u,class:"qr",alt:"手机连接二维码"}));}content.append(el("p",{class:"invitation-expiry"},"有效至 "+date(v.expires_at_ms)+" · 使用一次后失效"),el("div",{class:"code-box",tabindex:0,"aria-label":"连接码"},v.connection_code));if(role==="agent"){content.append(el("ol",{class:"help-list"},el("li",{},"下载并解压 Skill，在 Agent 环境中安装其依赖。"),el("li",{},"下载授权文件，按 Skill 的 init 步骤完成连接。"),el("li",{},"先检查手机状态，再获取通知或执行请求。")));}content.append(el("div",{class:"modal-footer"},btn("复制连接码",()=>copy(v.connection_code)),role==="agent"?btn("下载授权文件",()=>saveFile("monica-agent-invitation.json",JSON.stringify({connection_code:v.connection_code},null,2)),"primary"):btn("已完成",async()=>{closeModal();await load();},"primary")));modal(role==="device"?"扫描连接手机":"Agent 连接授权",content);}
  async function pause(d){await api(`/devices/${encodeURIComponent(d.device_id)}/pause`,{paused:!d.control_paused});toast(d.control_paused?"已恢复工作台控制；手机端暂停仍需在手机上恢复。":"已暂停新的远程操作。");await load();}
  function revoke(a){modal("撤销 Agent 授权",el("div",{},el("p",{},`撤销“${a.name||"Agent"}”后，它将无法继续读取或操作手机。当前租约也会失效。`),el("div",{class:"modal-footer"},btn("取消",closeModal),btn("确认撤销",e=>busy(e.currentTarget,async()=>{await api(`/identities/${encodeURIComponent(a.identity_id)}/revoke`,{});closeModal();toast("授权已撤销。");await load();}),"danger"))));}
  async function showImage(id,caption,container){const response=await fetch("./api/console/artifacts/"+encodeURIComponent(id),{credentials:"same-origin",cache:"no-store"});if(!response.ok)throw new Error("截图无法加载，可能已过期或没有访问权限。");const blob=await response.blob();if(blob.type!=="image/png")throw new Error("返回的截图格式不正确。");const u=URL.createObjectURL(blob);resources.add(u);container.replaceChildren(el("img",{src:u,class:"screenshot",alt:caption}),el("p",{class:"screenshot-caption"},caption));}
  async function capture(d){const content=el("div",{},el("div",{class:"loading",role:"status"},"正在请求手机截图…"));modal(d.name+" · 当前屏幕",content);try{let r=await api(`/devices/${encodeURIComponent(d.device_id)}/capture`,{});const id=r.command_id;if(!id)throw new Error("服务未返回截图请求编号。");const end=Date.now()+25000;while(Date.now()<end&&!['executed','failed','cancelled','expired','unknown'].includes(r.execution_status)){if(!state.modal)return;await new Promise(resolve=>setTimeout(resolve,700));r=await api("/commands/"+encodeURIComponent(id));}if(!state.modal)return;const artifact=r.result?.frame?.artifact_id||r.result?.artifact_id;if(r.execution_status!=="executed"||!artifact)throw new Error(errors[r.error?.code]||r.error?.message||"尚未获得截图。请在执行记录中查询原请求，不要连续重复操作。");await showImage(artifact,"实时请求返回 · "+date(Date.now()),content);await refreshData();}catch(e){if(state.modal)content.replaceChildren(errorBox(e),el("p",{class:"tiny muted"},"请确认手机在线、保持解锁，并处于已授权的应用内。"));}}
  function logDetail(l){const detail=el("div",{class:"detail-grid"},[["操作",commandNames[l.name]||l.name],["目标应用",appName(l.target_package)],["手机",l.device_name||l.device_id],["发起方",l.agent_name||"工作台"],["时间",date(l.issued_at_ms)],["状态",l.execution_status||l.delivery_status||"等待结果"],["请求编号",l.command_id]].map(([k,v])=>el("div",{},el("label",{},k),el("div",{class:"detail-value"+(k==="请求编号"?" mono":"")},v||"—"))));const body=el("div",{},detail);if(l.error)body.append(el("div",{class:"divider"}),errorBox(new Error(errors[l.error.code]||l.error.message||String(l.error))));if(l.artifact_id){const image=el("div",{class:"loading"},"正在读取截图…");body.append(image);showImage(l.artifact_id,"这次请求保存的截图",image).catch(e=>image.replaceChildren(errorBox(e)));}modal("执行详情",body,true);}
  function changePassword(){const old=el("input",{id:"old-password",type:"password",autocomplete:"current-password",required:true});const next=el("input",{id:"new-password",type:"password",autocomplete:"new-password",required:true,minlength:10,maxlength:128});const confirm=el("input",{id:"new-confirm",type:"password",autocomplete:"new-password",required:true,minlength:10,maxlength:128});const err=el("div");const form=el("form",{},field("当前密码",old),field("新密码",next,"10–128 个字符"),field("确认新密码",confirm),err);const submit=el("button",{type:"submit",class:"primary"},"保存新密码");form.append(el("div",{class:"modal-footer"},btn("取消",closeModal),submit));modal("修改密码",form);form.addEventListener("submit",async e=>{e.preventDefault();err.replaceChildren();if(next.value!==confirm.value){err.append(errorBox(new Error("两次新密码不一致。")));return;}submit.disabled=true;try{await api("/password",{current_password:old.value,new_password:next.value});closeModal();toast("密码已更新，其他浏览器的登录已失效。");}catch(e){err.append(errorBox(e));}finally{submit.disabled=false;}});}
  const capabilityChoices=[
    ["events.read","读取新通知","按触发条件接收消息"],
    ["screen.read","观察屏幕与 OCR","读取当前授权应用页面"],
    ["ui.control","操作手机","允许打开应用、点击、滑动和输入"]
  ];
  const providerNames={openai_compatible:"OpenAI 兼容接口",qwen_native:"千问原生接口",codex_bot:"Codex Bot"};
  function codexBotCandidates(deviceId,packages,screen){return state.agents.filter(a=>a.managed===false&&!a.revoked&&(a.grants||[]).some(g=>g.device_id===deviceId&&!g.revoked&&(g.capabilities||[]).includes("events.read")&&(!screen||(g.capabilities||[]).includes("screen.read"))&&packages.every(p=>(g.allowed_packages||g.packages||[]).includes(p))));}
  function reasonText(code){if(!code)return"无";if(errors[code])return errors[code];if(/^model_http_\d{3}$/.test(code))return"模型接口返回 HTTP "+code.slice(-3)+"，请检查模型地址、密钥和额度。";return code;}
  function reasonWithCode(code){const text=reasonText(code);return code&&text!==code?text+"（"+code+"）":text;}
  function notificationSummary(deviceId,packages){
    if(state.featureErrors.managed)return"诊断 API 暂不可用";
    if(!state.diagnosticsAt)return"等待服务器报告";
    if(!Array.isArray(state.notificationActivity))return"服务器尚未提供通知诊断";
    const rows=state.notificationActivity.filter(v=>v.device_id===deviceId&&packages.includes(v.package));
    const latest=rows.reduce((n,v)=>Math.max(n,Number(v.last_notification_at_ms)||0),0),count=rows.reduce((n,v)=>n+(Number.isFinite(v.count)?v.count:0),0);
    return latest?date(latest)+` · 留存 ${count} 条`:"服务器留存中尚无通知";
  }
  function workerDiagnostic(){
    const w=state.worker,live=w?.running===true&&w?.leader===true;
    const headline=!w?"工作进程状态未报告":w.running===false?"工作进程未运行":w.leader===true?"工作进程在线":"工作进程等待主节点";
    const detail=!w?"服务器尚未提供工作进程诊断，请刷新或检查部署版本。":w.running===false?"即使 Agent 已启用，新通知也不会被处理；请检查服务器工作进程。":!w.leader?"当前进程处于候选状态，不代表模型正在处理消息。":"只处理启用后新收到且符合触发条件的通知。模型调用结果见每个 Agent 的最近任务。";
    return el("section",{class:"panel worker-diagnostic"},el("div",{class:"section-heading"},el("h3",{},"通知处理诊断"),badge(headline,live?"good":"warn")),el("p",{},detail),el("div",{class:"agent-meta"},el("span",{},"工作进程心跳 · "+(w?.last_heartbeat_ms?date(w.last_heartbeat_ms):"尚未报告")),el("span",{},"诊断更新 · "+date(state.diagnosticsAt))),w?.last_error_code?errorBox(new Error(reasonText(w.last_error_code))):null);
  }
  function triggerSummary(a){const t=a.trigger||{},wechat=(a.packages||[]).includes("com.tencent.mm"),other=(a.packages||[]).some(p=>p!=="com.tencent.mm");return [wechat?"微信私聊："+(t.private_messages?"开启":"关闭"):null,wechat?"微信群："+(t.group_mentions?"仅 @"+(t.assistant_name||"未配置名称"):"关闭"):null,other?"其它应用新通知："+(t.private_messages?"开启":"关闭"):null].filter(Boolean).join("；")||"尚未选择触发应用";}
  function feedbackStatus(feedback){return feedback?.sent===true?(feedback.verified===true?{label:"回复已发送并核实",tone:"good",detail:"已通过手机页面核验；不代表对方已读。"}:{label:"发送结果待核实",tone:"warn",detail:"缺少完整核验结果，请查看手机和命令回执，不要自动重复发送。"}):{label:"仅保存反馈，未发送",tone:"",detail:"内容只保存在运行记录，没有向微信或其它应用发送。"};}
  function feedbackPanel(feedback,compact=false){if(feedback?.source!=="model"||typeof feedback.text!=="string")return null;const status=feedbackStatus(feedback);return el("section",{class:"run-feedback"+(compact?" compact":"")},el("div",{class:"section-heading"},el("h3",{},compact?"最近回复／反馈":"回复／处理反馈"),badge(status.label,status.tone)),el("p",{},compact?feedback.text.slice(0,240):feedback.text),el("span",{class:"tiny muted"},status.detail));}
  function runOutcome(run){const status=run.status||run.state;return ["completed","succeeded","executed"].includes(status)&&run.feedback?.source==="model"?feedbackStatus(run.feedback).label:runLabel(status);}
  function runOutcomeTone(run){const status=run.status||run.state;return ["completed","succeeded","executed"].includes(status)&&run.feedback?.source==="model"?feedbackStatus(run.feedback).tone:runTone(status);}
  const agentId=a=>a.agent_id||a.id;
  const runId=r=>r.run_id||r.id;
  function agents(page){
    page.append(el("section",{class:"managed-intro"},el("div",{},el("h2",{},"托管 Agent"),el("p",{},"在服务器上配置角色、模型和触发条件，按授权处理手机通知。保存并启用后，自动等待符合规则的新消息。")),btn("＋ 新建托管 Agent",()=>managedEditor(),"primary")));
    if(state.featureErrors.managed)page.append(errorBox(new Error("托管服务暂不可用："+state.featureErrors.managed.message)));
    else{page.append(workerDiagnostic());if(!state.managedAgents.length)page.append(el("div",{class:"panel empty managed-empty"},el("div",{class:"empty-icon"},"✦"),el("h3",{},"为手机安排一位助手"),el("p",{},"选一台手机，为它设置角色与模型。可以只观察，也可以明确允许操作和回复。新建后默认关闭。"),btn("配置第一个 Agent",()=>managedEditor(),"primary")));else page.append(el("div",{class:"managed-grid"},state.managedAgents.map(managedCard)));}
    page.append(el("div",{class:"section-heading external-heading"},el("div",{},el("h2",{},"外部 Agent 接入"),el("p",{},"Codex 等外部 Agent 通过 Skill 独立连接；授权不代表它的进程正在运行。"))));
    externalAgents(page);
  }
  function managedCard(a){
    const device=state.devices.find(d=>d.device_id===a.device_id),configured=a.model_configured===true;
    const last=a.last_run||state.agentRuns.find(r=>r.agent_id===agentId(a));
    const offline=state.worker?.running===false||a.worker_state==="stopped",workerReady=state.worker?.running===true&&state.worker?.leader===true;
    const issue=typeof a.last_error==="string"?reasonWithCode(a.last_error):last&&["failed","unknown"].includes(last.state)?reasonWithCode(last.reason_code):null;
    const relayBot=a.model?.provider==="codex_bot"&&a.model?.transport==="relay";
    const label=!a.enabled?"已关闭":offline?"已启用 · 工作进程离线":!configured?"已启用 · 模型未配置":!workerReady?"已启用 · 等待工作进程":relayBot&&a.bot_status?.online!==true?"已启用 · 等待 Codex Bot":last?.state==="running"?"正在处理":last?.reason_code==="screen_locked"?"手机锁屏，等待解锁":issue?"暂未完成，请查看原因":"正在运行 · 等待新消息";
    const details=el("dl",{class:"agent-diagnostic"},el("dt",{},"模型"),el("dd",{},configured?"配置已填写；调用是否成功以任务回执为准":"未配置，无法调用"),el("dt",{},"最近授权应用通知"),el("dd",{},notificationSummary(a.device_id,a.packages||[])),el("dt",{},"触发条件"),el("dd",{},triggerSummary(a)),el("dt",{},"最近任务"),el("dd",{},last?runLabel(last.state)+" · "+date(last.finished_at_ms||last.started_at_ms):"尚无符合条件的任务"));
    if(relayBot){const bot=state.agents.find(v=>v.identity_id===a.model.bot_identity_id);details.append(el("dt",{},"已授权的 Codex Bot"),el("dd",{class:"codex-bot-status"},bot?.name||"已选 Bot",badge(a.bot_status?.online===true?"最近已连接":a.bot_status?"等待 Bot":"连接状态未报告",a.bot_status?.online===true?"good":"warn"),el("small",{},"最近领取请求 · "+(a.bot_status?.last_seen_at_ms?date(a.bot_status.last_seen_at_ms):"尚无记录")),el("small",{},"连接状态只反映近期轮询，模型登录与调用结果以任务回执为准。")));}
    return el("article",{class:"panel managed-card"},el("div",{class:"section-heading"},el("h3",{},a.name||"托管 Agent"),badge(label,!a.enabled?"":!configured||issue||!workerReady||relayBot&&a.bot_status?.online!==true?"warn":"good")),el("p",{class:"agent-role"},a.role_prompt||"尚未填写角色说明"),el("div",{class:"agent-meta"},el("span",{},"手机 · "+(device?.name||a.device_id||"未选择")),el("span",{},providerNames[a.model?.provider]||"未选择模型接口"),el("span",{},a.model?.model||"未填写模型名")),el("div",{class:"permission-tags"},(a.packages||[]).map(p=>badge(appName(p))),...(a.allow_reply?[badge("允许微信回复","warn")]:[badge("不自动回复")])),details,issue?errorBox(new Error("最近任务原因 · "+issue)):null,feedbackPanel(last?.feedback,true),el("p",{class:"tiny muted"},"未符合规则、缺少通知正文或早于启用时间的通知，不会生成任务。"),el("div",{class:"managed-card-actions"},btn("编辑配置",()=>managedEditor(a),"small"),btn(a.enabled?"关闭":"启用",e=>busy(e.currentTarget,async()=>{await api(`/managed-agents/${encodeURIComponent(agentId(a))}/enabled`,{enabled:!a.enabled});await load();}),a.enabled?"small":"small primary",{disabled:!a.enabled&&!configured,title:!configured?"请先配置模型并保存":""}),btn("运行记录",()=>{location.hash="logs";},"quiet small")));
  }
  function managedEditor(existing=null){
    const edit=!!existing,draft=existing||{},model=draft.model||{},trigger=draft.trigger||{};
    if(!currentPhones().length){modal("先连接一台手机",el("div",{},el("p",{},"托管 Agent 需要选定一台已授权手机。"),btn("添加手机",addPhone,"primary")));return;}
    const name=el("input",{id:"managed-name",type:"text",required:true,maxlength:80,value:draft.name||""});
    const role=el("textarea",{id:"managed-role",rows:4,maxlength:8000,required:true,placeholder:"例如：帮助我整理消息，遇到不确定的请求先询问，不主动发送。"},draft.role_prompt||"");
    const device=el("select",{id:"managed-device"},currentPhones().map(d=>el("option",{value:d.device_id},d.name||d.device_id)));device.value=draft.device_id||currentPhones()[0].device_id;
    const provider=el("select",{id:"model-provider"},Object.entries(providerNames).map(([id,label])=>el("option",{value:id},label)));provider.value=model.provider||"openai_compatible";
    const initialTransport=model.transport||(model.provider==="codex_bot"?"http":"relay");
    const transport=el("select",{id:"codex-transport"},el("option",{value:"relay"},"已授权的 Codex Bot（推荐）"),el("option",{value:"http"},"接口桥接（高级）"));transport.value=initialTransport;
    const transportField=field("Codex 接入方式",transport);
    const botSelect=el("select",{id:"codex-bot-identity"}),botHint=el("small",{});
    const botField=el("div",{class:"form-field codex-bot-field"},el("label",{for:"codex-bot-identity"},"已授权的 Codex Bot"),botSelect,botHint,el("div",{class:"codex-download-row"},el("a",{href:"./api/console/codex-bot.zip",download:"monica-codex-bot.zip"},"下载 Codex Bot"),el("small",{},"解压后按包内说明启动。运行环境需先登录官方 Codex CLI，并保持联网；无需公网入站端口或复制登录凭据。")));
    const url=el("input",{id:"model-url",type:"url",autocomplete:"off",value:model.base_url||"",placeholder:"模型服务地址"});
    const urlField=field("接口地址",url);
    const style=el("select",{id:"qwen-api-style"},el("option",{value:"text"},"文本接口"),el("option",{value:"multimodal"},"多模态接口（可接收图片）"));style.value=model.api_style||"text";
    const styleField=field("千问接口类型",style);
    const modelName=el("input",{id:"model-name",type:"text",autocomplete:"off",value:model.model||"",placeholder:"填写服务提供方给出的模型名"});
    const key=el("input",{id:"model-key",type:"password",autocomplete:"new-password",placeholder:edit?"留空保留已配置密钥":"输入模型服务密钥"});
    const keyField=field("API 密钥",key,edit?"同一接口类型留空保留原密钥；切换类型不沿用原密钥。":"密钥只提交给当前工作台，不进入页面日志。");
    const insecure=el("input",{type:"checkbox",checked:model.allow_insecure_http===true});
    const insecureField=el("label",{class:"checkbox"},insecure,"明确允许此模型使用 HTTP 明文连接");
    const priv=el("input",{type:"checkbox",checked:trigger.private_messages===true}),group=el("input",{type:"checkbox",checked:trigger.group_mentions===true});
    const assistant=el("input",{id:"assistant-name",type:"text",maxlength:80,required:true,value:trigger.assistant_name||"Monica",placeholder:"群聊中被 @ 的助手名称"});
    const reply=el("input",{type:"checkbox",checked:draft.allow_reply===true});
    const packageBox=el("div",{class:"choice-grid"}),capsBox=el("div",{class:"choice-grid"});let packageChecks=[],capChecks=[];
    function updateBotChoices(){
      const chosen=botSelect.value||model.bot_identity_id||"",packages=packageChecks.filter(c=>c.input.checked).map(c=>c.pkg),screen=capChecks.some(c=>c.id==="screen.read"&&c.input.checked);
      const candidates=codexBotCandidates(device.value,packages,screen);
      botSelect.replaceChildren(el("option",{value:""},candidates.length?"请选择已授权的 Bot":"暂无符合权限的 Bot"),...candidates.map(a=>el("option",{value:a.identity_id},a.name||"外部 Agent")));
      botSelect.value=candidates.some(a=>a.identity_id===chosen)?chosen:candidates.length===1?candidates[0].identity_id:"";
      botHint.textContent=candidates.length?"授权只允许领取指定手机的任务。Bot 需在已登录 Codex 的运行环境中启动；选中不代表在线。":"请先为外部 Agent 授予这台手机、所选应用的通知读取权限；启用屏幕观察时还需观察权限。这里不会自动扩大授权。";
    }
    function permissions(){
      const phone=state.devices.find(d=>d.device_id===device.value);
      packageChecks=(phone?.allowed_packages||[]).filter(p=>p!=="com.monica.agent").map(pkg=>({pkg,input:el("input",{type:"checkbox",checked:edit?(draft.packages||[]).includes(pkg):pkg==="com.tencent.mm"})}));
      packageBox.replaceChildren(...packageChecks.map(c=>el("label",{class:"choice-card"},c.input,el("span",{},appName(c.pkg)))));
      capChecks=capabilityChoices.map(([id,label,hint])=>({id,input:el("input",{type:"checkbox",checked:edit?(draft.capabilities||[]).includes(id):id==="events.read"}),label,hint}));
      capsBox.replaceChildren(...capChecks.map(c=>el("label",{class:"choice-card"},c.input,el("span",{},c.label,el("small",{},c.hint)))));
      function sync(){const control=capChecks.find(c=>c.id==="ui.control").input.checked,screen=capChecks.find(c=>c.id==="screen.read").input.checked,wechat=packageChecks.some(c=>c.pkg==="com.tencent.mm"&&c.input.checked);reply.disabled=!(control&&screen&&wechat);if(reply.disabled)reply.checked=false;updateBotChoices();}
      capChecks.forEach(c=>{if(c.id==="events.read"){c.input.checked=true;c.input.disabled=true;}c.input.addEventListener("change",()=>{const screen=capChecks.find(x=>x.id==="screen.read").input,control=capChecks.find(x=>x.id==="ui.control").input;if(c.id==="ui.control"&&control.checked)screen.checked=true;if(c.id==="screen.read"&&!screen.checked)control.checked=false;sync();});});packageChecks.forEach(c=>c.input.addEventListener("change",sync));sync();
    }
    device.addEventListener("change",permissions);permissions();
    const modelHint=el("p",{class:"tiny muted"});
    function providerHint(){const codex=provider.value==="codex_bot",relay=codex&&transport.value==="relay";transportField.hidden=!codex;transport.disabled=!codex;botField.hidden=!relay;botSelect.disabled=!relay;styleField.hidden=provider.value!=="qwen_native";style.disabled=provider.value!=="qwen_native";urlField.hidden=relay;url.disabled=relay;keyField.hidden=relay;key.disabled=relay;insecureField.hidden=relay;insecure.disabled=relay;if(relay)key.value="";if(codex&&!modelName.value.trim())modelName.value="codex";modelHint.textContent=provider.value==="qwen_native"?"填写千问服务地址或完整端点与模型名；选择对应的文本或多模态类型。密钥不会回显。":codex?(relay?"Bot 主动连接工作台领取任务，无需公网入站地址或另填模型密钥。电脑离线时将等待 Bot；以后可移到独立登录的云端环境。":"连接独立运行并已登录的 Codex Bot 桥接服务，填写其兼容接口地址和密钥；不会自动连接当前桌面对话。"):"填写 OpenAI 兼容服务地址与模型名。保存不代表模型已完成请求。";}
    provider.addEventListener("change",()=>{key.value="";if(provider.value==="codex_bot")modelName.value=model.provider==="codex_bot"?(model.model||"codex"):"codex";providerHint();});transport.addEventListener("change",()=>{key.value="";providerHint();});providerHint();
    const error=el("div",{"aria-live":"polite"});
    const form=el("form",{class:"managed-form"},el("div",{class:"form-two"},field("名称",name),field("执行手机",device)),field("角色说明",role,"角色影响模型决策，不能扩大下面授予的权限。"),el("div",{class:"form-section"},el("h3",{},"应用与能力"),packageBox,capsBox),el("div",{class:"form-section"},el("h3",{},"触发条件"),el("label",{class:"checkbox"},priv,"微信私聊 / 其它应用新通知"),el("label",{class:"checkbox"},group,"群聊中被 @"),field("助手名称",assistant,"用于核对通知触发。基础能力仅需读取通知；屏幕观察与操作可单独授权。"),el("label",{class:"checkbox"},reply,el("span",{},"允许在微信自动发送回复",el("small",{},"需要微信、观察屏幕与操作权限。其它应用的处理反馈保存在运行记录。")))),el("div",{class:"form-section"},el("h3",{},"模型连接"),field("服务类型",provider),modelHint,transportField,botField,styleField,urlField,el("div",{class:"form-two"},field("模型名",modelName),keyField),insecureField),error);
    const primaryLabel=edit&&draft.enabled?"保存并恢复运行":"保存并启用";
    const submit=el("button",{type:"submit",class:"primary"},primaryLabel),saveOnly=el("button",{type:"submit"},"仅保存配置");
    const savedHint=el("p",{class:"managed-save-status",role:"status"});
    let savedId=edit?agentId(draft):null,savedRevision=-1,revision=0,saving=false,creationUncertain=false,enableAttempted=false,enableUncertain=false;
    let credentialProvider=model.provider||"openai_compatible",credentialTransport=initialTransport;
    function changed(){revision++;if(!saving&&!creationUncertain)submit.textContent=primaryLabel;}
    form.addEventListener("input",changed);form.addEventListener("change",changed);
    form.append(savedHint,el("p",{class:"tiny muted"},"所选手机、应用和权限会保存。系统权限未被撤回时，连接恢复无需重复授权；模型与手机就绪后，启用的助手处理符合规则的新通知。"),el("div",{class:"modal-footer"},btn("取消",closeModal),saveOnly,submit));modal(edit?"编辑托管 Agent":"配置托管 Agent",form,true);
    form.addEventListener("submit",async e=>{
      e.preventDefault();if(saving||creationUncertain)return;error.replaceChildren();const wantEnable=e.submitter!==saveOnly;
      if(!assistant.value.trim()){error.append(errorBox(new Error("请填写助手名称，用于通知触发识别。")));return;}
      const packages=packageChecks.filter(c=>c.input.checked).map(c=>c.pkg);
      if(!packages.length){error.append(errorBox(new Error("请至少选择一个授权应用。")));return;}
      const relay=provider.value==="codex_bot"&&transport.value==="relay";
      const modelBody=relay?{provider:"codex_bot",transport:"relay",bot_identity_id:botSelect.value,model:modelName.value.trim()||"codex",api_key:null}:{provider:provider.value,base_url:url.value.trim(),model:modelName.value.trim(),allow_insecure_http:insecure.checked};
      if(relay&&botSelect.value&&!codexBotCandidates(device.value,packages,capChecks.some(c=>c.id==="screen.read"&&c.input.checked)).some(a=>a.identity_id===botSelect.value)){error.append(errorBox(new Error("所选 Bot 的授权不覆盖当前手机和读取范围，请重新选择。")));return;}
      if(provider.value==="codex_bot"&&!relay)modelBody.transport="http";
      if(provider.value==="qwen_native")modelBody.api_style=style.value;
      if(!relay){if(key.value)modelBody.api_key=key.value;else if(provider.value!==credentialProvider||(provider.value==="codex_bot"&&transport.value!==credentialTransport))modelBody.api_key=null;}
      const body={name:name.value.trim(),role_prompt:role.value,device_id:device.value,packages,capabilities:["device.read",...capChecks.filter(c=>c.input.checked).map(c=>c.id)],allow_reply:reply.checked,trigger:{private_messages:priv.checked,group_mentions:group.checked,assistant_name:assistant.value.trim()},model:modelBody};
      saving=true;submit.disabled=true;saveOnly.disabled=true;let phase="save",creating=false;
      const inputs=[...form.querySelectorAll("input,select,textarea")].map(n=>[n,n.disabled]);inputs.forEach(([n])=>n.disabled=true);
      try{
        if(!savedId||savedRevision!==revision||(!wantEnable&&enableAttempted)){
          creating=!savedId;const value=await api(savedId?`/managed-agents/${encodeURIComponent(savedId)}`:"/managed-agents",body,savedId?"PUT":"POST");
          const id=agentId(value);if(typeof id!=="string"||!id||savedId&&id!==savedId)throw new Error("服务器未确认保存结果，请刷新列表核对，避免重复创建。");
          savedId=id;savedRevision=revision;credentialProvider=provider.value;credentialTransport=transport.value;key.value="";enableAttempted=false;enableUncertain=false;
          savedHint.textContent="配置已保存。重试启用会使用这份配置，不会新建助手。";
        }
        if(wantEnable){
          phase="enable";let value;
          if(enableUncertain){const snapshot=await api("/managed-agents");const current=(snapshot.agents||[]).find(a=>agentId(a)===savedId);if(!current)throw new Error("未找到已保存的助手，请刷新列表核对；不会新建重复配置。");if(current.enabled===true)value={agent:current};}
          if(!value){enableAttempted=true;value=await api(`/managed-agents/${encodeURIComponent(savedId)}/enabled`,{enabled:true});}
          if(value.agent?.enabled!==true)throw new Error("服务器尚未确认助手已运行，请核对后重试启用。");
        }
        closeModal();toast(wantEnable?"已保存并启用；模型和手机就绪后等待符合条件的新消息。":"配置已保存，助手已关闭，暂不处理消息。");await load();
      }catch(err){
        if(phase==="save"&&creating&&(!err.status||err.status>=500))creationUncertain=true;
        if(creationUncertain){savedHint.textContent="保存结果待核实，已停止重复创建。请关闭此窗口并刷新列表，找到已有配置后继续编辑。";}
        else if(phase==="enable"){enableUncertain=!err.status||err.status>=500;savedHint.textContent=enableUncertain?"配置已保存，启用结果待确认。重试会先查询当前状态，不会重复创建。":"配置已保存，但助手尚未运行。修正下方原因后，可直接重试启用。";}
        error.append(errorBox(err));
      }finally{saving=false;inputs.forEach(([n,disabled])=>n.disabled=disabled);submit.disabled=creationUncertain;saveOnly.disabled=creationUncertain;submit.textContent=savedId&&savedRevision===revision?"重试启用":primaryLabel;}
    });
  }
  function agentRunsPanel(page){
    const devices=el("select",{"aria-label":"运行记录手机"},el("option",{value:""},"全部手机"),currentPhones().map(d=>el("option",{value:d.device_id},d.name||d.device_id)));
    const agents=el("select",{"aria-label":"运行记录 Agent"},el("option",{value:""},"全部托管 Agent"),state.managedAgents.map(a=>el("option",{value:agentId(a)},a.name)));
    const list=el("div");
    function render(runs){list.replaceChildren();if(state.featureErrors.runs){list.append(errorBox(new Error("运行记录暂不可用："+state.featureErrors.runs.message)));return;}if(!runs.length){list.append(el("div",{class:"empty"},el("h3",{},"还没有托管运行记录"),el("p",{},"启用后，符合触发条件的新通知会生成运行记录。模型未配置、权限不足或失败也会如实显示。")));return;}list.append(el("div",{class:"run-list"},runs.map(r=>el("article",{class:"run-row"},el("div",{},el("h4",{},r.agent_name||state.managedAgents.find(a=>agentId(a)===r.agent_id)?.name||"托管 Agent"),el("p",{class:"tiny muted"},date(r.started_at_ms||r.created_at_ms)+" · "+(r.device_name||state.devices.find(d=>d.device_id===r.device_id)?.name||r.device_id||"手机"))),badge(runOutcome(r),runOutcomeTone(r)),btn("阶段详情",()=>runDetail(r),"quiet small")))));}
    async function query(){const q=new URLSearchParams();if(devices.value)q.set("device_id",devices.value);if(agents.value)q.set("agent_id",agents.value);try{const v=await api("/agent-runs"+(q.size?"?"+q:""));delete state.featureErrors.runs;render(v.runs||v.items||[]);}catch(e){list.replaceChildren(errorBox(e));}}
    devices.addEventListener("change",query);agents.addEventListener("change",query);
    page.append(el("section",{class:"panel"},el("div",{class:"table-title"},el("div",{},el("h3",{},"托管 Agent 运行"),el("p",{class:"tiny muted"},"通知触发、观察、模型、操作与停止的实际阶段")),btn("刷新运行",e=>busy(e.currentTarget,query),"small")),el("div",{class:"toolbar run-filters"},devices,agents),list));render(state.agentRuns);
  }
  function runLabel(s){return ({completed:"已完成",succeeded:"已完成",executed:"已完成",failed:"失败",cancelled:"已停止",unknown:"待核实",running:"正在运行",queued:"等待处理",ignored:"未触发",skipped:"已跳过",disabled:"已关闭"})[s]||s||"等待阶段记录";}
  function runTone(s){return ["completed","succeeded","executed"].includes(s)?"good":s==="failed"?"bad":["unknown","cancelled"].includes(s)?"warn":"";}
  function runDetail(run){
    const stages=run.stages||run.steps||run.events||[];
    const labels={notification:"收到通知",notification_chat_waiting:"等待聊天页就绪并核验",notification_chat_check_failed:"通知与聊天页面核验未通过",trigger:"核对触发条件",observe:"观察页面",model:"模型决策",action:"执行操作",reply:"回复核对",stop:"停止",completed:"完成",feedback:"处理反馈",waiting_bot:"等待 Codex Bot 领取",model_request:"请求模型",model_response:"模型返回",context_loaded:"读取会话上下文",context_saved:"保存会话上下文",reply_verified:"核实已发送回复",app_background_completed:"已返回后台等待新消息",app_background_unsupported:"当前手机不支持自动返回后台",app_background_failed:"返回后台未完成"};
    const reason=code=>code?el("p",{class:"run-reason"},reasonWithCode(code)):null;
    const usage=value=>{const parts=[["输入",value?.prompt_tokens],["输出",value?.completion_tokens],["总计",value?.total_tokens]].filter(([,n])=>Number.isFinite(n)).map(([label,n])=>`${label} ${n}`);return parts.length?el("p",{class:"tiny muted"},"Token · "+parts.join(" / ")):null;};
    const body=el("div",{},el("div",{class:"detail-grid"},el("div",{},el("label",{},"Agent"),run.agent_name||"托管 Agent"),el("div",{},el("label",{},"结果"),runOutcome(run)),el("div",{},el("label",{},"开始时间"),date(run.started_at_ms)),el("div",{},el("label",{},"总耗时"),Number.isFinite(run.elapsed_ms)?`${run.elapsed_ms} ms`:"等待完成")),reason(run.reason_code),usage(run.usage),el("ol",{class:"stage-list"},stages.map((s,i)=>el("li",{},el("span",{class:"stage-number"},i+1),el("div",{},el("div",{class:"stage-title"},el("strong",{},labels[s.stage||s.phase||s.name]||s.stage||s.phase||s.name||"处理阶段"),s.status||s.state?badge(runLabel(s.status||s.state),runTone(s.status||s.state)):null),el("p",{class:"tiny muted"},date(s.at_ms||s.started_at_ms)+(Number.isFinite((s.elapsed_ms??s.duration_ms))?` · ${s.elapsed_ms??s.duration_ms} ms`:"")),reason(s.reason_code),usage(s),typeof s.chat_verified==="boolean"?el("p",{class:"tiny muted"},"聊天页核对 · "+(s.chat_verified?"通过":"未通过")):null,typeof s.reply_verified==="boolean"?el("p",{class:"tiny muted"},"回复核对 · "+(s.reply_verified?"通过":"未通过")):null,typeof s.perception_trustworthy==="boolean"?el("p",{class:"tiny muted"},"页面识别可信 · "+(s.perception_trustworthy?"是":"否")):null,typeof s.chat_title_present==="boolean"?el("p",{class:"tiny muted"},"聊天页名称 · "+(s.chat_title_present?"已读到":"未读到")):null,Number.isInteger(s.visible_line_count)&&s.visible_line_count>=0?el("p",{class:"tiny muted"},"可见文字行数 · "+s.visible_line_count):null,s.command_id?el("span",{class:"mono muted"},"命令 "+s.command_id):null)))));
    if(run.feedback)body.append(feedbackPanel(run.feedback));
    if(!stages.length)body.append(el("p",{class:"status-note"},"尚无阶段回执，请刷新运行记录查看；没有用推测步骤代替真实结果。"));
    if(run.error)body.append(errorBox(new Error(typeof run.error==="string"?reasonWithCode(run.error):run.error.code?reasonWithCode(run.error.code):run.error.message||"任务未完成")));
    modal("托管运行阶段",body,true);
  }
  function inputUuid(){
    if(!globalThis.crypto?.getRandomValues)throw new Error("浏览器不支持安全生成请求编号，请使用新版浏览器。");
    const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
    const h=[...bytes].map(x=>x.toString(16).padStart(2,"0")).join("");return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;
  }
  function remoteControl(device){
    const apps=(device.allowed_packages||[]),select=el("select",{"aria-label":"接管应用"},apps.map(p=>el("option",{value:p},appName(p))));
    if(apps.includes("com.tencent.mm"))select.value="com.tencent.mm";
    const statusLine=el("div",{class:"remote-status",role:"status"},"尚未开始"),caption=el("div",{class:"remote-caption"},"实时画面将在连接后显示"),error=el("div");
    const canvas=el("canvas",{class:"remote-canvas",tabindex:0,"aria-label":"手机实时画面，点击或拖动操作"});
    const overlay=el("div",{class:"remote-placeholder"},el("div",{class:"phone-symbol"},"▯"),el("h3",{},"连接手机实时画面"),el("p",{},"选择已授权应用并开始接管。完成手机首次无障碍设置后，普通画面无需每次确认投屏；手机应保持解锁。"));
    const stage=el("div",{class:"remote-stage"},canvas,overlay);
    const activity=el("div",{class:"remote-activity","aria-label":"本次接管操作记录"});
    const text=el("textarea",{rows:2,maxlength:2000,placeholder:"输入到手机当前焦点，不自动发送；已有草稿不会被覆盖。","aria-label":"输入中文或文字"});
    let session=null,closed=false,paused=false,busyInput=false,needsReview=false,frame=null,lastFrameAt=0,frameTimer=null,statusTimer=null,renewTimer=null,frameAbort=null,statusAbort=null,renewing=false,frameInFlight=false,gesture=null,releaseStarted=false;
    let fpsStart=performance.now(),fpsCount=0,fps=0;
    const start=btn("开始接管",()=>connect(),"primary"),pauseButton=btn("暂停画面",()=>{paused=!paused;pauseButton.textContent=paused?"继续画面":"暂停画面";if(paused){statusLine.textContent="画面已暂停，本会话仍占用手机；退出会释放控制。";}else{statusLine.textContent="正在恢复实时画面…";scheduleFrame(0);}updateControls();},"small",{disabled:true});
    const backButton=btn("返回",()=>sendInput("back",{}),"small",{disabled:true}),inputButton=btn("输入文字",()=>{if(!text.value)return;sendInput("input_text",{text:text.value,expected_previous_text:null});},"small primary",{disabled:true});
    const reviewButton=btn("已核实画面，继续",()=>{needsReview=false;error.replaceChildren();updateControls();},"small",{hidden:true});
    const exit=btn("退出接管",closeModal,"small danger");
    const fullscreen=btn("全屏",async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await box.requestFullscreen();}catch(_){toast("浏览器未允许全屏，仍可在当前窗口操作。");}},"small");
    const body=el("div",{class:"remote-shell"},el("div",{class:"remote-toolbar"},el("div",{class:"actions"},select,start,pauseButton),el("div",{class:"actions"},fullscreen,exit)),statusLine,error,stage,caption,el("div",{class:"remote-input"},text,el("div",{class:"actions"},backButton,inputButton,reviewButton)),el("p",{class:"tiny muted remote-hint"},"短按点击，拖动滑动。画面按手机当前方向显示；输入与手势需等待手机真实回执，处理期间请勿重复操作。"),el("details",{class:"remote-log"},el("summary",{},"本次操作回执"),activity));
    const box=modal((device.name||"手机")+" · 实时接管",body,true);box.classList.add("remote-modal");
    function isOpen(){return !closed&&activeRemote?.dispose===dispose;}
    function updateControls(){const ready=isOpen()&&!!session&&!!frame&&!paused&&!busyInput&&!needsReview&&Date.now()-lastFrameAt<3000;backButton.disabled=!ready;inputButton.disabled=!ready;text.disabled=!session||busyInput||closed;pauseButton.disabled=!session||closed;reviewButton.hidden=!needsReview;canvas.classList.toggle("input-disabled",!ready);}
    function log(name,stateText,tone=""){const line=el("div",{class:"remote-log-row"},el("span",{},commandNames[name]||name),badge(stateText,tone),muted(new Date().toLocaleTimeString("zh-CN"),"tiny"));activity.prepend(line);while(activity.children.length>20)activity.lastChild.remove();return line;}
    function outcome(line,label,tone=""){const old=line.querySelector(".badge");if(old)old.replaceWith(badge(label,tone));}
    async function release(keepalive=false){
      if(!session||releaseStarted)return;releaseStarted=true;
      try{await api(`/remote-sessions/${encodeURIComponent(session.session_id)}`,undefined,"DELETE",{keepalive});}
      catch(e){if(!keepalive)toast("退出请求未确认，请在手机上停止投屏；租约到期后会自动释放。");}
    }
    function dispose(keepalive=false){if(closed)return;closed=true;clearTimeout(frameTimer);clearTimeout(statusTimer);clearInterval(renewTimer);frameAbort?.abort();statusAbort?.abort();gesture=null;updateControls();release(keepalive);if(document.fullscreenElement===box)document.exitFullscreen().catch(()=>{});}
    activeRemote={dispose};
    function stopView(message){if(!isOpen())return;statusLine.textContent="接管已结束";error.replaceChildren(errorBox(new Error(message)));dispose();}
    function handleError(e){if([401,403,404,409,410].includes(e.status)){stopView(e.message||"会话已失效，请重新开始。");return true;}return false;}
    function scheduleFrame(delay=125){clearTimeout(frameTimer);if(isOpen()&&session&&!paused)frameTimer=setTimeout(pollFrame,delay);}
    async function connect(){
      start.disabled=true;error.replaceChildren();statusLine.textContent="正在申请独占控制…";
      try{
        const value=await api(`/devices/${encodeURIComponent(device.device_id)}/remote-sessions`,{target_package:select.value});
        if(!value.session_id||!value.stream_id)throw new Error("服务未返回有效的接管会话。");
        session=value;
        if(!isOpen()){await release(true);return;}
        select.disabled=true;start.hidden=true;pauseButton.disabled=false;statusLine.textContent="正在连接手机画面，普通截图沿用首次设置的无障碍权限。";
        renewTimer=setInterval(renew,10000);scheduleFrame(0);pollStatus();updateControls();
      }catch(e){if(!isOpen())return;error.replaceChildren(errorBox(e));statusLine.textContent="尚未接管";start.disabled=false;}
    }
    async function renew(){
      if(!isOpen()||!session||renewing)return;renewing=true;
      try{const value=await api(`/remote-sessions/${encodeURIComponent(session.session_id)}/renew`,{});if(isOpen())session={...session,...value};}
      catch(e){if(isOpen()&&!handleError(e)){error.replaceChildren(errorBox(new Error("续期未确认，不重试操作。请检查连接，必要时退出并重新接管。")));needsReview=true;updateControls();}}
      finally{renewing=false;}
    }
    async function pollStatus(){
      if(!isOpen()||!session)return;statusAbort=new AbortController();
      try{
        const value=await api(`/remote-sessions/${encodeURIComponent(session.session_id)}`,undefined,undefined,{signal:statusAbort.signal});
        if(!isOpen())return;session={...session,...value};
        if(["permission_required","screen_permission_required"].includes(value.code)||value.stream_status==="permission_required"){
          statusLine.textContent="请检查手机无障碍设置并解锁。若使用旧版手机或高级投屏，请按手机上的系统确认继续。";
        }else if(["closed","expired","stopped","failed"].includes(value.stream_status)){
          stopView(value.code?errors[value.code]||"实时流已停止，请在手机确认权限后重新接管。":"实时流已停止。");return;
        }else if(!frame){statusLine.textContent="正在连接手机画面，请保持手机解锁；已保存的授权会继续使用。";}
      }catch(e){if(isOpen()&&!handleError(e))statusLine.textContent="暂时无法确认连接状态，正在检查…";}
      finally{if(isOpen())statusTimer=setTimeout(pollStatus,1800);updateControls();}
    }
    async function decodeFrame(blob){
      if(globalThis.createImageBitmap)return createImageBitmap(blob);
      const url=URL.createObjectURL(blob),image=new Image();
      try{await new Promise((resolve,reject)=>{image.onload=resolve;image.onerror=reject;image.src=url;});return image;}
      finally{URL.revokeObjectURL(url);}
    }
    async function pollFrame(){
      if(!isOpen()||!session||paused||frameInFlight)return;frameInFlight=true;const began=performance.now();let wait=125;
      const controller=new AbortController();frameAbort=controller;const timeout=setTimeout(()=>controller.abort(),5000);
      try{
        const response=await fetch(`./api/console/remote-sessions/${encodeURIComponent(session.session_id)}/frame`,{credentials:"same-origin",cache:"no-store",signal:frameAbort.signal,headers:{Accept:"image/jpeg"}});
        if(!isOpen()||paused)return;
        if(response.status===204){if(!frame)statusLine.textContent="尚无实时画面，请检查手机是否解锁、无障碍是否仍开启；旧版或高级投屏可能需要手机确认。";return;}
        if(!response.ok){const value=await response.json().catch(()=>({}));const e=new Error(errors[value.error?.code]||value.error?.message||"实时画面暂不可用。");e.status=response.status;throw e;}
        const info={seq:Number(response.headers.get("X-Monica-Frame-Seq")),captured_at_ms:Number(response.headers.get("X-Monica-Captured-At")),width:Number(response.headers.get("X-Monica-Width")),height:Number(response.headers.get("X-Monica-Height")),source_width:Number(response.headers.get("X-Monica-Source-Width")),source_height:Number(response.headers.get("X-Monica-Source-Height")),rotation:Number(response.headers.get("X-Monica-Rotation"))};
        if(!Number.isInteger(info.seq)||info.seq<0||!Number.isFinite(info.width)||!Number.isFinite(info.height)||info.width<1||info.height<1)throw new Error("实时帧缺少尺寸或序号，暂不开放输入。");
        if(frame&&info.seq<=frame.seq)return;
        const blob=await response.blob();if(blob.size>8*1024*1024||blob.type.split(";")[0]!=="image/jpeg")throw new Error("实时帧格式不正确。");
        const image=await decodeFrame(blob);
        try{
          if(!isOpen()||paused)return;
          if(image.width!==info.width||image.height!==info.height)throw new Error("实时帧尺寸校验不一致。");
          if(canvas.width!==image.width||canvas.height!==image.height){canvas.width=image.width;canvas.height=image.height;}
          canvas.getContext("2d").drawImage(image,0,0);frame=info;lastFrameAt=Date.now();overlay.hidden=true;
          fpsCount++;if(performance.now()-fpsStart>=1000){fps=Math.round(fpsCount*1000/(performance.now()-fpsStart));fpsCount=0;fpsStart=performance.now();}
          if(!paused)statusLine.textContent=busyInput?"操作已提交，等待真实回执…":"实时画面已连接";
          caption.textContent=`${info.source_width||info.width} × ${info.source_height||info.height} · ${fps?fps+" fps · ":""}按手机当前方向显示`;
        }finally{image.close?.();}
      }catch(e){if(isOpen()&&!handleError(e)){statusLine.textContent="画面暂时中断，等待新帧…";wait=1000;}}
      finally{frameInFlight=false;clearTimeout(timeout);updateControls();scheduleFrame(Math.max(0,wait-(performance.now()-began)));}
    }
    function point(event,snapshot=frame){
      if(!snapshot)return null;const rect=canvas.getBoundingClientRect(),scale=Math.min(rect.width/snapshot.width,rect.height/snapshot.height),w=snapshot.width*scale,h=snapshot.height*scale;
      const x=(event.clientX-rect.left-(rect.width-w)/2)/w,y=(event.clientY-rect.top-(rect.height-h)/2)/h;
      return x>=0&&x<1&&y>=0&&y<1?{x,y}:null;
    }
    function canInput(){return isOpen()&&session&&frame&&!paused&&!busyInput&&!needsReview&&Date.now()-lastFrameAt<3000;}
    canvas.addEventListener("pointerdown",e=>{if(!canInput()||e.isPrimary===false||e.button>0)return;const p=point(e);if(!p)return;e.preventDefault();gesture={start:p,frame:{...frame},at:performance.now(),clientX:e.clientX,clientY:e.clientY};canvas.setPointerCapture(e.pointerId);});
    canvas.addEventListener("pointercancel",()=>{gesture=null;});
    canvas.addEventListener("pointerup",e=>{
      const g=gesture;gesture=null;if(!g||!canInput())return;if(frame.width!==g.frame.width||frame.height!==g.frame.height||frame.rotation!==g.frame.rotation){toast("手机方向已变化，请在最新画面上重新操作。");return;}const end=point(e,g.frame);if(!end)return;e.preventDefault();
      if(Math.hypot(e.clientX-g.clientX,e.clientY-g.clientY)<9)sendInput("tap",g.start,g.frame.seq);
      else sendInput("swipe",{...g.start,end_x:end.x,end_y:end.y,duration_ms:Math.round(Math.max(100,Math.min(1500,performance.now()-g.at)))},g.frame.seq);
    });
    async function sendInput(name,parameters,seq=frame?.seq){
      if(!canInput())return;if(name==="input_text"&&(!parameters.text||parameters.text.length>2000)){toast("请输入 1–2000 个字符。");return;}
      busyInput=true;error.replaceChildren();updateControls();const line=log(name,"正在提交");let acceptedId=null;
      try{
        let receipt=await api(`/remote-sessions/${encodeURIComponent(session.session_id)}/input`,{input_id:inputUuid(),name,parameters,frame_seq:seq});
        if(!receipt.command_id)throw new Error("未收到操作命令编号，结果需核实。");acceptedId=receipt.command_id;
        outcome(line,"已接收");const deadline=Date.now()+35000;
        while(isOpen()&&!['executed','failed','cancelled','expired','unknown'].includes(receipt.execution_status)&&Date.now()<deadline){await new Promise(r=>setTimeout(r,450));if(!isOpen())return;receipt=await api(`/commands/${encodeURIComponent(receipt.command_id)}`);}
        if(!isOpen())return;
        const result=receipt.execution_status;
        if(result==="executed"){outcome(line,"已执行","good");if(name==="input_text")text.value="";}
        else if(['failed','cancelled','expired'].includes(result)){outcome(line,runLabel(result),"bad");error.append(errorBox(new Error(errors[receipt.error?.code]||receipt.error?.message||"操作未完成，请查看画面后再决定下一步。")));}
        else{outcome(line,"结果待核实","warn");needsReview=true;error.append(errorBox(new Error("操作回执未确认，可能已提交。请核对画面，不会自动重发。")));}
      }catch(e){
        if(!isOpen())return;
        const uncertain=!!acceptedId||!e.status||e.status>=500;outcome(line,uncertain?"结果待核实":"未执行","warn");
        if(uncertain)needsReview=true;
        error.append(errorBox(e));if([401,403,410].includes(e.status))stopView(e.message);
      }finally{busyInput=false;updateControls();}
    }
    updateControls();
  }
  window.addEventListener("pagehide",()=>{activeRemote?.dispose(true);});
  async function refreshData(){
    const calls=[api("/devices"),api("/agents"),api("/logs?limit=30"),api("/managed-agents"),api("/agent-runs")];
    const results=await Promise.allSettled(calls);let firstError=null;
    results.forEach((r,i)=>{
      if(r.status==="fulfilled"){
        if(i===0)state.devices=r.value.devices||[];
        if(i===1)state.agents=r.value.agents||[];
        if(i===2){state.logs=r.value.items||[];state.next=r.value.next_cursor;}
        if(i===3){state.managedAgents=r.value.agents||r.value.managed_agents||[];state.bots=r.value.bots||[];state.worker=r.value.worker||null;state.notificationActivity=Array.isArray(r.value.notification_activity)?r.value.notification_activity:null;state.diagnosticsAt=Date.now();delete state.featureErrors.managed;}
        if(i===4){state.agentRuns=r.value.runs||r.value.items||[];delete state.featureErrors.runs;}
      }else if(i<3)firstError=firstError||r.reason;
      else {if(i===3){state.worker=null;state.notificationActivity=null;}state.featureErrors[i===3?"managed":"runs"]=r.reason;if(r.reason.status===401)firstError=r.reason;}
    });
    state.pageError=firstError;if(firstError?.status===401)throw firstError;
  }
  async function load(){if(state.loading)return;state.loading=true;try{await refreshData();if(!state.modal)shell();}catch(e){if(e.status===401){state.session=null;loginScreen();}else{state.pageError=e;shell();}}finally{state.loading=false;}}
  async function start(){try{state.boot=await api("/bootstrap");try{state.session=await api("/session");}catch(e){if(e.status!==401)throw e;}const r=location.hash.slice(1);state.route=titles[r]?r:"overview";if(state.session)await load();else loginScreen();}catch(e){root.replaceChildren(el("main",{class:"boot"},brand(),errorBox(e),btn("重新连接",start)));}}
  window.addEventListener("hashchange",()=>{if(!state.session)return;const r=location.hash.slice(1);state.route=titles[r]?r:"overview";closeModal();shell();});
  document.addEventListener("keydown",e=>{if(e.key==="Escape")closeModal();if(e.key==="Tab"&&state.modal){const items=[...modalRoot.querySelectorAll('button,input,select,textarea,a[href],[tabindex="0"]')].filter(n=>!n.disabled&&!n.hidden);const first=items[0],last=items[items.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}}});
  setInterval(()=>{if(state.session&&!document.hidden&&!state.modal&&["overview","phones","agents"].includes(state.route))load();},15000);
  start();
})();
