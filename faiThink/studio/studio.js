"use strict";
const $ = id => document.getElementById(id);
const text = (id, value) => { if ($(id)) $(id).textContent = value ?? "—" };
const show = (id, on) => { if ($(id)) $(id).hidden = !on };
const node = (name, value, cls) => {
  const el = document.createElement(name);
  if (value != null) el.textContent = value;
  if (cls) el.className = cls;
  return el;
};
const icons = {
  external:"M14 4h6v6M20 4 10 14M10 5H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-5",
  signal:"M9 8a5 5 0 0 0 0 8M15 8a5 5 0 0 1 0 8M6 4a10 10 0 0 0 0 16M18 4a10 10 0 0 1 0 16M11 12a1 1 0 1 1 2 0 1 1 0 1 1-2 0",
  camera:"M3 6h12v12H3zM15 10l6-4v12l-6-4",
  expand:"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  bot:"M4 7h16v13H4zM12 7V3M10 3h4M9 12v2M15 12v2M1 12v3M23 12v3M9 17h6",
  sliders:"M3 5h4m4 0h10M3 12h11m4 0h3M3 19h6m4 0h8M7 3h4v4H7zM14 10h4v4h-4zM9 17h4v4H9z",
  play:"M6 4l13 8-13 8z",stop:"M5 5h14v14H5z",pulse:"M2 12h5l3-8 4 16 3-8h5",
  box:"M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5"
};
document.querySelectorAll("[data-icon]").forEach(el => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d",icons[el.dataset.icon]);
  svg.setAttribute("viewBox","0 0 24 24");
  svg.append(path);
  el.append(svg);
});
const desk=!!$("config"), overlay=location.pathname==="/overlay", clean=location.pathname==="/clean";
if (!desk) document.body.classList.add(overlay?"overlay":clean?"clean":"program");
const names = {
  "gun-turret":"机枪炮塔","stone-wall":"石墙","repair-pack":"修理包","submachine-gun":"冲锋枪",
    "light-armor":"轻甲","heavy-armor":"重甲","firearm-magazine":"弹匣","raw-fish":"生鱼",
    "military":"军事学","military-2":"军事学 2","physical-projectile-damage-1":"实体弹药伤害 1",
    "physical-projectile-damage-2":"实体弹药伤害 2","weapon-shooting-speed-1":"武器射速 1",
    "weapon-shooting-speed-2":"武器射速 2","repair":"修理","catch_fish":"捕鱼","select_gun":"切换武器",
    "iron-plate":"铁板","copper-plate":"铜板","iron-ore":"铁矿石","copper-ore":"铜矿石",
  "coal":"煤炭","stone":"石头","wood":"木材","stone-furnace":"石炉","stone-brick":"石砖",
  "burner-mining-drill":"热能采矿机","electric-mining-drill":"电力采矿机","steel-plate":"钢材",
  "iron-gear-wheel":"铁齿轮","transport-belt":"传送带","underground-belt":"地下传送带","splitter":"分流器",
  "small-electric-pole":"小型电线杆","inserter":"机械臂","copper-cable":"铜线","electronic-circuit":"电子电路",
  "wooden-chest":"木箱","assembling-machine-1":"组装机 1","steam-power":"蒸汽动力","steam-engine":"蒸汽机",
  "automation-science-pack":"红瓶","logistic-science-pack":"绿瓶","chemical-science-pack":"蓝瓶",
  "automation":"自动化","logistics":"物流学","electronics":"电子学","steel-processing":"钢材加工",
  "nauvis":"新地星","fulgora":"雷神星","vulcanus":"火神星","gleba":"句芒星","aquilo":"玄冥星",
  "opening":"起步建设","research-recovery":"恢复科研供瓶","delivery":"物资补给","fuel":"燃料维护","research":"科学研究",
  "mine":"采集","walk_to":"前往工位","place":"建造设备","craft":"手工制作","take":"领取物资",
  "put":"放入物资","reflex":"紧急避险","lab":"实验室","power":"发电","mall":"建材区",
  "science":"科研生产","oil":"石油加工","start":"开场","skip_cutscene":"跳过开场"
};
function label(s=""){
  return String(s || "").replace(/starter-([a-z-]+)-(\d+)/g,(_,k,n)=>(({"iron-ore":"铁矿","copper-ore":"铜矿",coal:"煤矿",stone:"采石场"})[k]||k)+" "+n)
    .replace(/[a-z][a-z0-9_-]*/g,k=>names[k]||k);
}
const timeString = sec => [Math.floor(sec/3600), Math.floor(sec/60)%60, sec%60]
  .map(x=>String(x).padStart(2,"0")).join(":");
