#include <Arduino.h>
#include "board_config.h"
#include "config_store.h"
#include "led_wifi_manager.h"
#include "swd_dap_engine.h"
#include "tcp_server_session.h"
#include "web_portal.h"

#include <ESP8266WiFi.h>

// ============================================================================
// ESP-WLE-Debug — ESP8266 firmware entry
//
// Single-core cooperative main loop. Because the ESP8266 lwIP build exposes
// only 2 listening TCP PCBs, services are time-multiplexed by WiFi state:
//   WAIT_WIFI_20S : (nothing listening; beacon not connected yet)
//   STA_CONNECTED : TCP :3240 DAP + TCP :3241 session/UART + UDP :32400
//   AP_PROVISION  : HTTP :80 captive portal (WiFi provisioning + settings)
// ============================================================================

static uint8_t s_appliedMode = 0xFF;

void setup() {
    // UART0 (GPIO1/GPIO3) is handed over to the target UART; suppress core logs
    Serial.setDebugOutput(false);

    // WiFi must be in STA mode before reading the MAC / hostname
    WiFi.persistent(false);
    WiFi.mode(WIFI_STA);
    WiFi.setSleepMode(WIFI_NONE_SLEEP);
    delay(50);

    configLoad();
    dapEngineInit();
    wifiAndLedInit();

    // Take over UART0 for target passthrough at the configured baudrate (8N1)
    sessionUartInit();

    // Register HTTP routes now; listening starts only in AP provisioning mode
    webPortalInit();
}

void loop() {
    wifiAndLedLoop();

    WleNetState st = wifiGetState();
    if (st != s_appliedMode) {
        if (st == NET_STATE_STA_CONNECTED) {
            webPortalStop();
            sessionServersStart();
        } else if (st == NET_STATE_AP_PROVISION) {
            sessionServersStop();
            webPortalStart();
        } else {
            sessionServersStop();
            webPortalStop();
        }
        s_appliedMode = (uint8_t)st;
    }

    if (st == NET_STATE_STA_CONNECTED) {
        sessionServersLoop();
    } else if (st == NET_STATE_AP_PROVISION) {
        webPortalLoop();
    }

    yield(); // feed WDT + run lwIP / WiFi housekeeping
}