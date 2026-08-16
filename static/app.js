const $ = id => document.getElementById(id);
let lastAnswer = "JARVIS CORE ONLINE.";
let pendingRequest = null;

function clock(){ $("clock").textContent = new Date().toLocaleTimeString(); }
setInterval(clock,1000); clock();

function printTerminal(text){
  const t = $("terminal");
  t.innerHTML = "";
  String(text).split("\n").forEach(line => {
    const d = document.createElement("div");
    d.textContent = "> " + line;
    t.appendChild(d);
  });
  lastAnswer = String(text);
}

async function runCommand(command){
  try {
    const r = await fetch("/api/command", {
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({command})
    });
    const d = await r.json();
    if(d.requires_confirmation){
      showPermission(d);
      printTerminal("Permission required: " + d.permission + "\n" + d.description);
      return;
    }
    printTerminal(d.answer || d.error || "Done.");
    if(d.answer) speak(d.answer);
  } catch(e) {
    printTerminal("Connection error: " + e.message);
  }
}

async function sendCommand(){
  const v=$("commandInput").value.trim();
  if(!v) return;
  $("commandInput").value="";
  await runCommand(v);
}

function showPermission(d){
  pendingRequest = d.request_id;
  $("confirmCapability").textContent = d.permission || d.capability;
  $("confirmDescription").textContent = d.description || "JARVIS wants to perform a privileged action.";
  $("confirmDetails").textContent = JSON.stringify(d.details || {}, null, 2);
  $("rememberPermission").checked = false;
  $("confirmModal").classList.remove("hidden");
}

async function decidePermission(allow){
  if(!pendingRequest) return;
  const requestId = pendingRequest;
  pendingRequest = null;
  $("confirmModal").classList.add("hidden");
  const remember = $("rememberPermission").checked;
  const r = await fetch("/api/permissions/decide", {
    method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify({request_id:requestId,allow,remember})
  });
  const d = await r.json();
  printTerminal(d.answer || (d.denied ? "Permission denied." : "Done."));
  if(d.answer) speak(d.answer);
  loadPermissions();
}

async function resetPermissions(){
  if(!confirm("Reset all remembered permissions?")) return;
  await fetch("/api/permissions/reset", {method:"POST"});
  loadPermissions();
  printTerminal("All remembered permissions reset.");
}

async function loadPermissions(){
  const d=await (await fetch("/api/permissions")).json();
  const entries=Object.entries(d.labels);
  $("permissionsList").innerHTML=entries.map(([key,label])=>`<div class="permission-item"><span>${esc(label)}</span><b class="${d.permissions[key]?'granted':'locked'}">${d.permissions[key]?'ALLOWED':'ASK'}</b></div>`).join("");
  const allowed=Object.values(d.permissions).filter(Boolean).length;
  $("permissionState").textContent=allowed ? `${allowed} GRANTED` : "LOCKED";
}
loadPermissions();

async function refreshPlatform(){
  const d=await (await fetch("/api/platform")).json();
  $("platform").textContent=(d.windows?"WINDOWS":"NON-WINDOWS")+" · LOCAL";
}
refreshPlatform();

async function refreshVitals(){
  const d=await (await fetch("/api/vitals")).json();
  $("cpu").textContent=d.cpu+"%"; $("mem").textContent=d.memory+"%"; $("disk").textContent=d.disk+"%";
  $("cpuBar").style.width=d.cpu+"%"; $("memBar").style.width=d.memory+"%"; $("diskBar").style.width=d.disk+"%";
}
setInterval(refreshVitals,2500); refreshVitals();

function fmtUptime(sec){
  if(sec==null) return "—";
  sec=Math.max(0,Math.floor(sec));
  const d=Math.floor(sec/86400); sec%=86400;
  const h=Math.floor(sec/3600); sec%=3600;
  const m=Math.floor(sec/60);
  return `${d}d ${h}h ${m}m`;
}

async function refreshSystemIntelligence(){
  try{
    const d=await (await fetch('/api/system')).json();
    const b=d.battery;
    $('battery').textContent=b ? `${Math.round(b.percent)}%` : 'N/A';
    $('batteryState').textContent=b ? (b.plugged ? 'Charging / AC' : 'On battery') : 'Unavailable';
    const g=(d.gpu||[])[0];
    $('gpuLoad').textContent=g ? `${g.utilization}%` : 'N/A';
    $('gpuName').textContent=g ? `${g.name} · ${g.memory_used_mb}/${g.memory_total_mb} MB` : 'No NVIDIA telemetry detected';
    $('cpuLoad').textContent=d.cpu ? `${d.cpu.usage_percent}%` : 'N/A';
    $('cpuFreq').textContent=d.cpu && d.cpu.frequency_mhz ? `${d.cpu.frequency_mhz} MHz · ${d.cpu.cores_logical} threads` : '—';
    $('ramUsed').textContent=d.memory ? `${d.memory.usage_percent}%` : 'N/A';
    $('ramDetail').textContent=d.memory ? `${d.memory.used_gb}/${d.memory.total_gb} GB` : '—';
    $('uptime').textContent=fmtUptime(d.uptime_seconds);
    const pr=await (await fetch('/api/processes')).json();
    $('processCount').textContent=(pr.processes||[]).length;
  }catch(e){ $('hardwareState').textContent='ERROR'; }
}
setInterval(refreshSystemIntelligence,3000); refreshSystemIntelligence();

