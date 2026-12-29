#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// ============================================================================
// ESP-WLE-Debug Cross-Platform Network & IPC Protocol v1
// ============================================================================

#define WLE_PROTO_VERSION           1

// Network Ports
#define WLE_DISCOVER_UDP_PORT       32400
#define WLE_DAP_TCP_PORT            3240
#define WLE_UART_TCP_PORT           3241
#define WLE_LOCAL_TCP_SERIAL_PORT   3242

// Magic Identifiers
#define WLE_MAGIC_DISCOVER_REQ      0x51524C57u // "WLRQ" (Little-Endian)
#define WLE_MAGIC_DISCOVER_RESP     0x53524C57u // "WLRS"
#define WLE_MAGIC_CTRL              0x43454C57u // "WLEC"
#define WLE_MAGIC_SHM               0x53454C57u // "WLES"

// elaphureLink Compatible Handshake Constants (on TCP :3240)
#define EL_LINK_IDENTIFIER          0x8a656c70u // Big-endian wire format check supported
#define EL_CMD_HANDSHAKE            0x00000000u
#define EL_DAP_VERSION              0x00000001u

// WLE Framed DAP Packet Prefix (allows unambiguous multi-byte TCP framing on :3240)
// Frame format: [0x57, 0x4C, uint16_le payload_len, payload[payload_len]]
// Note: Server auto-detects both elaphureLink handshake/raw CMSIS-DAP packets AND WLE framed batches!
#define WLE_DAP_FRAME_SYNC0         0x57u       // 'W'
#define WLE_DAP_FRAME_SYNC1         0x4Cu       // 'L'

// UART & Session Control Multiplexing Frame Types (on TCP :3241)
// Frame format: [uint8_t frame_type, uint16_le payload_len, payload[payload_len]]
#define WLE_UART_FRAME_AUTH_REQ     0x01u // Client -> ESP: wle_auth_req_t
#define WLE_UART_FRAME_AUTH_RESP    0x02u // ESP -> Client: wle_auth_resp_t
#define WLE_UART_FRAME_DATA         0x10u // Bidirectional raw UART serial bytes
#define WLE_UART_FRAME_CONFIG       0x11u // Client -> ESP: wle_uart_config_t
#define WLE_UART_FRAME_PING         0x20u // Bidirectional keepalive heartbeat
#define WLE_UART_FRAME_PONG         0x21u // Heartbeat reply with RSSI & stats
#define WLE_UART_FRAME_TARGET_RST   0x30u // Trigger hardware/SWD target reset

// Shared Memory Name (Windows Local Session Namespace - works between 64-bit Client & 32-bit Keil UV4)
#define WLE_SHM_NAME                "Local\\ESP_WLE_Debug_SharedState_v1"

#pragma pack(push, 1)

// 1. UDP Discovery Request (PC -> 255.255.255.255:32400)
typedef struct {
    uint32_t magic;              // WLE_MAGIC_DISCOVER_REQ
    uint8_t  proto_ver;          // WLE_PROTO_VERSION
    uint8_t  reserved[3];
    uint32_t nonce;              // Echoed back for latency measurement
} wle_discover_req_t;

// 2. UDP Discovery Response (ESP32-S3 -> PC unicast)
typedef struct {
    uint32_t magic;              // WLE_MAGIC_DISCOVER_RESP
    uint8_t  proto_ver;          // WLE_PROTO_VERSION
    uint8_t  busy;               // 0 = IDLE (available), 1 = BUSY (locked by a client)
    int8_t   rssi;               // WiFi RSSI in dBm
    uint8_t  led_mode;           // Current LED config mode
    uint32_t nonce;              // Echoed from request
    uint16_t dap_port;           // 3240
    uint16_t uart_port;          // 3241
    uint32_t uart_baud;          // Current configured UART baudrate
    char     device_name[32];    // Custom device name from Web Portal
    char     mac_str[18];        // "AA:BB:CC:DD:EE:FF"
    char     fw_version[16];     // e.g. "1.0.0-S3"
    char     owner_host[32];     // Hostname/IP of currently connected exclusive client
} wle_discover_resp_t;

