// ============================================================================
// ESP-WLE-Debug 32-bit (x86) Wireless CMSIS-DAP Bridge for Arm Keil uVision
//
// Deployed inside isolated folder: <Keil_Root>\ARM\ESP_WLE\CMSIS_DAP.dll
// Loaded automatically by <Keil_Root>\ARM\ESP_WLE\ESP_WLE_AGDI.dll.
// Redirects user-mode HID/SetupAPI I/O of isolated CMSIS_DAP_CORE.dll directly
// to ESP32-S3 TCP :3240 (TCP_NODELAY) + updates Named Shared Memory telemetry
// so ESP-WLE-Client.exe displays real-time Keil flashing/debugging progress!
// Zero kernel drivers. Zero modifications to Keil's native BIN\CMSIS_DAP.dll.
// ============================================================================

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <setupapi.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

#include "../protocol/wle_protocol.h"

// Standard HID Structures & Constants (self-contained to avoid WDK header issues)
typedef struct _HIDD_ATTRIBUTES {
    ULONG  Size;
    USHORT VendorID;
    USHORT ProductID;
    USHORT VersionNumber;
} HIDD_ATTRIBUTES, *PHIDD_ATTRIBUTES;

typedef struct _HIDP_CAPS {
    USHORT Usage;
    USHORT UsagePage;
    USHORT InputReportByteLength;
    USHORT OutputReportByteLength;
    USHORT FeatureReportByteLength;
    USHORT Reserved[17];
    USHORT NumberLinkCollectionNodes;
    USHORT NumberInputButtonCaps;
    USHORT NumberInputValueCaps;
    USHORT NumberInputDataIndices;
    USHORT NumberOutputButtonCaps;
    USHORT NumberOutputValueCaps;
    USHORT NumberOutputDataIndices;
    USHORT NumberFeatureButtonCaps;
    USHORT NumberFeatureValueCaps;
    USHORT NumberFeatureDataIndices;
} HIDP_CAPS, *PHIDP_CAPS;

typedef void* PHIDP_PREPARSED_DATA;
#define HIDP_STATUS_SUCCESS         ((LONG)0x00110000L)
#define WLE_REPORT_BYTE_LEN         1025  // 1-byte HID Report ID (0x00) + 1024-byte CMSIS-DAP packet
#define WLE_VIRTUAL_DEV_PATH_A      "\\\\?\\hid#esp_wle_wireless_dap#0001"
#define WLE_VIRTUAL_DEV_TOKEN       "esp_wle_wireless_dap"

#define WLE_FAKE_HDEVINFO_HID       ((HDEVINFO)(ULONG_PTR)0x574C4501u)
#define WLE_FAKE_HDEVINFO_EMPTY     ((HDEVINFO)(ULONG_PTR)0x574C4502u)
#define WLE_FAKE_PREPARSED          ((PHIDP_PREPARSED_DATA)(ULONG_PTR)0x574C4599u)

// HID Class GUID: {4D1E55B2-F16F-11CF-88CB-001111000030}
static const GUID kHidClassGuid = {
    0x4D1E55B2, 0xF16F, 0x11CF, { 0x88, 0xCB, 0x00, 0x11, 0x11, 0x00, 0x00, 0x30 }
};

static HMODULE              g_hSelfModule = NULL;
static HMODULE              g_hCoreModule = NULL;
static CRITICAL_SECTION     g_initLock;
static volatile LONG        g_coreLoaded  = 0;

static HANDLE               g_hShmMap     = NULL;
static wle_shared_state_t*  g_pShm        = NULL;

// Shared persistent TCP_NODELAY socket across rapid metadata/session handles
static CRITICAL_SECTION     g_sharedTcpLock;
static SOCKET               g_sharedTcpSock = INVALID_SOCKET;
// CMSIS-DAP keeps the DAP_Transfer match mask across packets. Keil 5.43
// programs it in one packet and uses it for MATCH_VALUE polling in following
// packets. Older ESP-WLE firmware reset its local mask for every packet; this
// host-side compatibility shim prepends the saved mask to those polling
// packets. New firmware also keeps this state natively.
static uint32_t             g_persistentMatchMask = 0xFFFFFFFFu;

#ifdef WLE_TRACE_DAP
#include <stdarg.h>
// Diagnostic-only build switch: never compiled into the shipped bridge.
// Writes hex DAP request/response frames next to the deployed DLL so the
// real Keil flash flow can be compared against the firmware dispatcher.
static FILE* g_traceFp = NULL;

static void traceEnsureOpen(void) {
    if (!g_traceFp) {
        char path[MAX_PATH] = {0};
        if (g_hSelfModule) GetModuleFileNameA(g_hSelfModule, path, MAX_PATH);
        char* slash = strrchr(path, '\\');
        if (slash) {
            strcpy(slash + 1, "keil_dap_trace.log");
            g_traceFp = fopen(path, "ab");
        }
    }
}

static void traceEvent(const char* fmt, ...) {
    traceEnsureOpen();
    if (!g_traceFp) return;
    fprintf(g_traceFp, "[%llu] ", (unsigned long long)GetTickCount64());
    va_list ap;
    va_start(ap, fmt);
    vfprintf(g_traceFp, fmt, ap);
    va_end(ap);
    fprintf(g_traceFp, "\n");
    fflush(g_traceFp);
}

static void traceDapFrame(const uint8_t* req, size_t reqLen,
                          const uint8_t* resp, size_t respLen,
                          BOOL ok, BOOL hadPendingRead, int queuedCount) {
    traceEnsureOpen();
    if (!g_traceFp) return;
    fprintf(g_traceFp, "[%llu] TX %lu | RX %lu | ok=%d pending=%d q=%d | ",
            (unsigned long long)GetTickCount64(),
            (unsigned long)reqLen, (unsigned long)respLen,
            ok ? 1 : 0, hadPendingRead ? 1 : 0, queuedCount);
    size_t reqShow = reqLen > 260 ? 260 : reqLen;
    for (size_t i = 0; i < reqShow; ++i) fprintf(g_traceFp, "%02X", req[i]);
    if (reqLen > reqShow) fprintf(g_traceFp, "..");
    fprintf(g_traceFp, " | ");
    size_t respShow = respLen > 260 ? 260 : respLen;
    for (size_t i = 0; i < respShow; ++i) fprintf(g_traceFp, "%02X", resp[i]);
    if (respLen > respShow) fprintf(g_traceFp, "..");
    fprintf(g_traceFp, "\n");
    fflush(g_traceFp);
}
#endif

// Ring queue of 1025-byte HID input reports returned by ESP32-S3
#define MAX_RESP_QUEUE      16
typedef struct {
    HANDLE              hKernelDummyEvent; // Real OS HANDLE representing our virtual HID file
    CRITICAL_SECTION    ioLock;
    volatile BOOL       closing;

    // Queued responses ready for ReadFile
    uint8_t             respQueue[MAX_RESP_QUEUE][WLE_REPORT_BYTE_LEN];
    int                 qHead;
    int                 qTail;
    int                 qCount;

    // Pending overlapped ReadFile submitted by CMSIS_DAP_CORE reader thread
    BOOL                hasPendingRead;
    uint8_t*            pendingBuf;
    DWORD               pendingLen;
    LPOVERLAPPED        pendingOv;
} WleHidHandleCtx;

#define MAX_VIRTUAL_HANDLES 8
static WleHidHandleCtx* g_handles[MAX_VIRTUAL_HANDLES] = {0};
static CRITICAL_SECTION g_handleTableLock;