function makeWave(){
  const w=$("wave"); w.innerHTML="";
  for(let i=0;i<65;i++){
    const x=document.createElement("i");
    x.style.setProperty("--h",(8+Math.random()*75)+"px");
    w.appendChild(x);
  }
}
makeWave(); setInterval(makeWave,700);

async function loadNotes(){
  const ns=await (await fetch("/api/notes")).json();
  $("noteCount").textContent=ns.length+" NOTES";
  $("notes").innerHTML=ns.map(n=>`<div class="note" onclick="openNote(${JSON.stringify(n.path)})"><b>${esc(n.title)}</b><small>${esc(n.folder)}</small><p>${esc(n.content.replace(/\s+/g," "))}</p></div>`).join("");
}
async function openNote(path){
  const d=await (await fetch("/api/note/"+encodeURIComponent(path))).json();
  printTerminal(d.content);
}
async function saveNote(){
  const title=$("noteTitle").value.trim()||"Untitled", body=$("noteBody").value;
  await fetch("/api/note",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({title,body,folder:$("noteFolder").value})});
  $("noteTitle").value=""; $("noteBody").value=""; loadNotes(); runCommand("vault");
}
loadNotes();

async function loadSkills(){
  const s=await (await fetch("/api/skills")).json();
  $("skillsList").innerHTML=s.map(x=>`<div class="skill"><b>${esc(x.name)}</b><p>${esc(x.content.split("\n").filter(Boolean).slice(1).join(" ").slice(0,180))}</p></div>`).join("");
}
loadSkills();

async function loadGraph(){
  const d=await (await fetch("/api/graph")).json(), c=$("graphCanvas"), ctx=c.getContext("2d");
  const ratio=window.devicePixelRatio||1, w=c.clientWidth, h=c.clientHeight;
  c.width=w*ratio; c.height=h*ratio; ctx.setTransform(ratio,0,0,ratio,0,0);
  const n=d.nodes.length||1;
  const pts=d.nodes.map((x,i)=>({x:w/2+Math.cos(i/n*Math.PI*2)*(w*.32),y:h/2+Math.sin(i/n*Math.PI*2)*(h*.32),label:x.label}));
  ctx.clearRect(0,0,w,h); ctx.lineWidth=1; ctx.strokeStyle="#28416f";
  d.edges.forEach(e=>{const a=d.nodes.findIndex(x=>x.id===e.source),b=d.nodes.findIndex(x=>x.id===e.target);if(a>=0&&b>=0){ctx.beginPath();ctx.moveTo(pts[a].x,pts[a].y);ctx.lineTo(pts[b].x,pts[b].y);ctx.stroke();}});
  pts.forEach(p=>{ctx.beginPath();ctx.fillStyle="#3e74ff";ctx.arc(p.x,p.y,4,0,Math.PI*2);ctx.fill();ctx.fillStyle="#7d8aa6";ctx.font="10px monospace";ctx.fillText(p.label.slice(0,18),p.x+7,p.y+3);});
}
loadGraph(); window.addEventListener("resize",loadGraph);

async function addEvent(){
  const title=$("eventTitle").value.trim(), when=$("eventTime").value;
  if(!title||!when)return;
  const d=await (await fetch("/api/schedule",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({title,when})})).json();
  printTerminal(d.message); speak(d.message); $("eventTitle").value="";
}

function speak(text){
  if(!("speechSynthesis" in window))return;
  speechSynthesis.cancel();
  const u=new SpeechSynthesisUtterance(String(text));
  u.rate=.95; u.pitch=1; speechSynthesis.speak(u);
}
function speakLast(){speak(lastAnswer)}

let recognition=null, listening=false;
function setupRecognition(){
  const R=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!R){$("voiceStatus").textContent="STT NOT SUPPORTED";return;}
  recognition=new R(); recognition.lang="en-IN"; recognition.interimResults=false; recognition.continuous=false;
  recognition.onstart=()=>{$("voiceStatus").textContent="LISTENING · SPEAK NOW"; listening=true};
  recognition.onend=()=>{$("voiceStatus").textContent="BROWSER STT · LOCAL TTS"; listening=false};
  recognition.onerror=e=>printTerminal("Voice error: "+e.error);
  recognition.onresult=e=>{const text=e.results[0][0].transcript; printTerminal("Heard: "+text); runCommand(text)};
}
function toggleVoice(){
  if(!recognition){setupRecognition(); if(!recognition)return;}
  if(listening) recognition.stop(); else recognition.start();
}
setupRecognition();

function esc(s){return String(s).replace(/[&<>"']/g,m=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[m]))}
