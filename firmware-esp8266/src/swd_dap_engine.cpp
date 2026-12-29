#include "swd_dap_engine.h"
#include "config_store.h"
#include "led_wifi_manager.h"
#include <esp8266_peri.h>

// CMSIS-DAP Command IDs
#define ID_DAP_Info                 0x00
#define ID_DAP_HostStatus           0x01
#define ID_DAP_Connect              0x02
#define ID_DAP_Disconnect           0x03
#define ID_DAP_TransferConfigure    0x04
#define ID_DAP_Transfer             0x05
#define ID_DAP_TransferBlock        0x06
#define ID_DAP_TransferAbort        0x07
#define ID_DAP_WriteABORT           0x08
#define ID_DAP_Delay                0x09
#define ID_DAP_ResetTarget          0x0A
#define ID_DAP_SWJ_Pins             0x10
#define ID_DAP_SWJ_Clock            0x11
#define ID_DAP_SWJ_Sequence         0x12
#define ID_DAP_SWD_Configure        0x13
#define ID_DAP_SWD_Sequence         0x1D
#define ID_DAP_QueueCommands        0x7E
#define ID_DAP_ExecuteCommands      0x7F

// CMSIS-DAP Status & Port Constants
#define DAP_OK                      0x00
#define DAP_ERROR                   0xFF
#define DAP_PORT_DISABLED           0x00
#define DAP_PORT_SWD                0x01
#define DAP_PORT_JTAG               0x02

// SWD Transfer Request & ACK Bits
#define DAP_TRANSFER_APnDP          (1U << 0)
#define DAP_TRANSFER_RnW            (1U << 1)
#define DAP_TRANSFER_A2             (1U << 2)
#define DAP_TRANSFER_A3             (1U << 3)
#define DAP_TRANSFER_MATCH_VALUE    (1U << 4)
#define DAP_TRANSFER_MATCH_MASK     (1U << 5)

#define DAP_TRANSFER_OK             (1U << 0)
#define DAP_TRANSFER_WAIT           (1U << 1)
#define DAP_TRANSFER_FAULT          (1U << 2)
#define DAP_TRANSFER_ERROR          (1U << 3)
#define DAP_TRANSFER_MISMATCH       (1U << 4)

#define DP_RDBUFF_REQ               (0x0CU) // APnDP=0, A[3:2]=3 (0xC)

static uint8_t  s_pinClk  = DEFAULT_PIN_SWCLK;
static uint8_t  s_pinDio  = DEFAULT_PIN_SWDIO;
static uint8_t  s_pinRst  = DEFAULT_PIN_NRST;

static uint8_t  s_debugPort    = DAP_PORT_DISABLED;
static uint8_t  s_idleCycles   = 4;
static uint16_t s_waitRetry    = 100;
static uint16_t s_matchRetry   = 100;
static uint8_t  s_turnaround   = 1;
static uint8_t  s_dataPhase    = 0;
static uint32_t s_clockHz      = 1000000;
static uint32_t s_halfCycleTicks = 80; // CPU cycles per half SWCLK at 160MHz
static volatile bool s_transferAbort = false;
// CMSIS-DAP keeps the MATCH_MASK across DAP_Transfer packets. Keil writes the
// mask in one packet (e.g. 0x00010000) and then issues MATCH_VALUE polling
// batches in later packets. Resetting this per packet breaks flash erase.
static uint32_t s_transferMatchMask = 0xFFFFFFFFUL;
static volatile uint64_t s_totalCmds = 0;

// ----------------------------------------------------------------------------
// Fast Direct Register GPIO Helpers for ESP8266
//   GPIO 0..15 : GPOS / GPOC / GPES / GPEC / GPI registers (single-cycle-ish)
//   GPIO 16    : RTC-domain pin, slow digitalWrite/digitalRead fallback
//   WLE_PIN_NONE (0xFF): not connected -> no-op, reads as HIGH
// ----------------------------------------------------------------------------
static inline void fastPinHigh(uint8_t pin) {
    if (pin < 16)      GPOS = (1UL << pin);
    else if (pin != WLE_PIN_NONE) digitalWrite(pin, HIGH);
}

static inline void fastPinLow(uint8_t pin) {
    if (pin < 16)      GPOC = (1UL << pin);
    else if (pin != WLE_PIN_NONE) digitalWrite(pin, LOW);
}

static inline void fastPinWrite(uint8_t pin, uint32_t val) {
    if (val) fastPinHigh(pin);
    else     fastPinLow(pin);
}

static inline void fastPinOutMode(uint8_t pin) {
    if (pin < 16)      GPES = (1UL << pin);
    else if (pin != WLE_PIN_NONE) pinMode(pin, OUTPUT);
}

