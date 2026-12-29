#include "tcp_server_session.h"
#include "config_store.h"
#include "led_wifi_manager.h"
#include "swd_dap_engine.h"
#include "web_portal.h"
#include "wle_protocol.h"

#include <ESP8266WiFi.h>
#include <WiFiUdp.h>

// ============================================================================
// ESP8266 single-core cooperative servers:
//   - UDP :32400  discovery responder
//   - TCP :3241   exclusive session arbiter + hardware UART0 bridge
//   - TCP :3240   low-latency CMSIS-DAP / SWD server
// All socket I/O is non-blocking and polled from loop(); no FreeRTOS tasks.
// ============================================================================

// Sized for WLE_DAP_MAX_PACKET (1024) + 4-byte WLE frame header + margin
#define WLE_DAP_BUF_SIZE       (4 + WLE_DAP_MAX_PACKET + 32)
// Client chunks UART data at 1024 bytes per frame (pc-client network.py)
#define WLE_UART_MAX_PAYLOAD   1024
#define WLE_UART_NET_BUF       (3 + WLE_UART_MAX_PAYLOAD + 32)

static WiFiServer s_dapServer(WLE_DAP_TCP_PORT);
static WiFiServer s_uartServer(WLE_UART_TCP_PORT);
static WiFiUDP    s_udp;
static bool       s_serversStarted = false;

static bool       s_sessionBusy = false;
static IPAddress  s_ownerIp;
static uint32_t   s_sessionToken = 0;
static char       s_ownerHost[32] = {0};

static WiFiClient s_dapClient;
static bool       s_dapClientActive = false;
static bool       s_dapClientIsOwner = true;
static bool       s_dapConnFresh = true;
static size_t     s_dapRxFill = 0;

// 0 = idle, 1 = waiting for auth frame, 2 = active UART bridge
static uint8_t    s_uartConnState = 0;
static WiFiClient s_uartClient;
static uint8_t    s_authBuf[3 + sizeof(wle_auth_req_t)];
static size_t     s_authFill = 0;
static uint32_t   s_authStartMs = 0;
static size_t     s_uartNetFill = 0;
static uint32_t   s_lastClientSeenMs = 0;

static uint32_t   s_currentBaud = 115200;
static SerialConfig s_uartCfg = SERIAL_8N1;
static bool       s_uartHwInitialized = false;
static uint64_t   s_uartRxTotal = 0;
static uint64_t   s_uartTxTotal = 0;

static uint8_t    s_dapRxBuf[WLE_DAP_BUF_SIZE];
static uint8_t    s_dapTxBuf[WLE_DAP_BUF_SIZE];
static uint8_t    s_uartNetBuf[WLE_UART_NET_BUF];
static uint8_t    s_uartHwBuf[512];

// ----------------------------------------------------------------------------
// Status getters
// ----------------------------------------------------------------------------
bool sessionIsBusy() {
    return s_sessionBusy;
}

const char* sessionGetOwnerName() {
    return s_sessionBusy ? s_ownerHost : "";
}

uint32_t sessionGetCurrentBaud() {
    return s_currentBaud;
}

uint64_t sessionGetUartRxTotal() {
    return s_uartRxTotal;
}

uint64_t sessionGetUartTxTotal() {
    return s_uartTxTotal;
}

// ----------------------------------------------------------------------------
// Blocking-free send helper (WiFiClient::write loops internally until sent or
// timeout; returns 0 when the peer is gone)
// ----------------------------------------------------------------------------
static bool sendAll(WiFiClient& c, const void* data, size_t len) {
    const uint8_t* p = (const uint8_t*)data;
    size_t sent = 0;
    uint32_t lastProgressMs = millis();
    while (sent < len) {
        size_t n = c.write(p + sent, len - sent);
        if (n > 0) {
            sent += n;
            lastProgressMs = millis();
            continue;
        }
        // Retry briefly when lwIP send buffer is transiently full on large DAP read responses.
        if (!c.connected() || (millis() - lastProgressMs > 500UL)) {
            return false;
        }
        yield();
    }
    return true;
}

static bool sendUartFrame(WiFiClient& c, uint8_t frameType, const void* payload, uint16_t len) {
    uint8_t hdr[3] = { frameType, (uint8_t)(len & 0xFF), (uint8_t)(len >> 8) };
    if (!sendAll(c, hdr, 3)) return false;
    if (len > 0 && payload != nullptr) {
        if (!sendAll(c, payload, len)) return false;
    }
    return true;
}

