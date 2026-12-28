#include "led_wifi_manager.h"
#include "config_nvs.h"
#include <WiFi.h>
#include <DNSServer.h>
#include <ESPmDNS.h>

static WleNetState s_netState = NET_STATE_WAIT_WIFI_20S;
static uint32_t s_connectStartMs = 0;
static uint32_t s_lastBlinkMs = 0;
static bool s_blinkOn = false;
static volatile uint32_t s_lastActivityMs = 0;
static DNSServer s_dnsServer;
static bool s_dnsRunning = false;

static void writeLedHardware(uint8_t r, uint8_t g, uint8_t b, bool monoOn) {
    uint8_t brt = g_config.led_brightness;
    if (brt == 0) brt = 36;
    uint8_t sr = (uint16_t(r) * brt) / 255;
    uint8_t sg = (uint16_t(g) * brt) / 255;
    uint8_t sb = (uint16_t(b) * brt) / 255;

    switch (g_config.led_mode) {
        case LED_HW_AUTO_DUAL_RGB:
            neopixelWrite(PIN_RGB_V1_0, sr, sg, sb);
            neopixelWrite(PIN_RGB_V1_1, sr, sg, sb);
            break;
        case LED_HW_RGB_GPIO48:
            neopixelWrite(PIN_RGB_V1_0, sr, sg, sb);
            break;
        case LED_HW_RGB_GPIO38:
            neopixelWrite(PIN_RGB_V1_1, sr, sg, sb);
            break;
        case LED_HW_MONO_CUSTOM:
            pinMode(g_config.led_custom_pin, OUTPUT);
            digitalWrite(g_config.led_custom_pin, monoOn ? HIGH : LOW);
            break;
        default:
            neopixelWrite(PIN_RGB_V1_0, sr, sg, sb);
            neopixelWrite(PIN_RGB_V1_1, sr, sg, sb);
            break;
    }
}

static void startStaAttempt() {
    if (s_dnsRunning) {
        s_dnsServer.stop();
        s_dnsRunning = false;
    }
    s_netState = NET_STATE_WAIT_WIFI_20S;
    s_connectStartMs = millis();

    // Turn off LED during the initial 20-second WiFi connection attempt window
    writeLedHardware(0, 0, 0, false);

    WiFi.persistent(false);
    WiFi.disconnect(true, true);
    delay(50);
    WiFi.mode(WIFI_STA);
    WiFi.setHostname(g_config.device_name);
    WiFi.setSleep(false); // Critical: Disable WiFi power-save modem sleep for minimal SWD TCP latency!

    if (strlen(g_config.wifi_ssid) > 0) {
        if (g_config.use_static_ip) {
            IPAddress ip, gw, mask;
            if (ip.fromString(g_config.static_ip) &&
                gw.fromString(g_config.static_gw) &&
                mask.fromString(g_config.static_mask)) {
                WiFi.config(ip, gw, mask);
            }
        }
        Serial.printf("[WiFi] Connecting to '%s' (20s timeout)...\n", g_config.wifi_ssid);
        WiFi.begin(g_config.wifi_ssid, g_config.wifi_pass);
    } else {
        Serial.println("[WiFi] No saved SSID in NVS. Waiting 20s before launching Provisioning AP...");
    }
}

static void enterProvisioningApMode() {
    s_netState = NET_STATE_AP_PROVISION;
    s_lastBlinkMs = millis();
    s_blinkOn = true;

    WiFi.disconnect(false, true);
    // Use AP+STA so Web Admin Portal can still scan nearby routers without dropping the AP!
    WiFi.mode(WIFI_AP_STA);
    WiFi.setSleep(false);

    IPAddress apIP(192, 168, 4, 1);
    IPAddress netMsk(255, 255, 255, 0);
    WiFi.softAPConfig(apIP, apIP, netMsk); // Enables lwIP DHCP Server automatically on 192.168.4.x

    // Open WiFi AP with NO password (NULL) as specified
    const char* apName = (strlen(g_config.device_name) > 0) ? g_config.device_name : "ESP-WLE-Setup";
    WiFi.softAP(apName, NULL, 6, 0, 4);

    // Start Captive Portal DNS server so mobile/PC browsers auto-redirect to 192.168.4.1
    s_dnsServer.setErrorReplyCode(DNSReplyCode::NoError);
    s_dnsServer.start(53, "*", apIP);
    s_dnsRunning = true;

    // Immediately light up LED for first blink cycle
    writeLedHardware(255, 100, 0, true);
    Serial.printf("[WiFi] >20s unlinked! Provisioning AP '%s' started (OPEN, DHCP 192.168.4.1)\n", apName);
}

void wifiAndLedInit() {
    startStaAttempt();
}

void wifiTriggerReconnect() {
    startStaAttempt();
}

void ledNotifyActivity() {
    s_lastActivityMs = millis();
}

void wifiAndLedLoop() {
    uint32_t now = millis();

    if (s_dnsRunning) {
        s_dnsServer.processNextRequest();
    }

    switch (s_netState) {
        case NET_STATE_WAIT_WIFI_20S: {
            if (strlen(g_config.wifi_ssid) > 0 && WiFi.status() == WL_CONNECTED) {
                s_netState = NET_STATE_STA_CONNECTED;
                WiFi.setSleep(false);
                if (MDNS.begin(g_config.device_name)) {
                    MDNS.addService("esp-wle", "tcp", 3240);
                    MDNS.addService("http", "tcp", 80);
                }
                writeLedHardware(0, 255, 40, true); // Steady Green = Online
                Serial.printf("[WiFi] Connected! IP: %s\n", WiFi.localIP().toString().c_str());
            } else if (now - s_connectStartMs >= WIFI_CONNECT_TIMEOUT_MS) {
                // Exceeded 20 seconds without connecting -> Blink LED & start open DHCP AP!
                enterProvisioningApMode();
            }
            break;
        }

        case NET_STATE_STA_CONNECTED: {
            if (WiFi.status() != WL_CONNECTED) {
                Serial.println("[WiFi] Connection lost, restarting 20s connect timer...");
                startStaAttempt();
                break;
            }
            // Pulse Cyan/Blue when SWD or UART traffic occurred in last 60ms, else steady Green
            if (now - s_lastActivityMs < 60) {
                bool fastToggle = ((now / 30) & 1) != 0;
                if (fastToggle) {
                    writeLedHardware(0, 140, 255, true);
                } else {
                    writeLedHardware(0, 40, 120, false);
                }
            } else {
                writeLedHardware(0, 220, 40, true);
            }
            break;
        }

        case NET_STATE_AP_PROVISION: {
            // Blink LED continuously (250ms ON / 250ms OFF)
            if (now - s_lastBlinkMs >= 250) {
                s_lastBlinkMs = now;
                s_blinkOn = !s_blinkOn;
                if (s_blinkOn) {
                    writeLedHardware(255, 90, 0, true); // Bright Amber-Orange alert blink
                } else {
                    writeLedHardware(0, 0, 0, false);
                }
            }
            break;
        }
    }
}

WleNetState wifiGetState() {
    return s_netState;
}

String wifiGetActiveIP() {
    if (s_netState == NET_STATE_STA_CONNECTED) {
        return WiFi.localIP().toString();
    }
    return WiFi.softAPIP().toString();
}

int8_t wifiGetRSSI() {
    if (s_netState == NET_STATE_STA_CONNECTED) {
        return (int8_t)WiFi.RSSI();
    }
    return 0;
}
