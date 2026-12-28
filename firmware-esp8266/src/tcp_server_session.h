#pragma once
#include <Arduino.h>

// ESP8266 is single-core and its lwIP build only provides 2 listening TCP
// PCBs, so the servers are cooperative (non-blocking polled from loop()):
//   - STA connected : TCP :3240 (CMSIS-DAP) + TCP :3241 (session/UART) + UDP :32400
//   - AP provisioning: HTTP :80 portal only (see web_portal)
void sessionUartInit();        // take over UART0 for target passthrough (call in setup)
void sessionServersStart();
void sessionServersStop();
void sessionServersLoop();

bool sessionIsBusy();
const char* sessionGetOwnerName();
void sessionForceRelease();

void sessionApplyUartConfig(uint32_t baud, uint8_t data_bits, uint8_t parity, uint8_t stop_bits);
uint32_t sessionGetCurrentBaud();
uint64_t sessionGetUartRxTotal();
uint64_t sessionGetUartTxTotal();