const phaseName={idle:"待开播",server:"准备地图",joining:"连接中",loading:"载入中",playing:"直播中",
  paused:"已暂停",lost:"镜头离线",stopping:"正在停止",ended:"已结束",error:"启动异常"};
let setup=null, latest=null, toastTimer=0, busy=false, closed=false, retryAt=0, eventsKey="";
function toast(message){
  text("toast",message);show("toast",true);clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>show("toast",false),5000);
}
async function api(path, data){
  const opts={cache:"no-store",signal:AbortSignal.timeout(path==="clear"?150000:path==="probe"?17000:path==="bili"?36000:5000)};
  if(data!==undefined){
    opts.method="POST";opts.headers={"Content-Type":"application/json","X-Studio":setup.token};
    opts.body=JSON.stringify(data);
  }
  const res=await fetch("/api/"+path,opts);
  const value=await res.json();
  if(!res.ok)throw Error(value.error||"连接已更新，请刷新页面");
  return value;
}
function renderGame(s){
  const v=s.video, p=s.player, game=$("game"), active=["playing","paused"].includes(s.phase);
  const available=active && p.cameras>0 && v.alive;
  const preview=desk && !!setup?.poster && !s.running && s.phase!=="error";
  if(!overlay){
    if(available && !game.getAttribute("src") && Date.now()>retryAt){
      game.src="/game.mjpg?t="+Date.now();
    }
    if(!available && game.hasAttribute("src"))game.removeAttribute("src");
    const ready=available && v.ready && !v.error;
    show("game",ready);
    show("empty",!ready && !preview);
    show("poster",preview);
    text("waitTitle",v.error || (active?"等待第一帧":s.phase==="idle"?"等待原版游戏画面":phaseName[s.phase]));
    text("waitDesc",s.phase==="idle"?"在直播台启动机器人，原版客户端会自动入场":s.note);
    if(s.phase==="error" && !desk)text("waitDesc","等待重新连接");
    text("frame",ready && v.size ? v.size.join(" × ")+"  ·  "+v.fps+" FPS":"");
    text("source",preview?"原版实测截图 · 非直播":"原版客户端 · 自动跟随");
  }
  show("hud",active && !clean && (overlay || (v.ready && !v.error)));
  text("signal",phaseName[s.phase]||"连接中");
  document.body.classList.toggle("playing",s.phase==="playing");
}
$("game").onerror=()=>{
  $("game").removeAttribute("src");retryAt=Date.now()+1000;
};
function describe(s){
  const p=s.player, stage=p.stage||{}, paused=s.phase==="paused" || s.phase==="lost";
  const action=paused?"工作已暂停":label(p.action?.reason)||label(p.waiting)|| (p.blocker?"正在调整计划":"等待下一项任务");
  const defending=p.defending;
  const project=defending?"基地防御":p.bus?.current||label(p.action?.project || p.job);
  const model=s.params.llm?"DeepSeek 辅助":"规则模式";
  text("clock",timeString(s.elapsed));text("code",stage.id||"—");text("stage",stage.name||"准备入场");
  text("model",model);text("action",action);
  text("context",desk ? [label(p.action?.name),project].filter(Boolean).join(" · ") :
      (p.blocker ? "遇到阻塞 · "+label(p.blocker) : stage.goal || label(p.job)));
  if(!desk)return;
  text("place",label(p.surface)||"新地星");
  text("note",s.age>8 && s.phase==="playing"?"状态更新延迟，请检查镜像":s.note);
  const voyage=p.voyage;
  if(voyage)text("stage",voyage.destination+" · "+voyage.stage);
  text("goalText",voyage?voyage.detail:stage.goal);
  const total=stage.total, count=(p.finished||[]).filter(k=>k.startsWith("M"+stage.phase+".")).length;
  $("targets").replaceChildren(...(p.targets||[]).map(([k,value,target])=>{
    const group=node("div");
    group.append(node("span",label(k)),node("b",value+" / "+target,value>=target?"met":""));
    return group;
  }));
  $("segments").replaceChildren(...Array.from({length:total||0},(_,i)=>node("i","",i<count?"done":i===count?"next":"")));
  text("progress",total?"本阶段已完成 "+count+" / "+total+" 项":"累计完成 "+(p.finished||[]).length+" 项");
  show("construction",voyage?voyage.progress!=null:!!p.bus);
  if(voyage&&voyage.progress!=null){
    text("sectionTitle","新地星 → "+voyage.destination);
    $("workMeter").max=100;
    $("workMeter").value=voyage.progress;
    text("workCount",voyage.detail+" · "+voyage.launches+" 批补给发射");
  }else if(p.bus){
    const b=p.bus;
    text("sectionTitle",b.current?"总线施工 · "+b.current:"总线 · 生产检查");
    $("workMeter").max=b.total||1;
    $("workMeter").value=b.placed;
    text("workCount","已安装 "+b.placed+" / "+b.total+" 件 · "+b.done+" / "+b.sections+" 段");
  }
  text("actionLabel",paused?"调度状态":"当前动作");
  const choice = p.switch;
  const a=p.action;
  const need=(p.targets||[]).find(([key])=>key===a?.item);
  let why=paused?"等待继续指令":p.blocker?label(p.blocker):label(p.waiting)||stage.goal||"等待首个任务";
  if(!paused && a){
    if(stage.id==="M1.1" && need && need[1]<need[2])why=label(need[0])+"还差 "+(need[2]-need[1])+"，"+label(a.reason);
    else if(a.name==="walk_to")why="接近目标工位，进入可操作范围";
    else if(a.name==="fuel")why="为 "+project+" 补充燃料，维持运转";
    else if(a.name==="place" && a.item)why="在 "+project+" 安装"+label(a.item);
    else if(choice && choice.reason!==a.reason && choice.tick===a.start)why=label(choice.reason);
    else if(a.item && a.name==="mine")why=project+" 需要"+label(a.item)+"，背包现有 "+(p.stock?.[a.item]||0);
  }
  if(!paused && defending && p.defense){
    const source=p.defense.source;
    const hint=source ? " · 虫巢 "+source.pos.join(",")+" · 区块污染 "+source.pollution : "";
    why=p.defense.reason+hint;
  }
  text("why",why);
  text("result",p.result?(p.result.ok?"已确认 · ":"待复核 · ")+label(p.result.reason):"等待动作完成");
  const lacking=Object.entries(p.shortage||{}).slice(0,4).map(([k,n])=>label(k)+" × "+n).join("、");
  text("blocker",[paused?"":label(p.stall),label(p.blocker),lacking].filter(Boolean).join(" · ")||"暂无");
  text("research",p.tech?label(p.tech)+" · "+Math.round(100*p.progress)+"%":"未在研究");
  const note=p.advice?.error?"规则回退 · "+p.advice.error:p.advice?.reason;
  text("advice",s.params.llm ? [p.calls+" 次请求 / "+p.used+" 次采纳",note].filter(Boolean).join(" · ") : "未启用，使用本地规则");
  text("hp",p.health!=null?Math.round(p.health)+" / "+Math.round(p.maxHealth||p.health):"—");
  text("verified",p.tick?p.verified+" / "+p.actions:"—");
  text("built",p.tick?p.running+" / "+p.projects:"—");text("techs",p.researched);
  text("lag",p.tick?Math.round(p.lag*1000/60)+" ms":"—");
  text("coords",p.position?p.position.map(Math.round).join(", "):"");
  text("tick",p.tick?"Tick "+p.tick.toLocaleString("zh-CN"):"");
  text("eventsTitle",p.tick?(s.running?"近期动态":"上一场记录"):"开播流程");
  show("steps",!p.tick);show("events",!!p.tick);
  renderData(p);
}
function renderData(p){
  const eventLabels={district:"规划",survey_failed:"选址",idle:"等待",ok:"已确认",retry:"待复核",switch:"切换任务",control:"操作回读",milestone:"达成",defer:"推迟",blocked:"受阻",
    local_pause:"暂停",local_resume:"恢复",advice_used:"采纳建议",start:"连接",stop:"结束"};
  const id=JSON.stringify([p.events,p.stock,p.rates,p.capacity]);
  if(id===eventsKey)return;
  eventsKey=id;
  const events=(p.events||[]).map(e=>{
    const row=node("div","",e.kind);
    row.append(node("time",e.at),node("b",eventLabels[e.kind]||"记录"),node("span",label(e.text)));
    return row;
  });
  $("events").replaceChildren(...events);
  const colors={"iron-plate":"#c2d4e4","copper-plate":"#ec9872","coal":"#777e86","stone":"#caba9e",
                "wood":"#b98652","transport-belt":"#ecb75a"};
  const stock=[...Object.keys(colors),...Object.keys(p.stock||{}).filter(k=>!(k in colors))].slice(0,14);
  $("stock").replaceChildren(...stock.map(k=>{
    const el=node("div"), swatch=node("i");
    swatch.style.setProperty("--ore",colors[k]||"#95ac9c");
    el.append(swatch,node("span",label(k)),node("b",p.stock?p.stock[k]||0:"—"));return el;
  }));
  const rates=(p.rates||[]).slice(0,5).map(r=>label(r.product)+" "+r.rate+"/分");
  const info=[rates.length?"最近实测 · "+rates.join("，"):"尚无实测产量"];
  if(p.capacity)info.push("发电额定容量 "+p.capacity+" kW");
  if(p.tick)info.push("阵亡 "+p.deaths+" 次");
  text("rates",info.join(" · "));
}
function lockButtons(){
  if(!desk)return;
  const s=latest;
  const selected=$("slot").value, slot=setup?.slots[selected];
  const clearing=s?.clearing||clearingSlot;
  $("slot").disabled=busy||!!clearing;
  $("clearSlot").disabled=busy||!!clearing||!slot?.revision||!setup.docker||!s||s.running||s.video.alive||closed;
  text("clearSlot","清空 "+selected.toUpperCase()+" 档");
  text("slotHint",clearing?"正在备份并清空 "+clearing.toUpperCase()+" 档…":
       slot?.saved?"下次启动将继续当前进度":slot?.revision?"仍有本地记录":"下次启动将创建新地图");
  $("start").disabled=busy||!!clearing||!setup||s?.running||!setup.factorio||!setup.docker||closed;
  $("stop").disabled=busy||s?.phase==="stopping";
  $("pause").disabled=busy||!["paused","playing"].includes(s?.phase);
  $("exit").disabled=busy||!!clearing||s?.running||closed;
}
function render(s){
  const previous=latest;
  latest=s;
  renderGame(s);describe(s);
  if(!desk)return;
  if(!outputBusy)renderBili(s.bili);
  show("config",!s.running);show("decision",s.running);show("actions",s.running);
  show("camera",s.phase==="lost"&&!s.video.alive);
  text("pause",s.player.paused?"继续":"暂停");
  text("service","本机已连接");$("service").className="service on";
  if(previous&&!s.running&&!clearingSlot&&(previous.running||previous.slotChanges!==s.slotChanges))loadSetup(false).catch(()=>{});
  lockButtons();
}
async function poll(){
  if(closed)return;
  try{
    const s=await api("state");
    if(!closed)render(s);
  }catch(err){
    show("hud",false);show("game",false);show("poster",false);show("empty",true);
    $("game").removeAttribute("src");
    text("signal","信号断开");text("waitTitle",closed?"直播台已关闭":"直播台连接中断");
    text("waitDesc",closed?"双击启动脚本可重新打开":"等待本机服务恢复");
    if(desk){text("service","离线");$("service").className="service off";$("start").disabled=$("clearSlot").disabled=true}
  }
  if(!closed)setTimeout(poll,650);
}
function updateForm(){
  const slot=setup.slots[$("slot").value];
  $("seed").disabled=slot.saved;
  if(slot.saved)$("seed").value="";
  $("seed").placeholder=slot.saved?"沿用原地图":"留空随机";
  text("goalHint",$("goal").value==="fulgora"?"从当前存档继续建厂、发射和太空科研，完成无人往返后载人登陆雷神星。全程自主仍在验证。":
       $("goal").value==="M1.6"?"适合首次开播。开局会有人工采集及临时补料。":
       "开局先建临时设施。电矿和物流科技就绪后，分段建设矿带、集中冶炼、板材主带、科研支线和实验室。完整通关仍在验证。");
  const on=$("llm").checked;
  show("api",on);text("rule",on?"可选辅助":"规则模式");
  if(!on)$("key").value="";
  lockButtons();
}
async function loadSetup(initial){
  setup=await api("setup");
  if(setup.poster)$("poster").src="/cover.jpg";
  for(const o of $("slot").options){
    const info=setup.slots[o.value];
    o.textContent=o.value.toUpperCase()+" 档 · "+(info.saved?"继续游玩":"新地图");
  }
  $("key").placeholder=setup.key?"已检测到本机配置，留空使用":"仅本次使用，不保存";
  if(initial){$("fast").value=setup.fast;$("deep").value=setup.deep}
  $("checks").replaceChildren(node("span",setup.factorio?"原版客户端":"未找到 Factorio",setup.factorio?"on":"off"),
                              node("span",setup.docker?"Docker 命令可用":"未找到 Docker",setup.docker?"on":"off"));
  if(!setup.factorio||!setup.docker)toast("请检查 FACTORIO_EXE 和 Docker Desktop 后重启直播台");
  const origin="http://127.0.0.1:"+setup.out;
  $("open").href=origin+"/";
  $("sources").replaceChildren(...[["带 AI 状态的原版画面","/"],["纯游戏画面","/clean"],["仅透明状态层","/overlay"]].map(([name,path])=>{
    const group=node("div"),row=node("div","","row"),input=node("input"),button=node("button","复制","sub");
    input.value=origin+path;input.readOnly=true;input.setAttribute("aria-label",name);
    button.onclick=async()=>{
      try{await navigator.clipboard.writeText(input.value);button.textContent="已复制";setTimeout(()=>button.textContent="复制",1500)}
      catch{input.select();button.textContent="请按 Ctrl+C"}
    };
    row.append(input,button);group.append(node("b",name),row);return group;
  }));
  updateForm();lockButtons();
}
async function command(cmd,data={}){
  if(busy||!setup)return;
  busy=true;lockButtons();
  try{
    await api(cmd,data);
    if(cmd==="exit"){
      closed=true;show("poster",false);show("empty",true);text("waitTitle","直播台已关闭");
      text("waitDesc","双击启动脚本可重新打开");text("service","离线");$("service").className="service off";
    }else if(cmd==="start")render(await api("state"));
  }catch(e){toast(e.message)}
  finally{busy=false;lockButtons()}
}
let outputBusy=false, clearingSlot=null, clearRequest=null;
function askClear(){
  if($("clearSlot").disabled)return;
  const slot=$("slot").value, name=slot.toUpperCase()+" 档";
  clearRequest={slot,confirm:slot,revision:setup.slots[slot].revision};
  text("clearTitle","清空 "+name+"并重新开始？");
  text("confirmClear","确认清空 "+name);
  $("clearDialog").showModal();
}
async function confirmClear(){
  const request=clearRequest;
  $("clearDialog").close();
  if(!request||request.slot!==$("slot").value||$("clearSlot").disabled)return;
  busy=true;clearingSlot=request.slot;lockButtons();
  try{
    await api("clear",request);
    $("seed").value="";
    await loadSetup(false);
    render(await api("state"));
    toast(request.slot.toUpperCase()+" 档已清空，旧进度已备份。可填写新种子或留空随机。");
  }catch(e){
    toast(e.message);
    await loadSetup(false).catch(()=>{});
  }finally{busy=false;clearingSlot=null;lockButtons()}
}
function renderBili(out){
  const open=!!out?.active;
  show("biliOn",open);
  $("outState").classList.toggle("on",open);
  text("outState",open?"窗口已打开":"窗口未打开");
  $("output").classList.toggle("opened",open);
  text("output",open?"关闭输出窗口":"打开直播姬输出窗口");
  $("output").disabled=!setup||!out||closed;
  if(open)$("subtitle").checked=out.hud;
  const sound=latest?.running ? latest.params.audio : $("sound").checked;
  text("soundHelp",sound?"直播姬选择游戏所在的扬声器，或单独添加 Factorio.exe 的应用音频。两者选一，避免回声。":
    latest?.running?"本场已关闭原版声音。需要声音时，停止本场并勾选「原版游戏声音」后再启动。":"请先勾选开播设置中的「原版游戏声音」，再在直播姬开启相应扬声器。");
}
async function editOutput(close){
  if(outputBusy||!setup||closed)return;
  outputBusy=true;
  show("biliErr",false);
  $("output").disabled=$("subtitle").disabled=true;
  text("outState",close?"正在关闭…":"正在准备…");
  try{
    const out=await api("bili",{hud:$("subtitle").checked,close});
    latest.bili=out;renderBili(out);
  }catch(e){text("biliErr",e.message);show("biliErr",true)}
  finally{outputBusy=false;$("subtitle").disabled=false;renderBili(latest?.bili)}
}
if(desk){
  $("clearSlot").onclick=askClear;
  $("confirmClear").onclick=confirmClear;
  $("cancelClear").onclick=()=>$("clearDialog").close();
  $("clearDialog").onclose=()=>{clearRequest=null};
  for(const id of ["slot","goal","llm"])$(id).onchange=updateForm;
  for (const id of ["llm","key","fast"])$(id).oninput=()=>text("probeStatus","向日常模型发送一次短请求");
  $("probe").onclick=async()=>{
    if(busy||!setup)return;
    busy=true;lockButtons();
    for(const id of ["probe","llm","key","fast"])$(id).disabled=true;
    text("probeStatus","正在请求 DeepSeek…");
    try{
      await api("probe",{key:$("key").value.trim(),fast:$("fast").value.trim()});
      text("probeStatus","连接成功 · 日常模型已响应");
    }catch(e){text("probeStatus",e.message)}
    finally{
      busy=false;lockButtons();
      for(const id of ["probe","llm","key","fast"])$(id).disabled=false;
    }
  };
  $("config").onsubmit=e=>{
    e.preventDefault();
    const data={slot:$("slot").value,goal:$("goal").value,size:$("size").value,minutes:Number($("minutes").value),
      seed:$("seed").disabled||!$("seed").value?null:Number($("seed").value),
      audio:$("sound").checked,pause:$("hold").checked,llm:$("llm").checked};
    if(data.llm)Object.assign(data,{key:$("key").value.trim(),fast:$("fast").value.trim(),deep:$("deep").value.trim()});
    $("key").value="";command("start",data);
  };
  $("guide").onclick=()=>{renderBili(latest?.bili);$("obs").showModal()};
  $("close").onclick=()=>$("obs").close();
  $("output").onclick=()=>editOutput(!!latest?.bili?.active);
  $("subtitle").onchange=()=>{if(latest?.bili?.active)editOutput(false)};
  $("fullscreen").onclick=()=>document.fullscreenElement?document.exitFullscreen():$("screen").requestFullscreen();
  $("camera").onclick=()=>command("camera");
  $("pause").onclick=()=>command(latest.player.paused?"resume":"pause");
  $("stop").onclick=()=>command("stop");$("exit").onclick=()=>command("exit");
  loadSetup(true).catch(()=>toast("无法读取本机配置，请检查服务"));
}
poll();
