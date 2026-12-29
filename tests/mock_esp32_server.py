#!/usr/bin/env python3
"""
Mock ESP32-S3 Wireless Debugger + Virtual STM32F103C8T6 Target Simulator
Simulates:
  - UDP :32400 Broadcast Discovery Responder
  - TCP :3241  1-to-1 Exclusive Session Lock + Bidirectional UART Echo & Config
  - TCP :3240  CMSIS-DAP v2.1.1 + WLE Framed SWD Server backed by 64KB Flash & 20KB SRAM
"""
import socket
import struct
import threading
import time
import sys

WLE_DISCOVER_UDP_PORT = 32400
WLE_DAP_TCP_PORT      = 3240
WLE_UART_TCP_PORT     = 3241

WLE_MAGIC_DISCOVER_REQ  = 0x51524C57
WLE_MAGIC_DISCOVER_RESP = 0x53524C57
WLE_MAGIC_CTRL          = 0x43454C57


class VirtualStm32Target:
    def __init__(self):
        self.dpidr = 0x1BA01477  # Cortex-M3 SW-DP
        self.dp_select = 0
        self.dp_ctrlstat = 0xF0000000
        self.ap_csw = 0x23000052
        self.ap_tar = 0
        self.dhcsr = (1 << 17) | (1 << 16)  # S_HALT | S_REGRDY
        self.dcrsr = 0
        self.dcrdr = 0
        self.demcr = 0
        self.core_regs = [0] * 32
        self.flash_cr = 0x80
        self.flash_sr = 0x00
        self.flash_ar = 0x08000000
        self.key_step = 0
        self.sram = bytearray(b"\x00" * (20 * 1024))      # 0x20000000 .. 0x20005000
        self.flash = bytearray(b"\xFF" * (128 * 1024))    # 0x08000000 .. 0x08020000

    def read_mem32(self, addr):
        if 0x08000000 <= addr <= 0x08020000 - 4:
            off = addr - 0x08000000
            return struct.unpack_from("<I", self.flash, off)[0]
        if 0x20000000 <= addr <= 0x20005000 - 4:
            off = addr - 0x20000000
            return struct.unpack_from("<I", self.sram, off)[0]
        if addr == 0xE000ED00:
            return 0x411FC231  # ARM Cortex-M3 r1p1
        if addr == 0xE0042000:
            return 0x20036410  # STM32F103 Medium-density DEV_ID=0x410
        if addr == 0x1FFFF7E0:
            return 0x00000040  # 64 KB Flash
        if addr == 0x1FFFF7E8:
            return 0x11223344
        if addr == 0x1FFFF7EC:
            return 0x55667788
        if addr == 0x1FFFF7F0:
            return 0x99AABBCC
        if addr == 0xE000EDF0:
            return self.dhcsr | (1 << 16)
        if addr == 0xE000EDF8:
            return self.dcrdr
        if addr == 0xE000EDFC:
            return self.demcr
        if addr == 0x40021000:
            return 0x00000003  # RCC_CR: HSION | HSIRDY
        if addr == 0x4002200C:
            return self.flash_sr
        if addr == 0x40022010:
            return self.flash_cr
        return 0

    def write_mem32(self, addr, val):
        if 0x20000000 <= addr <= 0x20005000 - 4:
            struct.pack_into("<I", self.sram, addr - 0x20000000, val)
            return
        if 0x08000000 <= addr <= 0x08020000 - 4:
            off = addr - 0x08000000
            cur = struct.unpack_from("<I", self.flash, off)[0]
            struct.pack_into("<I", self.flash, off, cur & val)
            return
        if addr == 0xE000EDF0:  # DHCSR
            if (val >> 16) == 0xA05F:
                if val & 0x02:
                    self.dhcsr |= (1 << 17)
                else:
                    # Simulate SRAM stub execution!
                    self._simulate_sram_stub()
                    self.dhcsr |= (1 << 17)  # Hit BKPT #0 immediately!
            return
        if addr == 0xE000EDF4:  # DCRSR
            reg_idx = val & 0x1F
            if val & (1 << 16):
                self.core_regs[reg_idx] = self.dcrdr
            else:
                self.dcrdr = self.core_regs[reg_idx]
            return
        if addr == 0xE000EDF8:  # DCRDR
            self.dcrdr = val
            return
        if addr == 0xE000EDFC:  # DEMCR
            self.demcr = val
            return
        if addr == 0xE000ED0C:  # SCB_AIRCR (SYSRESETREQ)
            if (val >> 16) == 0x05FA and (val & 0x04):
                if self.demcr & 0x01:  # VC_CORERESET
                    self.dhcsr |= (1 << 17)  # Stay halted after reset
            return
        if addr == 0x40022004:  # FLASH_KEYR
            if val == 0x45670123:
                self.key_step = 1
            elif val == 0xCDEF89AB and self.key_step == 1:
                self.flash_cr &= ~0x80
                self.key_step = 2
            return
        if addr == 0x4002200C:
            self.flash_sr = 0
            return
        if addr == 0x40022014:
            self.flash_ar = val
            return
        if addr == 0x40022010:
            self.flash_cr = val
            # Page Erase trigger (PER | STRT = 0x42)
            if (val & 0x42) == 0x42 and not (val & 0x80):
                p_off = (self.flash_ar - 0x08000000) & ~0x3FF
                if 0 <= p_off <= len(self.flash) - 1024:
                    self.flash[p_off:p_off + 1024] = b"\xFF" * 1024

    def _simulate_sram_stub(self):
        # Built-in STM32F1 stub puts R0=src_sram, R1=dst_flash, R2=halfword_count
        r0 = self.core_regs[0]
        r1 = self.core_regs[1]
        r2 = self.core_regs[2]
        if 0x20000000 <= r0 < 0x20005000 and 0x08000000 <= r1 < 0x08020000 and 0 < r2 <= 2048:
            src_off = r0 - 0x20000000
            dst_off = r1 - 0x08000000
            nbytes = r2 * 2
            for i in range(nbytes):
                self.flash[dst_off + i] &= self.sram[src_off + i]
        self.core_regs[0] = 0  # Return 0 = success