// 3. 1-to-1 Exclusive Session Handshake (over TCP :3241)
typedef struct {
    uint32_t magic;              // WLE_MAGIC_CTRL
    uint8_t  proto_ver;          // WLE_PROTO_VERSION
    uint8_t  reserved[3];
    char     client_hostname[32];
} wle_auth_req_t;

typedef struct {
    uint32_t magic;              // WLE_MAGIC_CTRL
    uint8_t  accepted;           // 1 = Exclusive lock granted, 0 = Rejected (busy)
    int8_t   rssi;
    uint16_t reserved;
    uint32_t session_token;      // Assigned session token
    uint32_t current_baud;       // Active UART baudrate
    char     device_name[32];
    char     reject_reason[32];
} wle_auth_resp_t;

// 4. UART Configuration Payload (WLE_UART_FRAME_CONFIG)
typedef struct {
    uint32_t baudrate;           // e.g. 115200
    uint8_t  data_bits;          // 5, 6, 7, 8 (default 8)
    uint8_t  parity;             // 0=None, 1=Odd, 2=Even
    uint8_t  stop_bits;          // 1=1bit, 2=2bits
    uint8_t  reserved;
} wle_uart_config_t;

// 5. Heartbeat Pong Telemetry (WLE_UART_FRAME_PONG)
typedef struct {
    int8_t   rssi;
    uint8_t  dap_connected;      // 1 if TCP :3240 has an active stream (e.g. Keil)
    uint16_t reserved;
    uint64_t uart_rx_total;      // Bytes received by ESP UART RX from target MCU
    uint64_t uart_tx_total;      // Bytes transmitted by ESP UART TX to target MCU
    uint64_t dap_cmd_count;      // Total DAP commands executed
} wle_pong_stats_t;

// 6. elaphureLink Handshake Packet (Big-Endian fields on wire in standard elaphureLink)
typedef struct {
    uint32_t identifier;
    uint32_t command;
    uint32_t version;
} el_handshake_pkt_t;

// 7. Cross-Bitness Windows Named Shared Memory (x64 Client <-> x86 Keil UV4 CMSIS_DAP.dll)
// Uses fixed-width types so 32-bit and 64-bit processes have identical byte offsets!
typedef struct {
    uint32_t magic;                  // WLE_MAGIC_SHM
    uint32_t struct_size;            // sizeof(wle_shared_state_t)
    uint32_t client_connected;       // 1 = PC Client has an active exclusive ESP32-S3 session
    uint32_t target_ipv4_host_order; // e.g. 0xC0A80164 for 192.168.1.100
    char     target_ip_str[24];      // "192.168.1.100"
    uint16_t dap_port;               // 3240
    uint16_t swd_clock_cap_khz;      // Max SWD clock cap for Keil in kHz (0 = default 1000 kHz)
    uint32_t session_token;          // Shared token for same-host authentication
    char     device_name[32];        // "ESP-WLE-XXXX"

    // Real-time Telemetry written by 32-bit Keil CMSIS_DAP.dll -> displayed in 64-bit Client GUI!
    volatile uint32_t keil_pid;              // UV4.exe PID when active, 0 when disconnected
    volatile uint32_t keil_session_active;   // 1 = Keil currently holds DAP connection
    volatile uint32_t keil_stage;            // 0=Idle, 1=Connecting, 2=Programming/MemoryWrite, 3=Debugging
    volatile uint32_t keil_swj_clock_hz;     // Configured SWD clock in Keil
    volatile uint32_t keil_target_dpidr;     // Target DPIDR seen by Keil
    volatile uint32_t keil_block_write_cnt;  // Number of block writes in current session
    volatile uint64_t keil_tx_bytes;         // Total bytes written via DAP block/mem transfers
    volatile uint64_t keil_rx_bytes;         // Total bytes read via DAP block/mem transfers
    volatile uint64_t keil_session_bytes;    // Bytes written in current flash burst (for progress bar)
    volatile uint64_t keil_last_update_ms;   // GetTickCount64() timestamp from Keil DLL
    char     keil_status_text[64];           // Human-readable status string
} wle_shared_state_t;

#pragma pack(pop)

#ifdef __cplusplus
}
#endif