// ============================================================================
// Shared Memory & Target IP Resolution
// ============================================================================
static void openOrCreateSharedMemory(void) {
    if (g_pShm) return;
    g_hShmMap = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE,
                                   0, sizeof(wle_shared_state_t), WLE_SHM_NAME);
    if (g_hShmMap) {
        BOOL existed = (GetLastError() == ERROR_ALREADY_EXISTS);
        g_pShm = (wle_shared_state_t*)MapViewOfFile(g_hShmMap, FILE_MAP_ALL_ACCESS,
                                                    0, 0, sizeof(wle_shared_state_t));
        if (g_pShm && !existed) {
            memset(g_pShm, 0, sizeof(wle_shared_state_t));
            g_pShm->magic       = WLE_MAGIC_SHM;
            g_pShm->struct_size = sizeof(wle_shared_state_t);
            g_pShm->dap_port    = WLE_DAP_TCP_PORT;
        }
    }
}

static BOOL getActiveWirelessTarget(char* outIp, size_t ipCap, uint16_t* outPort, char* outName, size_t nameCap) {
    openOrCreateSharedMemory();
    if (g_pShm && g_pShm->magic == WLE_MAGIC_SHM && g_pShm->target_ip_str[0] != '\0') {
        strncpy(outIp, g_pShm->target_ip_str, ipCap - 1);
        outIp[ipCap - 1] = '\0';
        *outPort = g_pShm->dap_port ? g_pShm->dap_port : WLE_DAP_TCP_PORT;
        strncpy(outName, g_pShm->device_name[0] ? g_pShm->device_name : "ESP-WLE-Debug", nameCap - 1);
        outName[nameCap - 1] = '\0';
        return TRUE;
    }

    // Fallback: check last_target.txt in same directory as this DLL
    char path[MAX_PATH] = {0};
    GetModuleFileNameA(g_hSelfModule, path, MAX_PATH);
    char* slash = strrchr(path, '\\');
    if (slash) {
        strcpy(slash + 1, "last_target.txt");
        FILE* fp = fopen(path, "r");
        if (fp) {
            char line[128] = {0};
            if (fgets(line, sizeof(line), fp)) {
                char ip[32] = {0}, name[32] = "ESP-WLE-Debug";
                int port = WLE_DAP_TCP_PORT;
                if (sscanf(line, "%31[^:]:%d:%31[^\r\n]", ip, &port, name) >= 1 && ip[0]) {
                    strncpy(outIp, ip, ipCap - 1);
                    *outPort = (uint16_t)port;
                    strncpy(outName, name, nameCap - 1);
                    fclose(fp);
                    return TRUE;
                }
            }
            fclose(fp);
        }
    }
    return FALSE;
}

static void updateKeilTelemetry(const uint8_t* dapReq, size_t reqLen,
                                const uint8_t* dapResp, size_t respLen) {
    if (!g_pShm || reqLen == 0) return;
    g_pShm->keil_pid            = GetCurrentProcessId();
    g_pShm->keil_session_active = 1;
    g_pShm->keil_last_update_ms = GetTickCount64();

    uint8_t cmd = dapReq[0];
    if (cmd == 0x02) { // ID_DAP_Connect
        g_pShm->keil_stage = 1;
        g_pShm->keil_session_bytes = 0;
        g_pShm->keil_block_write_cnt = 0;
        strncpy(g_pShm->keil_status_text, "Keil 已建立无线 SWD 连接", sizeof(g_pShm->keil_status_text) - 1);
    } else if (cmd == 0x03) { // ID_DAP_Disconnect
        g_pShm->keil_stage = 0;
        g_pShm->keil_session_active = 0;
        strncpy(g_pShm->keil_status_text, "Keil 会话已结束", sizeof(g_pShm->keil_status_text) - 1);
    } else if (cmd == 0x11 && reqLen >= 5) { // ID_DAP_SWJ_Clock
        uint32_t hz = (uint32_t)dapReq[1] | ((uint32_t)dapReq[2] << 8) |
                      ((uint32_t)dapReq[3] << 16) | ((uint32_t)dapReq[4] << 24);
        g_pShm->keil_swj_clock_hz = hz;
    } else if (cmd == 0x06 && reqLen >= 5) { // ID_DAP_TransferBlock
        uint16_t cnt = (uint16_t)dapReq[2] | ((uint16_t)dapReq[3] << 8);
        uint8_t  rb  = dapReq[4];
        uint32_t bytes = (uint32_t)cnt * 4U;
        if (rb & 0x02) {
            g_pShm->keil_rx_bytes += bytes;
        } else {
            g_pShm->keil_stage = 2;
            g_pShm->keil_block_write_cnt++;
            g_pShm->keil_tx_bytes += bytes;
            g_pShm->keil_session_bytes += bytes;
            snprintf(g_pShm->keil_status_text, sizeof(g_pShm->keil_status_text),
                     "Keil 正在高速烧录/写入数据 (%llu KB)",
                     (unsigned long long)(g_pShm->keil_session_bytes / 1024ULL));
        }
    } else if (cmd == 0x05 && reqLen >= 4) { // ID_DAP_Transfer
        if (g_pShm->keil_stage == 1) {
            g_pShm->keil_stage = 3;
            strncpy(g_pShm->keil_status_text, "Keil 在线调试会话运行中", sizeof(g_pShm->keil_status_text) - 1);
        }
        // Capture DPIDR read (reqCount==1, reqByte==0x02 -> DP 0x00 Read)
        if (dapReq[2] >= 1 && dapReq[3] == 0x02 && respLen >= 7 && dapResp[2] == 0x01) {
            uint32_t dpidr = (uint32_t)dapResp[3] | ((uint32_t)dapResp[4] << 8) |
                             ((uint32_t)dapResp[5] << 16) | ((uint32_t)dapResp[6] << 24);
            if ((dpidr & 0x0FFFu) != 0) {
                g_pShm->keil_target_dpidr = dpidr;
            }
        }
    } else if (cmd == 0x7F && reqLen >= 4) { // ID_DAP_ExecuteCommands (batched!)
        // Scan subcommands for block write byte accounting
        if (g_pShm->keil_stage == 1) g_pShm->keil_stage = 3;
        g_pShm->keil_tx_bytes += reqLen;
    }
}

// ============================================================================
// Virtual Handle Management & TCP :3240 Transport
// ============================================================================
static WleHidHandleCtx* lookupVirtualHandle(HANDLE h) {
    if (!h || h == INVALID_HANDLE_VALUE) return NULL;
    WleHidHandleCtx* found = NULL;
    EnterCriticalSection(&g_handleTableLock);
    for (int i = 0; i < MAX_VIRTUAL_HANDLES; ++i) {
        if (g_handles[i] && g_handles[i]->hKernelDummyEvent == h) {
            found = g_handles[i];
            break;
        }
    }
    LeaveCriticalSection(&g_handleTableLock);
    return found;
}