static inline void fastPinInMode(uint8_t pin) {
    if (pin < 16)      GPEC = (1UL << pin);
    else if (pin != WLE_PIN_NONE) pinMode(pin, INPUT_PULLUP);
}

static inline uint32_t fastPinRead(uint8_t pin) {
    if (pin < 16) return (GPI >> pin) & 1U;
    if (pin == WLE_PIN_NONE) return 1U;
    return digitalRead(pin) ? 1U : 0U;
}

// Half SWCLK period delay using the Xtensa CCOUNT cycle counter.
// SWD is fully host-clocked: WiFi interrupt jitter only stretches the clock,
// the target never times out, so interrupts stay enabled for WiFi stability.
static inline void swdDelayHalf() {
    uint32_t ticks = s_halfCycleTicks;
    uint32_t start = ESP.getCycleCount();
    while ((uint32_t)(ESP.getCycleCount() - start) < ticks) {
        // tight spin
    }
}

static void updateClockDelay(uint32_t hz) {
    if (hz < 10000)    hz = 10000;
    // Bit-banged ceiling on ESP8266 @160MHz (actual clock is somewhat slower
    // than requested because of loop/call overhead).
    if (hz > 4000000)  hz = 4000000;
    s_clockHz = hz;
    uint32_t halfTicks = (uint32_t)(F_CPU / (hz * 2UL));
    // Keep the full half-period: function/loop overhead is added on top of the
    // spin, so the effective SWCLK is never faster than the requested clock
    // (slower is safe: SWD is fully host-clocked and the target has no timeout).
    s_halfCycleTicks = (halfTicks < 2) ? 2 : halfTicks;
}

void dapReinitPins() {
    // Release previously configured pins first (pin changed in Web Portal)
    if (s_pinClk != WLE_PIN_NONE) { pinMode(s_pinClk, INPUT); }
    if (s_pinDio != WLE_PIN_NONE) { pinMode(s_pinDio, INPUT); }
    if (s_pinRst != WLE_PIN_NONE) { pinMode(s_pinRst, INPUT); }

    s_pinClk = g_config.pin_swclk;
    s_pinDio = g_config.pin_swdio;
    s_pinRst = g_config.pin_nrst;

    if (s_pinClk != WLE_PIN_NONE) {
        pinMode(s_pinClk, OUTPUT);
        fastPinHigh(s_pinClk);           // SWCLK idles HIGH
    }

    if (s_pinDio != WLE_PIN_NONE) {
        pinMode(s_pinDio, INPUT_PULLUP); // pull-up keeps SWDIO HIGH while idle
        fastPinHigh(s_pinDio);           // latch HIGH before enabling output driver
        fastPinOutMode(s_pinDio);
    }

    if (s_pinRst != WLE_PIN_NONE) {
        pinMode(s_pinRst, INPUT_PULLUP); // open-drain inactive
    }
}

void dapEngineInit() {
    updateClockDelay(1000000);
    dapReinitPins();
}

void dapTriggerHardwareReset(uint32_t hold_ms) {
    if (s_pinRst != WLE_PIN_NONE) {
        pinMode(s_pinRst, OUTPUT);
        fastPinLow(s_pinRst);
        delay(hold_ms);
        pinMode(s_pinRst, INPUT_PULLUP);
        delay(10);
    } else {
        // No hardware nRST wired: caller falls back to SWD soft reset
        delay(2);
    }
}

uint64_t dapGetTotalCmdCount() {
    return s_totalCmds;
}

// ----------------------------------------------------------------------------
// Low-level SWD Bit Primitives
// ----------------------------------------------------------------------------
static inline void swdWriteBit(uint32_t bit) {
    fastPinWrite(s_pinDio, bit & 1U);
    fastPinLow(s_pinClk);
    swdDelayHalf();
    fastPinHigh(s_pinClk);
    swdDelayHalf();
}

static inline uint32_t swdReadBit() {
    fastPinLow(s_pinClk);
    swdDelayHalf();
    uint32_t b = fastPinRead(s_pinDio);
    fastPinHigh(s_pinClk);
    swdDelayHalf();
    return b;
}

static inline void swdTurnaroundCycles(uint8_t cycles) {
    for (uint8_t i = 0; i < cycles; ++i) {
        fastPinLow(s_pinClk);
        swdDelayHalf();
        fastPinHigh(s_pinClk);
        swdDelayHalf();
    }
}

