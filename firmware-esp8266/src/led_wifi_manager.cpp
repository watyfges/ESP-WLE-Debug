#include "led_wifi_manager.h"
#include "config_store.h"
#include <ESP8266WiFi.h>
#include <DNSServer.h>
#include <ESP8266mDNS.h>
#include <user_interface.h>

static WleNetState s_netState = NET_STATE_WAIT_WIFI_20S;
static uint32_t s_connectStartMs = 0;
static uint32_t s_lastBlinkMs = 0;
static bool s_blinkOn = false;
static volatile uint32_t s_lastActivityMs = 0;
static DNSServer s_dnsServer;
static bool s_dnsRunning = false;

// ----------------------------------------------------------------------------
// Status LED: ESP-01(S) has no addressable RGB LED. Optional single-colour
// LED on a custom GPIO (active HIGH). LED_HW_NONE disables all output.
// ----------------------------------------------------------------------------
static void writeLedHardware(bool on) {
    if (g_config.led_mode != LED_HW_MONO_CUSTOM) return;
    uint8_t pin = g_config.led_custom_pin;
    if (!wlePinValid(pin)) return;
    pinMode(pin, OUTPUT);
    digitalWrite(pin, on ? HIGH : LOW);
}

static void applyHostname() {
    // ESP8266 Arduino core has no WiFi.setHostname(); use the SDK call directly.
    // Must be set before WiFi.begin() so DHCP registers the right name.
    if (g_config.device_name[0] != '\0') {
        wifi_station_set_hostname(g_config.device_name);
    }
}

static void startStaAttempt() {
    if (s_dnsRunning) {
        s_dnsServer.stop();
        s_dnsRunning = false;
    }
    s_netState = NET_STATE_WAIT_WIFI_20S;
    s_connectStartMs = millis();
    writeLedHardware(false);

    WiFi.persistent(false);
    WiFi.disconnect(true);
    delay(50);
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(false);
    // Critical: disable WiFi modem sleep for minimal SWD TCP latency
    WiFi.setSleepMode(WIFI_NONE_SLEEP);
    applyHostname();

    if (strlen(g_config.wifi_ssid) > 0) {
        if (g_config.use_static_ip) {
            IPAddress ip, gw, mask;
            if (ip.fromString(g_config.static_ip) &&
                gw.fromString(g_config.static_gw) &&
                mask.fromString(g_config.static_mask)) {
                WiFi.config(ip, gw, mask);
            }
        }
        WiFi.begin(g_config.wifi_ssid, g_config.wifi_pass);
    }
}

static void enterProvisioningApMode() {
    s_netState = NET_STATE_AP_PROVISION;
    s_lastBlinkMs = millis();
    s_blinkOn = true;

    // Stop STA auto-retry (if any) but keep both interfaces for WiFi scanning
    WiFi.disconnect(false);
    WiFi.mode(WIFI_AP_STA);
    WiFi.setSleepMode(WIFI_NONE_SLEEP);

    IPAddress apIP(192, 168, 4, 1);
    IPAddress netMsk(255, 255, 255, 0);
    WiFi.softAPConfig(apIP, apIP, netMsk); // lwIP DHCP server serves 192.168.4.x automatically

    // Open WiFi AP with NO password (NULL)
    const char* apName = (strlen(g_config.device_name) > 0) ? g_config.device_name : "ESP-WLE-Setup";
    WiFi.softAP(apName, NULL, 1, 0, 2);

    // Captive Portal DNS: every domain resolves to 192.168.4.1
    s_dnsServer.setErrorReplyCode(DNSReplyCode::NoError);
    s_dnsServer.start(53, "*", apIP);
    s_dnsRunning = true;

    writeLedHardware(true);
}

void wifiAndLedInit() {
    startStaAttempt();
}

void wifiTriggerReconnect() {
    startStaAttempt();
}

void wifiEnterApProvisioning() {
    enterProvisioningApMode();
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
                WiFi.setSleepMode(WIFI_NONE_SLEEP);
                if (MDNS.begin(g_config.device_name)) {
                    MDNS.addService("esp-wle", "tcp", 3240);
                }
                writeLedHardware(true);
            } else if (now - s_connectStartMs >= WIFI_CONNECT_TIMEOUT_MS) {
                enterProvisioningApMode();
            }
            break;
        }

        case NET_STATE_STA_CONNECTED: {
            MDNS.update();
            if (WiFi.status() != WL_CONNECTED) {
                startStaAttempt();
                break;
            }
            // Mono LED: steady ON when idle, fast toggle while SWD/UART traffic is active
            if (now - s_lastActivityMs < 60) {
                bool fastToggle = ((now / 30) & 1) != 0;
                writeLedHardware(fastToggle);
            } else {
                writeLedHardware(true);
            }
            break;
        }

        case NET_STATE_AP_PROVISION: {
            // Blink continuously (250ms ON / 250ms OFF)
            if (now - s_lastBlinkMs >= 250) {
                s_lastBlinkMs = now;
                s_blinkOn = !s_blinkOn;
                writeLedHardware(s_blinkOn);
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