class MockEsp32Server:
    def __init__(self):
        self.target = VirtualStm32Target()
        self.lock = threading.Lock()
        self.busy = False
        self.owner_ip = ""
        self.owner_host = ""
        self.baud = 115200
        self.running = True

    def process_one_dap(self, req: bytes):
        cmd = req[0]
        if cmd == 0x00:  # ID_DAP_Info
            sub = req[1]
            if sub == 0x01:
                s = b"ESP-WLE\x00"
                return bytes([0x00, len(s)]) + s, 2
            if sub == 0x02:
                s = b"ESP-WLE-Debug CMSIS-DAP\x00"
                return bytes([0x00, len(s)]) + s, 2
            if sub == 0x03:
                s = b"AA:BB:CC:11:22:33\x00"
                return bytes([0x00, len(s)]) + s, 2
            if sub == 0x04:
                s = b"2.1.1\x00"
                return bytes([0x00, len(s)]) + s, 2
            if sub == 0xF0:
                return bytes([0x00, 1, 0x11]), 2
            if sub == 0xFE:
                return bytes([0x00, 1, 4]), 2
            if sub == 0xFF:
                return bytes([0x00, 2, 0x00, 0x04]), 2
            return bytes([0x00, 0]), 2
        if cmd == 0x01:
            return bytes([0x01, 0x00]), 3
        if cmd == 0x02:
            return bytes([0x02, 0x01]), 2
        if cmd == 0x03:
            return bytes([0x03, 0x00]), 1
        if cmd == 0x04:
            return bytes([0x04, 0x00]), 6
        if cmd == 0x08:
            return bytes([0x08, 0x00]), 6
        if cmd == 0x09:
            return bytes([0x09, 0x00]), 3
        if cmd == 0x0A:
            return bytes([0x0A, 0x00, 0x01]), 1
        if cmd == 0x10:
            return bytes([0x10, 0x83]), 7
        if cmd == 0x11:
            return bytes([0x11, 0x00]), 5
        if cmd == 0x12:
            bits = req[1] if req[1] != 0 else 256
            blen = (bits + 7) // 8
            return bytes([0x12, 0x00]), 2 + blen
        if cmd == 0x13:
            return bytes([0x13, 0x00]), 2
        if cmd == 0x1D:
            scnt = req[1]
            pos = 2
            out = bytearray([0x1D, 0x00])
            for _ in range(scnt):
                info = req[pos]
                pos += 1
                cyc = (info & 0x3F) or 64
                nbytes = (cyc + 7) // 8
                if info & 0x80:
                    out.extend(b"\xFF" * nbytes)
                else:
                    pos += nbytes
            return bytes(out), pos
        if cmd == 0x05:  # ID_DAP_Transfer
            cnt = req[2]
            pos = 3
            out = bytearray([0x05, cnt, 0x01])
            for _ in range(cnt):
                rb = req[pos]
                pos += 1
                is_ap = (rb & 1) != 0
                is_rd = (rb & 2) != 0
                addr = rb & 0x0C
                if is_rd:
                    if rb & 0x10:  # MATCH_VALUE
                        pos += 4
                        continue
                    val = self._reg_read(is_ap, addr)
                    out.extend(struct.pack("<I", val))
                else:
                    val = struct.unpack_from("<I", req, pos)[0]
                    pos += 4
                    if not (rb & 0x20):
                        self._reg_write(is_ap, addr, val)
            return bytes(out), pos
        if cmd == 0x06:  # ID_DAP_TransferBlock
            cnt = struct.unpack_from("<H", req, 2)[0]
            rb = req[4]
            is_ap = (rb & 1) != 0
            is_rd = (rb & 2) != 0
            addr = rb & 0x0C
            out = bytearray([0x06, cnt & 0xFF, cnt >> 8, 0x01])
            if is_rd:
                for _ in range(cnt):
                    out.extend(struct.pack("<I", self._reg_read(is_ap, addr)))
                return bytes(out), 5
            else:
                pos = 5
                for _ in range(cnt):
                    val = struct.unpack_from("<I", req, pos)[0]
                    pos += 4
                    self._reg_write(is_ap, addr, val)
                return bytes(out), pos
        if cmd in (0x7E, 0x7F):
            num = req[1]
            pos = 2
            out = bytearray([cmd, num])
            for _ in range(num):
                sub_resp, sub_cons = self.process_one_dap(req[pos:])
                out.extend(sub_resp)
                pos += sub_cons
            return bytes(out), pos
        return bytes([cmd, 0xFF]), len(req)

    def _reg_read(self, is_ap, addr):
        if not is_ap:
            if addr == 0x00:
                return self.target.dpidr
            if addr == 0x04:
                return self.target.dp_ctrlstat
            return 0
        else:
            if addr == 0x00:
                return self.target.ap_csw
            if addr == 0x04:
                return self.target.ap_tar
            if addr == 0x0C:
                v = self.target.read_mem32(self.target.ap_tar)
                if self.target.ap_csw & 0x10:
                    self.target.ap_tar += 4
                return v
            if addr == 0xFC:  # IDR
                return 0x24770011
            return 0

    def _reg_write(self, is_ap, addr, val):
        if not is_ap:
            if addr == 0x04:
                self.target.dp_ctrlstat = val | 0xA0000000
            elif addr == 0x08:
                self.target.dp_select = val
        else:
            if addr == 0x00:
                self.target.ap_csw = val
            elif addr == 0x04:
                self.target.ap_tar = val
            elif addr == 0x0C:
                self.target.write_mem32(self.target.ap_tar, val)
                if self.target.ap_csw & 0x10:
                    self.target.ap_tar += 4

    def udp_loop(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", WLE_DISCOVER_UDP_PORT))
        s.settimeout(0.5)
        while self.running:
            try:
                data, addr = s.recvfrom(256)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(data) >= 12:
                magic, pver, _, _, _, nonce = struct.unpack_from("<IBBBBI", data, 0)
                if magic == WLE_MAGIC_DISCOVER_REQ:
                    with self.lock:
                        busy_b = 1 if self.busy else 0
                        owner_b = self.owner_host.encode("utf-8")[:31].ljust(32, b"\x00")
                    resp = struct.pack(
                        "<IBBbBIHHI32s18s16s32s",
                        WLE_MAGIC_DISCOVER_RESP,
                        1,
                        busy_b,
                        -46,
                        0,
                        nonce,
                        WLE_DAP_TCP_PORT,
                        WLE_UART_TCP_PORT,
                        self.baud,
                        b"ESP-WLE-MockS3".ljust(32, b"\x00"),
                        b"AA:BB:CC:11:22:33".ljust(18, b"\x00"),
                        b"1.0.0-S3".ljust(16, b"\x00"),
                        owner_b,
                    )
                    s.sendto(resp, addr)
        s.close()

    def uart_loop(self):
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind(("127.0.0.1", WLE_UART_TCP_PORT))
        ls.listen(4)
        ls.settimeout(0.5)
        while self.running:
            try:
                cs, addr = ls.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_uart_client, args=(cs, addr), daemon=True).start()
        ls.close()

    def _handle_uart_client(self, cs: socket.socket, addr):
        try:
            hdr = cs.recv(3)
            if len(hdr) < 3 or hdr[0] != 0x01:
                cs.close()
                return
            plen = hdr[1] | (hdr[2] << 8)
            pay = cs.recv(plen)
            magic, pver = struct.unpack_from("<IB", pay, 0)
            host = pay[8:40].split(b"\x00", 1)[0].decode("utf-8", "ignore") or addr[0]

            with self.lock:
                if not self.busy:
                    self.busy = True
                    self.owner_ip = addr[0]
                    self.owner_host = host
                    granted = True
                else:
                    granted = False
                    cur_owner = self.owner_host

            if not granted:
                ar = struct.pack(
                    "<IBbHII32s32s",
                    WLE_MAGIC_CTRL, 0, -46, 0, 0, self.baud,
                    b"ESP-WLE-MockS3".ljust(32, b"\x00"),
                    f"Locked by {cur_owner}".encode("utf-8")[:31].ljust(32, b"\x00"),
                )
                cs.sendall(bytes([0x02, len(ar) & 0xFF, len(ar) >> 8]) + ar)
                cs.close()
                return

            ar = struct.pack(
                "<IBbHII32s32s",
                WLE_MAGIC_CTRL, 1, -46, 0, 0x12345678, self.baud,
                b"ESP-WLE-MockS3".ljust(32, b"\x00"),
                b"".ljust(32, b"\x00"),
            )
            cs.sendall(bytes([0x02, len(ar) & 0xFF, len(ar) >> 8]) + ar)

            buf = bytearray()
            while self.running:
                chunk = cs.recv(1024)
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= 3:
                    ft = buf[0]
                    fl = buf[1] | (buf[2] << 8)
                    if len(buf) < 3 + fl:
                        break
                    fpay = bytes(buf[3:3 + fl])
                    del buf[:3 + fl]
                    if ft == 0x10:  # Echo UART RX back with prefix "MCU_ACK:"
                        reply = b"MCU_ECHO:" + fpay
                        cs.sendall(bytes([0x10, len(reply) & 0xFF, len(reply) >> 8]) + reply)
                    elif ft == 0x11 and fl >= 8:
                        self.baud = struct.unpack_from("<I", fpay, 0)[0]
                    elif ft == 0x20:
                        pong = struct.pack("<bBHIQQQ", -45, 0, 0, 0, 100, 100, 50)
                        # Match exact wle_pong_stats_t: int8, uint8, uint16, uint64, uint64, uint64 (28 bytes)
                        pong = struct.pack("<bBHQQQ", -45, 0, 0, 100, 100, 50)
                        cs.sendall(bytes([0x21, len(pong) & 0xFF, len(pong) >> 8]) + pong)
        except Exception:
            pass
        finally:
            try:
                cs.close()
            except Exception:
                pass
            with self.lock:
                self.busy = False
                self.owner_ip = ""
                self.owner_host = ""

    def dap_loop(self):
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind(("127.0.0.1", WLE_DAP_TCP_PORT))
        ls.listen(4)
        ls.settimeout(0.5)
        while self.running:
            try:
                ds, _ = ls.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                buf = bytearray()
                while self.running:
                    chunk = ds.recv(4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    while len(buf) >= 4:
                        if buf[0] == 0x57 and buf[1] == 0x4C:
                            flen = buf[2] | (buf[3] << 8)
                            if len(buf) < 4 + flen:
                                break
                            req = bytes(buf[4:4 + flen])
                            del buf[:4 + flen]
                            resp, _ = self.process_one_dap(req)
                            ds.sendall(bytes([0x57, 0x4C, len(resp) & 0xFF, len(resp) >> 8]) + resp)
                        else:
                            break
            except Exception:
                pass
            finally:
                ds.close()
        ls.close()

    def start(self):
        for fn in (self.udp_loop, self.uart_loop, self.dap_loop):
            threading.Thread(target=fn, daemon=True).start()


if __name__ == "__main__":
    srv = MockEsp32Server()
    srv.start()
    print("MOCK_ESP32_READY", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        srv.running = False