static SOCKET connectWirelessDapSocket(void) {
    char ip[32] = {0}, name[32] = {0};
    uint16_t port = WLE_DAP_TCP_PORT;
    if (!getActiveWirelessTarget(ip, sizeof(ip), &port, name, sizeof(name))) {
        return INVALID_SOCKET;
    }

    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return INVALID_SOCKET;

    int nodelay = 1;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (const char*)&nodelay, sizeof(nodelay));

    // Non-blocking 1.5s connect timeout so Keil UI stays snappy if ESP32 is offline
    u_long nonBlock = 1;
    ioctlsocket(s, FIONBIO, &nonBlock);

    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port   = htons(port);
    addr.sin_addr.s_addr = inet_addr(ip);

    connect(s, (struct sockaddr*)&addr, sizeof(addr));
    fd_set wfds;
    FD_ZERO(&wfds);
    FD_SET(s, &wfds);
    struct timeval tv = { 1, 500000 };
    if (select(0, NULL, &wfds, NULL, &tv) <= 0) {
        closesocket(s);
        return INVALID_SOCKET;
    }
    int soErr = 0;
    int errLen = sizeof(soErr);
    getsockopt(s, SOL_SOCKET, SO_ERROR, (char*)&soErr, &errLen);
    if (soErr != 0) {
        closesocket(s);
        return INVALID_SOCKET;
    }

    nonBlock = 0;
    ioctlsocket(s, FIONBIO, &nonBlock);
    DWORD rwTimeoutMs = 8000;
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char*)&rwTimeoutMs, sizeof(rwTimeoutMs));
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, (const char*)&rwTimeoutMs, sizeof(rwTimeoutMs));
    return s;
}

static BOOL sendAllTcp(SOCKET s, const uint8_t* buf, int len) {
    int sent = 0;
    while (sent < len) {
        int n = send(s, (const char*)(buf + sent), len - sent, 0);
        if (n <= 0) return FALSE;
        sent += n;
    }
    return TRUE;
}

static BOOL recvAllTcp(SOCKET s, uint8_t* buf, int len) {
    int got = 0;
    while (got < len) {
        int n = recv(s, (char*)(buf + got), len - got, 0);
        if (n <= 0) return FALSE;
        got += n;
    }
    return TRUE;
}

// ============================================================================
// Hooked SETUPAPI / HID / KERNEL32 Functions for Isolated CMSIS_DAP_CORE.dll
// ============================================================================
static HDEVINFO WINAPI Hook_SetupDiGetClassDevsA(
    const GUID* ClassGuid, PCSTR Enumerator, HWND hwndParent, DWORD Flags)
{
    (void)Enumerator; (void)hwndParent; (void)Flags;
    if (ClassGuid && memcmp(ClassGuid, &kHidClassGuid, sizeof(GUID)) == 0) {
        return WLE_FAKE_HDEVINFO_HID;
    }
    return WLE_FAKE_HDEVINFO_EMPTY;
}

static BOOL WINAPI Hook_SetupDiEnumDeviceInterfaces(
    HDEVINFO DeviceInfoSet, PSP_DEVINFO_DATA DeviceInfoData,
    const GUID* InterfaceClassGuid, DWORD MemberIndex,
    PSP_DEVICE_INTERFACE_DATA DeviceInterfaceData)
{
    (void)DeviceInfoData; (void)InterfaceClassGuid;
    if (DeviceInfoSet == WLE_FAKE_HDEVINFO_HID && MemberIndex == 0) {
        char ip[32], name[32];
        uint16_t port = 0;
        if (getActiveWirelessTarget(ip, sizeof(ip), &port, name, sizeof(name))) {
            if (DeviceInterfaceData) {
                DeviceInterfaceData->InterfaceClassGuid = kHidClassGuid;
                DeviceInterfaceData->Flags = SPINT_ACTIVE | SPINT_DEFAULT;
                DeviceInterfaceData->Reserved = 0;
            }
            return TRUE;
        }
    }
    SetLastError(ERROR_NO_MORE_ITEMS);
    return FALSE;
}

static BOOL WINAPI Hook_SetupDiGetDeviceInterfaceDetailA(
    HDEVINFO DeviceInfoSet, PSP_DEVICE_INTERFACE_DATA DeviceInterfaceData,
    PSP_DEVICE_INTERFACE_DETAIL_DATA_A DeviceInterfaceDetailData,
    DWORD DeviceInterfaceDetailDataSize, PDWORD RequiredSize,
    PSP_DEVINFO_DATA DeviceInfoData)
{
    (void)DeviceInterfaceData;
    if (DeviceInfoSet != WLE_FAKE_HDEVINFO_HID) {
        SetLastError(ERROR_INVALID_HANDLE);
        return FALSE;
    }
    DWORD needed = (DWORD)(offsetof(SP_DEVICE_INTERFACE_DETAIL_DATA_A, DevicePath) +
                           strlen(WLE_VIRTUAL_DEV_PATH_A) + 1);
    if (RequiredSize) *RequiredSize = needed;
    if (DeviceInfoData) {
        DeviceInfoData->DevInst = 1;
        DeviceInfoData->ClassGuid = kHidClassGuid;
    }
    if (!DeviceInterfaceDetailData || DeviceInterfaceDetailDataSize < needed) {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        return FALSE;
    }
    strcpy(DeviceInterfaceDetailData->DevicePath, WLE_VIRTUAL_DEV_PATH_A);
    return TRUE;
}

static BOOL WINAPI Hook_SetupDiDestroyDeviceInfoList(HDEVINFO DeviceInfoSet) {
    if (DeviceInfoSet == WLE_FAKE_HDEVINFO_HID || DeviceInfoSet == WLE_FAKE_HDEVINFO_EMPTY) {
        return TRUE;
    }
    return SetupDiDestroyDeviceInfoList(DeviceInfoSet);
}

// --- HID.DLL Hooks ---
static void WINAPI Hook_HidD_GetHidGuid(LPGUID HidGuid) {
    if (HidGuid) *HidGuid = kHidClassGuid;
}

static BOOLEAN WINAPI Hook_HidD_GetAttributes(HANDLE HidDeviceObject, PHIDD_ATTRIBUTES Attributes) {
    if (lookupVirtualHandle(HidDeviceObject) && Attributes) {
        Attributes->VendorID      = 0xC251;
        Attributes->ProductID     = 0xF001;
        Attributes->VersionNumber = 0x0211;
        return TRUE;
    }
    return FALSE;
}

static BOOLEAN WINAPI Hook_HidD_GetProductString(HANDLE HidDeviceObject, PVOID Buffer, ULONG BufferLength) {
    if (lookupVirtualHandle(HidDeviceObject) && Buffer && BufferLength >= 64) {
        const wchar_t* prod = L"ESP-WLE-Debug CMSIS-DAP";
        wcsncpy((wchar_t*)Buffer, prod, BufferLength / sizeof(wchar_t) - 1);
        ((wchar_t*)Buffer)[BufferLength / sizeof(wchar_t) - 1] = L'\0';
        return TRUE;
    }
    return FALSE;
}

static BOOLEAN WINAPI Hook_HidD_GetSerialNumberString(HANDLE HidDeviceObject, PVOID Buffer, ULONG BufferLength) {
    if (lookupVirtualHandle(HidDeviceObject) && Buffer && BufferLength >= 64) {
        char ip[32] = "0.0.0.0", name[32] = "ESP-WLE";
        uint16_t port = WLE_DAP_TCP_PORT;
        getActiveWirelessTarget(ip, sizeof(ip), &port, name, sizeof(name));
        char combined[80];
        snprintf(combined, sizeof(combined), "%s [%s]", name, ip);
        MultiByteToWideChar(CP_UTF8, 0, combined, -1, (wchar_t*)Buffer, (int)(BufferLength / sizeof(wchar_t)));
        return TRUE;
    }
    return FALSE;
}

static BOOLEAN WINAPI Hook_HidD_GetPreparsedData(HANDLE HidDeviceObject, PHIDP_PREPARSED_DATA* PreparsedData) {
    if (lookupVirtualHandle(HidDeviceObject) && PreparsedData) {
        *PreparsedData = WLE_FAKE_PREPARSED;
        return TRUE;
    }
    return FALSE;
}