// Execute a single SWD bus transaction (with WAIT retries handled by caller)
static uint8_t swdTransferOnce(uint8_t req, uint32_t* data) {
    uint32_t ack = 0;
    uint32_t bit, val, parity;

    // 1. Packet Request (8 bits): Start(1), APnDP, RnW, A2, A3, Parity, Stop(0), Park(1)
    if (s_pinClk != WLE_PIN_NONE) fastPinOutMode(s_pinClk);
    fastPinOutMode(s_pinDio);
    swdWriteBit(1U);
    bit = (req >> 0) & 1U; swdWriteBit(bit); parity  = bit;
    bit = (req >> 1) & 1U; swdWriteBit(bit); parity += bit;
    bit = (req >> 2) & 1U; swdWriteBit(bit); parity += bit;
    bit = (req >> 3) & 1U; swdWriteBit(bit); parity += bit;
    swdWriteBit(parity & 1U);
    swdWriteBit(0U); // Stop
    swdWriteBit(1U); // Park

    // 2. Turnaround (Host -> Target)
    fastPinInMode(s_pinDio);
    swdTurnaroundCycles(s_turnaround);

    // 3. Read 3-bit ACK
    bit = swdReadBit(); ack  = (bit << 0);
    bit = swdReadBit(); ack |= (bit << 1);
    bit = swdReadBit(); ack |= (bit << 2);

    if (ack == DAP_TRANSFER_OK) {
        if (req & DAP_TRANSFER_RnW) {
            // Target -> Host Read 32-bit data + parity
            val = 0;
            parity = 0;
            for (uint32_t n = 0; n < 32; ++n) {
                bit = swdReadBit();
                parity += bit;
                val |= (bit << n);
            }
            bit = swdReadBit(); // Parity bit
            // Turnaround (Target -> Host)
            swdTurnaroundCycles(s_turnaround);
            fastPinOutMode(s_pinDio);
            if (data) {
                if ((parity ^ bit) & 1U) {
                    ack = DAP_TRANSFER_ERROR;
                } else {
                    *data = val;
                }
            }
        } else {
            // Turnaround (Target -> Host) then Host -> Target Write 32-bit data + parity
            swdTurnaroundCycles(s_turnaround);
            fastPinOutMode(s_pinDio);
            val = data ? *data : 0;
            parity = 0;
            for (uint32_t n = 0; n < 32; ++n) {
                bit = (val >> n) & 1U;
                swdWriteBit(bit);
                parity += bit;
            }
            swdWriteBit(parity & 1U);
        }

        // Idle cycles
        if (s_idleCycles > 0) {
            fastPinLow(s_pinDio);
            for (uint8_t n = 0; n < s_idleCycles; ++n) {
                fastPinLow(s_pinClk);
                swdDelayHalf();
                fastPinHigh(s_pinClk);
                swdDelayHalf();
            }
        }
        fastPinHigh(s_pinDio);
        return (uint8_t)ack;
    }

    if (ack == DAP_TRANSFER_WAIT || ack == DAP_TRANSFER_FAULT) {
        if (s_dataPhase && (req & DAP_TRANSFER_RnW)) {
            for (uint32_t n = 0; n < 33; ++n) swdReadBit();
        }
        swdTurnaroundCycles(s_turnaround);
        fastPinOutMode(s_pinDio);
        if (s_dataPhase && !(req & DAP_TRANSFER_RnW)) {
            fastPinLow(s_pinDio);
            for (uint32_t n = 0; n < 33; ++n) {
                fastPinLow(s_pinClk); swdDelayHalf();
                fastPinHigh(s_pinClk); swdDelayHalf();
            }
        }
        fastPinHigh(s_pinDio);
        return (uint8_t)ack;
    }

    // Protocol error: back off 32+1+turnaround clocks
    swdTurnaroundCycles(s_turnaround);
    for (uint32_t n = 0; n < 33; ++n) swdReadBit();
    fastPinOutMode(s_pinDio);
    fastPinHigh(s_pinDio);
    return (uint8_t)ack;
}

// Inline SWD Line Reset for transparent recovery after noisy protocol glitches
// (e.g. ACK=0x07/0x00 where the target did not execute or auto-increment TAR).
static bool swdInlineLineReset() {
    if (s_pinClk != WLE_PIN_NONE) fastPinOutMode(s_pinClk);
    fastPinOutMode(s_pinDio);
    for (uint8_t i = 0; i < 56; ++i) swdWriteBit(1U);
    for (uint8_t i = 0; i < 4; ++i)  swdWriteBit(0U);
    uint32_t dpidr = 0;
    uint8_t ack = swdTransferOnce(0x02, &dpidr); // DP IDCODE read
    if (ack != DAP_TRANSFER_OK || dpidr == 0 || dpidr == 0xFFFFFFFFUL) {
        return false;
    }
    uint32_t abortVal = 0x1EUL; // Clear all sticky error flags
    swdTransferOnce(0x00, &abortVal);
    return true;
}

