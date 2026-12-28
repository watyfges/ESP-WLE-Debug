#include <Arduino.h>
#include "board_config.h"
#include "config_nvs.h"
#include "led_wifi_manager.h"
#include "swd_dap_engine.h"
#include "tcp_server_session.h"
#include "web_portal.h"

void setup() {
    Serial.begin(115200);
    delay(100);
    Serial.println("\n==============================================");
    Serial.println("  ESP-WLE-Debug Wireless SWD & UART Probe");
    Serial.printf("  Firmware: %s (ESP32-S3 44-Pin Standard)\n", WLE_FW_VERSION);
    Serial.println("==============================================");

    // 1. Load saved WiFi, Device Name, LED & Pin Config from NVS
    configLoadFromNVS();
    Serial.printf("[CFG] Device Name : %s\n", g_config.device_name);
    Serial.printf("[CFG] SWD Pins    : SWCLK=GPIO%u, SWDIO=GPIO%u, NRST=GPIO%u\n",
                  g_config.pin_swclk, g_config.pin_swdio, g_config.pin_nrst);
    Serial.printf("[CFG] UART1 Pins  : TX=GPIO%u, RX=GPIO%u @ %lu bps\n",
                  g_config.pin_uart_tx, g_config.pin_uart_rx, (unsigned long)g_config.uart_baud);

    // 2. Initialize SWD Physical Layer
    dapEngineInit();

    // 3. Start WiFi Connection State Machine (20s timeout -> Blinking LED + Open DHCP AP)
    wifiAndLedInit();

    // 4. Start Web Management Portal (HTTP :80 + Captive Portal)
    webPortalInit();

    // 5. Start UDP Discovery (:32400), Exclusive UART Bridge (:3241), and Core-1 DAP Server (:3240)
    sessionServersInit();
}

void loop() {
    wifiAndLedLoop();
    webPortalLoop();
    delay(5);
}