static BOOLEAN WINAPI Hook_HidD_FreePreparsedData(PHIDP_PREPARSED_DATA PreparsedData) {
    (void)PreparsedData;
    return TRUE;
}

static LONG WINAPI Hook_HidP_GetCaps(PHIDP_PREPARSED_DATA PreparsedData, PHIDP_CAPS Capabilities) {
    if (PreparsedData == WLE_FAKE_PREPARSED && Capabilities) {
        memset(Capabilities, 0, sizeof(HIDP_CAPS));
        Capabilities->Usage                  = 0x0001;
        Capabilities->UsagePage              = 0xFF00;
        Capabilities->InputReportByteLength  = WLE_REPORT_BYTE_LEN;
        Capabilities->OutputReportByteLength = WLE_REPORT_BYTE_LEN;
        return HIDP_STATUS_SUCCESS;
    }
    return 0;
}

static BOOLEAN WINAPI Hook_HidD_SetNumInputBuffers(HANDLE HidDeviceObject, ULONG NumberBuffers) {
    (void)HidDeviceObject; (void)NumberBuffers;
    return TRUE;
}

static BOOLEAN WINAPI Hook_HidD_FlushQueue(HANDLE HidDeviceObject) {
    WleHidHandleCtx* ctx = lookupVirtualHandle(HidDeviceObject);
    if (ctx) {
        EnterCriticalSection(&ctx->ioLock);
        ctx->qHead = ctx->qTail = ctx->qCount = 0;
        LeaveCriticalSection(&ctx->ioLock);
    }
    return TRUE;
}

static SOCKET ensureSharedDapSocketLocked(void) {
    if (g_sharedTcpSock != INVALID_SOCKET) {
        return g_sharedTcpSock;
    }
    g_sharedTcpSock = connectWirelessDapSocket();
    return g_sharedTcpSock;
}

static uint32_t getWirelessSwdClockCapHz(void) {
    openOrCreateSharedMemory();
    uint32_t cap = 1000000U;
    if (g_pShm && g_pShm->magic == WLE_MAGIC_SHM && g_pShm->swd_clock_cap_khz > 0) {
        cap = (uint32_t)g_pShm->swd_clock_cap_khz * 1000U;
    }
    if (cap < 10000U) cap = 10000U;
    if (cap > 4000000U) cap = 4000000U;
    return cap;
}

// Clamp aggressive Keil CMSIS-DAP defaults before sending over wireless TCP so
// both new and already-flashed ESP firmware stay stable on noisy/2-wire targets.
static BOOL sanitizeDapCommandForWireless(const uint8_t* request, uint16_t requestLen,
                                          uint8_t* outBuf, uint16_t* outLen) {
    if (requestLen == 0 || requestLen > WLE_REPORT_BYTE_LEN - 1) return FALSE;
    uint8_t cmd = request[0];
    if (cmd == 0x11 && requestLen >= 5) { // ID_DAP_SWJ_Clock
        uint32_t reqHz = (uint32_t)request[1] | ((uint32_t)request[2] << 8) |
                         ((uint32_t)request[3] << 16) | ((uint32_t)request[4] << 24);
        uint32_t capHz = getWirelessSwdClockCapHz();
        uint32_t effHz = (reqHz == 0 || reqHz > capHz) ? capHz : reqHz;
        if (effHz < 10000U) effHz = 10000U;
        memcpy(outBuf, request, requestLen);
        outBuf[1] = (uint8_t)(effHz & 0xFF);
        outBuf[2] = (uint8_t)((effHz >> 8) & 0xFF);
        outBuf[3] = (uint8_t)((effHz >> 16) & 0xFF);
        outBuf[4] = (uint8_t)((effHz >> 24) & 0xFF);
        *outLen = requestLen;
        return TRUE;
    }
    if (cmd == 0x04 && requestLen >= 6) { // ID_DAP_TransferConfigure
        memcpy(outBuf, request, requestLen);
        if (outBuf[1] < 4) outBuf[1] = 4; // Minimum 4 idle cycles
        uint16_t waitRetry = (uint16_t)outBuf[2] | ((uint16_t)outBuf[3] << 8);
        if (waitRetry < 200) {
            outBuf[2] = 0xC8;
            outBuf[3] = 0x00;
        }
        *outLen = requestLen;
        return TRUE;
    }
    if (cmd == 0x10 && requestLen >= 7) { // ID_DAP_SWJ_Pins
        memcpy(outBuf, request, requestLen);
        uint32_t pinWaitUs = (uint32_t)outBuf[3] | ((uint32_t)outBuf[4] << 8) |
                             ((uint32_t)outBuf[5] << 16) | ((uint32_t)outBuf[6] << 24);
        if (pinWaitUs > 200000U) {
            pinWaitUs = 200000U; // 200 ms cap protects older ESP8266 FW from SW WDT
            outBuf[3] = (uint8_t)(pinWaitUs & 0xFF);
            outBuf[4] = (uint8_t)((pinWaitUs >> 8) & 0xFF);
            outBuf[5] = (uint8_t)((pinWaitUs >> 16) & 0xFF);
            outBuf[6] = (uint8_t)((pinWaitUs >> 24) & 0xFF);
        }
        *outLen = requestLen;
        return TRUE;
    }
    return FALSE;
}

// Prepare a DAP_Transfer packet for the ESP-WLE firmware's per-packet match
// mask scope. Returns TRUE when a synthetic MATCH_MASK write was prepended.
static BOOL prepareDapTransferWithMatchMask(const uint8_t* request, uint16_t requestLen,
                                            uint8_t* sendBuffer, uint16_t* sendLen) {
    if (requestLen < 3 || request[0] != 0x05) return FALSE;
    uint8_t count = request[2];
    size_t pos = 3;
    BOOL hasMatchValue = FALSE;
    BOOL hasMaskWrite = FALSE;
    uint32_t maskAtStart = g_persistentMatchMask;
    uint32_t lastMask = maskAtStart;

    for (uint8_t i = 0; i < count; ++i) {
        if (pos >= requestLen) return FALSE;
        uint8_t reqByte = request[pos++];
        if (reqByte & 0x02) { // RnW: optional MATCH_VALUE data
            if (reqByte & 0x10) {
                if (requestLen - pos < 4) return FALSE;
                pos += 4;
                hasMatchValue = TRUE;
            }
        } else { // Write: always carries 4 data bytes
            if (requestLen - pos < 4) return FALSE;
            uint32_t data = (uint32_t)request[pos] |
                            ((uint32_t)request[pos + 1] << 8) |
                            ((uint32_t)request[pos + 2] << 16) |
                            ((uint32_t)request[pos + 3] << 24);
            pos += 4;
            if (reqByte & 0x20) { // MATCH_MASK
                hasMaskWrite = TRUE;
                lastMask = data;
            }
        }
    }
    if (hasMaskWrite) g_persistentMatchMask = lastMask;
    if (!hasMatchValue || count == 0xFF) return FALSE;

    // Keep only the meaningful bytes, prepend [Write + MATCH_MASK, mask] and
    // increase the transfer count. Firmware response count is adjusted by -1.
    size_t newLen = pos + 5;
    if (newLen > WLE_REPORT_BYTE_LEN - 1) return FALSE;
    sendBuffer[0] = 0x05;
    sendBuffer[1] = request[1];
    sendBuffer[2] = (uint8_t)(count + 1);
    sendBuffer[3] = 0x20;
    sendBuffer[4] = (uint8_t)(maskAtStart & 0xFF);
    sendBuffer[5] = (uint8_t)((maskAtStart >> 8) & 0xFF);
    sendBuffer[6] = (uint8_t)((maskAtStart >> 16) & 0xFF);
    sendBuffer[7] = (uint8_t)((maskAtStart >> 24) & 0xFF);
    memcpy(sendBuffer + 8, request + 3, pos - 3);
    *sendLen = (uint16_t)newLen;
    return TRUE;
}