// ----------------------------------------------------------------------------
// Hardware UART0 <-> target (GPIO1 = U0TXD -> target RX, GPIO3 = U0RXD <- target TX)
// On ESP8266 UART0 is also the flashing/log port, so all debug prints are
// disabled; UART1 is TX-only and cannot carry full-duplex passthrough.
// ----------------------------------------------------------------------------
static SerialConfig makeSerialConfig(uint8_t dataBits, uint8_t parity, uint8_t stopBits) {
    uint8_t p = (parity > 2) ? 0 : parity; // 0=None, 1=Odd, 2=Even
    uint8_t s = (stopBits == 2) ? 2 : 1;
    switch (dataBits) {
        case 5:
            if (s == 1) return (p == 0) ? SERIAL_5N1 : (p == 1) ? SERIAL_5O1 : SERIAL_5E1;
            return              (p == 0) ? SERIAL_5N2 : (p == 1) ? SERIAL_5O2 : SERIAL_5E2;
        case 6:
            if (s == 1) return (p == 0) ? SERIAL_6N1 : (p == 1) ? SERIAL_6O1 : SERIAL_6E1;
            return              (p == 0) ? SERIAL_6N2 : (p == 1) ? SERIAL_6O2 : SERIAL_6E2;
        case 7:
            if (s == 1) return (p == 0) ? SERIAL_7N1 : (p == 1) ? SERIAL_7O1 : SERIAL_7E1;
            return              (p == 0) ? SERIAL_7N2 : (p == 1) ? SERIAL_7O2 : SERIAL_7E2;
        default:
            if (s == 1) return (p == 0) ? SERIAL_8N1 : (p == 1) ? SERIAL_8O1 : SERIAL_8E1;
            return              (p == 0) ? SERIAL_8N2 : (p == 1) ? SERIAL_8O2 : SERIAL_8E2;
    }
}

static void uartHwBegin(uint32_t baud, SerialConfig cfg) {
    // Serial.begin() calls end() internally and resets UART0 pin swap, so the
    // optional swap to GPIO15(TX)/GPIO13(RX) must be re-applied after begin().
    Serial.begin(baud, cfg, SERIAL_FULL);
    if (configUartSwapped()) Serial.swap();
    s_uartCfg = cfg;
}

void sessionUartInit() {
    s_currentBaud = g_config.uart_baud ? g_config.uart_baud : 115200;
    if (s_currentBaud < 300) s_currentBaud = 115200;

    Serial.setDebugOutput(false);
    Serial.setRxBufferSize(1024);
    uartHwBegin(s_currentBaud, SERIAL_8N1);
    s_uartHwInitialized = true;
}

void sessionApplyUartConfig(uint32_t baud, uint8_t data_bits, uint8_t parity, uint8_t stop_bits) {
    if (baud < 300) baud = 115200;
    if (baud > 4000000) baud = 4000000;
    SerialConfig cfg = makeSerialConfig(data_bits, parity, stop_bits);
    if (s_uartHwInitialized && baud == s_currentBaud && cfg == s_uartCfg) return;

    s_currentBaud = baud;
    if (s_uartHwInitialized) {
        uartHwBegin(baud, cfg);
    } else {
        s_uartCfg = cfg;
    }
}

// ----------------------------------------------------------------------------
// Lock / connection helpers
// ----------------------------------------------------------------------------
static void releaseLock() {
    s_sessionBusy  = false;
    s_ownerIp      = IPAddress(0, 0, 0, 0);
    s_sessionToken = 0;
    s_ownerHost[0] = '\0';
}

static void dapCloseClient() {
    // stop() is safe on an empty client; call unconditionally so a socket that
    // has already reached CLOSE_WAIT is still released properly.
    s_dapClient.stop();
    s_dapClientActive = false;
    s_dapClientIsOwner = true;
    s_dapConnFresh = true;
    s_dapRxFill = 0;
}

static void uartCloseClient() {
    s_uartClient.stop();
    s_uartConnState = 0;
    s_authFill = 0;
    s_uartNetFill = 0;
}

void sessionForceRelease() {
    uartCloseClient();
    dapCloseClient();
    releaseLock();
}

