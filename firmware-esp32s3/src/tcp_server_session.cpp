#include "tcp_server_session.h"
#include "config_nvs.h"
#include "led_wifi_manager.h"
#include "swd_dap_engine.h"
#include "wle_protocol.h"

#include <WiFi.h>
#include <WiFiUdp.h>
#include "driver/uart.h"
#include <lwip/sockets.h>
#include <lwip/netdb.h>

// ============================================================================
// Dual-Core Network & Hardware Bridge Architecture:
// - Core 0: UDP Discovery (:32400) + 1-to-1 Session Arbiter + UART1 Bridge (:3241)
// - Core 1: Dedicated Low-Latency TCP_NODELAY CMSIS-DAP Server (:3240)
// ============================================================================

static portMUX_TYPE s_sessionMux = portMUX_INITIALIZER_UNLOCKED;
static volatile bool     s_sessionBusy  = false;
static volatile uint32_t s_ownerIpNbo   = 0; // Network byte order IPv4 of exclusive client
static volatile uint32_t s_sessionToken = 0;
static char              s_ownerHost[32] = {0};

static volatile int      s_uartClientSock = -1;
static volatile int      s_dapClientSock  = -1;

static volatile uint32_t s_currentBaud    = 115200;
static volatile uint64_t s_uartRxTotal    = 0;
static volatile uint64_t s_uartTxTotal    = 0;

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

static void configureSocketLowLatency(int sock) {
    int yes = 1;
    setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof(yes));
    setsockopt(sock, SOL_SOCKET, SO_KEEPALIVE, &yes, sizeof(yes));
    int keepIdle = 3;
    int keepIntvl = 2;
    int keepCnt = 3;
    setsockopt(sock, IPPROTO_TCP, TCP_KEEPIDLE, &keepIdle, sizeof(keepIdle));
    setsockopt(sock, IPPROTO_TCP, TCP_KEEPINTVL, &keepIntvl, sizeof(keepIntvl));
    setsockopt(sock, IPPROTO_TCP, TCP_KEEPCNT, &keepCnt, sizeof(keepCnt));
}

static bool sendAll(int sock, const void* data, size_t len) {
    const uint8_t* p = (const uint8_t*)data;
    size_t sent = 0;
    while (sent < len) {
        int n = lwip_send(sock, p + sent, len - sent, 0);
        if (n <= 0) return false;
        sent += (size_t)n;
    }
    return true;
}

static bool sendUartFrame(int sock, uint8_t frameType, const void* payload, uint16_t len) {
    uint8_t hdr[3] = { frameType, (uint8_t)(len & 0xFF), (uint8_t)(len >> 8) };
    if (!sendAll(sock, hdr, 3)) return false;
    if (len > 0 && payload != nullptr) {
        if (!sendAll(sock, payload, len)) return false;
    }
    return true;
}

void sessionForceRelease() {
    int uSock = s_uartClientSock;
    int dSock = s_dapClientSock;
    if (uSock >= 0) lwip_close(uSock);
    if (dSock >= 0) lwip_close(dSock);
    s_uartClientSock = -1;
    s_dapClientSock  = -1;

    portENTER_CRITICAL(&s_sessionMux);
    s_sessionBusy  = false;
    s_ownerIpNbo   = 0;
    s_sessionToken = 0;
    s_ownerHost[0] = '\0';
    portEXIT_CRITICAL(&s_sessionMux);
}