static void closeSharedDapSocket(void) {
    EnterCriticalSection(&g_sharedTcpLock);
    if (g_sharedTcpSock != INVALID_SOCKET) {
        closesocket(g_sharedTcpSock);
        g_sharedTcpSock = INVALID_SOCKET;
    }
    LeaveCriticalSection(&g_sharedTcpLock);
}

// --- KERNEL32.DLL I/O Hooks ---
static HANDLE WINAPI Hook_CreateFileA(
    LPCSTR lpFileName, DWORD dwDesiredAccess, DWORD dwShareMode,
    LPSECURITY_ATTRIBUTES lpSecurityAttributes, DWORD dwCreationDisposition,
    DWORD dwFlagsAndAttributes, HANDLE hTemplateFile)
{
    if (lpFileName && strstr(lpFileName, WLE_VIRTUAL_DEV_TOKEN) != NULL) {
        WleHidHandleCtx* ctx = (WleHidHandleCtx*)calloc(1, sizeof(WleHidHandleCtx));
        if (!ctx) {
            SetLastError(ERROR_NOT_ENOUGH_MEMORY);
            return INVALID_HANDLE_VALUE;
        }
        ctx->hKernelDummyEvent = CreateEventA(NULL, TRUE, FALSE, NULL);
        InitializeCriticalSection(&ctx->ioLock);

        if (dwDesiredAccess & (GENERIC_READ | GENERIC_WRITE)) {
            EnterCriticalSection(&g_sharedTcpLock);
            SOCKET s = ensureSharedDapSocketLocked();
            LeaveCriticalSection(&g_sharedTcpLock);
            if (s == INVALID_SOCKET) {
                DeleteCriticalSection(&ctx->ioLock);
                CloseHandle(ctx->hKernelDummyEvent);
                free(ctx);
                SetLastError(ERROR_DEVICE_NOT_CONNECTED);
                return INVALID_HANDLE_VALUE;
            }
        }

        EnterCriticalSection(&g_handleTableLock);
        int slot = -1;
        for (int i = 0; i < MAX_VIRTUAL_HANDLES; ++i) {
            if (g_handles[i] == NULL) {
                g_handles[i] = ctx;
                slot = i;
                break;
            }
        }
        LeaveCriticalSection(&g_handleTableLock);

        if (slot < 0) {
            DeleteCriticalSection(&ctx->ioLock);
            CloseHandle(ctx->hKernelDummyEvent);
            free(ctx);
            SetLastError(ERROR_TOO_MANY_OPEN_FILES);
            return INVALID_HANDLE_VALUE;
        }
        return ctx->hKernelDummyEvent;
    }

    return CreateFileA(lpFileName, dwDesiredAccess, dwShareMode,
                       lpSecurityAttributes, dwCreationDisposition,
                       dwFlagsAndAttributes, hTemplateFile);
}

static BOOL WINAPI Hook_WriteFile(
    HANDLE hFile, LPCVOID lpBuffer, DWORD nNumberOfBytesToWrite,
    LPDWORD lpNumberOfBytesWritten, LPOVERLAPPED lpOverlapped)
{
    WleHidHandleCtx* ctx = lookupVirtualHandle(hFile);
    if (!ctx) {
        return WriteFile(hFile, lpBuffer, nNumberOfBytesToWrite, lpNumberOfBytesWritten, lpOverlapped);
    }

    if (ctx->closing || !lpBuffer || nNumberOfBytesToWrite < 2) {
        SetLastError(ERROR_GEN_FAILURE);
        return FALSE;
    }

    // Strip 1-byte Windows HID Report ID (lpBuffer[0] == 0x00)
    const uint8_t* rawBuf = (const uint8_t*)lpBuffer;
    const uint8_t* dapPay = rawBuf + 1;
    uint16_t       dapLen = (uint16_t)(nNumberOfBytesToWrite - 1);
    if (dapLen > 1024) dapLen = 1024;
#ifdef WLE_TRACE_DAP
    traceEvent("WRITE_START len=%lu cmd=0x%02X", (unsigned long)nNumberOfBytesToWrite, dapPay[0]);
#endif

    uint8_t respHdr[4] = {0};
    uint8_t respReport[WLE_REPORT_BYTE_LEN];
    memset(respReport, 0, sizeof(respReport));
    uint16_t respLen = 0;
    BOOL ok = FALSE;
    uint8_t composed[WLE_REPORT_BYTE_LEN];
    const uint8_t* dapSend = dapPay;
    uint16_t dapSendLen = dapLen;
    BOOL injectedMatchMask = FALSE;

    EnterCriticalSection(&g_sharedTcpLock);
    if (sanitizeDapCommandForWireless(dapPay, dapLen, composed, &dapSendLen)) {
        dapSend = composed;
    } else if (prepareDapTransferWithMatchMask(dapPay, dapLen, composed, &dapSendLen)) {
        dapSend = composed;
        injectedMatchMask = TRUE;
    }
    uint8_t frameHdr[4] = {
        WLE_DAP_FRAME_SYNC0,
        WLE_DAP_FRAME_SYNC1,
        (uint8_t)(dapSendLen & 0xFF),
        (uint8_t)(dapSendLen >> 8)
    };
    for (int attempt = 0; attempt < 2 && !ok; ++attempt) {
        SOCKET s = ensureSharedDapSocketLocked();
        if (s == INVALID_SOCKET) break;
        ok = sendAllTcp(s, frameHdr, 4) && sendAllTcp(s, dapSend, dapSendLen);
        if (ok) {
            ok = recvAllTcp(s, respHdr, 4);
            if (ok && respHdr[0] == WLE_DAP_FRAME_SYNC0 && respHdr[1] == WLE_DAP_FRAME_SYNC1) {
                respLen = (uint16_t)respHdr[2] | ((uint16_t)respHdr[3] << 8);
                if (respLen <= 1024) {
                    if (respLen > 0) ok = recvAllTcp(s, respReport + 1, respLen);
                } else {
                    ok = FALSE;
                }
            } else {
                ok = FALSE;
            }
        }
        if (!ok) {
            closesocket(g_sharedTcpSock);
            g_sharedTcpSock = INVALID_SOCKET;
        }
    }
    if (ok && injectedMatchMask && respLen >= 2 &&
        respReport[1] == 0x05 && respReport[2] > 0) {
        // Remove the synthetic MATCH_MASK transfer from the reported count so
        // Keil's CMSIS-DAP core sees the exact count it requested.
        respReport[2]--;
    }
    if (ok && dapSendLen >= 1 && dapSend[0] == 0x03) {
        // ID_DAP_Disconnect: release TCP :3240 cleanly so PC Client can also use SWD!
        closesocket(g_sharedTcpSock);
        g_sharedTcpSock = INVALID_SOCKET;
    }
#ifdef WLE_TRACE_DAP
    traceDapFrame(dapSend, dapSendLen, respReport + 1, respLen, ok,
                  ctx->hasPendingRead, ctx->qCount);
#endif
    LeaveCriticalSection(&g_sharedTcpLock);

    if (!ok) {
        SetLastError(ERROR_DEVICE_NOT_CONNECTED);
        return FALSE;
    }

    EnterCriticalSection(&ctx->ioLock);
    if (injectedMatchMask) {
        updateKeilTelemetry(dapPay, dapLen, respReport + 1, respLen);
    } else {
        updateKeilTelemetry(dapSend, dapSendLen, respReport + 1, respLen);
    }

    // Deliver response either directly to a waiting overlapped ReadFile, or into respQueue!
    if (ctx->hasPendingRead) {
        DWORD copyLen = (ctx->pendingLen < WLE_REPORT_BYTE_LEN) ? ctx->pendingLen : WLE_REPORT_BYTE_LEN;
        memcpy(ctx->pendingBuf, respReport, copyLen);
        LPOVERLAPPED rOv = ctx->pendingOv;
        ctx->hasPendingRead = FALSE;
        ctx->pendingBuf = NULL;
        ctx->pendingOv  = NULL;
        if (rOv) {
            rOv->Internal     = 0; // STATUS_SUCCESS
            rOv->InternalHigh = copyLen;
            if (rOv->hEvent) SetEvent(rOv->hEvent);
        }
    } else if (ctx->qCount < MAX_RESP_QUEUE) {
        memcpy(ctx->respQueue[ctx->qTail], respReport, WLE_REPORT_BYTE_LEN);
        ctx->qTail = (ctx->qTail + 1) % MAX_RESP_QUEUE;
        ctx->qCount++;
    }

    LeaveCriticalSection(&ctx->ioLock);

    if (lpNumberOfBytesWritten) *lpNumberOfBytesWritten = nNumberOfBytesToWrite;
    if (lpOverlapped) {
        lpOverlapped->Internal     = 0;
        lpOverlapped->InternalHigh = nNumberOfBytesToWrite;
        if (lpOverlapped->hEvent) SetEvent(lpOverlapped->hEvent);
    }
    return TRUE;
}