static uint8_t swdTransferRetry(uint8_t req, uint32_t* data) {
    uint8_t ack = 0;
    uint8_t protoRetry = 0;
    uint16_t retry = s_waitRetry;
    while (!s_transferAbort) {
        ack = swdTransferOnce(req, data);
        if (ack == DAP_TRANSFER_OK || ack == DAP_TRANSFER_FAULT) {
            return ack;
        }
        if (ack == DAP_TRANSFER_WAIT) {
            if (retry == 0) return ack;
            if ((retry & 0x1F) == 0) yield();
            retry--;
            continue;
        }
        if (ack == DAP_TRANSFER_ERROR) {
            // Only retry idempotent DP reads on parity error so AP TAR never drifts.
            if (!(req & DAP_TRANSFER_APnDP) && (req & DAP_TRANSFER_RnW) && protoRetry < 3) {
                protoRetry++;
                yield();
                continue;
            }
            return ack;
        }
        // Protocol error (e.g. 0x07/0x00): line-reset and retry safely
        if (protoRetry >= 3) return ack;
        protoRetry++;
        yield();
        if (!swdInlineLineReset()) return ack;
    }
    return ack;
}

// ============================================================================
// Single Command Execution (returns response length, writes *consumed)
// ============================================================================
static size_t executeOneCommand(const uint8_t* req, size_t req_avail,
                                uint8_t* resp, size_t resp_max,
                                size_t* consumed) {
    if (req_avail == 0 || resp_max < 4) {
        *consumed = 0;
        return 0;
    }

    uint8_t cmd = req[0];
    resp[0] = cmd;
    s_totalCmds++;
    ledNotifyActivity();

    switch (cmd) {
        case ID_DAP_Info: {
            if (req_avail < 2) { *consumed = 0; return 0; }
            *consumed = 2;
            uint8_t id = req[1];
            const char* strVal = nullptr;
            switch (id) {
                case 0x01: strVal = "ESP-WLE"; break;                // Vendor
                case 0x02: strVal = "ESP-WLE-Debug CMSIS-DAP"; break;// Product
                case 0x03: {                                         // Serial Number
                    String mac = configGetFullMac();
                    uint8_t len = (uint8_t)(mac.length() + 1);
                    resp[1] = len;
                    memcpy(&resp[2], mac.c_str(), len);
                    return 2 + len;
                }
                case 0x04: strVal = "2.1.1"; break;                  // CMSIS-DAP FW Version
                case 0xF0: {                                         // Capabilities: SWD (bit0) + Atomic (bit4)
                    resp[1] = 1;
                    resp[2] = 0x11; // Bit0: SWD supported, Bit4: Atomic commands supported
                    return 3;
                }
                case 0xFE: {                                         // Packet Count
                    resp[1] = 1;
                    resp[2] = 4;
                    return 3;
                }
                case 0xFF: {                                         // Max Packet Size
                    resp[1] = 2;
                    resp[2] = (uint8_t)(WLE_DAP_MAX_PACKET & 0xFF);
                    resp[3] = (uint8_t)(WLE_DAP_MAX_PACKET >> 8);
                    return 4;
                }
                default:
                    resp[1] = 0;
                    return 2;
            }
            uint8_t slen = (uint8_t)(strlen(strVal) + 1);
            resp[1] = slen;
            memcpy(&resp[2], strVal, slen);
            return 2 + slen;
        }

        case ID_DAP_HostStatus: {
            if (req_avail < 3) { *consumed = 0; return 0; }
            *consumed = 3;
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_Connect: {
            if (req_avail < 2) { *consumed = 0; return 0; }
            *consumed = 2;
            uint8_t port = req[1];
            if (port == 0 || port == DAP_PORT_SWD) {
                s_debugPort = DAP_PORT_SWD;
                dapReinitPins();
                resp[1] = DAP_PORT_SWD;
            } else {
                resp[1] = DAP_PORT_DISABLED;
            }
            return 2;
        }

        case ID_DAP_Disconnect: {
            *consumed = 1;
            s_debugPort = DAP_PORT_DISABLED;
            fastPinInMode(s_pinDio);
            if (s_pinClk != WLE_PIN_NONE) {
                fastPinInMode(s_pinClk);
            }
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_TransferConfigure: {
            if (req_avail < 6) { *consumed = 0; return 0; }
            *consumed = 6;
            s_idleCycles = (req[1] < 4) ? 4 : req[1];
            s_waitRetry  = (uint16_t)req[2] | ((uint16_t)req[3] << 8);
            if (s_waitRetry < 200) s_waitRetry = 200;
            s_matchRetry = (uint16_t)req[4] | ((uint16_t)req[5] << 8);
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_Transfer: {
            if (req_avail < 3) { *consumed = 0; return 0; }
            uint8_t reqCount = req[2];
            // Pre-scan exact byte length of this DAP_Transfer packet
            size_t pos = 3;
            for (uint8_t i = 0; i < reqCount; ++i) {
                if (pos >= req_avail) { *consumed = 0; return 0; }
                uint8_t r = req[pos++];
                if (r & DAP_TRANSFER_RnW) {
                    if (r & DAP_TRANSFER_MATCH_VALUE) pos += 4;
                } else {
                    pos += 4;
                }
            }
            if (pos > req_avail) { *consumed = 0; return 0; }
            *consumed = pos;

            s_transferAbort = false;
            uint8_t  respCount = 0;
            uint8_t  respVal   = 0;
            uint32_t data      = 0;
            bool     postRead  = false;
            bool     checkWrite = false;
            size_t   rPos = 3;
            size_t   wPos = 3;

            for (; respCount < reqCount; ++respCount) {
                uint8_t reqByte = req[rPos++];
                if (reqByte & DAP_TRANSFER_RnW) {
                    if (postRead) {
                        if ((reqByte & (DAP_TRANSFER_APnDP | DAP_TRANSFER_MATCH_VALUE)) == DAP_TRANSFER_APnDP) {
                            // Next request is also normal AP read: pipeline directly!
                            respVal = swdTransferRetry(reqByte, &data);
                        } else {
                            // Harvest previous AP read via DP RDBUFF
                            respVal = swdTransferRetry(DP_RDBUFF_REQ | DAP_TRANSFER_RnW, &data);
                            postRead = false;
                        }
                        if (respVal != DAP_TRANSFER_OK) break;
                        resp[wPos++] = (uint8_t)(data >> 0);
                        resp[wPos++] = (uint8_t)(data >> 8);
                        resp[wPos++] = (uint8_t)(data >> 16);
                        resp[wPos++] = (uint8_t)(data >> 24);
                    }
                    if (reqByte & DAP_TRANSFER_MATCH_VALUE) {
                        uint32_t matchVal = (uint32_t)req[rPos] | ((uint32_t)req[rPos+1] << 8) |
                                            ((uint32_t)req[rPos+2] << 16) | ((uint32_t)req[rPos+3] << 24);
                        rPos += 4;
                        uint16_t mRetry = s_matchRetry;
                        uint8_t  errRetry = 3;
                        do {
                            respVal = swdTransferRetry(reqByte, (reqByte & DAP_TRANSFER_APnDP) ? nullptr : &data);
                            if (respVal == DAP_TRANSFER_ERROR && errRetry > 0) {
                                errRetry--;
                                yield();
                                continue;
                            }
                            if (respVal != DAP_TRANSFER_OK) break;
                            if (reqByte & DAP_TRANSFER_APnDP) {
                                respVal = swdTransferRetry(DP_RDBUFF_REQ | DAP_TRANSFER_RnW, &data);
                                if (respVal == DAP_TRANSFER_ERROR && errRetry > 0) {
                                    errRetry--;
                                    yield();
                                    continue;
                                }
                                if (respVal != DAP_TRANSFER_OK) break;
                            }
                            if ((data & s_transferMatchMask) == (matchVal & s_transferMatchMask)) break;
                            if ((mRetry & 0x0F) == 0) yield();
                        } while (!s_transferAbort && mRetry--);
                        if (respVal == DAP_TRANSFER_OK &&
                            ((data & s_transferMatchMask) != (matchVal & s_transferMatchMask))) {
                            respVal |= DAP_TRANSFER_MISMATCH;
                        }
                        if (respVal != DAP_TRANSFER_OK) break;
                    } else {
                        if (reqByte & DAP_TRANSFER_APnDP) {
                            if (!postRead) {
                                respVal = swdTransferRetry(reqByte, nullptr);
                                if (respVal != DAP_TRANSFER_OK) break;
                                postRead = true;
                            }
                        } else {
                            respVal = swdTransferRetry(reqByte, &data);
                            if (respVal != DAP_TRANSFER_OK) break;
                            resp[wPos++] = (uint8_t)(data >> 0);
                            resp[wPos++] = (uint8_t)(data >> 8);
                            resp[wPos++] = (uint8_t)(data >> 16);
                            resp[wPos++] = (uint8_t)(data >> 24);
                        }
                    }
                    checkWrite = false;
                } else {
                    // Write transfer
                    if (postRead) {
                        respVal = swdTransferRetry(DP_RDBUFF_REQ | DAP_TRANSFER_RnW, &data);
                        if (respVal != DAP_TRANSFER_OK) break;
                        resp[wPos++] = (uint8_t)(data >> 0);
                        resp[wPos++] = (uint8_t)(data >> 8);
                        resp[wPos++] = (uint8_t)(data >> 16);
                        resp[wPos++] = (uint8_t)(data >> 24);
                        postRead = false;
                    }
                    data = (uint32_t)req[rPos] | ((uint32_t)req[rPos+1] << 8) |
                           ((uint32_t)req[rPos+2] << 16) | ((uint32_t)req[rPos+3] << 24);
                    rPos += 4;
                    if (reqByte & DAP_TRANSFER_MATCH_MASK) {
                        s_transferMatchMask = data;
                        respVal = DAP_TRANSFER_OK;
                    } else {
                        respVal = swdTransferRetry(reqByte, &data);
                        if (respVal != DAP_TRANSFER_OK) break;
                        checkWrite = true;
                    }
                }
                if (s_transferAbort) break;
            }

            if (respCount == reqCount) {
                if (postRead) {
                    respVal = swdTransferRetry(DP_RDBUFF_REQ | DAP_TRANSFER_RnW, &data);
                    if (respVal == DAP_TRANSFER_OK) {
                        resp[wPos++] = (uint8_t)(data >> 0);
                        resp[wPos++] = (uint8_t)(data >> 8);
                        resp[wPos++] = (uint8_t)(data >> 16);
                        resp[wPos++] = (uint8_t)(data >> 24);
                    } else {
                        respCount--;
                    }
                } else if (checkWrite) {
                    respVal = swdTransferRetry(DP_RDBUFF_REQ | DAP_TRANSFER_RnW, nullptr);
                    if (respVal != DAP_TRANSFER_OK) {
                        respCount--;
                    }
                }
            }

            resp[1] = respCount;
            resp[2] = respVal;
            return wPos;
        }

        case ID_DAP_TransferBlock: {
            if (req_avail < 5) { *consumed = 0; return 0; }
            uint16_t reqCount = (uint16_t)req[2] | ((uint16_t)req[3] << 8);
            uint8_t  reqByte  = req[4];
            size_t   needLen  = 5 + ((reqByte & DAP_TRANSFER_RnW) ? 0 : (size_t(reqCount) * 4));
            if (req_avail < needLen) { *consumed = 0; return 0; }
            *consumed = needLen;

            s_transferAbort = false;
            uint16_t respCount = 0;
            uint8_t  respVal   = 0;
            size_t   wPos      = 4;
            uint32_t data      = 0;

            if (reqCount == 0) {
                resp[1] = 0; resp[2] = 0; resp[3] = 0;
                return 4;
            }

            if (reqByte & DAP_TRANSFER_RnW) {
                if (reqByte & DAP_TRANSFER_APnDP) {
                    // Pipelined AP Block Read: 1 prime + (N-1) AP reads + 1 RDBUFF
                    respVal = swdTransferRetry(reqByte, nullptr);
                    if (respVal == DAP_TRANSFER_OK) {
                        for (respCount = 0; respCount < reqCount; ++respCount) {
                            uint8_t nextReq = (respCount < (reqCount - 1))
                                              ? reqByte
                                              : (DP_RDBUFF_REQ | DAP_TRANSFER_RnW);
                            respVal = swdTransferRetry(nextReq, &data);
                            if (respVal != DAP_TRANSFER_OK) break;
                            resp[wPos++] = (uint8_t)(data >> 0);
                            resp[wPos++] = (uint8_t)(data >> 8);
                            resp[wPos++] = (uint8_t)(data >> 16);
                            resp[wPos++] = (uint8_t)(data >> 24);
                            if ((respCount & 0x0F) == 0x0F) yield();
                            if (s_transferAbort) break;
                        }
                    }
                } else {
                    for (respCount = 0; respCount < reqCount; ++respCount) {
                        respVal = swdTransferRetry(reqByte, &data);
                        if (respVal != DAP_TRANSFER_OK) break;
                        resp[wPos++] = (uint8_t)(data >> 0);
                        resp[wPos++] = (uint8_t)(data >> 8);
                        resp[wPos++] = (uint8_t)(data >> 16);
                        resp[wPos++] = (uint8_t)(data >> 24);
                        if (s_transferAbort) break;
                    }
                }
            } else {
                // Block Write
                size_t rPos = 5;
                for (respCount = 0; respCount < reqCount; ++respCount) {
                    data = (uint32_t)req[rPos] | ((uint32_t)req[rPos+1] << 8) |
                           ((uint32_t)req[rPos+2] << 16) | ((uint32_t)req[rPos+3] << 24);
                    rPos += 4;
                    respVal = swdTransferRetry(reqByte, &data);
                    if (respVal != DAP_TRANSFER_OK) break;
                    if ((respCount & 0x0F) == 0x0F) yield();
                    if (s_transferAbort) break;
                }
                if (respCount == reqCount) {
                    respVal = swdTransferRetry(DP_RDBUFF_REQ | DAP_TRANSFER_RnW, nullptr);
                    if (respVal != DAP_TRANSFER_OK) {
                        respCount--;
                    }
                }
            }

            resp[1] = (uint8_t)(respCount & 0xFF);
            resp[2] = (uint8_t)(respCount >> 8);
            resp[3] = respVal;
            return wPos;
        }

        case ID_DAP_TransferAbort: {
            *consumed = 1;
            s_transferAbort = true;
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_WriteABORT: {
            if (req_avail < 6) { *consumed = 0; return 0; }
            *consumed = 6;
            uint32_t abortVal = (uint32_t)req[2] | ((uint32_t)req[3] << 8) |
                                ((uint32_t)req[4] << 16) | ((uint32_t)req[5] << 24);
            // DP ABORT register is APnDP=0, RnW=0, A[3:2]=0
            uint8_t ack = swdTransferOnce(0x00, &abortVal);
            resp[1] = (ack == DAP_TRANSFER_OK) ? DAP_OK : DAP_ERROR;
            return 2;
        }

        case ID_DAP_Delay: {
            if (req_avail < 3) { *consumed = 0; return 0; }
            *consumed = 3;
            uint16_t delayUs = (uint16_t)req[1] | ((uint16_t)req[2] << 8);
            delayMicroseconds(delayUs);
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_ResetTarget: {
            *consumed = 1;
            dapTriggerHardwareReset(15);
            resp[1] = DAP_OK;
            resp[2] = 1; // Device-specific reset sequence executed
            return 3;
        }

        case ID_DAP_SWJ_Pins: {
            if (req_avail < 7) { *consumed = 0; return 0; }
            *consumed = 7;
            uint8_t  pinOut    = req[1];
            uint8_t  pinSelect = req[2];
            uint32_t pinWaitUs = (uint32_t)req[3] | ((uint32_t)req[4] << 8) |
                                 ((uint32_t)req[5] << 16) | ((uint32_t)req[6] << 24);
            if (pinWaitUs > 2000000UL) pinWaitUs = 2000000UL;
            // Bit0: SWCLK/TCK, Bit1: SWDIO/TMS, Bit7: nRESET
            if ((pinSelect & (1U << 0)) && s_pinClk != WLE_PIN_NONE) {
                fastPinOutMode(s_pinClk);
                fastPinWrite(s_pinClk, (pinOut >> 0) & 1U);
            }
            if ((pinSelect & (1U << 1)) && s_pinDio != WLE_PIN_NONE) {
                fastPinOutMode(s_pinDio);
                fastPinWrite(s_pinDio, (pinOut >> 1) & 1U);
            }
            if ((pinSelect & (1U << 7)) && s_pinRst != WLE_PIN_NONE) {
                if (pinOut & (1U << 7)) {
                    pinMode(s_pinRst, INPUT_PULLUP);
                } else {
                    pinMode(s_pinRst, OUTPUT);
                    fastPinLow(s_pinRst);
                }
            }

            uint8_t waitMask = pinSelect;
            if (s_pinClk == WLE_PIN_NONE) waitMask &= ~(1U << 0);
            if (s_pinDio == WLE_PIN_NONE) waitMask &= ~(1U << 1);
            if (s_pinRst == WLE_PIN_NONE) waitMask &= ~(1U << 7);

            uint32_t startUs = micros();
            uint8_t  pinIn = 0;
            do {
                pinIn = 0;
                if (s_pinClk != WLE_PIN_NONE && fastPinRead(s_pinClk)) pinIn |= (1U << 0);
                if (s_pinDio != WLE_PIN_NONE && fastPinRead(s_pinDio)) pinIn |= (1U << 1);
                if (s_pinRst == WLE_PIN_NONE) {
                    if (pinSelect & (1U << 7)) pinIn |= (pinOut & (1U << 7));
                    else                       pinIn |= (1U << 7);
                } else if (digitalRead(s_pinRst)) {
                    pinIn |= (1U << 7);
                }
                if ((pinIn & waitMask) == (pinOut & waitMask)) break;
                if ((uint32_t)(micros() - startUs) >= 1000UL) yield();
            } while ((uint32_t)(micros() - startUs) < pinWaitUs);

            resp[1] = pinIn;
            return 2;
        }

        case ID_DAP_SWJ_Clock: {
            if (req_avail < 5) { *consumed = 0; return 0; }
            *consumed = 5;
            uint32_t clk = (uint32_t)req[1] | ((uint32_t)req[2] << 8) |
                           ((uint32_t)req[3] << 16) | ((uint32_t)req[4] << 24);
            updateClockDelay(clk);
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_SWJ_Sequence: {
            if (req_avail < 2) { *consumed = 0; return 0; }
            uint32_t bitCount = req[1];
            if (bitCount == 0) bitCount = 256;
            size_t byteCount = (bitCount + 7) / 8;
            if (req_avail < 2 + byteCount) { *consumed = 0; return 0; }
            *consumed = 2 + byteCount;

            if (s_pinClk != WLE_PIN_NONE) fastPinOutMode(s_pinClk);
            fastPinOutMode(s_pinDio);
            const uint8_t* seqData = &req[2];
            for (uint32_t i = 0; i < bitCount; ++i) {
                uint32_t b = (seqData[i >> 3] >> (i & 7)) & 1U;
                swdWriteBit(b);
            }
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_SWD_Configure: {
            if (req_avail < 2) { *consumed = 0; return 0; }
            *consumed = 2;
            uint8_t cfg = req[1];
            s_turnaround = (cfg & 0x03) + 1;
            s_dataPhase  = (cfg & 0x04) ? 1 : 0;
            resp[1] = DAP_OK;
            return 2;
        }

        case ID_DAP_SWD_Sequence: {
            if (req_avail < 2) { *consumed = 0; return 0; }
            uint8_t seqCount = req[1];
            // Pre-verify packet completeness
            size_t pos = 2;
            for (uint8_t s = 0; s < seqCount; ++s) {
                if (pos >= req_avail) { *consumed = 0; return 0; }
                uint8_t info = req[pos++];
                uint32_t cycles = info & 0x3F;
                if (cycles == 0) cycles = 64;
                if ((info & 0x80) == 0) { // Output sequence carries data bytes
                    pos += (cycles + 7) / 8;
                }
            }
            if (pos > req_avail) { *consumed = 0; return 0; }
            *consumed = pos;

            if (s_pinClk != WLE_PIN_NONE) fastPinOutMode(s_pinClk);
            resp[1] = DAP_OK;
            size_t rPos = 2;
            size_t wPos = 2;
            for (uint8_t s = 0; s < seqCount; ++s) {
                uint8_t info = req[rPos++];
                uint32_t cycles = info & 0x3F;
                if (cycles == 0) cycles = 64;
                if (info & 0x80) {
                    // Input mode: capture SWDIO bits
                    fastPinInMode(s_pinDio);
                    size_t outBytes = (cycles + 7) / 8;
                    memset(&resp[wPos], 0, outBytes);
                    for (uint32_t i = 0; i < cycles; ++i) {
                        if (swdReadBit()) {
                            resp[wPos + (i >> 3)] |= (1U << (i & 7));
                        }
                    }
                    wPos += outBytes;
                } else {
                    // Output mode: drive SWDIO bits
                    fastPinOutMode(s_pinDio);
                    for (uint32_t i = 0; i < cycles; ++i) {
                        uint32_t b = (req[rPos + (i >> 3)] >> (i & 7)) & 1U;
                        swdWriteBit(b);
                    }
                    rPos += (cycles + 7) / 8;
                }
            }
            fastPinOutMode(s_pinDio);
            fastPinHigh(s_pinDio);
            return wPos;
        }

        default: {
            // Unknown single-byte fallback
            *consumed = req_avail;
            resp[1] = DAP_ERROR;
            return 2;
        }
    }
}

size_t dapProcessCommand(const uint8_t* req_buf, size_t req_avail,
                         uint8_t* resp_buf, size_t resp_max,
                         size_t* req_consumed) {
    if (req_avail == 0) {
        *req_consumed = 0;
        return 0;
    }

    // Support ID_DAP_ExecuteCommands (0x7F): [0x7F, num_cmds, cmd1..., cmd2...]
    if (req_buf[0] == ID_DAP_ExecuteCommands || req_buf[0] == ID_DAP_QueueCommands) {
        if (req_avail < 2) {
            *req_consumed = 0;
            return 0;
        }
        uint8_t numCmds = req_buf[1];
        resp_buf[0] = req_buf[0];
        resp_buf[1] = numCmds;
        size_t rOffset = 2;
        size_t wOffset = 2;
        for (uint8_t i = 0; i < numCmds; ++i) {
            size_t subConsumed = 0;
            size_t subWritten = executeOneCommand(
                req_buf + rOffset, req_avail - rOffset,
                resp_buf + wOffset, resp_max - wOffset,
                &subConsumed);
            if (subConsumed == 0) {
                *req_consumed = 0; // Need more TCP bytes
                return 0;
            }
            rOffset += subConsumed;
            wOffset += subWritten;
        }
        *req_consumed = rOffset;
        return wOffset;
    }

    return executeOneCommand(req_buf, req_avail, resp_buf, resp_max, req_consumed);
}