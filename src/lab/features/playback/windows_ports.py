"""Read only the local endpoints owned by the requested Windows PID."""
import ctypes
from ctypes import wintypes
import ipaddress
import socket
import struct


def endpoints(pid):
    # MIB_TCP[6]ROW_OWNER_PID and MIB_UDP[6]ROW_OWNER_PID contain DWORDs
    # and inline addresses only. TCP_TABLE_OWNER_PID_LISTENER excludes outgoing TCP.
    api = ctypes.WinDLL("iphlpapi")
    for family, width in ((socket.AF_INET, 4), (socket.AF_INET6, 16)):
        for tcp in (True, False):
            query = api.GetExtendedTcpTable if tcp else api.GetExtendedUdpTable
            kind = 3 if tcp else 1
            length = wintypes.DWORD()
            for _ in range(5):
                buf = ctypes.create_string_buffer(length.value) if length.value else None
                status = query(buf, ctypes.byref(length), False, family, kind, 0)
                if status == 0 and buf is not None:
                    break
                if status != 122:  # ERROR_INSUFFICIENT_BUFFER
                    raise ctypes.WinError(status)
            else:
                raise OSError("Windows socket table unavailable")
            if width == 4:
                stride, address, port = (24, 4, 8) if tcp else (12, 0, 4)
            else:
                stride, address, port = (56 if tcp else 28), 0, 20
            rows, = struct.unpack_from("<I", buf)
            if 4 + rows * stride > len(buf):
                raise OSError("Invalid Windows socket table")
            for pos in range(4, 4 + rows * stride, stride):
                owner, = struct.unpack_from("<I", buf, pos + stride - 4)
                if owner == pid:
                    ip = ipaddress.ip_address(buf[pos+address:pos+address+width])
                    yield ("tcp" if tcp else "udp", ip, struct.unpack_from("!H", buf, pos+port)[0])