static BOOL WINAPI Hook_ReadFile(
    HANDLE hFile, LPVOID lpBuffer, DWORD nNumberOfBytesToRead,
    LPDWORD lpNumberOfBytesRead, LPOVERLAPPED lpOverlapped)
{
    WleHidHandleCtx* ctx = lookupVirtualHandle(hFile);
    if (!ctx) {
        return ReadFile(hFile, lpBuffer, nNumberOfBytesToRead, lpNumberOfBytesRead, lpOverlapped);
    }

    EnterCriticalSection(&ctx->ioLock);
    if (ctx->closing) {
        LeaveCriticalSection(&ctx->ioLock);
        SetLastError(ERROR_OPERATION_ABORTED);
        return FALSE;
    }

    if (ctx->qCount > 0) {
        DWORD copyLen = (nNumberOfBytesToRead < WLE_REPORT_BYTE_LEN) ? nNumberOfBytesToRead : WLE_REPORT_BYTE_LEN;
        memcpy(lpBuffer, ctx->respQueue[ctx->qHead], copyLen);
        ctx->qHead = (ctx->qHead + 1) % MAX_RESP_QUEUE;
        ctx->qCount--;
#ifdef WLE_TRACE_DAP
        traceEvent("READ_FROM_Q q_left=%d len=%lu", ctx->qCount, (unsigned long)copyLen);
#endif
        LeaveCriticalSection(&ctx->ioLock);

        if (lpNumberOfBytesRead) *lpNumberOfBytesRead = copyLen;
        if (lpOverlapped) {
            lpOverlapped->Internal     = 0;
            lpOverlapped->InternalHigh = copyLen;
            if (lpOverlapped->hEvent) SetEvent(lpOverlapped->hEvent);
        }
        return TRUE;
    }

    // Queue empty: if Overlapped I/O, park as ERROR_IO_PENDING until WriteFile receives ESP32 response!
    if (lpOverlapped) {
#ifdef WLE_TRACE_DAP
        if (ctx->hasPendingRead) traceEvent("READ_PENDING_CLOBBER prev_ov=%p new_ov=%p", ctx->pendingOv, lpOverlapped);
        else traceEvent("READ_PENDING_PARK ov=%p", lpOverlapped);
#endif
        lpOverlapped->Internal     = 0x00000103L; // STATUS_PENDING
        lpOverlapped->InternalHigh = 0;
        if (lpOverlapped->hEvent) ResetEvent(lpOverlapped->hEvent);
        ctx->hasPendingRead = TRUE;
        ctx->pendingBuf     = (uint8_t*)lpBuffer;
        ctx->pendingLen     = nNumberOfBytesToRead;
        ctx->pendingOv      = lpOverlapped;
        LeaveCriticalSection(&ctx->ioLock);
        SetLastError(ERROR_IO_PENDING);
        return FALSE;
    }

    LeaveCriticalSection(&ctx->ioLock);
    if (lpNumberOfBytesRead) *lpNumberOfBytesRead = 0;
    return FALSE;
}

static BOOL WINAPI Hook_GetOverlappedResult(
    HANDLE hFile, LPOVERLAPPED lpOverlapped,
    LPDWORD lpNumberOfBytesTransferred, BOOL bWait)
{
    WleHidHandleCtx* ctx = lookupVirtualHandle(hFile);
    if (!ctx) {
        return GetOverlappedResult(hFile, lpOverlapped, lpNumberOfBytesTransferred, bWait);
    }
    if (!lpOverlapped) {
        SetLastError(ERROR_INVALID_PARAMETER);
        return FALSE;
    }
    if (lpOverlapped->Internal == 0x00000103L) { // STATUS_PENDING
        if (!bWait) {
            SetLastError(ERROR_IO_INCOMPLETE);
            return FALSE;
        }
        if (lpOverlapped->hEvent) {
            WaitForSingleObject(lpOverlapped->hEvent, INFINITE);
        }
    }
    if (lpOverlapped->Internal != 0) {
        SetLastError(ERROR_OPERATION_ABORTED);
        return FALSE;
    }
    if (lpNumberOfBytesTransferred) {
        *lpNumberOfBytesTransferred = (DWORD)lpOverlapped->InternalHigh;
    }
    return TRUE;
}

static BOOL WINAPI Hook_CancelIo(HANDLE hFile) {
    WleHidHandleCtx* ctx = lookupVirtualHandle(hFile);
    if (!ctx) {
        return CancelIo(hFile);
    }
    EnterCriticalSection(&ctx->ioLock);
#ifdef WLE_TRACE_DAP
    traceEvent("CANCEL_IO hadPending=%d", ctx->hasPendingRead ? 1 : 0);
#endif
    if (ctx->hasPendingRead) {
        LPOVERLAPPED rOv = ctx->pendingOv;
        ctx->hasPendingRead = FALSE;
        ctx->pendingBuf = NULL;
        ctx->pendingOv  = NULL;
        if (rOv) {
            rOv->Internal     = 0xC0000120L; // STATUS_CANCELLED
            rOv->InternalHigh = 0;
            if (rOv->hEvent) SetEvent(rOv->hEvent);
        }
    }
    LeaveCriticalSection(&ctx->ioLock);
    return TRUE;
}

