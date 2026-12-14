'use strict';
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="dap-token"]').content;
let files = [], cursor = 0, status = {}, samples = [], channels = [], sampleConfig = [], toastTimer;
const colors = ['#087e76','#da8857','#567dc1','#ac68b4','#c4a143','#dd5b77','#6b9984','#737780','#1f479a','#c43d6b'];
const types = ['u8','i8','u16','i16','u32','i32','f32','f64'];
const names = {flash:['固件烧录','加载固件与 Flash 算法，通过 Wi-Fi 完成烧录和校验。'],memory:['内存查看','按地址查看 RAM、Flash 与寄存器，或导出二进制数据。'],rtt:['RTT 终端','通过 SWD 访问目标 RTT 缓冲区，收发调试信息。'],scope:['变量示波器','读取程序变量，观察随时间变化的多通道波形。']};
function toast(text,error=false){$('toast').textContent=text;$('toast').className='toast show'+(error?' error':'');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').className='toast',6500);}
function log(text){const out=$('log-output');out.textContent=(out.textContent+'\n'+text).split('\n').slice(-250).join('\n');out.scrollTop=out.scrollHeight;}
async function api(path,data){const options=data===undefined?{}:{method:'POST',headers:{'X-DAP-Token':token,'Content-Type':'application/json'},body:JSON.stringify(data)};const response=await fetch('/api/'+path,options);const result=await response.json();if(!response.ok)throw Error(result.error||'请求失败');return result;}
function action(id,fn){$(id).addEventListener('click',async()=>{const button=$(id);button.disabled=true;try{await fn();}catch(e){toast(e.message,true);log(e.message);}finally{button.disabled=false;updateControls();}});}
function save(blob,name){const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),5000);}
document.querySelectorAll('.nav').forEach(button=>button.onclick=()=>{document.querySelectorAll('.nav').forEach(b=>b.classList.toggle('active',b===button));document.querySelectorAll('.page').forEach(p=>p.classList.toggle('active',p.id==='page-'+button.dataset.page));const [name,desc]=names[button.dataset.page];$('page-name').textContent=$('heading').textContent=name;$('subtitle').textContent=desc;draw();});
function fillSelect(id,items,placeholder){const select=$(id),old=select.value;select.replaceChildren(new Option(placeholder,''),...items.map(f=>new Option(f.name,f.id)));if(items.some(f=>f.id===old))select.value=old;}
function updateFiles(){fillSelect('axf-file',files.filter(f=>['.axf','.elf'].includes(f.suffix)),'请选择符号文件');const mode=$('backend').value;fillSelect('algorithm',files.filter(f=>f.suffix===(mode==='flm'?'.flm':'.cfg')),mode==='flm'?'请选择 FLM 算法':'使用内置芯片配置');fillSelect('firmware',files.filter(f=>['.bin','.hex','.elf','.axf'].includes(f.suffix)),'请选择固件');details();}
function details(){const algo=files.find(f=>f.id===$('algorithm').value),firmware=files.find(f=>f.id===$('firmware').value);$('algorithm-details').textContent=algo?(algo.algorithm?`${algo.algorithm.name}\nFlash: 0x${algo.algorithm.start.toString(16)} / ${algo.algorithm.size.toLocaleString()} B\nPage: ${algo.algorithm.page_size} B`:algo.name+' · 已加载 CFG 配置'):'尚未加载外部算法';$('firmware-details').textContent=firmware?`${firmware.name} · ${firmware.size.toLocaleString()} 字节`:'HEX / ELF 使用文件中携带的地址。';$('flash-address').disabled=!!firmware&&firmware.suffix!=='.bin';}
$('backend').onchange=()=>{$('flm-options').hidden=$('backend').value!=='flm';$('cfg-options').hidden=$('backend').value!=='openocd';updateFiles();};$('algorithm').onchange=$('firmware').onchange=details;
async function upload(input,selection){if(!input.files.length)return;const form=new FormData();form.append('file',input.files[0]);try{const response=await fetch('/api/upload',{method:'POST',headers:{'X-DAP-Token':token},body:form}),meta=await response.json();if(!response.ok)throw Error(meta.error);if(selection==='algorithm'){$('backend').value=meta.suffix==='.flm'?'flm':'openocd';$('backend').onchange();}files.push(meta);updateFiles();$(selection).value=meta.id;details();toast('已加载 '+meta.name);}catch(e){toast(e.message,true);}finally{input.value='';}}
$('algorithm-file').onchange=()=>upload($('algorithm-file'),'algorithm');$('firmware-file').onchange=()=>upload($('firmware-file'),'firmware');
let targetPending = false;
let replayIndex = null, replayFrame = null;
let previousDevices = null;
function showDevices(next) {
  const selector = $('device');
  const devices = next.devices || [];
  const selected = next.connection_config?.uid || selector.value;
  const signature = JSON.stringify(devices);
  if (previousDevices !== signature || selector.value !== selected) {
    const initial = previousDevices === null || previousDevices === '[]';
    previousDevices = signature;
    selector.replaceChildren(new Option(devices.length ? '请选择在线设备' : '等待 ESP32 上线', ''),
      ...devices.map(uid => new Option(uid, uid)));
    if (devices.includes(selected)) selector.value = selected;
    else if (!selected && initial && devices.length === 1) selector.value = devices[0];
  }
  $('device-count').textContent = devices.length + ' 台在线';
  $('device-port').textContent = next.device_port || '未启动';
  $('side-state').textContent = next.connected ? 'STM32 已连接' : '目标未连接';
  $('relay-info').textContent = devices.length
    ? '选择设备 UID 后，点击“连接目标”通过 SWD 访问 STM32。'
    : '手机连接 ESP32 热点，打开 192.168.4.1 配置网络和服务器。';
}
async function refresh() {
  const next = await api('status');
  const firstLoad = !status.targets;
  status = next;
  showDevices(next);
  if (next.last_flash) showFlash(next.last_flash);
  $('connection-badge').textContent = next.busy ? '烧录中' : next.connected ? '目标已连接' : '目标未连接';
  $('connection-badge').className = 'badge' + (next.connected ? ' on' : '');
  $('side-dot').className = 'dot' + (next.connected ? ' on' : '');
  $('rtt-state').textContent = next.rtt ? '采集中' : '未采集';
  $('scope-state').textContent = next.scope ? '采集中' : '未采集';
  if (!$('target-list').children.length) next.targets.filter(name=>name!=='generic_cortex_m.cfg').forEach(name => $('target-list').append(new Option(name, name)));
  if (JSON.stringify(files) !== JSON.stringify(next.files)) {
    files = next.files;
    updateFiles();
  }
  const cfg = next.connection_config;
  if (firstLoad && ['openocd','flm'].includes(cfg?.backend)) {
    $('backend').value=cfg.backend;
    $('backend').onchange();
    for(const [id,key] of [['target','target'],['algorithm','algorithm'],['ram-start','ram_start'],['ram-size','ram_size']])
      if(cfg[key]!==undefined) $(id).value=cfg[key];
    details();
  }
  updateControls();
  return next;
}
action('connect', async () => {
  targetPending = true;
  updateControls();
  try {
    await api('connect', {uid:$('device').value, speed:$('speed').value, backend:'pyocd',
      nreset:$('nreset').checked});
    await refresh();
    toast('目标连接成功');
  } finally {
    targetPending = false;
    updateControls();
  }
});
action('disconnect', async () => {
  await api('disconnect', {});
  await refresh();
});
let lastFlashId = 0;
function showFlash(event) {
  if (event.id <= lastFlashId) return;
  lastFlashId = event.id;
  const percent = Math.round(100 * (event.progress || 0));
  $('flash-panel').dataset.state = event.state;
  $('flash-progress').style.width = percent + '%';
  $('flash-percent').textContent = percent + '%';
  $('flash-track').setAttribute('aria-valuenow', percent);
  if (event.state === 'failed') {
    $('flash-state').textContent = event.stage + '失败';
    $('flash-note').textContent = event.error;
  } else if (event.state === 'complete') {
    $('flash-state').textContent = '烧录成功';
    $('flash-note').textContent = '已写入并校验 ' + event.size.toLocaleString() + ' 字节';
  } else {
    $('flash-state').textContent = event.stage;
    $('flash-note').textContent = '按阶段显示进度，擦写期间请保持连接，勿断电。';
  }
}
let flashPending = false;
$('use-f405').onclick = () => {
  $('algorithm').value = '';
  $('target').value = 'stm32f4x.cfg';
  details();
  updateControls();
};
$('target').oninput = () => {
  $('algorithm').value = '';
  details();
  updateControls();
};
action('flash', async () => {
  if (!status.connected || !status.session_id) throw Error('请先连接目标');
  if (!$('firmware').value) throw Error('请先加载固件');
  const engine = {backend:$('backend').value, target:$('target').value.trim(),
    algorithm:$('algorithm').value, ram_start:$('ram-start').value, ram_size:$('ram-size').value};
  flashPending = true;
  updateControls();
  try {
    await api('flash', {engine, firmware:$('firmware').value, address:$('flash-address').value,
      reset:$('reset-after').checked, session_id:status.session_id});
    status.busy = true;
    await refresh();
  } finally {
    flashPending = false;
    updateControls();
  }
});
document.querySelectorAll('[data-control]').forEach(b=>b.onclick=async()=>{try{await api('control',{action:b.dataset.control});toast('已执行 '+b.textContent);}catch(e){toast(e.message,true);}});
function memoryRequest(download=false){return {address:$('memory-address').value,length:$('memory-length').value,halt:$('memory-halt').checked,download};}
action('memory-read',async()=>{const result=await api('memory',memoryRequest()),bytes=result.hex.match(/../g)||[];let text='ADDRESS    '+Array.from({length:16},(_,i)=>i.toString(16).padStart(2,'0').toUpperCase()).join(' ')+'   ASCII\n';for(let i=0;i<bytes.length;i+=16){const row=bytes.slice(i,i+16);text+=(result.address+i).toString(16).padStart(8,'0').toUpperCase()+'   '+row.join(' ').toUpperCase().padEnd(47)+'   '+row.map(h=>{const v=parseInt(h,16);return v>=32&&v<127?String.fromCharCode(v):'.';}).join('')+'\n';}$('memory-output').textContent=text;});
action('memory-save',async()=>{const response=await fetch('/api/memory',{method:'POST',headers:{'X-DAP-Token':token,'Content-Type':'application/json'},body:JSON.stringify(memoryRequest(true))});if(!response.ok)throw Error((await response.json()).error);save(await response.blob(),'memory_'+$('memory-address').value+'.bin');});
function rttConfig(search){return {address:$('rtt-address').value,length:$('rtt-length').value,up_channel:$('rtt-up').value,down_channel:$('rtt-down').value,search};}
for(const [id,search] of [['rtt-search',true],['rtt-start',false]])action(id,async()=>{const result=await api('rtt',rttConfig(search));$('rtt-address').value='0x'+result.address.toString(16);await refresh();});
action('rtt-stop',async()=>{await api('rtt',{stop:true});await refresh();});$('rtt-clear').onclick=()=>$('rtt-output').textContent='';
action('rtt-send',async()=>{const result=await api('rtt',{send:$('rtt-input').value+'\n'});if(result.written<result.requested)toast(`RTT 缓冲区空间不足，仅发送 ${result.written}/${result.requested} 字节`,true);else $('rtt-input').value='';});$('rtt-input').onkeydown=e=>{if(e.key==='Enter')$('rtt-send').click();};
function addChannel(){if(channels.length>=10)return toast('最多 10 通道',true);const row=document.createElement('div');row.className='channel';const name=document.createElement('input'),address=document.createElement('input'),type=document.createElement('select'),value=document.createElement('span'),remove=document.createElement('button');name.value='CH'+(channels.length+1);name.style.borderLeftColor=colors[channels.length];name.setAttribute('aria-label','通道名称');address.value='0x20000000';address.setAttribute('aria-label','变量地址');types.forEach(t=>type.append(new Option(t,t)));type.value='f32';type.setAttribute('aria-label','数据类型');value.className='value';value.textContent='—';remove.className='remove';remove.textContent='×';remove.setAttribute('aria-label','删除通道');const entry={row,name,address,type,value};remove.onclick=()=>{channels=channels.filter(c=>c!==entry);row.remove();};row.append(name,address,type,value,remove);$('channels').append(row);channels.push(entry);}
$('add-channel').onclick=addChannel;addChannel();
let normalInterval = $('scope-interval').value;
function bufferMode(enabled) {
  $('scope-buffered').checked = enabled;
  $('scope-interval').value = enabled ? 1 : normalInterval;
  $('buffer-hint').hidden = !enabled;
  updateControls();
}
$('scope-buffered').onchange = () => {
  if ($('scope-buffered').checked) normalInterval = $('scope-interval').value;
  bufferMode($('scope-buffered').checked);
};
action('scope-start',async()=>{const config=channels.map(c=>({name:c.name.value,address:c.address.value,type:c.type.value}));await api('scope',{channels:config,buffered:$('scope-buffered').checked,interval_ms:$('scope-interval').value});await syncScope();});
action('scope-stop',async()=>{await api('scope',{stop:true});await refresh();});
$('scope-clear').onclick=()=>{endReplay();samples=[];updateControls();draw();};
$('scope-csv').onclick=()=>{if(!samples.length)return toast('暂无采样数据',true);const csvCell=x=>'"'+String(x).replaceAll('"','""')+'"';const text=['time_unix_s,elapsed_s,'+sampleConfig.map(c=>csvCell(c.name)).join(','),...samples.map(s=>[s.time,(s.time-samples[0].time).toFixed(6),...s.values.map(v=>v??'')].join(','))].join('\r\n');save(new Blob(['\uFEFF'+text],{type:'text/csv;charset=utf-8'}),'variables.csv');};
function pauseReplay() {
  cancelAnimationFrame(replayFrame);
  replayFrame = null;
  $('replay-toggle').textContent = '回放';
}
function endReplay() {
  pauseReplay();
  replayIndex = null;
}
function plotWindow() {
  if (replayIndex === null) return samples.slice(samples.at(-1)?.missed!==undefined ? -4000 : -400);
  const point = samples[replayIndex];
  if (!point) return [];
  $('replay-index').value = replayIndex;
  $('replay-time').textContent = (point.time - samples[0].time).toFixed(3) + ' s';
  point.values.forEach((v,i) => {
    if (channels[i]) channels[i].value.textContent = v === null ? '—' : String(Number(v.toPrecision(7)));
  });
  let left = replayIndex;
  while (left > 0 && point.time - samples[left-1].time <= .100001) left--;
  return samples.slice(left, replayIndex+1);
}
$('replay-index').oninput = () => {
  pauseReplay();
  replayIndex = Number($('replay-index').value);
  draw();
};
$('replay-exit').onclick = () => { endReplay(); renderSamples(); };
$('replay-toggle').onclick = () => {
  if (replayFrame !== null) return pauseReplay();
  if (!samples.length || status.scope) return;
  if (replayIndex === null || replayIndex >= samples.length-1) replayIndex = 0;
  const origin = performance.now(), first = samples[replayIndex].time;
  $('replay-toggle').textContent='暂停';
  function advance(now) {
    const target = first + (now-origin)/1000;
    while (replayIndex+1 < samples.length && samples[replayIndex+1].time <= target) replayIndex++;
    draw();
    if (replayIndex === samples.length-1) pauseReplay();
    else replayFrame = requestAnimationFrame(advance);
  }
  replayFrame = requestAnimationFrame(advance);
};
function draw(){const canvas=$('chart'),rect=canvas.getBoundingClientRect();if(!rect.width)return;const dpr=devicePixelRatio||1,w=rect.width,h=rect.height;canvas.width=w*dpr;canvas.height=h*dpr;const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);ctx.clearRect(0,0,w,h);const left=65,right=w-18,top=18,bottom=h-30;ctx.font='10px Consolas';ctx.lineWidth=1;let view=plotWindow(),values=view.flatMap(s=>s.values).filter(v=>v!==null);let low=values.length?Math.min(...values):0,high=values.length?Math.max(...values):1;if(high===low){high+=Math.max(1,Math.abs(high)*.1);low-=Math.max(1,Math.abs(low)*.1);}const pad=(high-low)*.08;low-=pad;high+=pad;for(let i=0;i<=5;i++){const y=top+(bottom-top)*i/5;ctx.strokeStyle='#e9eef1';ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke();ctx.fillStyle='#8c9aa5';ctx.textAlign='right';const val=high-(high-low)*i/5;ctx.fillText(Number(val.toPrecision(4)).toString(),left-10,y+3);}for(let i=0;i<=5;i++){const x=left+(right-left)*i/5;ctx.strokeStyle='#f0f3f5';ctx.beginPath();ctx.moveTo(x,top);ctx.lineTo(x,bottom);ctx.stroke();ctx.textAlign='center';ctx.fillStyle='#8c9aa5';let elapsed=view.length?(view[0].time-samples[0].time+(view.at(-1).time-view[0].time)*i/5):i;ctx.fillText(elapsed.toFixed(replayIndex!==null?3:1)+'s',x,bottom+19);}if(view.length){const start=view[0].time,end=view.at(-1).time;sampleConfig.forEach((c,index)=>{ctx.strokeStyle=colors[index];ctx.lineWidth=1.8;ctx.beginPath();let connected=false;for(const sample of view){const value=sample.values[index];if(value==null){connected=false;continue;}const x=left+(right-left)*(sample.time-start)/(end-start||1),y=bottom-(bottom-top)*(value-low)/(high-low);if(!connected){ctx.moveTo(x,y);connected=true;}else ctx.lineTo(x,y);}ctx.stroke();});}$('chart-empty').style.display=samples.length?'none':'grid';$('sample-count').textContent=samples.length.toLocaleString()+' 个采样点（最多保留 10,000）';}
new ResizeObserver(draw).observe($('chart'));
// Keep wiring tied to the active session. The next flash job owns its algorithm.
function updateControls(){
  if(status.connected&&status.connection_config){
    const cfg=status.connection_config;
    if(cfg.speed!==undefined) $('speed').value=cfg.speed;
    $('nreset').checked=!!cfg.nreset;
  }
  const locked = targetPending || !!status.connected || !!status.busy || demoStarting;
  const writing = flashPending || !!status.busy;
  for(const id of ['device','speed','nreset']) $(id).disabled=locked;
  for(const id of ['backend','target','algorithm','algorithm-file','ram-start','ram-size','use-f405',
    'firmware','firmware-file','reset-after']) $(id).disabled=writing;
  $('flash-address').disabled = writing || files.some(f=>f.id===$('firmware').value && f.suffix!=='.bin');
  $('connect').disabled = locked || !$('device').value;
  $('disconnect').disabled=!status.connected||writing;
  const cfg = $('target').value.trim();
  const external = $('algorithm').value;
  const flm = $('backend').value === 'flm';
  const reason = writing ? '正在烧录，请保持连接。'
    : !status.connected ? '请先连接目标。连接后仍可修改算法。'
    : flm && !external ? '请加载并选择 FLM 算法。'
    : !flm && !status.openocd ? '未找到 OpenOCD，请安装或选择 FLM。'
    : !flm && !external && (!status.targets?.includes(cfg) || cfg==='generic_cortex_m.cfg')
      ? '请选择芯片对应的内置 CFG，或加载外部 CFG。'
    : !$('firmware').value ? '请加载要烧录的固件。' : '';
  $('flash').disabled=!!reason;
  $('flash-guide').textContent=reason || '开始烧录时自动切换引擎，无需断开目标。';
  $('three-phase').disabled=locked || !$('device').value;
  $('phase-reset').disabled=!status.connected||!!status.busy;
  $('add-channel').disabled=!!status.scope;
  $('replay-panel').hidden=!!status.scope || samples.length<2 || samples.at(-1)?.missed===undefined;
  $('replay-index').max=Math.max(0,samples.length-1);
  if (replayIndex===null) $('replay-time').textContent='100 ms 窗口';
  $('scope-buffered').disabled=!!status.scope;
  $('scope-interval').disabled=!!status.scope || $('scope-buffered').checked;
  $('scope-start').disabled=!!status.scope || !status.connected || writing;
  $('scope-stop').disabled=!status.scope;
  if (status.scope_config?.buffered) {
    $('flash').disabled=true;
    $('flash-guide').textContent='请先停止探针缓存采样，再烧录。';
  }
  for(const row of channels)for(const element of [row.name,row.address,row.type,...row.row.querySelectorAll('button')])element.disabled=!!status.scope;
}
setInterval(updateControls,500);
$('log-clear').onclick=()=>$('log-output').textContent='';
function renderSamples() {
  if (samples.length > 10000) samples.splice(0, samples.length - 10000);
  const latest = samples.at(-1);
  if (!latest) return;
  latest.values.forEach((v,i)=>{
    if(channels[i]) channels[i].value.textContent=v===null?'NaN / Inf':String(Number(v.toPrecision(7)));
  });
  const windowSize = Math.min(1000, samples.length - 1);
  const span = latest.time - samples[samples.length - 1 - windowSize].time;
  const rate = span > 0 ? Math.round(windowSize / span) : 0;
  $('sample-timing').textContent = latest.missed === undefined
    ? '本次读取 ' + latest.duration_ms + ' ms'
    : '实测 ' + rate + ' 组/秒 · 最近间隔 ' + latest.duration_ms + ' ms · 探针累计漏采 ' + latest.missed + ' 组';
  draw();
}
async function poll(){try{const result=await api('events?after='+cursor);if(result.gap)log('事件缓冲区溢出，部分采样点已丢失');for(const event of result.events){cursor=event.id;if(event.kind==='log')log(new Date(event.time*1000).toLocaleTimeString()+'  '+event.text);if(event.kind==='sample' && event.scope_id===displayedScope){samples.push(event);}if(event.kind==='rtt'){const out=$('rtt-output');out.textContent=(out.textContent+event.text).slice(-200000);out.scrollTop=out.scrollHeight;}if(event.kind==='flash')showFlash(event);if(event.kind==='acquisition_error')toast(event.error,true);}if(result.events.some(e=>e.kind==='sample'))renderSamples();}catch(e){$('connection-badge').textContent='本地服务离线';}finally{setTimeout(poll,status.scope_config?.buffered ? 100 : 250);}}
let demoStarting = false;
let displayedScope = null;
async function syncScope() {
  const current = await refresh();
  const config = current.scope_config;
  if (!config || displayedScope === config.id) return;
  endReplay();
  displayedScope = config.id;
  samples = [];
  sampleConfig = config.channels;
  channels = [];
  $('channels').replaceChildren();
  if (!config.buffered) normalInterval = config.interval_ms;
  bufferMode(!!config.buffered);
  for (const channel of sampleConfig) {
    addChannel();
    const row = channels.at(-1);
    row.name.value = channel.name;
    row.address.value = '0x' + channel.address.toString(16).padStart(8, '0');
    row.type.value = channel.type;
  }
  updateControls();
  draw();
}
action('three-phase', async () => {
  demoStarting = true;
  try {
    await api('three-phase', {uid:$('device').value, speed:$('speed').value});
    await syncScope();
    toast('三相演示已启动');
  } finally {
    demoStarting = false;
  }
});
action('phase-reset', async () => {
  await api('control', {action:'reset'});
  await refresh();
  toast('已复位目标');
});
$('backend').onchange();
if (location.hash === '#scope') document.querySelector('[data-page="scope"]').click();
syncScope().then(()=>poll()).catch(e=>toast(e.message,true));
setInterval(()=>syncScope().catch(()=>{}),2500);
