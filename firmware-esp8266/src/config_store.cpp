#include "config_store.h"
#include <EEPROM.h>
#include <ESP8266WiFi.h>

WleDeviceConfig g_config;

// ----------------------------------------------------------------------------
// EEPROM blob layout
// ----------------------------------------------------------------------------
static const uint32_t WLE_CFG_MAGIC   = 0x31454C57UL; // "WLE1"
static const uint16_t WLE_CFG_VERSION = 1;
static const int      WLE_EEPROM_SIZE = 512;

struct __attribute__((packed)) WleCfgBlob {
    uint32_t        magic;
    uint16_t        version;
    uint16_t        size;
    WleDeviceConfig cfg;
    uint32_t        crc;
};

static uint32_t crc32Update(uint32_t crc, const uint8_t* data, size_t len) {
    crc = ~crc;
    for (size_t i = 0; i < len; ++i) {
        crc ^= data[i];
        for (uint8_t b = 0; b < 8; ++b) {
            crc = (crc >> 1) ^ (0xEDB88320UL & (uint32_t)(-(int32_t)(crc & 1U)));
        }
    }
    return ~crc;
}

static uint32_t blobCrc(const WleCfgBlob& blob) {
    // magic + version + size + cfg (everything except the trailing crc field)
    return crc32Update(0, (const uint8_t*)&blob, sizeof(WleCfgBlob) - sizeof(uint32_t));
}