static BOOL WINAPI Hook_CloseHandle(HANDLE hObject) {
    WleHidHandleCtx* ctx = NULL;
    EnterCriticalSection(&g_handleTableLock);
    for (int i = 0; i < MAX_VIRTUAL_HANDLES; ++i) {
        if (g_handles[i] && g_handles[i]->hKernelDummyEvent == hObject) {
            ctx = g_handles[i];
            g_handles[i] = NULL;
            break;
        }
    }
    LeaveCriticalSection(&g_handleTableLock);

    if (!ctx) {
        return CloseHandle(hObject);
    }

    EnterCriticalSection(&ctx->ioLock);
#ifdef WLE_TRACE_DAP
    traceEvent("CLOSE_HANDLE hadPending=%d q=%d", ctx->hasPendingRead ? 1 : 0, ctx->qCount);
#endif
    ctx->closing = TRUE;
    if (ctx->hasPendingRead && ctx->pendingOv) {
        ctx->pendingOv->Internal = 0xC0000120L;
        if (ctx->pendingOv->hEvent) SetEvent(ctx->pendingOv->hEvent);
        ctx->hasPendingRead = FALSE;
    }
    LeaveCriticalSection(&ctx->ioLock);

    if (g_pShm && g_pShm->keil_pid == GetCurrentProcessId()) {
        g_pShm->keil_session_active = 0;
        g_pShm->keil_stage = 0;
    }

    DeleteCriticalSection(&ctx->ioLock);
    BOOL res = CloseHandle(ctx->hKernelDummyEvent);
    free(ctx);
    return res;
}

// ============================================================================
// Scoped IAT Patcher (patches ONLY CMSIS_DAP_CORE.dll in-memory image)
// ============================================================================
typedef struct {
    const char* dllName;
    const char* funcName;
    void*       hookProc;
} IatHookEntry;

static const IatHookEntry kIatHooks[] = {
    { "SETUPAPI.dll", "SetupDiGetClassDevsA",             (void*)Hook_SetupDiGetClassDevsA },
    { "SETUPAPI.dll", "SetupDiEnumDeviceInterfaces",      (void*)Hook_SetupDiEnumDeviceInterfaces },
    { "SETUPAPI.dll", "SetupDiGetDeviceInterfaceDetailA", (void*)Hook_SetupDiGetDeviceInterfaceDetailA },
    { "SETUPAPI.dll", "SetupDiDestroyDeviceInfoList",     (void*)Hook_SetupDiDestroyDeviceInfoList },

    { "HID.DLL",      "HidD_GetHidGuid",                  (void*)Hook_HidD_GetHidGuid },
    { "HID.DLL",      "HidD_GetAttributes",               (void*)Hook_HidD_GetAttributes },
    { "HID.DLL",      "HidD_GetProductString",            (void*)Hook_HidD_GetProductString },
    { "HID.DLL",      "HidD_GetSerialNumberString",       (void*)Hook_HidD_GetSerialNumberString },
    { "HID.DLL",      "HidD_GetPreparsedData",            (void*)Hook_HidD_GetPreparsedData },
    { "HID.DLL",      "HidD_FreePreparsedData",           (void*)Hook_HidD_FreePreparsedData },
    { "HID.DLL",      "HidP_GetCaps",                     (void*)Hook_HidP_GetCaps },
    { "HID.DLL",      "HidD_SetNumInputBuffers",          (void*)Hook_HidD_SetNumInputBuffers },
    { "HID.DLL",      "HidD_FlushQueue",                  (void*)Hook_HidD_FlushQueue },

    { "KERNEL32.dll", "CreateFileA",                      (void*)Hook_CreateFileA },
    { "KERNEL32.dll", "WriteFile",                        (void*)Hook_WriteFile },
    { "KERNEL32.dll", "ReadFile",                         (void*)Hook_ReadFile },
    { "KERNEL32.dll", "GetOverlappedResult",              (void*)Hook_GetOverlappedResult },
    { "KERNEL32.dll", "CancelIo",                         (void*)Hook_CancelIo },
    { "KERNEL32.dll", "CloseHandle",                      (void*)Hook_CloseHandle },
};

typedef struct {
    void** slotAddr;
    void*  origFunc;
} SavedIatSlot;

static SavedIatSlot g_savedIat[32];
static size_t       g_savedIatCount = 0;

static void patchModuleIat(HMODULE hMod) {
    if (!hMod) return;
    g_savedIatCount = 0;
    uint8_t* base = (uint8_t*)hMod;
    PIMAGE_DOS_HEADER dos = (PIMAGE_DOS_HEADER)base;
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) return;
    PIMAGE_NT_HEADERS nt = (PIMAGE_NT_HEADERS)(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE) return;

    DWORD impRva = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT].VirtualAddress;
    if (!impRva) return;

    PIMAGE_IMPORT_DESCRIPTOR desc = (PIMAGE_IMPORT_DESCRIPTOR)(base + impRva);
    for (; desc->Name != 0; ++desc) {
        const char* modName = (const char*)(base + desc->Name);
        PIMAGE_THUNK_DATA origThunk = (PIMAGE_THUNK_DATA)(base + (desc->OriginalFirstThunk ? desc->OriginalFirstThunk : desc->FirstThunk));
        PIMAGE_THUNK_DATA iatThunk  = (PIMAGE_THUNK_DATA)(base + desc->FirstThunk);

        for (; origThunk->u1.AddressOfData != 0; ++origThunk, ++iatThunk) {
            if (IMAGE_SNAP_BY_ORDINAL(origThunk->u1.Ordinal)) continue;
            PIMAGE_IMPORT_BY_NAME byName = (PIMAGE_IMPORT_BY_NAME)(base + origThunk->u1.AddressOfData);
            const char* fnName = (const char*)byName->Name;

            for (size_t i = 0; i < sizeof(kIatHooks) / sizeof(kIatHooks[0]); ++i) {
                if (_stricmp(modName, kIatHooks[i].dllName) == 0 &&
                    strcmp(fnName, kIatHooks[i].funcName) == 0) {
                    DWORD oldProt = 0;
                    if (VirtualProtect(&iatThunk->u1.Function, sizeof(ULONG_PTR), PAGE_READWRITE, &oldProt)) {
                        if (g_savedIatCount < 32) {
                            g_savedIat[g_savedIatCount].slotAddr = (void**)&iatThunk->u1.Function;
                            g_savedIat[g_savedIatCount].origFunc = (void*)iatThunk->u1.Function;
                            g_savedIatCount++;
                        }
                        iatThunk->u1.Function = (ULONG_PTR)kIatHooks[i].hookProc;
                        VirtualProtect(&iatThunk->u1.Function, sizeof(ULONG_PTR), oldProt, &oldProt);
                    }
                    break;
                }
            }
        }
    }
}

static void unpatchModuleIat(void) {
    for (size_t i = 0; i < g_savedIatCount; ++i) {
        DWORD oldProt = 0;
        if (VirtualProtect(g_savedIat[i].slotAddr, sizeof(ULONG_PTR), PAGE_READWRITE, &oldProt)) {
            *g_savedIat[i].slotAddr = g_savedIat[i].origFunc;
            VirtualProtect(g_savedIat[i].slotAddr, sizeof(ULONG_PTR), oldProt, &oldProt);
        }
    }
    g_savedIatCount = 0;
}

