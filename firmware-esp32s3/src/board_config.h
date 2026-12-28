#pragma once
#include <Arduino.h>

// ============================================================================
// Official Espressif 44-Pin ESP32-S3-DevKitC-1 Pin Mapping
// All external debug & UART signals are grouped on the LEFT J1 Header!
// ============================================================================

#define WLE_FW_VERSION              "1.0.0-S3"

// Left Header (J1) Default Signals
#define DEFAULT_PIN_SWCLK           4   // J1 Pin 4
#define DEFAULT_PIN_SWDIO           5   // J1 Pin 5
#define DEFAULT_PIN_NRST            6   // J1 Pin 6 (Optional hardware target nRESET)
#define DEFAULT_PIN_UART_TX         17  // J1 Pin 10 (Hardware U1TXD -> Target RX)
#define DEFAULT_PIN_UART_RX         18  // J1 Pin 11 (Hardware U1RXD -> Target TX)

// Onboard Addressable RGB LED (WS2812) on 44-pin ESP32-S3-DevKitC-1:
// - Revision v1.0 boards wire RGB LED to GPIO 48 (J3 Pin 16)
// - Revision v1.1 boards wire RGB LED to GPIO 38 (J3 Pin 10)
#define PIN_RGB_V1_0                48
#define PIN_RGB_V1_1                38

enum WleLedHwMode : uint8_t {
    LED_HW_AUTO_DUAL_RGB = 0, // Drive BOTH GPIO 48 & GPIO 38 WS2812 (works on v1.0 and v1.1 out-of-the-box)
    LED_HW_RGB_GPIO48    = 1, // WS2812 on GPIO 48 only (v1.0)
    LED_HW_RGB_GPIO38    = 2, // WS2812 on GPIO 38 only (v1.1)
    LED_HW_MONO_CUSTOM   = 3  // Standard monochrome digital HIGH/LOW LED on custom pin
};

// WiFi Connection Timeout before Blinking LED + Launching Open DHCP Provisioning AP
#define WIFI_CONNECT_TIMEOUT_MS     20000UL