void sessionApplyUartConfig(uint32_t baud, uint8_t data_bits, uint8_t parity, uint8_t stop_bits) {
    if (baud < 300) baud = 115200;
    if (baud > 4000000) baud = 4000000;
    s_currentBaud = baud;

    uart_word_length_t wl = UART_DATA_8_BITS;
    if (data_bits == 7) wl = UART_DATA_7_BITS;
    else if (data_bits == 6) wl = UART_DATA_6_BITS;
    else if (data_bits == 5) wl = UART_DATA_5_BITS;

    uart_parity_t par = UART_PARITY_DISABLE;
    if (parity == 1) par = UART_PARITY_ODD;
    else if (parity == 2) par = UART_PARITY_EVEN;

    uart_stop_bits_t sb = (stop_bits == 2) ? UART_STOP_BITS_2 : UART_STOP_BITS_1;

    uart_config_t ucfg = {};
    ucfg.baud_rate  = (int)baud;
    ucfg.data_bits  = wl;
    ucfg.parity     = par;
    ucfg.stop_bits  = sb;
    ucfg.flow_ctrl  = UART_HW_FLOWCTRL_DISABLE;
    ucfg.source_clk = UART_SCLK_DEFAULT;

    uart_param_config(UART_NUM_1, &ucfg);
    uart_set_pin(UART_NUM_1, g_config.pin_uart_tx, g_config.pin_uart_rx,
                 UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
}

static void initHardwareUart1() {
    s_currentBaud = g_config.uart_baud ? g_config.uart_baud : 115200;
    uart_driver_install(UART_NUM_1, 8192, 8192, 0, nullptr, 0);
    sessionApplyUartConfig(s_currentBaud, 8, 0, 1);
}

// ============================================================================
// Task 1 (Core 0): UDP Broadcast Discovery Responder (:32400)
// ============================================================================
static void udpDiscoveryTask(void* arg) {
    int sock = lwip_socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    int broadcast = 1;
    setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &broadcast, sizeof(broadcast));

    struct sockaddr_in addr = {};
    addr.sin_family      = AF_INET;
    addr.sin_port        = htons(WLE_DISCOVER_UDP_PORT);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    lwip_bind(sock, (struct sockaddr*)&addr, sizeof(addr));

    String macStr = configGetFullMac();
    uint8_t rxBuf[128];

    while (true) {
        struct sockaddr_in from = {};
        socklen_t fromLen = sizeof(from);
        int n = lwip_recvfrom(sock, rxBuf, sizeof(rxBuf), 0, (struct sockaddr*)&from, &fromLen);
        if (n >= (int)sizeof(wle_discover_req_t)) {
            const wle_discover_req_t* req = (const wle_discover_req_t*)rxBuf;
            if (req->magic == WLE_MAGIC_DISCOVER_REQ) {
                wle_discover_resp_t resp = {};
                resp.magic      = WLE_MAGIC_DISCOVER_RESP;
                resp.proto_ver  = WLE_PROTO_VERSION;
                resp.rssi       = wifiGetRSSI();
                resp.led_mode   = g_config.led_mode;
                resp.nonce      = req->nonce;
                resp.dap_port   = WLE_DAP_TCP_PORT;
                resp.uart_port  = WLE_UART_TCP_PORT;
                resp.uart_baud  = s_currentBaud;

                strncpy(resp.device_name, g_config.device_name, sizeof(resp.device_name) - 1);
                strncpy(resp.mac_str, macStr.c_str(), sizeof(resp.mac_str) - 1);
                strncpy(resp.fw_version, WLE_FW_VERSION, sizeof(resp.fw_version) - 1);

                portENTER_CRITICAL(&s_sessionMux);
                resp.busy = s_sessionBusy ? 1 : 0;
                strncpy(resp.owner_host, s_ownerHost, sizeof(resp.owner_host) - 1);
                portEXIT_CRITICAL(&s_sessionMux);

                lwip_sendto(sock, &resp, sizeof(resp), 0, (struct sockaddr*)&from, fromLen);
            }
        }
    }
}