static void sessionCloseByUartPeer() {
    uartCloseClient();
    if (s_dapClientActive) dapCloseClient();
    releaseLock();
}

// ----------------------------------------------------------------------------
// UDP Broadcast Discovery Responder (:32400)
// ----------------------------------------------------------------------------
static void udpPoll() {
    int pktLen = s_udp.parsePacket();
    if (pktLen <= 0) return;

    uint8_t rxBuf[64];
    int n = s_udp.read(rxBuf, sizeof(rxBuf));
    if (n < (int)sizeof(wle_discover_req_t)) return;

    const wle_discover_req_t* req = (const wle_discover_req_t*)rxBuf;
    if (req->magic != WLE_MAGIC_DISCOVER_REQ) return;

    wle_discover_resp_t resp;
    memset(&resp, 0, sizeof(resp));
    resp.magic     = WLE_MAGIC_DISCOVER_RESP;
    resp.proto_ver = WLE_PROTO_VERSION;
    resp.rssi      = wifiGetRSSI();
    resp.led_mode  = g_config.led_mode;
    resp.nonce     = req->nonce;
    resp.dap_port  = WLE_DAP_TCP_PORT;
    resp.uart_port = WLE_UART_TCP_PORT;
    resp.uart_baud = s_currentBaud;
    strncpy(resp.device_name, g_config.device_name, sizeof(resp.device_name) - 1);
    String macStr = configGetFullMac();
    strncpy(resp.mac_str, macStr.c_str(), sizeof(resp.mac_str) - 1);
    strncpy(resp.fw_version, WLE_FW_VERSION, sizeof(resp.fw_version) - 1);
    resp.busy = s_sessionBusy ? 1 : 0;
    strncpy(resp.owner_host, s_ownerHost, sizeof(resp.owner_host) - 1);

    IPAddress rip = s_udp.remoteIP();
    uint16_t  rport = s_udp.remotePort();
    s_udp.beginPacket(rip, rport);
    s_udp.write((const uint8_t*)&resp, sizeof(resp));
    s_udp.endPacket();
}

