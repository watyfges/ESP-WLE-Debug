#pragma once
#include <Arduino.h>

// ============================================================================
// High-Speed ARM SWD Physical Layer & CMSIS-DAP v2.1.1 Command Processor
// ESP8266 port: bit-banged via direct GPIO registers at 160 MHz.
// ============================================================================

void dapEngineInit();
void dapReinitPins();

// Process a single CMSIS-DAP request packet and write response into resp_buf.
// Returns number of response bytes written to resp_buf (0 if invalid).
// Also sets *req_consumed to exact number of bytes consumed from req_buf
// (critical for TCP stream / queued command parsing!).
size_t dapProcessCommand(const uint8_t* req_buf, size_t req_avail,
                         uint8_t* resp_buf, size_t resp_max,
                         size_t* req_consumed);

void dapTriggerHardwareReset(uint32_t hold_ms = 20);
uint64_t dapGetTotalCmdCount();