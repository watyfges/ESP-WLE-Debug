#pragma once
#include <Arduino.h>

enum WleNetState : uint8_t {
    NET_STATE_WAIT_WIFI_20S = 0, // Trying to connect to router within initial 20s window (LED unlit)
    NET_STATE_STA_CONNECTED = 1, // Connected to router (LED on / pulses on SWD+UART traffic)
    NET_STATE_AP_PROVISION  = 2  // >20s unlinked -> Blinking LED + Open Passwordless WiFi AP + DHCP + Captive Portal
};

void wifiAndLedInit();
void wifiAndLedLoop();
void wifiTriggerReconnect();
void wifiEnterApProvisioning();
void ledNotifyActivity();

WleNetState wifiGetState();
String wifiGetActiveIP();
int8_t wifiGetRSSI();