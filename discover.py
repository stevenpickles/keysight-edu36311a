"""Find EDU36311A supplies on the local network, without mDNS.

One UDP broadcast to the portmapper (port 111) asks every device whether it runs the VXI-11
instrument service, the method Keysight's own tools use for LAN instruments. Each device that
answers is then asked *IDN? on the SCPI socket, and only EDU36311A supplies are kept.
Broadcasts stay on the local subnet: a supply behind a router still needs --ip.
"""
import random
import select
import socket
import struct
import time

VXI11_CORE = 395183  # VXI-11 core channel program number
SCPI_PORT = 5025


def portmap_replies(broadcast="255.255.255.255", port=111, wait=2.0):
    """{ip: VXI-11 port (0 if not registered)} for every portmapper that answers."""
    xid = random.getrandbits(32)
    # ONC RPC call: portmapper (100000) v2, GETPORT (3), no auth; args: program, version 1, TCP (6), 0
    msg = struct.pack(">14I", xid, 0, 2, 100000, 2, 3, 0, 0, 0, 0, VXI11_CORE, 1, 6, 0)
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sk.sendto(msg, (broadcast, port))
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0:
            if not select.select([sk], [], [], left)[0]:
                break
            data, (ip, _) = sk.recvfrom(1024)
            # reply: xid, REPLY (1), accepted (0), verifier (0, 0), success (0), port
            if len(data) >= 28 and struct.unpack(">6I", data[:24]) == (xid, 1, 0, 0, 0, 0):
                found[ip] = struct.unpack(">I", data[24:28])[0]
    return found


def identify(ip, port=SCPI_PORT, timeout=2.0):
    """The *IDN? reply from ip, or None. Skips stale replies the supply may hand a new connection."""
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.sendall(b"*IDN?\n")
            f = s.makefile("rb")
            for _ in range(5):
                line = f.readline().decode("ascii", "replace").strip()
                if not line:
                    return None
                if line.startswith("Keysight"):
                    return line
    except OSError:
        return None
    return None


def serial_of(idn):
    parts = idn.split(",")
    return parts[2].strip() if len(parts) > 2 else ""


def find(serial=None, broadcast="255.255.255.255", portmap_port=111, scpi_port=SCPI_PORT, wait=2.0):
    """[(ip, idn)] of EDU36311A supplies that answer, optionally only the one with this serial."""
    out = []
    for ip in sorted(portmap_replies(broadcast, portmap_port, wait)):
        idn = identify(ip, scpi_port)
        if idn and "EDU36311A" in idn and (serial is None or serial_of(idn) == serial):
            out.append((ip, idn))
    return out


if __name__ == "__main__":
    supplies = find()
    for ip, idn in supplies:
        print(f"{ip}  {idn}")
    if not supplies:
        print("No EDU36311A answered on this subnet.")
