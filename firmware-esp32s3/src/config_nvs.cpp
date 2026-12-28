#include "config_nvs.h"
#include <Preferences.h>
#include <WiFi.h>
#include <esp_mac.h>

WleDeviceConfig g_config;
static Preferences s_prefs;

String configGetFullMac() {
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    char buf[20];
    snprintf(buf, sizeof(buf), "%02X:%02X:%02X:%02X:%02X:%02X",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    return String(buf);
}

String configGetMacSuffix() {
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    char buf[8];
    snprintf(buf, sizeof(buf), "%02X%02X", mac[4], mac[5]);
    return String(buf);
}

static void setDefaults() {
    memset(&g_config, 0, sizeof(g_config));
    String defName = "ESP-WLE-" + configGetMacSuffix();
    strncpy(g_config.device_name, defName.c_str(), sizeof(g_config.device_name) - 1);

    g_config.use_static_ip  = false;
    strncpy(g_config.static_ip,   "192.168.1.200", sizeof(g_config.static_ip) - 1);
    strncpy(g_config.static_gw,   "192.168.1.1",   sizeof(g_config.static_gw) - 1);
    strncpy(g_config.static_mask, "255.255.255.0", sizeof(g_config.static_mask) - 1);

    g_config.uart_baud      = 115200;
    g_config.led_mode       = LED_HW_AUTO_DUAL_RGB;
    g_config.led_custom_pin = PIN_RGB_V1_0;
    g_config.led_brightness = 36;

    g_config.pin_swclk      = DEFAULT_PIN_SWCLK;
    g_config.pin_swdio      = DEFAULT_PIN_SWDIO;
    g_config.pin_nrst       = DEFAULT_PIN_NRST;
    g_config.pin_uart_tx    = DEFAULT_PIN_UART_TX;
    g_config.pin_uart_rx    = DEFAULT_PIN_UART_RX;
}

void configLoadFromNVS() {
    setDefaults();
    if (!s_prefs.begin("wle_cfg", true)) {
        return;
    }

    String ssid = s_prefs.getString("ssid", "");
    String pass = s_prefs.getString("pass", "");
    String name = s_prefs.getString("name", g_config.device_name);

    strncpy(g_config.wifi_ssid, ssid.c_str(), sizeof(g_config.wifi_ssid) - 1);
    strncpy(g_config.wifi_pass, pass.c_str(), sizeof(g_config.wifi_pass) - 1);
    if (name.length() > 0) {
        strncpy(g_config.device_name, name.c_str(), sizeof(g_config.device_name) - 1);
    }

    g_config.use_static_ip  = s_prefs.getBool("static_en", false);
    String sip = s_prefs.getString("sip", g_config.static_ip);
    String sgw = s_prefs.getString("sgw", g_config.static_gw);
    String smk = s_prefs.getString("smk", g_config.static_mask);
    strncpy(g_config.static_ip,   sip.c_str(), sizeof(g_config.static_ip) - 1);
    strncpy(g_config.static_gw,   sgw.c_str(), sizeof(g_config.static_gw) - 1);
    strncpy(g_config.static_mask, smk.c_str(), sizeof(g_config.static_mask) - 1);

    g_config.uart_baud      = s_prefs.getUInt("baud", 115200);
    g_config.led_mode       = s_prefs.getUChar("led_mode", LED_HW_AUTO_DUAL_RGB);
    g_config.led_custom_pin = s_prefs.getUChar("led_pin", PIN_RGB_V1_0);
    g_config.led_brightness = s_prefs.getUChar("led_brt", 36);

    g_config.pin_swclk      = s_prefs.getUChar("p_clk", DEFAULT_PIN_SWCLK);
    g_config.pin_swdio      = s_prefs.getUChar("p_dio", DEFAULT_PIN_SWDIO);
    g_config.pin_nrst       = s_prefs.getUChar("p_rst", DEFAULT_PIN_NRST);
    g_config.pin_uart_tx    = s_prefs.getUChar("p_tx",  DEFAULT_PIN_UART_TX);
    g_config.pin_uart_rx    = s_prefs.getUChar("p_rx",  DEFAULT_PIN_UART_RX);

    s_prefs.end();
}

void configSaveToNVS() {
    if (!s_prefs.begin("wle_cfg", false)) {
        return;
    }
    s_prefs.putString("ssid", g_config.wifi_ssid);
    s_prefs.putString("pass", g_config.wifi_pass);
    s_prefs.putString("name", g_config.device_name);
    s_prefs.putBool("static_en", g_config.use_static_ip);
    s_prefs.putString("sip", g_config.static_ip);
    s_prefs.putString("sgw", g_config.static_gw);
    s_prefs.putString("smk", g_config.static_mask);

    s_prefs.putUInt("baud",      g_config.uart_baud);
    s_prefs.putUChar("led_mode", g_config.led_mode);
    s_prefs.putUChar("led_pin",  g_config.led_custom_pin);
    s_prefs.putUChar("led_brt",  g_config.led_brightness);

    s_prefs.putUChar("p_clk", g_config.pin_swclk);
    s_prefs.putUChar("p_dio", g_config.pin_swdio);
    s_prefs.putUChar("p_rst", g_config.pin_nrst);
    s_prefs.putUChar("p_tx",  g_config.pin_uart_tx);
    s_prefs.putUChar("p_rx",  g_config.pin_uart_rx);
    s_prefs.end();
}

void configResetFactory() {
    if (s_prefs.begin("wle_cfg", false)) {
        s_prefs.clear();
        s_prefs.end();
    }
    setDefaults();
}