// ============================================================================
// Task 2 (Core 0): Exclusive Session Arbiter & Hardware UART1 Bridge (:3241)
// ============================================================================
static void uartAndSessionServerTask(void* arg) {
    int listenSock = lwip_socket(AF_INET, SOCK_STREAM, IPPROTO_IP);
    int opt = 1;
    setsockopt(listenSock, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    struct sockaddr_in addr = {};
    addr.sin_family      = AF_INET;
    addr.sin_port        = htons(WLE_UART_TCP_PORT);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    lwip_bind(listenSock, (struct sockaddr*)&addr, sizeof(addr));
    lwip_listen(listenSock, 2);

    static uint8_t netRxBuf[2048];
    static uint8_t uartHwBuf[1024];

    while (true) {
        struct sockaddr_in clientAddr = {};
        socklen_t addrLen = sizeof(clientAddr);
        int cSock = lwip_accept(listenSock, (struct sockaddr*)&clientAddr, &addrLen);
        if (cSock < 0) {
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        configureSocketLowLatency(cSock);

        // Read initial authentication frame (timeout 3s)
        struct timeval tv = { 3, 0 };
        setsockopt(cSock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

        uint8_t hdr[3] = {0};
        wle_auth_req_t authReq = {};
        int hLen = lwip_recv(cSock, hdr, 3, MSG_WAITALL);
        uint16_t payLen = (uint16_t)hdr[1] | ((uint16_t)hdr[2] << 8);
        if (hLen != 3 || hdr[0] != WLE_UART_FRAME_AUTH_REQ || payLen != sizeof(wle_auth_req_t)) {
            lwip_close(cSock);
            continue;
        }
        if (lwip_recv(cSock, &authReq, sizeof(authReq), MSG_WAITALL) != sizeof(authReq) ||
            authReq.magic != WLE_MAGIC_CTRL) {
            lwip_close(cSock);
            continue;
        }

        // Enforce strict 1-Server-to-1-Client exclusive lock!
        uint32_t remoteIp = clientAddr.sin_addr.s_addr;
        bool granted = false;
        uint32_t assignedToken = 0;

        portENTER_CRITICAL(&s_sessionMux);
        if (!s_sessionBusy) {
            s_sessionBusy  = true;
            s_ownerIpNbo   = remoteIp;
            assignedToken  = (esp_random() | 1U);
            s_sessionToken = assignedToken;
            if (authReq.client_hostname[0]) {
                strncpy(s_ownerHost, authReq.client_hostname, sizeof(s_ownerHost) - 1);
            } else {
                inet_ntoa_r(clientAddr.sin_addr, s_ownerHost, sizeof(s_ownerHost) - 1);
            }
            granted = true;
        }
        portEXIT_CRITICAL(&s_sessionMux);

        wle_auth_resp_t authResp = {};
        authResp.magic         = WLE_MAGIC_CTRL;
        authResp.accepted      = granted ? 1 : 0;
        authResp.rssi          = wifiGetRSSI();
        authResp.session_token = assignedToken;
        authResp.current_baud  = s_currentBaud;
        strncpy(authResp.device_name, g_config.device_name, sizeof(authResp.device_name) - 1);
        if (!granted) {
            snprintf(authResp.reject_reason, sizeof(authResp.reject_reason), "Locked by %s", s_ownerHost);
            sendUartFrame(cSock, WLE_UART_FRAME_AUTH_RESP, &authResp, sizeof(authResp));
            lwip_close(cSock);
            continue;
        }

        sendUartFrame(cSock, WLE_UART_FRAME_AUTH_RESP, &authResp, sizeof(authResp));
        s_uartClientSock = cSock;

        // Clear stale UART RX FIFO upon fresh session connect
        uart_flush_input(UART_NUM_1);

        // Switch socket to short non-blocking/select loop for bidirectional UART duplex bridge
        struct timeval zeroTv = { 0, 0 };
        setsockopt(cSock, SOL_SOCKET, SO_RCVTIMEO, &zeroTv, sizeof(zeroTv));

        size_t rxFill = 0;
        uint32_t lastClientSeenMs = millis();
        bool alive = true;

        while (alive && s_uartClientSock == cSock) {
            // 1. Drain Hardware UART1 RX -> TCP Client
            int hwLen = uart_read_bytes(UART_NUM_1, uartHwBuf, sizeof(uartHwBuf), 0);
            if (hwLen > 0) {
                s_uartRxTotal += (uint64_t)hwLen;
                ledNotifyActivity();
                if (!sendUartFrame(cSock, WLE_UART_FRAME_DATA, uartHwBuf, (uint16_t)hwLen)) {
                    alive = false;
                    break;
                }
            }

            // 2. Poll TCP socket (up to 4ms wait when idle so CPU isn't starved)
            fd_set rfds;
            FD_ZERO(&rfds);
            FD_SET(cSock, &rfds);
            struct timeval selTv = { 0, hwLen > 0 ? 200 : 4000 };
            int ready = lwip_select(cSock + 1, &rfds, nullptr, nullptr, &selTv);
            if (ready < 0) {
                alive = false;
                break;
            }
            if (ready > 0 && FD_ISSET(cSock, &rfds)) {
                int n = lwip_recv(cSock, netRxBuf + rxFill, sizeof(netRxBuf) - rxFill, 0);
                if (n <= 0) {
                    alive = false;
                    break;
                }
                rxFill += (size_t)n;
                lastClientSeenMs = millis();

                // Parse multiplexed frames in netRxBuf
                size_t offset = 0;
                while (rxFill - offset >= 3) {
                    uint8_t  fType = netRxBuf[offset];
                    uint16_t fLen  = (uint16_t)netRxBuf[offset + 1] | ((uint16_t)netRxBuf[offset + 2] << 8);
                    if (fLen > 1536) { // Corrupt stream guard
                        alive = false;
                        break;
                    }
                    if (rxFill - offset < 3 + fLen) {
                        break; // Wait for rest of payload
                    }
                    const uint8_t* fPay = netRxBuf + offset + 3;

                    switch (fType) {
                        case WLE_UART_FRAME_DATA: {
                            if (fLen > 0) {
                                uart_write_bytes(UART_NUM_1, (const char*)fPay, fLen);
                                s_uartTxTotal += fLen;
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
                            wle_pong_stats_t pong = {};
                            pong.rssi          = wifiGetRSSI();
                            pong.dap_connected = (s_dapClientSock >= 0) ? 1 : 0;
                            pong.uart_rx_total = s_uartRxTotal;
                            pong.uart_tx_total = s_uartTxTotal;
                            pong.dap_cmd_count = dapGetTotalCmdCount();
                            if (!sendUartFrame(cSock, WLE_UART_FRAME_PONG, &pong, sizeof(pong))) {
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
                    memmove(netRxBuf, netRxBuf + offset, rxFill - offset);
                    rxFill -= offset;
                }
            }

            // Heartbeat watchdog (12 seconds without traffic/ping releases stale dead lock)
            if (millis() - lastClientSeenMs > 12000) {
                Serial.println("[Session] Client heartbeat timeout, releasing lock.");
                alive = false;
            }
        }

        // Clean up exclusive session lock
        if (s_uartClientSock == cSock) {
            lwip_close(cSock);
            s_uartClientSock = -1;
        }
        if (s_dapClientSock >= 0) {
            lwip_close(s_dapClientSock);
            s_dapClientSock = -1;
        }
        portENTER_CRITICAL(&s_sessionMux);
        s_sessionBusy  = false;
        s_ownerIpNbo   = 0;
        s_sessionToken = 0;
        s_ownerHost[0] = '\0';
        portEXIT_CRITICAL(&s_sessionMux);
        Serial.println("[Session] Client disconnected, server returned to IDLE.");
    }
}

// ============================================================================
// Task 3 (Core 1 High Priority): CMSIS-DAP TCP Server (:3240)
// Supports BOTH:
//   A) WLE Framed Protocol: [0x57 'W', 0x4C 'L', uint16_le len, dap_cmd...]
//   B) Standard elaphureLink Protocol (handshake 0x8a656c70 + raw CMSIS-DAP)
// Enforces 1-to-1 IP authorization: if locked by a client PC, only that PC's IP
// (including Keil UV4.exe on that same PC!) is permitted to connect to :3240!
// ============================================================================
static void dapTcpServerTask(void* arg) {
    int listenSock = lwip_socket(AF_INET, SOCK_STREAM, IPPROTO_IP);
    int opt = 1;
    setsockopt(listenSock, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    struct sockaddr_in addr = {};
    addr.sin_family      = AF_INET;
    addr.sin_port        = htons(WLE_DAP_TCP_PORT);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    lwip_bind(listenSock, (struct sockaddr*)&addr, sizeof(addr));
    lwip_listen(listenSock, 2);

    static uint8_t rxBuf[4096];
    static uint8_t txBuf[4096];

    while (true) {
        struct sockaddr_in clientAddr = {};
        socklen_t addrLen = sizeof(clientAddr);
        int dSock = lwip_accept(listenSock, (struct sockaddr*)&clientAddr, &addrLen);
        if (dSock < 0) {
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        // Check 1-to-1 IP lock: reject foreign hosts if locked by another PC!
        uint32_t remoteIp = clientAddr.sin_addr.s_addr;
        bool allowed = false;
        portENTER_CRITICAL(&s_sessionMux);
        if (!s_sessionBusy || s_ownerIpNbo == remoteIp) {
            allowed = true;
        }
        portEXIT_CRITICAL(&s_sessionMux);

        if (!allowed || s_dapClientSock >= 0) {
            // If same host reconnected (e.g. Keil restarted debug session), replace previous stale socket
            if (allowed && s_dapClientSock >= 0) {
                lwip_close(s_dapClientSock);
                s_dapClientSock = -1;
            } else {
                lwip_close(dSock);
                continue;
            }
        }

        configureSocketLowLatency(dSock);
        s_dapClientSock = dSock;

        size_t rxFill = 0;
        while (s_dapClientSock == dSock) {
            int n = lwip_recv(dSock, rxBuf + rxFill, sizeof(rxBuf) - rxFill, 0);
            if (n <= 0) break;
            rxFill += (size_t)n;

            size_t offset = 0;
            while (rxFill - offset > 0) {
                const uint8_t* p = rxBuf + offset;
                size_t avail = rxFill - offset;

                // Case 1: elaphureLink 12-byte Handshake [0x8a, 0x65, 0x6c, 0x70, 0,0,0,0, ver...]
                if (avail >= 4 && p[0] == 0x8a && p[1] == 0x65 && p[2] == 0x6c && p[3] == 0x70) {
                    if (avail < 12) break; // wait for full 12-byte handshake
                    uint8_t hsResp[12] = {
                        0x8a, 0x65, 0x6c, 0x70,
                        0x00, 0x00, 0x00, 0x00,
                        0x00, 0x00, 0x00, 0x01
                    };
                    if (!sendAll(dSock, hsResp, 12)) { offset = rxFill; rxFill = 0; goto dap_done; }
                    offset += 12;
                    continue;
                }

                // Case 2: WLE Framed DAP Packet [0x57 'W', 0x4C 'L', uint16_le reqLen, payload...]
                if (p[0] == WLE_DAP_FRAME_SYNC0 && (avail == 1 || p[1] == WLE_DAP_FRAME_SYNC1)) {
                    if (avail < 4) break;
                    uint16_t frameLen = (uint16_t)p[2] | ((uint16_t)p[3] << 8);
                    if (frameLen > 3072) goto dap_done;
                    if (avail < 4 + frameLen) break;

                    size_t consumed = 0;
                    size_t respLen = dapProcessCommand(p + 4, frameLen, txBuf + 4, sizeof(txBuf) - 4, &consumed);
                    txBuf[0] = WLE_DAP_FRAME_SYNC0;
                    txBuf[1] = WLE_DAP_FRAME_SYNC1;
                    txBuf[2] = (uint8_t)(respLen & 0xFF);
                    txBuf[3] = (uint8_t)(respLen >> 8);
                    if (!sendAll(dSock, txBuf, 4 + respLen)) goto dap_done;
                    offset += 4 + frameLen;
                    continue;
                }

                // Case 3: Unframed Raw CMSIS-DAP Stream (elaphureLink compatible)
                size_t consumed = 0;
                size_t respLen = dapProcessCommand(p, avail, txBuf, sizeof(txBuf), &consumed);
                if (consumed == 0) {
                    // Partial packet across TCP segment boundary; wait for next recv
                    break;
                }
                if (respLen > 0) {
                    if (!sendAll(dSock, txBuf, respLen)) goto dap_done;
                }
                offset += consumed;
            }

            if (offset > 0) {
                memmove(rxBuf, rxBuf + offset, rxFill - offset);
                rxFill -= offset;
            }
        }

    dap_done:
        if (s_dapClientSock == dSock) {
            lwip_close(dSock);
            s_dapClientSock = -1;
        }
    }
}

void sessionServersInit() {
    initHardwareUart1();
    xTaskCreatePinnedToCore(udpDiscoveryTask,         "wle_udp",  4096, nullptr, 3, nullptr, 0);
    xTaskCreatePinnedToCore(uartAndSessionServerTask, "wle_uart", 6144, nullptr, 5, nullptr, 0);
    // Pin DAP SWD Server to Core 1 at maximum non-watchdog priority for deterministic SWD timing!
    xTaskCreatePinnedToCore(dapTcpServerTask,         "wle_dap",  8192, nullptr, 18, nullptr, 1);
}