// ----------------------------------------------------------------------------
// TCP :3240 — CMSIS-DAP server (WLE framed / elaphureLink / raw stream)
// ----------------------------------------------------------------------------
static void dapServerPoll() {
    // Accept pending connections
    while (s_dapServer.hasClient()) {
        WiFiClient nc = s_dapServer.accept();
        if (!nc) break;

        IPAddress rip = nc.remoteIP();
        // 1-to-1 IP authorization for DAP: non-owner IPs may only open a short
        // HTTP admin request (never displace an active DAP/Keil session).
        bool isOwner = !s_sessionBusy || (s_ownerIp == rip);
        if (s_dapClientActive) {
            if (isOwner) {
                dapCloseClient();
            } else {
                nc.stop();
                continue;
            }
        }
        s_dapClient = nc;
        s_dapClient.setNoDelay(true);
        s_dapClientActive = true;
        s_dapClientIsOwner = isOwner;
        s_dapConnFresh = true;
        s_dapRxFill = 0;
    }

    if (!s_dapClientActive) return;
    if (!s_dapClient.connected() && s_dapClient.available() == 0) {
        dapCloseClient();
        return;
    }

    // Pull available bytes (bounded by buffer size)
    while (s_dapRxFill < sizeof(s_dapRxBuf)) {
        int av = s_dapClient.available();
        if (av <= 0) break;
        int space = (int)(sizeof(s_dapRxBuf) - s_dapRxFill);
        int n = s_dapClient.read(s_dapRxBuf + s_dapRxFill, av < space ? av : space);
        if (n <= 0) break;
        s_dapRxFill += (size_t)n;
    }

    size_t offset = 0;
    bool closeConn = false;

    while (s_dapRxFill - offset > 0 && !closeConn) {
        const uint8_t* p = s_dapRxBuf + offset;
        size_t avail = s_dapRxFill - offset;

        // Case 0: Lightweight STA HTTP Admin Portal multiplexed onto :3240
        if (s_dapConnFresh && offset == 0) {
            if (avail < 5 && (p[0] == 'G' || p[0] == 'P' || p[0] == 'H')) {
                break; // wait for HTTP method verb
            }
            if ((avail >= 4 && memcmp(p, "GET ", 4) == 0) ||
                (avail >= 5 && (memcmp(p, "POST ", 5) == 0 || memcmp(p, "HEAD ", 5) == 0))) {
                webPortalHandleStaHttp(s_dapClient, s_dapRxBuf, s_dapRxFill, sizeof(s_dapRxBuf));
                dapCloseClient();
                return;
            }
            s_dapConnFresh = false;
            if (!s_dapClientIsOwner) {
                // Non-owner attempted DAP traffic: reject immediately
                dapCloseClient();
                return;
            }
        }

        // Case 1: elaphureLink 12-byte Handshake [0x8a, 0x65, 0x6c, 0x70, ...]
        if (avail >= 4 && p[0] == 0x8a && p[1] == 0x65 && p[2] == 0x6c && p[3] == 0x70) {
            if (avail < 12) break; // wait for full handshake
            uint8_t hsResp[12] = {
                0x8a, 0x65, 0x6c, 0x70,
                0x00, 0x00, 0x00, 0x00,
                0x00, 0x00, 0x00, 0x01
            };
            if (!sendAll(s_dapClient, hsResp, 12)) { closeConn = true; break; }
            offset += 12;
            continue;
        }

        // Case 2: WLE Framed DAP Packet [0x57 'W', 0x4C 'L', uint16_le reqLen, payload...]
        if (p[0] == WLE_DAP_FRAME_SYNC0 && (avail == 1 || p[1] == WLE_DAP_FRAME_SYNC1)) {
            if (avail < 4) break;
            uint16_t frameLen = (uint16_t)p[2] | ((uint16_t)p[3] << 8);
            if (frameLen > WLE_DAP_MAX_PACKET) { closeConn = true; break; }
            if (avail < (size_t)4 + frameLen) break;

            size_t consumed = 0;
            size_t respLen = dapProcessCommand(p + 4, frameLen,
                                               s_dapTxBuf + 4, sizeof(s_dapTxBuf) - 4,
                                               &consumed);
            s_dapTxBuf[0] = WLE_DAP_FRAME_SYNC0;
            s_dapTxBuf[1] = WLE_DAP_FRAME_SYNC1;
            s_dapTxBuf[2] = (uint8_t)(respLen & 0xFF);
            s_dapTxBuf[3] = (uint8_t)(respLen >> 8);
            if (!sendAll(s_dapClient, s_dapTxBuf, 4 + respLen)) { closeConn = true; break; }
            offset += 4 + frameLen;
            continue;
        }

        // Case 3: Unframed Raw CMSIS-DAP Stream (elaphureLink compatible)
        size_t consumed = 0;
        size_t respLen = dapProcessCommand(p, avail, s_dapTxBuf, sizeof(s_dapTxBuf), &consumed);
        if (consumed == 0) {
            // Partial packet across TCP segment boundary; wait for next bytes
            break;
        }
        if (respLen > 0) {
            if (!sendAll(s_dapClient, s_dapTxBuf, respLen)) { closeConn = true; break; }
        }
        offset += consumed;
    }

    if (offset > 0) {
        memmove(s_dapRxBuf, s_dapRxBuf + offset, s_dapRxFill - offset);
        s_dapRxFill -= offset;
    }

    if (closeConn) { dapCloseClient(); return; }
    if (!s_dapClient.connected() && s_dapClient.available() == 0) dapCloseClient();
}

// ----------------------------------------------------------------------------
// TCP :3241 — Exclusive Session Arbiter & Hardware UART Bridge
// ----------------------------------------------------------------------------
static void uartAcceptPoll() {
    // Self-heal: a lock must always be backed by an authenticated UART session
    // (state 2). If the state machine is idle while the lock is still held, the
    // owner is gone — release it so the device is not stuck "busy" forever.
    if (s_sessionBusy && s_uartConnState == 0) {
        sessionForceRelease();
    }

    while (s_uartServer.hasClient()) {
        WiFiClient nc = s_uartServer.accept();
        if (!nc) break;
        if (s_uartConnState != 0) {
            // Only one connection may sit in the auth handshake state
            nc.stop();
            continue;
        }
        s_uartClient = nc;
        s_uartClient.setNoDelay(true);
        s_uartConnState = 1;
        s_authFill = 0;
        s_authStartMs = millis();
        break;
    }
}