// ============================================================================
// 83 Zero-Overhead x86 Naked Trampolines -> CMSIS_DAP_CORE.dll
// ============================================================================
#define EXPORT_LIST(X) \
    X(0,  CMSIS_DAP_Atomic_Control) \
    X(1,  CMSIS_DAP_Atomic_Result) \
    X(2,  CMSIS_DAP_Capabilities) \
    X(3,  CMSIS_DAP_Commands) \
    X(4,  CMSIS_DAP_ConfigureDAP) \
    X(5,  CMSIS_DAP_ConfigureDebugger) \
    X(6,  CMSIS_DAP_ConfigureInterface) \
    X(7,  CMSIS_DAP_Connect) \
    X(8,  CMSIS_DAP_Delay) \
    X(9,  CMSIS_DAP_Detect) \
    X(10, CMSIS_DAP_DetectNumberOfDevices) \
    X(11, CMSIS_DAP_Disconnect) \
    X(12, CMSIS_DAP_GetDeviceIDList) \
    X(13, CMSIS_DAP_GetGUID) \
    X(14, CMSIS_DAP_GetInterfaceVersion) \
    X(15, CMSIS_DAP_GetNumberOfDevices) \
    X(16, CMSIS_DAP_Identify) \
    X(17, CMSIS_DAP_JTAG_GetIDCODEs) \
    X(18, CMSIS_DAP_JTAG_GetIRLengths) \
    X(19, CMSIS_DAP_JTAG_Sequence) \
    X(20, CMSIS_DAP_PC_Capture) \
    X(21, CMSIS_DAP_PC_GetChannelInfos) \
    X(22, CMSIS_DAP_PC_GetCommonFrequency) \
    X(23, CMSIS_DAP_PC_GetData) \
    X(24, CMSIS_DAP_PC_GetNumberOfChannels) \
    X(25, CMSIS_DAP_PC_GetValues) \
    X(26, CMSIS_DAP_ResetDAP) \
    X(27, CMSIS_DAP_SWD_Sequence) \
    X(28, CMSIS_DAP_SWJ_Clock) \
    X(29, CMSIS_DAP_SWJ_Pins) \
    X(30, CMSIS_DAP_SWJ_Sequence) \
    X(31, CMSIS_DAP_SWO_Baudrate) \
    X(32, CMSIS_DAP_SWO_Control) \
    X(33, CMSIS_DAP_SWO_Data) \
    X(34, CMSIS_DAP_SWO_Status) \
    X(35, CMSIS_DAP_WriteABORT) \
    X(36, DAP_Configure) \
    X(37, DAP_Connect) \
    X(38, DAP_DefineSequence) \
    X(39, DAP_Disconnect) \
    X(40, DAP_GetDAPIDList) \
    X(41, DAP_GetInterfaceVersion) \
    X(42, DAP_GetNumberOfDAPs) \
    X(43, DAP_GetSupportedHostStatusIDs) \
    X(44, DAP_GetSupportedOptimisationLevel) \
    X(45, DAP_HostStatus) \
    X(46, DAP_ReadReg) \
    X(47, DAP_RegAccessBlock) \
    X(48, DAP_RegReadBlock) \
    X(49, DAP_RegReadRepeat) \
    X(50, DAP_RegReadWaitForValue) \
    X(51, DAP_RegWriteBlock) \
    X(52, DAP_RegWriteRepeat) \
    X(53, DAP_RunSequence) \
    X(54, DAP_SetCommTimeout) \
    X(55, DAP_Target) \
    X(56, DAP_WriteReg) \
    X(57, RDDI_Close) \
    X(58, RDDI_GetLastError) \
    X(59, RDDI_Open) \
    X(60, RDDI_SetLogCallback) \
    X(61, StreamingTrace_Attach) \
    X(62, StreamingTrace_Connect) \
    X(63, StreamingTrace_Detach) \
    X(64, StreamingTrace_Disconnect) \
    X(65, StreamingTrace_Flush) \
    X(66, StreamingTrace_GetConfigItem) \
    X(67, StreamingTrace_GetSinkCount) \
    X(68, StreamingTrace_GetSinkDetails) \
    X(69, StreamingTrace_SetConfigItem) \
    X(70, StreamingTrace_Start) \
    X(71, StreamingTrace_Stop) \
    X(72, StreamingTrace_SubmitEventBuffer) \
    X(73, StreamingTrace_WaitForEvent) \
    X(74, ULINKPLUS_FW_Command) \
    X(75, ULINKPLUS_GetInterfaceVersion) \
    X(76, ULINKPLUS_GetTimestamp) \
    X(77, ULINKPLUS_IO_CaptureControl) \
    X(78, ULINKPLUS_IO_CaptureGetData) \
    X(79, ULINKPLUS_IO_CaptureStatus) \
    X(80, ULINKPLUS_IO_GetInputs) \
    X(81, ULINKPLUS_IO_GetPinMode) \
    X(82, ULINKPLUS_IO_SetPinMode)

#define NUM_EXPORTS 83
void* g_pfnTable[NUM_EXPORTS] = {0};

static const char* const kExportNames[NUM_EXPORTS] = {
#define AS_STR(idx, name) #name,
    EXPORT_LIST(AS_STR)
#undef AS_STR
};

void* __cdecl wleResolveCoreExport(int idx) {
    if (!g_coreLoaded) {
        EnterCriticalSection(&g_initLock);
        if (!g_coreLoaded) {
            WSADATA wsa;
            WSAStartup(MAKEWORD(2, 2), &wsa);
            openOrCreateSharedMemory();

            char corePath[MAX_PATH] = {0};
            GetModuleFileNameA(g_hSelfModule, corePath, MAX_PATH);
            char* slash = strrchr(corePath, '\\');
            if (slash) {
                strcpy(slash + 1, "CMSIS_DAP_CORE.dll");
            }
            g_hCoreModule = LoadLibraryA(corePath);
            if (g_hCoreModule) {
                patchModuleIat(g_hCoreModule);
                for (int i = 0; i < NUM_EXPORTS; ++i) {
                    g_pfnTable[i] = (void*)GetProcAddress(g_hCoreModule, kExportNames[i]);
                }
            }
            InterlockedExchange(&g_coreLoaded, 1);
        }
        LeaveCriticalSection(&g_initLock);
    }
    return (idx >= 0 && idx < NUM_EXPORTS) ? g_pfnTable[idx] : NULL;
}

#define DEFINE_TRAMPOLINE(idx, name) \
    __attribute__((naked)) void __cdecl name(void) { \
        __asm__ volatile ( \
            "movl _g_pfnTable + " #idx " * 4, %%eax\n\t" \
            "testl %%eax, %%eax\n\t" \
            "jnz 1f\n\t" \
            "pushl $" #idx "\n\t" \
            "call _wleResolveCoreExport\n\t" \
            "addl $4, %%esp\n\t" \
            "1:\n\t" \
            "jmpl *%%eax\n\t" \
            : : : "eax" \
        ); \
    }

EXPORT_LIST(DEFINE_TRAMPOLINE)

BOOL WINAPI DllMain(HINSTANCE hinstDLL, DWORD fdwReason, LPVOID lpvReserved) {
    (void)lpvReserved;
    if (fdwReason == DLL_PROCESS_ATTACH) {
        g_hSelfModule = hinstDLL;
        DisableThreadLibraryCalls(hinstDLL);
        InitializeCriticalSection(&g_initLock);
        InitializeCriticalSection(&g_handleTableLock);
        InitializeCriticalSection(&g_sharedTcpLock);
    } else if (fdwReason == DLL_PROCESS_DETACH) {
        if (g_hCoreModule) {
            unpatchModuleIat();
            if (lpvReserved == NULL) {
                FreeLibrary(g_hCoreModule);
            }
            g_hCoreModule = NULL;
        }
        closeSharedDapSocket();
        if (g_pShm) {
            if (g_pShm->keil_pid == GetCurrentProcessId()) {
                g_pShm->keil_session_active = 0;
                g_pShm->keil_stage = 0;
            }
            UnmapViewOfFile(g_pShm);
            g_pShm = NULL;
        }
        if (g_hShmMap) {
            CloseHandle(g_hShmMap);
            g_hShmMap = NULL;
        }
    }
    return TRUE;
}
