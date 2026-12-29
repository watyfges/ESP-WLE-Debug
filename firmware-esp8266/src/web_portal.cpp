#include "web_portal.h"
#include "config_store.h"
#include "led_wifi_manager.h"
#include "tcp_server_session.h"
#include "swd_dap_engine.h"
#include <ESP8266WebServer.h>
#include <ESP8266WiFi.h>
#include <Updater.h>

static ESP8266WebServer s_server(80);
static bool s_portalStarted = false;
static bool s_apOtaOk = false;
static String s_apOtaErr;

static const char INDEX_HTML[] PROGMEM = R"rawliteral(
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>ESP-WLE-Debug 无线调试器 (ESP8266) 管理后台</title>
<style>
:root{--bg:#0f172a;--card:#1e293b;--border:#334155;--primary:#3b82f6;--primary-h:#2563eb;--ok:#10b981;--warn:#f59e0b;--err:#ef4444;--txt:#f8fafc;--sub:#94a3b8}
*{box-sizing:border-box;margin:0;padding:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}
body{background:var(--bg);color:var(--txt);padding:20px;line-height:1.5}
.wrap{max-width:760px;margin:0 auto}
header{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;padding-bottom:14px;border-bottom:1px solid var(--border)}
h1{font-size:1.35rem;font-weight:700;display:flex;align-items:center;gap:10px}
.badge{font-size:0.78rem;padding:3px 10px;border-radius:99px;font-weight:600}
.b-ok{background:rgba(16,185,129,.18);color:var(--ok);border:1px solid rgba(16,185,129,.4)}
.b-ap{background:rgba(245,158,11,.18);color:var(--warn);border:1px solid rgba(245,158,11,.4)}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:18px;margin-bottom:16px}
.card h2{font-size:1.02rem;margin-bottom:14px;color:#e2e8f0;display:flex;justify-content:space-between;align-items:center}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.stat{background:rgba(15,23,42,.6);padding:10px 12px;border-radius:8px;border:1px solid rgba(51,65,85,.7)}
.stat .k{font-size:0.76rem;color:var(--sub)}
.stat .v{font-size:0.96rem;font-weight:600;margin-top:2px;word-break:break-all}
.row{margin-bottom:12px}
label{display:block;font-size:0.84rem;color:var(--sub);margin-bottom:5px}
input,select{width:100%;padding:9px 12px;background:#0f172a;border:1px solid var(--border);border-radius:8px;color:var(--txt);font-size:0.92rem;outline:none}
input:focus,select:focus{border-color:var(--primary)}
.btns{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}
button{padding:9px 16px;border-radius:8px;border:none;font-size:0.9rem;font-weight:600;cursor:pointer;transition:.15s}
.btn-p{background:var(--primary);color:#fff}
.btn-p:hover{background:var(--primary-h)}
.btn-s{background:#334155;color:#f1f5f9}
.btn-s:hover{background:#475569}
.btn-d{background:rgba(239,68,68,.2);color:#fca5a5;border:1px solid rgba(239,68,68,.4)}
.btn-d:hover{background:rgba(239,68,68,.35)}
.wifi-list{max-height:170px;overflow-y:auto;margin-bottom:12px;border:1px solid var(--border);border-radius:8px;display:none}
.wifi-item{padding:8px 12px;border-bottom:1px solid rgba(51,65,85,.5);cursor:pointer;display:flex;justify-content:space-between;font-size:0.88rem}
.wifi-item:hover{background:rgba(59,130,246,.15)}
.toast{position:fixed;bottom:20px;right:20px;padding:10px 18px;border-radius:8px;background:var(--ok);color:#052e16;font-weight:600;display:none;z-index:99}
.pin-tip{font-size:0.8rem;color:var(--sub);background:rgba(15,23,42,.55);padding:10px;border-radius:8px;margin-top:8px}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>ESP-WLE-Debug 无线调试器 <span style="font-size:.8rem;color:var(--sub);font-weight:400">ESP8266</span></h1>
    <span id="modeBadge" class="badge b-ap">加载中...</span>
  </header>

  <div class="card">
    <h2>实时运行状态 <button class="btn-s" style="padding:4px 10px;font-size:0.78rem" onclick="loadStatus()">刷新</button></h2>
    <div class="grid">
      <div class="stat"><div class="k">设备名称</div><div class="v" id="stName">-</div></div>
      <div class="stat"><div class="k">当前 IP 地址</div><div class="v" id="stIp">-</div></div>
      <div class="stat"><div class="k">WiFi 信号 / MAC</div><div class="v" id="stRssi">-</div></div>
      <div class="stat"><div class="k">客户端独占会话</div><div class="v" id="stClient">-</div></div>
      <div class="stat"><div class="k">串口透传速率</div><div class="v" id="stUart">-</div></div>
      <div class="stat"><div class="k">固件 / 剩余内存</div><div class="v" id="stSys">-</div></div>
    </div>
    <div class="pin-tip">
      <b>ESP-01 / ESP-01S (8 脚) 默认接线：</b> SWCLK=GPIO<span id="pClk">2</span> · SWDIO=GPIO<span id="pDio">0</span> · TX=GPIO<span id="pTx">1</span>(→目标RX) · RX=GPIO<span id="pRx">3</span>(←目标TX) · NRST=<span id="pRst">未接</span><br>
      连上路由器后可直接访问 <b>http://&lt;设备IP&gt;:3240/</b> 打开轻量管理后台（与调试端口复用，无需额外占用监听槽），直接修改 WiFi 或一键切回本配网热点。
    </div>
  </div>

  <div class="card">
    <h2>WiFi 网络配置 <button class="btn-s" style="padding:4px 10px;font-size:0.78rem" onclick="scanWifi()" id="btnScan">扫描周边 WiFi</button></h2>
    <div id="wifiList" class="wifi-list"></div>
    <div class="row">
      <label>路由器 WiFi 名称 (SSID，仅 2.4GHz)</label>
      <input type="text" id="ssid" placeholder="输入或点击上方扫描选择 2.4GHz WiFi">
    </div>
    <div class="row">
      <label>WiFi 密码</label>
      <input type="password" id="pass" placeholder="输入路由器密码 (无密码则留空)">
    </div>
    <div class="row">
      <label>IP 获取方式</label>
      <select id="staticEn" onchange="toggleStatic()">
        <option value="0">DHCP 自动获取 (推荐)</option>
        <option value="1">静态固定 IP</option>
      </select>
    </div>
    <div id="staticBox" style="display:none">
      <div class="grid">
        <div class="row"><label>静态 IP</label><input type="text" id="sip"></div>
        <div class="row"><label>网关</label><input type="text" id="sgw"></div>
        <div class="row"><label>子网掩码</label><input type="text" id="smk"></div>
      </div>
    </div>
    <div class="btns">
      <button class="btn-p" onclick="saveWifi()">保存网络设置并连接</button>
    </div>
  </div>

  <div class="card">
    <h2>设备名称与引脚配置 (ESP8266)</h2>
    <div class="row">
      <label>设备名称 (用于客户端局域网搜索展示与配网热点名)</label>
      <input type="text" id="devName" maxlength="30" placeholder="例如: ESP-WLE-01">
    </div>
    <div class="grid">
      <div class="row">
        <label>板载状态 LED</label>
        <select id="ledMode">
          <option value="0">无板载状态 LED (ESP-01 / ESP-01S 默认)</option>
          <option value="3">普通单色 LED (高电平点亮，使用下方 LED 引脚)</option>
        </select>
      </div>
      <div class="row">
        <label>默认透传波特率</label>
        <input type="number" id="baud" value="115200">
      </div>
      <div class="row">
        <label>单色 LED 引脚 (仅 LED 模式 3)</label>
        <input type="number" id="ledPin" value="2" min="0" max="16">
      </div>
    </div>
    <div class="grid" style="margin-top:6px">
      <div class="row"><label>SWCLK 引脚 (GPIO)</label><input type="number" id="inClk" value="2" min="0" max="16"></div>
      <div class="row"><label>SWDIO 引脚 (GPIO)</label><input type="number" id="inDio" value="0" min="0" max="16"></div>
      <div class="row"><label>NRST 引脚 (255=未接)</label><input type="number" id="inRst" value="255" min="0" max="255"></div>
      <div class="row"><label>UART TX 引脚 (固定 1 或 15)</label><input type="number" id="inTx" value="1" min="1" max="15"></div>
      <div class="row"><label>UART RX 引脚 (固定 3 或 13)</label><input type="number" id="inRx" value="3" min="3" max="15"></div>
    </div>
    <div class="pin-tip">
      可用 GPIO：0–5、12–16（6–11 接 Flash 不可用）。ESP-01(S) 只有 GPIO0/1/2/3：SWCLK 只能放 GPIO2，SWDIO 只能放 GPIO0，无 NRST。<br>
      ESP-12F 等模块可改引脚，并把 UART 改到 TX=15 / RX=13（UART0 交换）。GPIO16 走慢速路径，仅建议做 NRST 或 LED。<br>
      注意：GPIO0 与 GPIO2 是启动配置脚，上电瞬间必须为高电平；若目标板把 SWDIO 拉低导致无法启动，请先断开目标或加 10k 上拉，启动后再接线。
    </div>
    <div class="btns">
      <button class="btn-p" onclick="saveDevice()">保存设备设置</button>
      <button class="btn-s" onclick="kickClient()">强制释放当前客户端占用</button>
      <button class="btn-s" onclick="rebootDev()">重启设备</button>
      <button class="btn-d" onclick="factoryReset()">恢复出厂设置</button>
    </div>
  </div>

  <div class="card">
    <h2>在线固件升级 (OTA)</h2>
    <div class="row">
      <label>选择 .bin 固件（ESP-01/01S 选 <b>firmware-esp01_1m.bin</b>，ESP-12E 选 <b>firmware-esp12e.bin</b>；当前可用空间：<span id="otaFree">-</span>）</label>
      <input type="file" id="otaFile" accept=".bin">
    </div>
    <div style="height:8px;background:#0f172a;border-radius:99px;overflow:hidden;border:1px solid var(--border);margin-top:6px">
      <div id="otaBar" style="height:100%;width:0%;background:var(--primary);transition:width .1s"></div>
    </div>
    <div id="otaMsg" class="pin-tip" style="margin-top:8px">升级期间请勿断电，完成后设备会自动重启。</div>
    <div class="btns">
      <button class="btn-p" id="btnOta" onclick="uploadOta()">上传并升级固件</button>
    </div>
  </div>
</div>
<div class="toast" id="toast">已保存</div>
<script>
function msg(t,err){const e=document.getElementById('toast');e.textContent=t;e.style.background=err?'#ef4444':'#10b981';e.style.color=err?'#fff':'#052e16';e.style.display='block';setTimeout(()=>e.style.display='none',2800);}
function toggleStatic(){document.getElementById('staticBox').style.display=document.getElementById('staticEn').value==='1'?'block':'none';}
async function loadStatus(fillInputs){
  try{
    const r=await fetch('/api/status');const d=await r.json();
    document.getElementById('stName').textContent=d.device_name;
    document.getElementById('stIp').textContent=d.ip+' ('+(d.ap_mode?'配网热点':'局域网')+')';
    document.getElementById('stRssi').textContent=(d.ap_mode?'AP模式':d.rssi+' dBm')+' | '+d.mac;
    document.getElementById('stClient').textContent=d.client_busy?('已锁定: '+d.owner_host):'空闲 (可被客户端搜索连接)';
    document.getElementById('stClient').style.color=d.client_busy?'#38bdf8':'#10b981';
    document.getElementById('stUart').textContent=d.uart_baud+' bps';
    document.getElementById('stSys').textContent=d.fw+' | '+d.free_heap+'B';
    if(d.free_ota!==undefined){document.getElementById('otaFree').textContent=Math.floor(d.free_ota/1024)+' KB';}
    const b=document.getElementById('modeBadge');
    b.textContent=d.ap_mode?'AP 配网模式 (无密码 DHCP)':'已连接路由器 (TCP服务器就绪)';
    b.className='badge '+(d.ap_mode?'b-ap':'b-ok');
    document.getElementById('pClk').textContent=d.pin_swclk;
    document.getElementById('pDio').textContent=d.pin_swdio;
    document.getElementById('pTx').textContent=d.pin_tx;
    document.getElementById('pRx').textContent=d.pin_rx;
    document.getElementById('pRst').textContent=(d.pin_nrst===255?'未接':'GPIO'+d.pin_nrst);
    if(fillInputs){
      document.getElementById('ssid').value=d.wifi_ssid||'';
      document.getElementById('devName').value=d.device_name||'';
      document.getElementById('staticEn').value=d.use_static?'1':'0';
      document.getElementById('sip').value=d.sip||'';
      document.getElementById('sgw').value=d.sgw||'';
      document.getElementById('smk').value=d.smk||'';
      document.getElementById('ledMode').value=d.led_mode;
      document.getElementById('ledPin').value=d.led_pin;
      document.getElementById('baud').value=d.uart_baud;
      document.getElementById('inClk').value=d.pin_swclk;
      document.getElementById('inDio').value=d.pin_swdio;
      document.getElementById('inRst').value=d.pin_nrst;
      document.getElementById('inTx').value=d.pin_tx;
      document.getElementById('inRx').value=d.pin_rx;
      toggleStatic();
    }
  }catch(e){}
}
async function scanWifi(){
  const btn=document.getElementById('btnScan');btn.textContent='扫描中...';
  try{
    const r=await fetch('/api/scan');const list=await r.json();
    const box=document.getElementById('wifiList');box.innerHTML='';box.style.display='block';
    if(!list.length){box.innerHTML='<div class="wifi-item">未扫描到 2.4GHz WiFi</div>';}
    list.forEach(w=>{
      const d=document.createElement('div');d.className='wifi-item';
      d.innerHTML='<span><b>'+w.ssid+'</b> '+(w.open?'(开放)':'')+'</span><span>'+w.rssi+' dBm</span>';
      d.onclick=()=>{document.getElementById('ssid').value=w.ssid;document.getElementById('pass').focus();};
      box.appendChild(d);
    });
  }catch(e){msg('扫描失败',true);}
  btn.textContent='扫描周边 WiFi';
}
async function saveWifi(){
  const body=new URLSearchParams({
    ssid:document.getElementById('ssid').value.trim(),
    pass:document.getElementById('pass').value,
    static_en:document.getElementById('staticEn').value,
    sip:document.getElementById('sip').value.trim(),
    sgw:document.getElementById('sgw').value.trim(),
    smk:document.getElementById('smk').value.trim()
  });
  await fetch('/api/save_wifi',{method:'POST',body});
  msg('WiFi 设置已保存，正在尝试连接路由器(20秒超时保护)...');
}
async function saveDevice(){
  const body=new URLSearchParams({
    name:document.getElementById('devName').value.trim(),
    led_mode:document.getElementById('ledMode').value,
    led_pin:document.getElementById('ledPin').value,
    baud:document.getElementById('baud').value,
    p_clk:document.getElementById('inClk').value,
    p_dio:document.getElementById('inDio').value,
    p_rst:document.getElementById('inRst').value,
    p_tx:document.getElementById('inTx').value,
    p_rx:document.getElementById('inRx').value
  });
  await fetch('/api/save_device',{method:'POST',body});
  msg('设备参数已保存并生效！');
  loadStatus(true);
}
async function kickClient(){await fetch('/api/kick',{method:'POST'});msg('已释放客户端独占会话');loadStatus();}
async function rebootDev(){if(confirm('确定重启 ESP-WLE 调试器吗？')){await fetch('/api/reboot',{method:'POST'});msg('设备正在重启...');}}
async function factoryReset(){if(confirm('确定清空所有 WiFi 与自定义设置恢复出厂吗？')){await fetch('/api/reset',{method:'POST'});msg('已恢复出厂并重启...');}}
function uploadOta(){
  const f=document.getElementById('otaFile').files[0];
  if(!f){msg('请先选择 .bin 固件文件',true);return;}
  if(!f.name.toLowerCase().endsWith('.bin')){msg('仅支持 .bin 固件文件',true);return;}
  const btn=document.getElementById('btnOta'),bar=document.getElementById('otaBar'),tip=document.getElementById('otaMsg');
  btn.disabled=true;bar.style.width='0%';tip.textContent='正在上传 0%...';
  const xhr=new XMLHttpRequest();
  xhr.open('POST','/api/ota',true);
  xhr.upload.onprogress=e=>{if(e.lengthComputable){const p=Math.round(e.loaded*100/e.total);bar.style.width=p+'%';tip.textContent='正在上传 '+p+'% ('+Math.round(e.loaded/1024)+'/'+Math.round(e.total/1024)+' KB)...';}};
  xhr.onload=()=>{
    btn.disabled=false;
    try{
      const r=JSON.parse(xhr.responseText);
      if(xhr.status===200&&r.ok){bar.style.width='100%';bar.style.background='#10b981';tip.textContent=r.msg||'升级成功，设备重启中...';msg('固件升级成功，即将重启');setTimeout(()=>location.reload(),6000);}
      else{bar.style.background='#ef4444';tip.textContent='升级失败: '+(r.error||xhr.status);msg('升级失败',true);}
    }catch(e){tip.textContent='响应异常: HTTP '+xhr.status;msg('升级失败',true);}
  };
  xhr.onerror=()=>{btn.disabled=false;bar.style.background='#ef4444';tip.textContent='网络中断，上传失败';msg('上传失败',true);};
  const fd=new FormData();fd.append('firmware',f,f.name);xhr.send(fd);
}
loadStatus(true);setInterval(()=>loadStatus(false),3000);
</script>
</body>
</html>
)rawliteral";

static String jsonEscape(const char* s) {
    String out;
    while (s && *s) {
        char c = *s++;
        if (c == '"' || c == '\\') out += '\\';
        out += c;
    }
    return out;
}

static void handleRoot() {
    s_server.send_P(200, "text/html; charset=utf-8", INDEX_HTML);
}

static void handleCaptiveRedirect() {
    s_server.sendHeader("Location", String("http://") + wifiGetActiveIP() + "/", true);
    s_server.send(302, "text/plain", "");
}

static void handleApiStatus() {
    bool apMode = (wifiGetState() == NET_STATE_AP_PROVISION);
    String json = "{";
    json += "\"device_name\":\"" + jsonEscape(g_config.device_name) + "\",";
    json += "\"wifi_ssid\":\"" + jsonEscape(g_config.wifi_ssid) + "\",";
    json += "\"ip\":\"" + wifiGetActiveIP() + "\",";
    json += "\"mac\":\"" + configGetFullMac() + "\",";
    json += "\"ap_mode\":" + String(apMode ? "true" : "false") + ",";
    json += "\"rssi\":" + String((int)wifiGetRSSI()) + ",";
    json += "\"use_static\":" + String(g_config.use_static_ip ? "true" : "false") + ",";
    json += "\"sip\":\"" + jsonEscape(g_config.static_ip) + "\",";
    json += "\"sgw\":\"" + jsonEscape(g_config.static_gw) + "\",";
    json += "\"smk\":\"" + jsonEscape(g_config.static_mask) + "\",";
    json += "\"led_mode\":" + String(g_config.led_mode) + ",";
    json += "\"led_pin\":" + String(g_config.led_custom_pin) + ",";
    json += "\"uart_baud\":" + String(sessionGetCurrentBaud()) + ",";
    json += "\"pin_swclk\":" + String(g_config.pin_swclk) + ",";
    json += "\"pin_swdio\":" + String(g_config.pin_swdio) + ",";
    json += "\"pin_nrst\":" + String(g_config.pin_nrst) + ",";
    json += "\"pin_tx\":" + String(g_config.pin_uart_tx) + ",";
    json += "\"pin_rx\":" + String(g_config.pin_uart_rx) + ",";
    json += "\"client_busy\":" + String(sessionIsBusy() ? "true" : "false") + ",";
    json += "\"owner_host\":\"" + jsonEscape(sessionGetOwnerName()) + "\",";
    json += "\"dap_cmds\":" + String((unsigned long)dapGetTotalCmdCount()) + ",";
    json += "\"uart_rx\":" + String((unsigned long)sessionGetUartRxTotal()) + ",";
    json += "\"uart_tx\":" + String((unsigned long)sessionGetUartTxTotal()) + ",";
    json += "\"fw\":\"" + String(WLE_FW_VERSION) + "\",";
    json += "\"free_ota\":" + String((unsigned long)ESP.getFreeSketchSpace()) + ",";
    json += "\"free_heap\":" + String((unsigned long)ESP.getFreeHeap());
    json += "}";
    s_server.send(200, "application/json; charset=utf-8", json);
}

static void handleApiScan() {
    WiFi.scanDelete();
    int n = WiFi.scanNetworks();
    if (n < 0) n = 0;
    String json = "[";
    for (int i = 0; i < n; ++i) {
        if (i > 0) json += ",";
        json += "{\"ssid\":\"" + jsonEscape(WiFi.SSID(i).c_str()) + "\",";
        json += "\"rssi\":" + String(WiFi.RSSI(i)) + ",";
        json += "\"open\":" + String(WiFi.encryptionType(i) == ENC_TYPE_NONE ? "true" : "false") + "}";
    }
    json += "]";
    WiFi.scanDelete();
    s_server.send(200, "application/json; charset=utf-8", json);
}

static void handleApiSaveWifi() {
    if (s_server.hasArg("ssid")) {
        strncpy(g_config.wifi_ssid, s_server.arg("ssid").c_str(), sizeof(g_config.wifi_ssid) - 1);
        g_config.wifi_ssid[sizeof(g_config.wifi_ssid) - 1] = '\0';
    }
    if (s_server.hasArg("pass")) {
        strncpy(g_config.wifi_pass, s_server.arg("pass").c_str(), sizeof(g_config.wifi_pass) - 1);
        g_config.wifi_pass[sizeof(g_config.wifi_pass) - 1] = '\0';
    }
    g_config.use_static_ip = (s_server.arg("static_en") == "1");
    if (s_server.hasArg("sip")) {
        strncpy(g_config.static_ip, s_server.arg("sip").c_str(), sizeof(g_config.static_ip) - 1);
        g_config.static_ip[sizeof(g_config.static_ip) - 1] = '\0';
    }
    if (s_server.hasArg("sgw")) {
        strncpy(g_config.static_gw, s_server.arg("sgw").c_str(), sizeof(g_config.static_gw) - 1);
        g_config.static_gw[sizeof(g_config.static_gw) - 1] = '\0';
    }
    if (s_server.hasArg("smk")) {
        strncpy(g_config.static_mask, s_server.arg("smk").c_str(), sizeof(g_config.static_mask) - 1);
        g_config.static_mask[sizeof(g_config.static_mask) - 1] = '\0';
    }

    configSave();
    s_server.send(200, "application/json", "{\"ok\":true}");
    delay(150);
    wifiTriggerReconnect();
}

static void handleApiSaveDevice() {
    bool wasSwapped = configUartSwapped();

    if (s_server.hasArg("name") && s_server.arg("name").length() > 0) {
        strncpy(g_config.device_name, s_server.arg("name").c_str(), sizeof(g_config.device_name) - 1);
        g_config.device_name[sizeof(g_config.device_name) - 1] = '\0';
    }
    if (s_server.hasArg("led_mode")) g_config.led_mode = (uint8_t)s_server.arg("led_mode").toInt();
    if (s_server.hasArg("led_pin"))  g_config.led_custom_pin = (uint8_t)s_server.arg("led_pin").toInt();
    if (s_server.hasArg("baud")) {
        uint32_t b = (uint32_t)s_server.arg("baud").toInt();
        if (b >= 300 && b <= 4000000) {
            g_config.uart_baud = b;
            sessionApplyUartConfig(b, 8, 0, 1);
        }
    }
    if (s_server.hasArg("p_clk")) g_config.pin_swclk = (uint8_t)s_server.arg("p_clk").toInt();
    if (s_server.hasArg("p_dio")) g_config.pin_swdio = (uint8_t)s_server.arg("p_dio").toInt();
    if (s_server.hasArg("p_rst")) {
        String v = s_server.arg("p_rst");
        v.trim();
        g_config.pin_nrst = (v.length() == 0) ? WLE_PIN_NONE : (uint8_t)v.toInt();
    }
    if (s_server.hasArg("p_tx"))  g_config.pin_uart_tx = (uint8_t)s_server.arg("p_tx").toInt();
    if (s_server.hasArg("p_rx"))  g_config.pin_uart_rx = (uint8_t)s_server.arg("p_rx").toInt();

    configSanitize();
    configSave();

    bool nowSwapped = configUartSwapped();
    if (wasSwapped != nowSwapped) {
        // UART0 pins changed: re-init UART0 (Serial.begin resets swap; init re-applies it)
        sessionUartInit();
    }
    dapReinitPins();

    s_server.send(200, "application/json", "{\"ok\":true}");
}

static void handleApOtaUpload() {
    HTTPUpload& upload = s_server.upload();
    if (upload.status == UPLOAD_FILE_START) {
        s_apOtaOk = false;
        s_apOtaErr = "";
        uint32_t freeSp = ESP.getFreeSketchSpace();
        uint32_t maxSpace = (freeSp > 0x1000) ? ((freeSp - 0x1000) & 0xFFFFF000UL) : 0;
        if (maxSpace < 65536UL) {
            s_apOtaErr = "可用 OTA 空间不足（512KB 模块不支持无线升级）";
            return;
        }
        Update.clearError();
        if (!Update.begin(maxSpace, U_FLASH)) {
            s_apOtaErr = Update.getErrorString();
        }
    } else if (upload.status == UPLOAD_FILE_WRITE) {
        if (!s_apOtaErr.isEmpty()) return;
        if (upload.totalSize == 0 && upload.currentSize > 0 && upload.buf[0] != 0xE9) {
            s_apOtaErr = "无效固件文件（需上传 ESP8266 .bin）";
            Update.end(false);
            return;
        }
        if (Update.write(upload.buf, upload.currentSize) != upload.currentSize) {
            s_apOtaErr = Update.getErrorString();
            Update.end(false);
        }
        yield();
    } else if (upload.status == UPLOAD_FILE_END) {
        if (s_apOtaErr.isEmpty()) {
            if (Update.end(true)) {
                s_apOtaOk = true;
            } else {
                s_apOtaErr = Update.getErrorString();
            }
        }
    } else if (upload.status == UPLOAD_FILE_ABORTED) {
        Update.end(false);
        s_apOtaErr = "上传已中断";
    }
}

static void handleApOtaDone() {
    if (s_apOtaOk) {
        s_server.send(200, "application/json; charset=utf-8",
                      "{\"ok\":true,\"msg\":\"固件更新成功，设备即将重启...\"}");
        delay(250);
        ESP.restart();
    } else {
        String err = s_apOtaErr.isEmpty() ? String("未知错误") : s_apOtaErr;
        s_server.send(400, "application/json; charset=utf-8",
                      "{\"ok\":false,\"error\":\"" + jsonEscape(err.c_str()) + "\"}");
    }
}

void webPortalInit() {
    s_server.on("/", HTTP_GET, handleRoot);
    s_server.on("/api/status", HTTP_GET, handleApiStatus);
    s_server.on("/api/scan", HTTP_GET, handleApiScan);
    s_server.on("/api/save_wifi", HTTP_POST, handleApiSaveWifi);
    s_server.on("/api/save_device", HTTP_POST, handleApiSaveDevice);
    s_server.on("/api/ota", HTTP_POST, handleApOtaDone, handleApOtaUpload);
    s_server.on("/api/kick", HTTP_POST, []() {
        sessionForceRelease();
        s_server.send(200, "application/json", "{\"ok\":true}");
    });
    s_server.on("/api/reboot", HTTP_POST, []() {
        s_server.send(200, "application/json", "{\"ok\":true}");
        delay(200);
        ESP.restart();
    });
    s_server.on("/api/reset", HTTP_POST, []() {
        configResetFactory();
        s_server.send(200, "application/json", "{\"ok\":true}");
        delay(200);
        ESP.restart();
    });

    // Captive Portal endpoints for Android, iOS/macOS, Windows NCSI
    s_server.on("/generate_204", HTTP_GET, handleCaptiveRedirect);
    s_server.on("/gen_204", HTTP_GET, handleCaptiveRedirect);
    s_server.on("/hotspot-detect.html", HTTP_GET, handleCaptiveRedirect);
    s_server.on("/ncsi.txt", HTTP_GET, handleCaptiveRedirect);
    s_server.on("/connecttest.txt", HTTP_GET, handleCaptiveRedirect);
    s_server.on("/redirect", HTTP_GET, handleCaptiveRedirect);
    s_server.onNotFound(handleRoot);
}

void webPortalStart() {
    if (s_portalStarted) return;
    s_server.begin();
    s_portalStarted = true;
}

void webPortalStop() {
    if (!s_portalStarted) return;
    s_server.stop();
    s_portalStarted = false;
}

void webPortalLoop() {
    if (s_portalStarted) s_server.handleClient();
}

// ============================================================================
// Lightweight STA-mode HTTP Admin Portal (multiplexed onto TCP :3240)
// Runs with zero extra lwIP listen PCBs while connected to a router so users
// can change WiFi, rename the device, or re-enter AP provisioning anytime.
// ============================================================================
static String htmlEscape(const char* s) {
    String out;
    while (s && *s) {
        char c = *s++;
        if (c == '&')      out += F("&amp;");
        else if (c == '<') out += F("&lt;");
        else if (c == '>') out += F("&gt;");
        else if (c == '"') out += F("&quot;");
        else               out += c;
    }
    return out;
}

static int hexVal(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static String urlDecode(const String& in) {
    String out;
    out.reserve(in.length());
    for (size_t i = 0; i < in.length(); ++i) {
        char c = in[i];
        if (c == '+') {
            out += ' ';
        } else if (c == '%' && i + 2 < in.length()) {
            int hi = hexVal(in[i + 1]);
            int lo = hexVal(in[i + 2]);
            if (hi >= 0 && lo >= 0) {
                out += (char)((hi << 4) | lo);
                i += 2;
            } else {
                out += c;
            }
        } else {
            out += c;
        }
    }
    return out;
}

static bool extractFormArg(const String& body, const char* key, String& outVal) {
    String prefix = String(key) + "=";
    int pos = 0;
    while (pos <= (int)body.length()) {
        int amp = body.indexOf('&', pos);
        int end = (amp < 0) ? (int)body.length() : amp;
        String pair = body.substring(pos, end);
        if (pair.startsWith(prefix)) {
            outVal = urlDecode(pair.substring(prefix.length()));
            return true;
        }
        if (amp < 0) break;
        pos = amp + 1;
    }
    return false;
}

static void sendStaHttpResp(WiFiClient& client, const char* statusLine,
                            const char* contentType, const String& body,
                            const char* extraHeader = nullptr) {
    String hdr;
    hdr.reserve(160);
    hdr += F("HTTP/1.1 ");
    hdr += statusLine;
    hdr += F("\r\nContent-Type: ");
    hdr += contentType;
    if (extraHeader && extraHeader[0]) {
        hdr += F("\r\n");
        hdr += extraHeader;
    }
    hdr += F("\r\nContent-Length: ");
    hdr += String(body.length());
    hdr += F("\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n");
    client.write((const uint8_t*)hdr.c_str(), hdr.length());
    if (body.length() > 0) {
        client.write((const uint8_t*)body.c_str(), body.length());
    }
}

static String staMsgPage(const String& title, const String& text, bool autoHome) {
    String h;
    h.reserve(640);
    h += F("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
           "<meta name='viewport' content='width=device-width,initial-scale=1'>");
    if (autoHome) h += F("<meta http-equiv='refresh' content='1;url=/'>");
    h += F("<title>");
    h += htmlEscape(title.c_str());
    h += F("</title><style>body{background:#0f172a;color:#f8fafc;"
           "font-family:sans-serif;padding:28px;max-width:480px;margin:0 auto}"
           ".c{background:#1e293b;border:1px solid #334155;border-radius:12px;padding:20px}"
           "a{color:#60a5fa}</style></head><body><div class='c'><h3>");
    h += htmlEscape(title.c_str());
    h += F("</h3><p>");
    h += text;
    h += F("</p><p style='margin-top:14px'><a href='/'>返回管理后台</a></p></div></body></html>");
    return h;
}

static String buildStaHomePage() {
    String h;
    h.reserve(2400);
    h += F("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
           "<meta name='viewport' content='width=device-width,initial-scale=1'>"
           "<title>ESP-WLE-Debug 轻量后台</title>"
           "<style>"
           "body{background:#0f172a;color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Microsoft YaHei',sans-serif;padding:16px;max-width:520px;margin:0 auto;line-height:1.45}"
           ".c{background:#1e293b;border:1px solid #334155;border-radius:12px;padding:15px;margin-bottom:13px}"
           "h2{margin:0 0 8px;font-size:1.12rem}h3{margin:0 0 10px;font-size:0.96rem;color:#e2e8f0}"
           ".kv{font-size:0.86rem;color:#cbd5e1;display:grid;grid-template-columns:88px 1fr;gap:4px 8px}"
           ".k{color:#94a3b8}label{display:block;font-size:0.82rem;color:#94a3b8;margin:8px 0 4px}"
           "input{width:100%;box-sizing:border-box;padding:8px 10px;background:#0f172a;border:1px solid #334155;border-radius:8px;color:#fff;font-size:0.92rem}"
           "button{margin-top:10px;padding:8px 14px;border:none;border-radius:8px;font-weight:600;cursor:pointer;font-size:0.88rem}"
           ".p{background:#3b82f6;color:#fff}.s{background:#334155;color:#f1f5f9}.w{background:#d97706;color:#fff}.d{background:#b91c1c;color:#fff}"
           ".row{display:flex;flex-wrap:wrap;gap:8px}.row form{margin:0}"
           ".tip{font-size:0.78rem;color:#94a3b8;margin-top:8px}"
           "</style></head><body>"
           "<div class='c'><h2>ESP-WLE-Debug 轻量后台 <span style='font-size:.78rem;color:#10b981'>STA 在线</span></h2><div class='kv'>");
    h += F("<span class='k'>设备名称</span><span>"); h += htmlEscape(g_config.device_name);
    h += F("</span><span class='k'>当前 IP</span><span>"); h += wifiGetActiveIP();
    h += F("</span><span class='k'>当前 WiFi</span><span>"); h += htmlEscape(g_config.wifi_ssid);
    h += F(" ("); h += String((int)wifiGetRSSI()); h += F(" dBm)</span><span class='k'>MAC 地址</span><span>");
    h += configGetFullMac();
    h += F("</span><span class='k'>客户端状态</span><span>");
    h += sessionIsBusy() ? (String(F("已锁定: ")) + htmlEscape(sessionGetOwnerName())) : String(F("空闲"));
    h += F("</span><span class='k'>固件 / 内存</span><span>");
    h += String(WLE_FW_VERSION); h += F(" / "); h += String((unsigned long)ESP.getFreeHeap()); h += F(" B</span></div>"
           "<div class='tip'>提示：本页复用 :3240 端口，不影响上位机调试与串口透传。</div></div>");

    h += F("<div class='c'><h3>重新配置 WiFi</h3><form method='POST' action='/wifi'>"
           "<label>WiFi 名称 (SSID，仅 2.4GHz)</label><input name='ssid' value='");
    h += htmlEscape(g_config.wifi_ssid);
    h += F("' maxlength='32' required><label>WiFi 密码 (开放网络留空)</label>"
           "<input name='pass' type='password' maxlength='64' placeholder='输入新密码'>"
           "<button class='p' type='submit'>保存并重连新 WiFi</button></form></div>");

    h += F("<div class='c'><h3>设备名称</h3><form method='POST' action='/name'>"
           "<label>名称 (局域网搜索与 AP 热点名)</label><input name='name' value='");
    h += htmlEscape(g_config.device_name);
    h += F("' maxlength='30' required><button class='s' type='submit'>保存名称</button></form></div>");

    uint32_t freeSp = ESP.getFreeSketchSpace();
    uint32_t freeKb = (freeSp > 0x1000) ? (((freeSp - 0x1000) & 0xFFFFF000UL) / 1024UL) : 0;
    h += F("<div class='c'><h3>在线升级固件 (.bin OTA)</h3>"
           "<div class='tip' style='margin:0 0 8px'>可用 OTA 空间：");
    h += String(freeKb);
    h += F(" KB。ESP-01/01S 选 firmware-esp01_1m.bin，ESP-12E 选 firmware-esp12e.bin。</div>"
           "<input id='of' type='file' accept='.bin'>"
           "<div style='height:8px;background:#0f172a;border-radius:99px;overflow:hidden;border:1px solid #334155;margin-top:8px'>"
           "<div id='ob' style='height:100%;width:0%;background:#3b82f6'></div></div>"
           "<div id='om' class='tip'>升级期间请勿断电，完成后自动重启。</div>"
           "<button class='p' id='obtn' type='button' onclick='upOta()'>上传并升级</button></div>");

    h += F("<div class='c'><h3>快捷操作</h3><div class='row'>"
           "<form method='POST' action='/ap'><button class='w' type='submit'>进入 AP 配网模式 (192.168.4.1)</button></form>"
           "<form method='POST' action='/kick'><button class='s' type='submit'>释放客户端占用</button></form>"
           "<form method='POST' action='/reboot'><button class='s' type='submit'>重启设备</button></form>"
           "<form method='POST' action='/reset' onsubmit=\"return confirm('确定清空 WiFi 与配置并恢复出厂？');\">"
           "<button class='d' type='submit'>恢复出厂设置</button></form></div></div>"
           "<script>function upOta(){var f=document.getElementById('of').files[0];if(!f){alert('请选择 .bin 文件');return;}"
           "var b=document.getElementById('obtn'),r=document.getElementById('ob'),m=document.getElementById('om');"
           "b.disabled=true;r.style.width='0%';r.style.background='#3b82f6';m.textContent='准备上传...';"
           "var x=new XMLHttpRequest();x.open('POST','/ota',true);x.setRequestHeader('Content-Type','application/octet-stream');"
           "x.upload.onprogress=function(e){if(e.lengthComputable){var p=Math.round(e.loaded*100/e.total);r.style.width=p+'%';m.textContent='正在上传 '+p+'%...';}};"
           "x.onload=function(){b.disabled=false;try{var d=JSON.parse(x.responseText);"
           "if(x.status===200&&d.ok){r.style.width='100%';r.style.background='#10b981';m.textContent=d.msg||'升级成功，重启中...';setTimeout(function(){location.reload();},6000);}"
           "else{r.style.background='#ef4444';m.textContent='失败: '+(d.error||x.status);}}"
           "catch(e){r.style.background='#ef4444';m.textContent='响应异常 HTTP '+x.status;}};"
           "x.onerror=function(){b.disabled=false;r.style.background='#ef4444';m.textContent='网络中断，升级失败';};"
           "x.send(f);}</script></body></html>");
    return h;
}

static void handleStaOtaUpload(WiFiClient& client, uint8_t* buf, size_t hdrEnd,
                               size_t totalBuffered, size_t bufCap, uint32_t contentLen) {
    uint32_t freeSp = ESP.getFreeSketchSpace();
    uint32_t freeSpace = (freeSp > 0x1000) ? ((freeSp - 0x1000) & 0xFFFFF000UL) : 0;
    if (contentLen < 4096UL) {
        sendStaHttpResp(client, "400 Bad Request", "application/json; charset=utf-8",
                        F("{\"ok\":false,\"error\":\"固件文件过小或无效\"}"));
        client.flush();
        return;
    }
    if (freeSpace < 65536UL || contentLen > freeSpace) {
        String err = String(F("{\"ok\":false,\"error\":\"可用 OTA 空间不足 (需要 ")) +
                     String(contentLen / 1024UL) + F(" KB, 可用 ") +
                     String(freeSpace / 1024UL) + F(" KB)\"}");
        sendStaHttpResp(client, "400 Bad Request", "application/json; charset=utf-8", err);
        client.flush();
        return;
    }

    size_t preLen = (totalBuffered > hdrEnd) ? (totalBuffered - hdrEnd) : 0;
    if (preLen > 0) {
        memmove(buf, buf + hdrEnd, preLen);
    }

    // Ensure at least the first byte is available to verify the ESP8266 0xE9 magic.
    uint32_t lastActivityMs = millis();
    while (preLen == 0 && (millis() - lastActivityMs < 3000UL)) {
        int av = client.available();
        if (av > 0) {
            int n = client.read(buf, av < (int)bufCap ? av : (int)bufCap);
            if (n > 0) {
                preLen = (size_t)n;
                lastActivityMs = millis();
                break;
            }
        }
        if (!client.connected()) break;
        yield();
    }

    if (preLen == 0 || buf[0] != 0xE9) {
        sendStaHttpResp(client, "400 Bad Request", "application/json; charset=utf-8",
                        F("{\"ok\":false,\"error\":\"无效固件文件（需上传 ESP8266 .bin）\"}"));
        client.flush();
        return;
    }

    Update.clearError();
    if (!Update.begin(contentLen, U_FLASH)) {
        String err = String(F("{\"ok\":false,\"error\":\"")) +
                     jsonEscape(Update.getErrorString().c_str()) + F("\"}");
        sendStaHttpResp(client, "500 Internal Server Error", "application/json; charset=utf-8", err);
        client.flush();
        return;
    }

    uint32_t written = 0;
    if (Update.write(buf, preLen) != preLen) {
        String err = String(F("{\"ok\":false,\"error\":\"")) +
                     jsonEscape(Update.getErrorString().c_str()) + F("\"}");
        Update.end(false);
        sendStaHttpResp(client, "500 Internal Server Error", "application/json; charset=utf-8", err);
        client.flush();
        return;
    }
    written += (uint32_t)preLen;
    yield();

    lastActivityMs = millis();
    while (written < contentLen) {
        uint32_t remain = contentLen - written;
        int av = client.available();
        if (av > 0) {
            size_t toRead = (size_t)av;
            if (toRead > bufCap) toRead = bufCap;
            if (toRead > remain) toRead = (size_t)remain;
            int n = client.read(buf, toRead);
            if (n > 0) {
                if (Update.write(buf, (size_t)n) != (size_t)n) {
                    String err = String(F("{\"ok\":false,\"error\":\"")) +
                                 jsonEscape(Update.getErrorString().c_str()) + F("\"}");
                    Update.end(false);
                    sendStaHttpResp(client, "500 Internal Server Error", "application/json; charset=utf-8", err);
                    client.flush();
                    return;
                }
                written += (uint32_t)n;
                lastActivityMs = millis();
                yield();
                continue;
            }
        }
        if (!client.connected() && client.available() <= 0) break;
        if (millis() - lastActivityMs > 15000UL) break;
        yield();
    }

    if (written == contentLen && Update.end(false)) {
        sendStaHttpResp(client, "200 OK", "application/json; charset=utf-8",
                        F("{\"ok\":true,\"msg\":\"固件升级成功，设备即将重启...\"}"));
        client.flush();
        client.stop();
        delay(250);
        ESP.restart();
        return;
    }

    String errMsg = (written < contentLen) ? String("上传超时或连接中断") : Update.getErrorString();
    Update.end(false);
    String err = String(F("{\"ok\":false,\"error\":\"")) + jsonEscape(errMsg.c_str()) + F("\"}");
    sendStaHttpResp(client, "500 Internal Server Error", "application/json; charset=utf-8", err);
    client.flush();
}

void webPortalHandleStaHttp(WiFiClient& client, uint8_t* buf, size_t initialLen, size_t bufCap) {
    if (bufCap < 16) return;
    size_t len = (initialLen < bufCap - 1) ? initialLen : (bufCap - 1);
    buf[len] = '\0';

    int hdrEnd = -1;
    uint32_t contentLen = 0;
    uint32_t startMs = millis();

    // Phase 1: read HTTP headers only (do not cap Content-Length yet so /ota can stream)
    while (millis() - startMs < 200UL) {
        char* sep = strstr((char*)buf, "\r\n\r\n");
        if (sep) {
            hdrEnd = (int)(sep - (char*)buf) + 4;
            const char* cl = strstr((char*)buf, "Content-Length:");
            if (!cl) cl = strstr((char*)buf, "content-length:");
            if (cl && cl < sep) {
                long parsed = strtol(cl + 15, nullptr, 10);
                contentLen = (parsed > 0) ? (uint32_t)parsed : 0;
            }
            break;
        }
        int av = client.available();
        if (av > 0 && len < bufCap - 1) {
            int space = (int)(bufCap - 1 - len);
            int n = client.read(buf + len, av < space ? av : space);
            if (n > 0) {
                len += (size_t)n;
                buf[len] = '\0';
                continue;
            }
        }
        if (!client.connected()) break;
        yield();
    }

    String reqLine;
    char* nl = strstr((char*)buf, "\r\n");
    if (nl) {
        *nl = '\0';
        reqLine = String((const char*)buf);
        *nl = '\r';
    } else {
        reqLine = String((const char*)buf);
    }

    int sp1 = reqLine.indexOf(' ');
    int sp2 = (sp1 >= 0) ? reqLine.indexOf(' ', sp1 + 1) : -1;
    String method = (sp1 > 0) ? reqLine.substring(0, sp1) : String("GET");
    String path = (sp1 >= 0 && sp2 > sp1) ? reqLine.substring(sp1 + 1, sp2) : String("/");
    int q = path.indexOf('?');
    if (q >= 0) path = path.substring(0, q);

    // Streaming OTA upload handler (never buffers whole .bin in RAM)
    if (method == "POST" && path == "/ota") {
        if (hdrEnd < 0) {
            sendStaHttpResp(client, "400 Bad Request", "application/json; charset=utf-8",
                            F("{\"ok\":false,\"error\":\"请求头不完整\"}"));
            client.flush();
            return;
        }
        handleStaOtaUpload(client, buf, (size_t)hdrEnd, len, bufCap, contentLen);
        return;
    }

    // Phase 2: read remaining body for small form POSTs (capped at 512 B)
    if (hdrEnd > 0 && contentLen > 0) {
        uint32_t formCap = (contentLen > 512U) ? 512U : contentLen;
        uint32_t bodyStartMs = millis();
        while ((int)len < hdrEnd + (int)formCap && len < bufCap - 1 && (millis() - bodyStartMs < 180UL)) {
            int av = client.available();
            if (av > 0) {
                int space = (int)(bufCap - 1 - len);
                int n = client.read(buf + len, av < space ? av : space);
                if (n > 0) {
                    len += (size_t)n;
                    buf[len] = '\0';
                    continue;
                }
            }
            if (!client.connected()) break;
            yield();
        }
    }

    String body;
    if (hdrEnd > 0 && (int)len > hdrEnd) {
        body = String((const char*)(buf + hdrEnd));
    }

    if (method == "GET" && path == "/favicon.ico") {
        client.print(F("HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n"));
        client.flush();
        return;
    }

    if (method == "POST" && path == "/wifi") {
        String ssid, pass;
        if (extractFormArg(body, "ssid", ssid)) {
            ssid.trim();
            strncpy(g_config.wifi_ssid, ssid.c_str(), sizeof(g_config.wifi_ssid) - 1);
            g_config.wifi_ssid[sizeof(g_config.wifi_ssid) - 1] = '\0';
        }
        if (extractFormArg(body, "pass", pass)) {
            strncpy(g_config.wifi_pass, pass.c_str(), sizeof(g_config.wifi_pass) - 1);
            g_config.wifi_pass[sizeof(g_config.wifi_pass) - 1] = '\0';
        }
        configSave();
        String msg = String(F("已保存新 WiFi：<b>")) + htmlEscape(g_config.wifi_ssid) +
                     F("</b>，正在尝试连接（20 秒连不上将自动开启 AP 配网热点 192.168.4.1）。");
        sendStaHttpResp(client, "200 OK", "text/html; charset=utf-8", staMsgPage("正在重连 WiFi", msg, false));
        client.flush();
        client.stop();
        delay(80);
        wifiTriggerReconnect();
        return;
    }

    if (method == "POST" && path == "/name") {
        String name;
        if (extractFormArg(body, "name", name)) {
            name.trim();
            if (name.length() > 0) {
                strncpy(g_config.device_name, name.c_str(), sizeof(g_config.device_name) - 1);
                g_config.device_name[sizeof(g_config.device_name) - 1] = '\0';
                configSanitize();
                configSave();
            }
        }
        sendStaHttpResp(client, "200 OK", "text/html; charset=utf-8",
                        staMsgPage("已保存", F("设备名称已更新，正在返回..."), true));
        client.flush();
        return;
    }

    if (method == "POST" && path == "/ap") {
        String msg = String(F("设备正在切换到 AP 配网模式。请连接无密码热点 <b>")) +
                     htmlEscape(g_config.device_name) +
                     F("</b>，然后浏览器打开 <b>http://192.168.4.1</b> 进行完整配网。");
        sendStaHttpResp(client, "200 OK", "text/html; charset=utf-8",
                        staMsgPage("已进入 AP 配网模式", msg, false));
        client.flush();
        client.stop();
        delay(80);
        wifiEnterApProvisioning();
        return;
    }

    if (method == "POST" && path == "/kick") {
        sessionForceRelease();
        sendStaHttpResp(client, "303 See Other", "text/plain; charset=utf-8", "", "Location: /");
        client.flush();
        return;
    }

    if (method == "POST" && path == "/reboot") {
        sendStaHttpResp(client, "200 OK", "text/html; charset=utf-8",
                        staMsgPage("正在重启", F("设备正在重启，请稍候重新刷新页面。"), false));
        client.flush();
        client.stop();
        delay(150);
        ESP.restart();
        return;
    }

    if (method == "POST" && path == "/reset") {
        configResetFactory();
        sendStaHttpResp(client, "200 OK", "text/html; charset=utf-8",
                        staMsgPage("已恢复出厂", F("配置已清空并正在重启，20 秒后将发射无密码配网热点。"), false));
        client.flush();
        client.stop();
        delay(150);
        ESP.restart();
        return;
    }

    if (method == "HEAD") {
        client.print(F("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n"));
        client.flush();
        return;
    }

    sendStaHttpResp(client, "200 OK", "text/html; charset=utf-8", buildStaHomePage());
    client.flush();
}