static void uartAuthPoll() {
    // NOTE: do not use `if (!s_uartClient)` here — WiFiClient::operator bool()
    // aliases connected(), which is false once the peer has sent FIN (CLOSE_WAIT).
    if (!s_uartClient.connected() && s_uartClient.available() == 0) {
        uartCloseClient();
        return;
    }

    const size_t need = sizeof(s_authBuf);
    int av = s_uartClient.available();
    if (av > 0 && s_authFill < need) {
        size_t want = need - s_authFill;
        int n = s_uartClient.read(s_authBuf + s_authFill, ((size_t)av < want) ? av : (int)want);
        if (n > 0) s_authFill += (size_t)n;
    }

    if (s_authFill < need) {
        if (millis() - s_authStartMs > 3000) uartCloseClient();
        return;
    }

    uint8_t  frameType = s_authBuf[0];
    uint16_t payLen = (uint16_t)s_authBuf[1] | ((uint16_t)s_authBuf[2] << 8);
    wle_auth_req_t authReq;
    memcpy(&authReq, s_authBuf + 3, sizeof(authReq));

    if (frameType != WLE_UART_FRAME_AUTH_REQ ||
        payLen != sizeof(wle_auth_req_t) ||
        authReq.magic != WLE_MAGIC_CTRL) {
        uartCloseClient();
        return;
    }

    IPAddress rip = s_uartClient.remoteIP();
    bool granted = false;
    uint32_t assignedToken = 0;

    // Enforce strict 1-Server-to-1-Client exclusive lock
    if (!s_sessionBusy) {
        s_sessionBusy = true;
        s_ownerIp     = rip;
        assignedToken = (uint32_t)ESP.random() | 1U;
        s_sessionToken = assignedToken;
        if (authReq.client_hostname[0]) {
            strncpy(s_ownerHost, authReq.client_hostname, sizeof(s_ownerHost) - 1);
            s_ownerHost[sizeof(s_ownerHost) - 1] = '\0';
        } else {
            snprintf(s_ownerHost, sizeof(s_ownerHost), "%u.%u.%u.%u",
                     (unsigned)rip[0], (unsigned)rip[1], (unsigned)rip[2], (unsigned)rip[3]);
        }
        granted = true;
    }

    wle_auth_resp_t authResp;
    memset(&authResp, 0, sizeof(authResp));
    authResp.magic         = WLE_MAGIC_CTRL;
    authResp.accepted      = granted ? 1 : 0;
    authResp.rssi          = wifiGetRSSI();
    authResp.session_token = assignedToken;
    authResp.current_baud  = s_currentBaud;
    strncpy(authResp.device_name, g_config.device_name, sizeof(authResp.device_name) - 1);
    if (!granted) {
        snprintf(authResp.reject_reason, sizeof(authResp.reject_reason), "Locked by %s", s_ownerHost);
        sendUartFrame(s_uartClient, WLE_UART_FRAME_AUTH_RESP, &authResp, sizeof(authResp));
        uartCloseClient();
        return;
    }

    if (!sendUartFrame(s_uartClient, WLE_UART_FRAME_AUTH_RESP, &authResp, sizeof(authResp))) {
        uartCloseClient();
        releaseLock();
        return;
    }

    // Clear stale UART RX bytes accumulated before the session connected
    while (Serial.available() > 0) (void)Serial.read();

    s_uartConnState = 2;
    s_uartNetFill = 0;
    s_lastClientSeenMs = millis();
}

