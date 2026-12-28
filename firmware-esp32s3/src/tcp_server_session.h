#pragma once
#include <Arduino.h>

void sessionServersInit();

bool sessionIsBusy();
const char* sessionGetOwnerName();
void sessionForceRelease();

void sessionApplyUartConfig(uint32_t baud, uint8_t data_bits, uint8_t parity, uint8_t stop_bits);
uint32_t sessionGetCurrentBaud();
uint64_t sessionGetUartRxTotal();
uint64_t sessionGetUartTxTotal();
