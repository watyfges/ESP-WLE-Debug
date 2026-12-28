#pragma once
#include <Arduino.h>
#include "board_config.h"

struct WleDeviceConfig {
    char     wifi_ssid[64];
    char     wifi_pass[64];
    char     device_name[32];
    bool     use_static_ip;
    char     static_ip[20];
    char     static_gw[20];
    char     static_mask[20];

    uint32_t uart_baud;
    uint8_t  led_mode;       // WleLedHwMode
    uint8_t  led_custom_pin; // Used when led_mode == LED_HW_MONO_CUSTOM
    uint8_t  led_brightness; // 1..255 (kept for protocol parity; mono LED ignores it)

    uint8_t  pin_swclk;
    uint8_t  pin_swdio;
    uint8_t  pin_nrst;       // WLE_PIN_NONE = no hardware nRST
    uint8_t  pin_uart_tx;
    uint8_t  pin_uart_rx;
};

extern WleDeviceConfig g_config;

// EEPROM-backed configuration (ESP8266 has no NVS; 512-byte emulated EEPROM)
void configLoad();
void configSave();
void configResetFactory();
void configSanitize();          // clamp pins/modes to legal ESP8266 values

String configGetMacSuffix();
String configGetFullMac();
bool   configUartSwapped();     // true when UART0 is swapped to GPIO15(TX)/GPIO13(RX)