String configGetFullMac() {
    uint8_t mac[6] = {0};
    WiFi.macAddress(mac);
    char buf[20];
    snprintf(buf, sizeof(buf), "%02X:%02X:%02X:%02X:%02X:%02X",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    return String(buf);
}

String configGetMacSuffix() {
    uint8_t mac[6] = {0};
    WiFi.macAddress(mac);
    char buf[8];
    snprintf(buf, sizeof(buf), "%02X%02X", mac[4], mac[5]);
    return String(buf);
}

static void setDefaults() {
    memset(&g_config, 0, sizeof(g_config));
    String defName = "ESP-WLE-" + configGetMacSuffix();
    strncpy(g_config.device_name, defName.c_str(), sizeof(g_config.device_name) - 1);

    g_config.use_static_ip = false;
    strncpy(g_config.static_ip,   "192.168.1.200", sizeof(g_config.static_ip) - 1);
    strncpy(g_config.static_gw,   "192.168.1.1",   sizeof(g_config.static_gw) - 1);
    strncpy(g_config.static_mask, "255.255.255.0", sizeof(g_config.static_mask) - 1);

    g_config.uart_baud      = 115200;
    g_config.led_mode       = LED_HW_NONE;
    g_config.led_custom_pin = 2;   // e.g. ESP-01S blue LED is on GPIO2 (active low, external)
    g_config.led_brightness = 36;

    g_config.pin_swclk      = DEFAULT_PIN_SWCLK;
    g_config.pin_swdio      = DEFAULT_PIN_SWDIO;
    g_config.pin_nrst       = DEFAULT_PIN_NRST;
    g_config.pin_uart_tx    = DEFAULT_PIN_UART_TX;
    g_config.pin_uart_rx    = DEFAULT_PIN_UART_RX;
}

bool configUartSwapped() {
    return (g_config.pin_uart_tx == 15 && g_config.pin_uart_rx == 13);
}

// Keep only pin assignments that are electrically meaningful on ESP8266.
void configSanitize() {
    // --- UART0: fixed pins, only normal (1/3) or swapped (15/13) ---
    if (!(g_config.pin_uart_tx == 15 && g_config.pin_uart_rx == 13)) {
        g_config.pin_uart_tx = DEFAULT_PIN_UART_TX;
        g_config.pin_uart_rx = DEFAULT_PIN_UART_RX;
    }

    // --- SWCLK / SWDIO: fast GPIOs, not sharing the UART pins, distinct ---
    bool clkOk = wlePinFastValid(g_config.pin_swclk) &&
                 g_config.pin_swclk != g_config.pin_uart_tx &&
                 g_config.pin_swclk != g_config.pin_uart_rx;
    if (!clkOk) g_config.pin_swclk = DEFAULT_PIN_SWCLK;

    bool dioOk = wlePinFastValid(g_config.pin_swdio) &&
                 g_config.pin_swdio != g_config.pin_uart_tx &&
                 g_config.pin_swdio != g_config.pin_uart_rx &&
                 g_config.pin_swdio != g_config.pin_swclk;
    if (!dioOk) g_config.pin_swdio = DEFAULT_PIN_SWDIO;

    // Last-resort: defaults collide with UART when user swapped UART onto GPIO2/0
    if (g_config.pin_swclk == g_config.pin_uart_tx || g_config.pin_swclk == g_config.pin_uart_rx) {
        g_config.pin_swclk = WLE_PIN_NONE;
    }
    if (g_config.pin_swdio == g_config.pin_uart_tx || g_config.pin_swdio == g_config.pin_uart_rx ||
        g_config.pin_swdio == g_config.pin_swclk) {
        g_config.pin_swdio = WLE_PIN_NONE;
    }

    // --- NRST: optional; WLE_PIN_NONE = not connected ---
    if (g_config.pin_nrst != WLE_PIN_NONE) {
        bool rstOk = wlePinValid(g_config.pin_nrst) &&
                     g_config.pin_nrst != g_config.pin_uart_tx &&
                     g_config.pin_nrst != g_config.pin_uart_rx &&
                     g_config.pin_nrst != g_config.pin_swclk &&
                     g_config.pin_nrst != g_config.pin_swdio;
        if (!rstOk) g_config.pin_nrst = WLE_PIN_NONE;
    }

    // --- LED mode ---
    if (g_config.led_mode != LED_HW_MONO_CUSTOM) {
        g_config.led_mode = LED_HW_NONE;
    }
    if (g_config.led_mode == LED_HW_MONO_CUSTOM) {
        bool ledOk = wlePinValid(g_config.led_custom_pin) &&
                     g_config.led_custom_pin != g_config.pin_uart_tx &&
                     g_config.led_custom_pin != g_config.pin_uart_rx &&
                     g_config.led_custom_pin != g_config.pin_swclk &&
                     g_config.led_custom_pin != g_config.pin_swdio;
        if (!ledOk) g_config.led_mode = LED_HW_NONE;
    }

    if (g_config.led_brightness == 0) g_config.led_brightness = 36;

    // --- UART baud ---
    if (g_config.uart_baud < 300)    g_config.uart_baud = 115200;
    if (g_config.uart_baud > 4000000) g_config.uart_baud = 4000000;
}

void configLoad() {
    setDefaults();
    EEPROM.begin(WLE_EEPROM_SIZE);

    WleCfgBlob blob;
    memset(&blob, 0, sizeof(blob));
    EEPROM.get(0, blob);

    if (blob.magic == WLE_CFG_MAGIC &&
        blob.version == WLE_CFG_VERSION &&
        blob.size == sizeof(WleDeviceConfig) &&
        blob.crc == blobCrc(blob)) {
        memcpy(&g_config, &blob.cfg, sizeof(g_config));
        // guarantee NUL termination for string fields
        g_config.wifi_ssid[sizeof(g_config.wifi_ssid) - 1]   = '\0';
        g_config.wifi_pass[sizeof(g_config.wifi_pass) - 1]   = '\0';
        g_config.device_name[sizeof(g_config.device_name) - 1] = '\0';
        g_config.static_ip[sizeof(g_config.static_ip) - 1]   = '\0';
        g_config.static_gw[sizeof(g_config.static_gw) - 1]   = '\0';
        g_config.static_mask[sizeof(g_config.static_mask) - 1] = '\0';
        if (g_config.device_name[0] == '\0') {
            String defName = "ESP-WLE-" + configGetMacSuffix();
            strncpy(g_config.device_name, defName.c_str(), sizeof(g_config.device_name) - 1);
        }
    }
    // Always sanitize (also migrates configs saved with pins illegal on ESP8266)
    configSanitize();
}

void configSave() {
    WleCfgBlob blob;
    memset(&blob, 0, sizeof(blob));
    blob.magic   = WLE_CFG_MAGIC;
    blob.version = WLE_CFG_VERSION;
    blob.size    = (uint16_t)sizeof(WleDeviceConfig);
    memcpy(&blob.cfg, &g_config, sizeof(g_config));
    blob.crc = blobCrc(blob);

    EEPROM.begin(WLE_EEPROM_SIZE);
    EEPROM.put(0, blob);
    EEPROM.commit();
}

void configResetFactory() {
    EEPROM.begin(WLE_EEPROM_SIZE);
    WleCfgBlob blob;
    memset(&blob, 0xFF, sizeof(blob)); // invalidate magic + crc
    EEPROM.put(0, blob);
    EEPROM.commit();
    setDefaults();
    configSanitize();
}