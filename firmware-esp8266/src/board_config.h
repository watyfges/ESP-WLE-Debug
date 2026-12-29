#pragma once
#include <Arduino.h>

// ============================================================================
// ESP-WLE-Debug — ESP8266 Pin Map & Board Limits
//
// Primary target: ESP-01 / ESP-01S (8-pin, ESP8266EX + 1MB SPI Flash)
//   Pin header: VCC, GND, TX(GPIO1), RX(GPIO3), CH_PD(EN), RST, GPIO0, GPIO2
//   ESP-01(S) only exposes 4 usable GPIOs, and GPIO1/3 are UART0, so the
//   wireless SWD probe uses:
//     SWCLK = GPIO2   (boot-strap, must be HIGH at power-on; idles HIGH)
//     SWDIO = GPIO0   (boot-strap, must be HIGH at power-on; target must not
//                      pull it LOW while ESP8266 resets — connect after boot or
//                      add a 10k pull-up)
//     UART  = GPIO1 (TX -> target RX) / GPIO3 (RX <- target TX) — fixed UART0
//     NRST  = none (WLE_PIN_NONE). Use SWD soft reset, or pick another module.
//
// Other modules (ESP-12F/ESP-12E, NodeMCU): change pins in the Web Portal
// (SWCLK/SWDIO/NRST) and optionally enable UART0 swap GPIO15(TX)/GPIO13(RX).
//
// ESP8266 rules enforced by configStore / web portal:
//   - SWCLK/SWDIO/NRST must be in {0..5, 12..16}; GPIO6..11 are SPI Flash.
//   - GPIO16 has no fast register access (slow digital path, not recommended
//     for SWCLK/SWDIO; OK as NRST or mono LED).
//   - UART is fixed to UART0: (TX=1, RX=3) or swapped (TX=15, RX=13).
// ============================================================================

#define WLE_FW_VERSION              "2.1.0-8266"

#define WLE_PIN_NONE                0xFF

// Default ESP-01 / ESP-01S wiring
#define DEFAULT_PIN_SWCLK           2   // GPIO2
#define DEFAULT_PIN_SWDIO           0   // GPIO0
#define DEFAULT_PIN_NRST            WLE_PIN_NONE
#define DEFAULT_PIN_UART_TX         1   // U0TXD (fixed to GPIO1)
#define DEFAULT_PIN_UART_RX         3   // U0RXD (fixed to GPIO3)

// Status LED modes for ESP8266 (no WS2812 on ESP-01(S)):
//   0 = LED_HW_NONE        无板载状态灯（默认，ESP-01 没有可编程 LED）
//   3 = LED_HW_MONO_CUSTOM 单色 LED（高电平点亮，引脚由 led_custom_pin 指定）
enum WleLedHwMode : uint8_t {
    LED_HW_NONE          = 0,
    LED_HW_MONO_CUSTOM   = 3
};

// Packet size advertised to CMSIS-DAP hosts. PC client chunks at 240 words
// (965-byte request / 964-byte response), Keil uses up to this value.
#define WLE_DAP_MAX_PACKET          1024

// WiFi Connection Timeout before Blinking LED + Launching Open DHCP Provisioning AP
#define WIFI_CONNECT_TIMEOUT_MS     20000UL

// ----------------------------------------------------------------------------
// Pin validation helpers (ESP8266: GPIO 6..11 are wired to the SPI flash)
// ----------------------------------------------------------------------------
static inline bool wlePinValid(uint8_t pin) {
    if (pin > 16) return false;
    if (pin >= 6 && pin <= 11) return false;
    return true;
}

// Can the pin be used for fast bit-banged SWD? (GPIO16 uses the slow RTC path)
static inline bool wlePinFastValid(uint8_t pin) {
    return wlePinValid(pin) && pin < 16;
}