static void uartActivePoll() {
    // A gracefully closed PC (client exit, PC shutdown, Wi-Fi down) leaves the
    // socket in CLOSE_WAIT: `!s_uartClient` used to be true there and returned
    // early WITHOUT releasing s_sessionBusy, so the device stayed "busy"
    // forever. Detect the closed peer here and release the exclusive lock.
    if (!s_uartClient.connected() && s_uartClient.available() == 0) {
        sessionCloseByUartPeer();
        return;
    }

    // 1. Drain hardware UART0 RX -> TCP client
    int hwAvail = Serial.available();
    if (hwAvail > 0) {
        size_t want = ((size_t)hwAvail < sizeof(s_uartHwBuf)) ? (size_t)hwAvail : sizeof(s_uartHwBuf);
        int hwLen = Serial.read(s_uartHwBuf, want);
        if (hwLen > 0) {
            s_uartRxTotal += (uint64_t)hwLen;
            ledNotifyActivity();
            if (!sendUartFrame(s_uartClient, WLE_UART_FRAME_DATA, s_uartHwBuf, (uint16_t)hwLen)) {
                sessionCloseByUartPeer();
                return;
            }
        }
    }

    // 2. Drain TCP client -> frame parser
    while (s_uartNetFill < sizeof(s_uartNetBuf)) {
        int av = s_uartClient.available();
        if (av <= 0) break;
        int space = (int)(sizeof(s_uartNetBuf) - s_uartNetFill);
        int n = s_uartClient.read(s_uartNetBuf + s_uartNetFill, av < space ? av : space);
        if (n <= 0) break;
        s_uartNetFill += (size_t)n;
        s_lastClientSeenMs = millis();
    }

    size_t offset = 0;
    bool alive = true;

    while (s_uartNetFill - offset >= 3) {
        uint8_t  fType = s_uartNetBuf[offset];
        uint16_t fLen  = (uint16_t)s_uartNetBuf[offset + 1] | ((uint16_t)s_uartNetBuf[offset + 2] << 8);
        if (fLen > WLE_UART_MAX_PAYLOAD) { // corrupt stream guard
            alive = false;
            break;
        }
        if (s_uartNetFill - offset < (size_t)3 + fLen) break; // wait for rest of payload

        const uint8_t* fPay = s_uartNetBuf + offset + 3;
        switch (fType) {
            case WLE_UART_FRAME_DATA: {
                if (fLen > 0) {
                    size_t wrote = Serial.write(fPay, fLen);
                    s_uartTxTotal += (uint64_t)wrote;
                    ledNotifyActivity();
                }
                break;
            }
            case WLE_UART_FRAME_CONFIG: {
                if (fLen >= sizeof(wle_uart_config_t)) {
                    const wle_uart_config_t* cfg = (const wle_uart_config_t*)fPay;
                    sessionApplyUartConfig(cfg->baudrate, cfg->data_bits, cfg->parity, cfg->stop_bits);
                }
                break;
            }
            case WLE_UART_FRAME_PING: {
                wle_pong_stats_t pong;
                memset(&pong, 0, sizeof(pong));
                pong.rssi          = wifiGetRSSI();
                pong.dap_connected = s_dapClientActive ? 1 : 0;
                pong.uart_rx_total = s_uartRxTotal;
                pong.uart_tx_total = s_uartTxTotal;
                pong.dap_cmd_count = dapGetTotalCmdCount();
                if (!sendUartFrame(s_uartClient, WLE_UART_FRAME_PONG, &pong, sizeof(pong))) {
                    alive = false;
                }
                break;
            }
            case WLE_UART_FRAME_TARGET_RST: {
                dapTriggerHardwareReset(20);
                break;
            }
            default:
                break;
        }
        offset += 3 + fLen;
    }

    if (offset > 0) {
        memmove(s_uartNetBuf, s_uartNetBuf + offset, s_uartNetFill - offset);
        s_uartNetFill -= offset;
    }

    if (!alive) {
        sessionCloseByUartPeer();
        return;
    }

    // Heartbeat watchdog (12 s without traffic releases stale lock)
    if (millis() - s_lastClientSeenMs > 12000) {
        sessionCloseByUartPeer();
        return;
    }
    if (!s_uartClient.connected() && s_uartClient.available() == 0) {
        sessionCloseByUartPeer();
    }
}

// ----------------------------------------------------------------------------
// Server lifecycle & main poll entry
// ----------------------------------------------------------------------------
void sessionServersStart() {
    if (s_serversStarted) return;
    s_dapServer.begin();
    s_dapServer.setNoDelay(true);
    s_uartServer.begin();
    s_uartServer.setNoDelay(true);
    s_udp.begin(WLE_DISCOVER_UDP_PORT);
    s_serversStarted = true;
}

void sessionServersStop() {
    if (!s_serversStarted) return;
    sessionForceRelease();
    s_dapServer.stop();
    s_uartServer.stop();
    s_udp.stop();
    s_serversStarted = false;
}

void sessionServersLoop() {
    if (!s_serversStarted) return;
    udpPoll();
    dapServerPoll();
    uartAcceptPoll();
    if (s_uartConnState == 1) {
        uartAuthPoll();
    } else if (s_uartConnState == 2) {
        uartActivePoll();
    }
}