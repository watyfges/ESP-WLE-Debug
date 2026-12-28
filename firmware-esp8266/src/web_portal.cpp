#include "web_portal.h"
#include "config_store.h"
#include "led_wifi_manager.h"
#include "tcp_server_session.h"
#include "swd_dap_engine.h"
#include <ESP8266WebServer.h>
#include <ESP8266WiFi.h>

static ESP8266WebServer s_server(80);
static bool s_portalStarted = false;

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
      连上路由器后 HTTP 管理页会自动让位给调试端口 3240 / 3241（ESP8266 lwIP 只有 2 个监听槽）；需要重新配网时，让设备连不上原 WiFi（或恢复出厂）等待 20 秒即回到本热点。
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

void webPortalInit() {
    s_server.on("/", HTTP_GET, handleRoot);
    s_server.on("/api/status", HTTP_GET, handleApiStatus);
    s_server.on("/api/scan", HTTP_GET, handleApiScan);
    s_server.on("/api/save_wifi", HTTP_POST, handleApiSaveWifi);
    s_server.on("/api/save_device", HTTP_POST, handleApiSaveDevice);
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