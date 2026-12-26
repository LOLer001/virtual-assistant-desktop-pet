"use strict";
const $ = selector => document.querySelector(selector);
const content = $("#content");
const dialog = $("#dialog");
const key = location.hash.slice(1) || sessionStorage.getItem("pet-session");
if (key) sessionStorage.setItem("pet-session", key);
history.replaceState(null, "", "/");

const symbols = {
  play: "e768", share: "e72d", chat: "e8bd", calendar: "e787", bell: "ea8f", next: "e76c", user: "e77b",
  away: "e708", time: "e823", add: "e710", heart: "eb51", edit: "e70f", trash: "e74d", external: "e8a7",
  check: "e73e", bookmark: "e734", bookmarked: "e735", news: "e8a1", home: "e80f", mood: "e76e",
  link: "e71b", reload: "e72c", book: "e8f1", chatbox: "e8f2", cancel: "e711",
};
const names = {today:"今天", works:"视频动态", tasks:"任务提醒", memory:"记忆卡", settings:"偏好设置"};
const mark = '<span class="mark"><img src="/portrait.png" alt=""></span>';
let data, page = "today", tab = "recent", toastTimer, formAction;
let lastView = "", serial = 0, refreshing = false;

function escapeText(text) {
  return String(text ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function icon(type) { return `<i aria-hidden="true">&#x${symbols[type]};</i>`; }
function badge(type, color = "") { return `<span class="badge ${color}">${icon(type)}</span>`; }
function button(label, action, type = "link", id = "", glyph = "") {
  return `<button class="${type}" data-action="${action}" data-id="${escapeText(id)}">${glyph ? icon(glyph) : ""}${escapeText(label)}</button>`;
}
function iconButton(glyph, label, action, id = "", active = false) {
  return `<button class="icon-button${active ? " active" : ""}" aria-label="${label}" title="${label}" data-action="${action}" data-id="${escapeText(id)}">${icon(glyph)}</button>`;
}
function stamp(unix, full = false) {
  if (!unix) return "待确认";
  const date = new Date(unix * 1000);
  const settings = {timeZone: data.timezone, hour:"2-digit", minute:"2-digit", hourCycle:"h23"};
  if (full) Object.assign(settings, {month:"numeric", day:"numeric"});
  return date.toLocaleString("zh-CN", settings);
}
function card(title, body, action = "", classes = "") {
  return `<section class="card ${classes}"><div class="head"><h2>${escapeText(title)}</h2>${action}</div><div>${body}</div></section>`;
}
function row(title, description = "", tools = "", picture = "") {
  return `<div class="row">${picture}<div class="copy"><h3>${title}</h3>${description ? `<p>${description}</p>` : ""}</div>${tools}</div>`;
}
function empty(text) {return `<div class="empty">${mark}<span>${escapeText(text)}</span></div>`;}
function anchor(url, title, css = "work-title") {
  if (!/^https:\/\/www\.bilibili\.com\/(video\/BV[0-9a-zA-Z]{10}(?:\?p=\d+)?|read\/cv\d+|opus\/\d+)\/?$/.test(url))
    return escapeText(title);
  return `<a class="${css}" href="${escapeText(url)}" target="_blank" rel="noreferrer noopener">${escapeText(title)} ${icon("external")}</a>`;
}
function showToast(message) {
  const toast = $("#toast");
  toast.hidden = false;
  toast.textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {toast.hidden = true;}, 3800);
}
async function api(path, body) {
  const options = {headers:{"X-Pet-Key":key || ""}, cache:"no-store", signal: AbortSignal.timeout(26000)};
  if (body) {
    options.method = "POST";
    options.body = JSON.stringify(body);
    options.headers["Content-Type"] = "application/json";
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "会话已结束，请从桌宠重新打开手记。");
  return result;
}

function modeLabel() {
  return data.mode === "cloud" ? (data.service_ok ? "云端运行" : "等待云端响应") : "电脑本地";
}
function routing() {
  const models = data.models || {};
  const label = target => {
    if (!target?.model) return "等待核验";
    const effort = target.effort === "off" ? "关闭思考" : target.effort;
    return escapeText([target.version || target.model, effort].filter(Boolean).join(" · "));
  };
  const chat = models.mode === "fixed" ? escapeText(models.model || "固定模型") : label(models.chat);
  const bg = models.mode === "fixed" ? chat : label(models.background);
  const details = data.mode === "cloud"
    ? (!data.service_ok ? "暂时收不到云端心跳，正在重新核对" :
       data.online ? "电脑关机后，私聊和定时任务仍由云端处理" : "云端后台已启动，QQ 还没有连上")
    : "聊天和定时任务需要这台电脑保持运行";
  return `<section class="runtime" aria-label="运行位置与模型">
    <div><strong>${modeLabel()}</strong><small>${details}</small></div>
    <div><span>私聊与追问</span><strong>${chat}</strong></div>
    <div><span>后台浏览</span><strong>${bg}</strong></div>
  </section>`;
}

function today() {
  const now = Date.now() / 1000;
  const focus = data.focus_until > now;
  const hour = Number(new Intl.DateTimeFormat("en-GB", {
    timeZone:data.timezone,hour:"2-digit",hourCycle:"h23",
  }).formatToParts(new Date()).find(item=>item.type==="hour").value);
  const greeting = hour < 5 ? "夜深了" : hour < 12 ? "早上好" : hour < 18 ? "下午好" : "晚上好";
  const presence = focus ? "专注中" : data.online ? "QQ 在线" : data.paired ? "QQ 等待连接" : "QQ 待配对";
  const title = focus ? `专注到 ${stamp(data.focus_until)}` : `${greeting}，我是${data.name}`;
  const detail = focus ? "你先忙，到点的提醒我会照常发。" : data.activity === "待机" && data.online ?
    (data.name === "大肥鱼" ? "我在呢。今天想留点时间翻翻新视频。" : "我在这里，陪你安静地待一会儿。") : data.detail;
  const hero = `<section class="hero">
    <div class="inline"><span class="status"><span class="dot ${data.online ? "on" : ""}"></span>${presence}</span>
      ${focus ? "" : `<span class="muted">·　${escapeText(data.activity)}</span>`}</div>
    <h2>${escapeText(title)}</h2>
    <p class="lead">${data.url && !focus ? anchor(data.url,detail) : escapeText(detail)}</p>
    ${button(focus ? "结束专注" : "专注 25 分钟", "focus", "secondary", focus ? "0" : "25",focus ? "check" : "away")}
    <div class="orbit"></div><span class="spark one">✦</span><span class="spark two">✦</span><span class="spark three">✧</span>
    <img class="portrait" src="/portrait.png" alt="${data.name}">
  </section>`;
  const states = [["discoveries","浏览作品","play",""],["shares","主动分享","share","green"],
                  ["comments","提交评论","chat","purple"],["replies","私聊回复","chatbox","peach"]];
  const stats = states.map(([field,label,picture,color]) =>
    `<div class="stat">${badge(picture,color)}<div><strong>${data.counts[field]}</strong><small>${label}</small></div></div>`).join("");
  const events = data.timeline.map(item=>{
    const map = {share:["share","green"], comment:["chat","purple"], comment_reply:["chat","purple"],
                 news:["news","peach"], reminder:["bell","peach"], reset_alert:["reload","green"], proactive:["chatbox","green"]};
    const text = item.text.replace(/^在《(.+)》留言：/, "《$1》 · ");
    return row(item.url ? anchor(item.url,item.label) : escapeText(item.label), escapeText(text),
               `<time title="${stamp(item.at,true)}">${stamp(item.at,true)}</time>`, badge(...(map[item.kind] || ["play",""])));
  }).join("");
  const activity = card("最近活动", events || empty("有了新活动，就会记在这里。"), button("视频动态","works","link","","next"),"log");
  const agenda = card("接下来", taskRows(true), button("全部任务","tasks","link","","next"),"compact");
  const newest = data.checks[0];
  const note = newest ? card("最近一条评论", checkRow(newest, true), button("更多","checks","link","","next")) : "";
  return hero + routing() + `<div class="stats">${stats}</div><div class="grid">${activity}<div class="stack">${agenda}${note}</div></div>`;
}
function taskRows(compact) {
  const tasks = data.reminders.map(item=>({
    due:item.due_at, label:item.text, note:item.repeat, glyph:"bell", color:"purple",
    controls: iconButton("trash","取消提醒","cancel",item.id)
  }));
  if (data.news) tasks.push({
    due:data.news.due_at, label:"每日新闻表", note:"每天", glyph:"news", color:"peach",
    controls:iconButton("edit","修改新闻时间","news")+iconButton("trash","停发新闻表","news-off")
  });
  if (data.reset) tasks.push({
    due:data.reset.next_check_at, label:"Codex 重置监控", note:`每 ${data.reset.interval_hours} 小时`,
    glyph:"reload", color:"green",
    controls:iconButton("edit","修改检查间隔","reset")+iconButton("trash","停用监控","reset-off")
  });
  if (!tasks.length) return empty("还没有待办，点「新建提醒」安排一件事。");
  tasks.sort((a,b)=>a.due-b.due);
  return tasks.slice(0,compact ? 4 : tasks.length).map(task=>{
    const due = task.due < Date.now()/1000 ? "等待处理" : stamp(task.due,true);
    return row(escapeText(task.label), `${due}　·　${task.note}`,
               compact ? "" : `<div class="inline">${task.controls}</div>`, badge(task.glyph,task.color));
  }).join("");
}
function tasks() {
  return card("任务日程", taskRows(false)) +
    card("定时服务",
      row("每日新闻表",data.news ? `每天 ${escapeText(data.news.time)} 发到 QQ` : "按指定时间整理中文新闻并发到 QQ",
          button(data.news ? "调整时间":"设置时间","news","secondary"),badge("news","peach"))+
      row("Codex 重置监控",data.reset?.last_checked_at ? `上次成功检查　${stamp(data.reset.last_checked_at,true)}` : "发现新的重置消息时通过 QQ 提醒",
          button(data.reset?"调整间隔":"开启监控","reset","secondary"),badge("reload","green"))) +
    `<p class="hint">任务时区　${escapeText(data.timezone)}　·　提醒通过已配对的 QQ 发送。离线错过的提醒会在重连后补发。</p>`;
}
function checkRow(item,compact=false) {
  const color = item.status === "visible" ? "green" : item.status === "pending" ? "purple" : "peach";
  const status = `<span class="pill ${color}">${escapeText(item.label)}</span>`;
  const checked = item.checked_at ? `核验于 ${stamp(item.checked_at,true)}` : "等待核验";
  const mention = item.author_mention_verified
    ? "作者页的 @ 对象正确。暂时无法确认对方是否收到通知。"
    : "已请求 @，公开提及尚未核实。";
  const appeal = item.status === "missing"
    ? '<a class="link" href="https://www.bilibili.com/blackboard/cmmnty-appeal.html" target="_blank" rel="noreferrer noopener">B 站官方申诉</a>'
    : "";
  return `<div class="row"><div class="copy">${anchor(item.url,item.title || "打开这条视频")}
    <p>${escapeText(item.body)}</p><div class="inline hint">${status}<small>${checked}</small></div>
    ${!compact && item.mention_requested && !item.mention_verified && item.status!=="visible" ? `<p>${mention}</p>` : ""}
    ${!compact ? `<div class="inline">${button("重新核验","recheck","link",item.url,"reload")}${appeal}</div>` : ""}
    </div></div>`;
}
function works() {
  const choices={recent:"浏览记录",checks:"评论核验",saved:"我的收藏"};
  const tabs=Object.entries(choices).map(([key,label])=>
    `<button class="${tab===key ? "selected":""}" data-tab="${key}">${label}</button>`).join("");
  let body;
  if (tab==="checks") {
    body = data.checks.map(item=>checkRow(item)).join("") || empty("收到评论回执后，会在这里核对公开状态和 @。");
  } else {
    body = data[tab].map(item=>{
      const saved = data.saved.find(x=>x.url===item.url);
      const control = saved ? iconButton("bookmarked","移出我的收藏","unsave",saved.id,true)
                            : iconButton("bookmark","保存到我的收藏","save",item.url);
      return row(anchor(item.url,item.title), (item.note ? escapeText(item.note)+"<br>" : "") + stamp(item.created_at,true),control);
    }).join("") || empty(tab==="saved" ? "点浏览记录右侧的星标，就能在这里找回视频。" : "还没有浏览记录。");
  }
  return `<div class="tabs">${tabs}</div>`+card(choices[tab],body);
}
function memory() {
  const list=data.memories.map(m=>row(escapeText(m.text),`第 ${m.id} 条　·　${stamp(m.created_at,true)}`,
    `<div class="inline">${iconButton("edit","编辑记忆","edit-memory",m.id)}${iconButton("trash","删除记忆","forget",m.id)}</div>`,
    badge("book","purple"))).join("");
  return card(`私人记忆 · ${data.card_count}`,list||empty("试试记下你爱喝的咖啡，或者家里小猫的名字。"),
    button("添加记忆","new-memory","secondary","","add")) +
    '<p class="hint">你主动保存的记忆只用于相关私聊。删除记忆卡后，原有聊天记录仍会保留。</p>';
}
function settings() {
  const styles=data.tones.map(t=>`<button class="chip" data-style="${t}" aria-pressed="${t===data.tone}">${t}</button>`).join("");
  const topics=data.topics.map(t=>`<span class="chip">${escapeText(t)}</span>`).join("");
  const switches=[["proactive","主动聊天","有话想说时主动找你"],["sharing","主动分享","把有趣的作品分享给你的 QQ"],
    ["comments","B 站评论","可在作品下留言，并接着回复你的评论"],["mentions","评论中 @ 我","由她判断什么时候适合邀你一起看"]];
  const controls=switches.map(([k,label,note])=>{
    const blocked=(k==="comments"&&!data.controls.can_comment)||(k==="mentions"&&!data.controls.can_mention);
    const detail=blocked ? k==="comments" ? "需要先授权 B 站评论" : "需要开启评论，并配置提及对象" : note;
    return row(label,detail,`<button class="toggle" role="switch" aria-label="${label}"
      aria-checked="${data.controls[k]}" data-toggle="${k}" ${blocked ? "disabled" : ""}></button>`);
  }).join("");
  const current=data.tones.includes(data.tone)?"":`<p class="hint">已设定自定义语气</p>`;
  return card("聊天语气",`<div class="inline settings">${styles}</div>${current}`)+
    card("优先分享的题材",`<div class="inline settings">${topics||"自由挑选"}</div>`,button("编辑题材","topics","link","","edit"))+
    card("主动互动",controls)+
    card("连接情况",row("QQ 私聊",data.online?"在线":data.paired?"等待连接":"尚未配对", "",badge("chatbox","green"))+
    row("B 站",data.bili_saved?"已保存登录信息，使用时核验":"尚未登录","",badge("play"))+
    row("运行位置",modeLabel(),"",badge("home")));
}
function render() {
  const contents={today,works,tasks,memory,settings};
  $("#date").textContent = new Date().toLocaleDateString("zh-CN",{timeZone:data.timezone, month:"long",day:"numeric",weekday:"long"});
  $("#heading").textContent = names[page];
  const identity = `${data.host}-${data.online}-${data.paired}`;
  if ($("#account").dataset.identity !== identity) {
    $("#account").dataset.identity = identity;
    $("#account").innerHTML = mark + `<div><strong>${escapeText(data.name)}</strong><span class="status"><span class="dot ${data.online?"on":""}"></span>${data.online?"QQ 在线":data.paired?"等待连接":"QQ 待配对"}</span></div>`;
  }
  document.body.dataset.host=data.host;
  document.title=data.name+" · 桌宠手记";
  for (const btn of document.querySelectorAll("nav button")) {
    if (btn.dataset.page === page) btn.setAttribute("aria-current","page");
    else btn.removeAttribute("aria-current");
  }
  const html = contents[page]();
  if (html!==lastView) {
    content.innerHTML=html;
    lastView=html;
  }
  content.setAttribute("aria-busy","false");
}
async function update() {
  const token=++serial;
  try {
    const next=await api(page==="memory"?"/api/private":"/api/overview");
    if (token!==serial) return;
    data=next;
    $("#notice").hidden=true;
    render();
  } catch(error) {
    if (token!==serial) return;
    $("#notice").textContent = data?.mode==="cloud" ? "云端未响应。以下是上次读取的数据，正在重连。" :
      "暂时无法读取手记，正在重连。若仍未恢复，请从桌宠重新打开。";
    $("#notice").hidden=false;
    if (!data) content.textContent="";
  }
}
async function navigate(dest,section) {
  page=dest;
  tab=section||"recent";
  if (dest!=="memory" && data) data.memories=[];
  await update();
  window.scrollTo(0,0);
}
async function mutate(body) {
  const result=await api("/api/action",body);
  if (result.message.startsWith("未保存") ||
      (body.action==="reminder" && !result.message.startsWith("记好"))) {
    throw Error(result.message);
  }
  showToast(result.message);
  await update();
}
function editor(action, id) {
  const forms = {
    "new-reminder":["新建提醒","用平时在 QQ 里的说法","reminder","textarea","明天上午 9 点提醒我开会",""],
    "new-memory":["添加记忆","你希望我记住什么？","remember","textarea","我喜欢无糖拿铁",""],
    "edit-memory":["编辑记忆","记忆内容","remember","textarea","",data.memories.find(row=>row.id===id)?.text],
    topics:["优先分享的题材","最多 8 项，用逗号隔开。留空可自由挑选。","topics","text","科技，二次元",data.topics.join("，")],
    news:["每日新闻表","每天的发送时间","news","time","",data.news?.time || "08:30"],
    reset:["Codex 重置监控","每隔多少小时检查一次？","reset","number","",data.reset?.interval_hours || 6],
    cancel:["取消这条提醒？","取消后，这条提醒会从日程中移除。","cancel"],
    forget:["删除这条记忆？","删除后，这张记忆卡会从助手的记忆库中移除。","forget"],
    "news-off":["停发每日新闻表？","你可以随时重新设置时间。","news"],
    "reset-off":["停用重置监控？","停用后将暂停检查 Codex 重置消息。","reset"],
  };
  const [title,label,name,kind,placeholder,value]=forms[action];
  $("#title").textContent=title;
  const fields=$("#fields");
  fields.innerHTML=`<label for="value">${escapeText(label)}</label>`;
  if (kind) {
    const el=document.createElement(kind==="textarea"?"textarea":"input");
    el.id="value";
    if(kind!=="textarea") el.type=kind;
    el.value=value ?? "";
    el.placeholder=placeholder;
    el.required=name!=="topics";
    if (kind==="number") {el.min=1;el.max=168;}
    if (kind==="textarea") el.maxLength=name==="remember"?160:220;
    fields.append(el);
    if (name==="reminder") {
      fields.insertAdjacentHTML("beforeend",'<p class="hint">也可以写「20分钟后提醒我喝水」或「每周一上午9点提醒我开会」。</p>');
    }
  }
  formAction={action:name,id:id||undefined};
  $("#error").hidden=true;
  $("#submit").textContent=kind?"保存":"确认";
  dialog.showModal();
  $("#value")?.focus();
}
document.addEventListener("click",async event=>{
  const btn=event.target.closest("button");
  if(!btn||btn.disabled) return;
  const {page:dest,tab:section,action,id,style,toggle}=btn.dataset;
  try {
    if(dest) return await navigate(dest);
    if(section) return await navigate("works",section);
    if(style) return await mutate({action:"tone",value:style});
    if(toggle) return await mutate({action:"switch",key:toggle,value:!data.controls[toggle]});
    if(!action) return;
    if(action==="close") return dialog.close();
    if(!data) return;
    if(action==="checks") return await navigate("works","checks");
    if(action==="works" || action==="tasks") return await navigate(action);
    if(action==="recheck") {
      btn.disabled = true;
      try { return await mutate({action,value:id}); }
      finally { btn.disabled = false; }
    }
    if(action==="save") return await mutate({action,value:id});
    if(action==="unsave") return await mutate({action,id:Number(id)});
    if(action==="focus") return await mutate({action,value:Number(id)});
    editor(action,Number(id));
  } catch(error) { showToast(error.message); }
});
$("#editor").addEventListener("submit",async event=>{
  event.preventDefault();
  const input=$("#value");
  let value=input?.value.trim() ?? null;
  if (input?.type==="number") value=Number(value);
  if (formAction.action==="topics") value=value.split(/[，,、\n]/).map(s=>s.trim()).filter(Boolean);
  $("#submit").disabled=true;
  try {
    await mutate({...formAction,value});
    dialog.close();
  } catch(error) {
    $("#error").textContent=error.message;
    $("#error").hidden=false;
  } finally {
    $("#submit").disabled=false;
  }
});
dialog.addEventListener("close",()=>{$("#fields").replaceChildren();});
update();
setInterval(async () => {
  if (refreshing || document.hidden || dialog.open) return;
  refreshing = true;
  try { await update(); } finally { refreshing = false; }
}, 5000);
