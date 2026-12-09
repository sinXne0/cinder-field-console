# Cinder Plug

**Cinder Plug** presents the CardputerZero as a USB Ethernet adapter and becomes
the target's DHCP, DNS and optional internet gateway.  It turns the right USB-C
device port into a small network implant for authorized testing.

## Requirements

- Cinder runs as root (the `cinder.service` unit does).
- The left USB switch is **up/top (DEVICE/SLAVE)**.
- The target is connected to the **right USB-C** port with a data cable.
- `configfs` mounted at `/sys/kernel/config`, a USB device controller under
  `/sys/class/udc`, `dnsmasq`, and the kernel gadget modules (`libcomposite`,
  `usb_f_ecm` or `usb_f_rndis`).  `tcpdump` enables capture.

The Cinder OS image ships these modules and tools.  If a dependency is missing,
the screen disables start and names what is missing.

## Modes

| Mode | What it does |
|---|---|
| **Capture** | USB Ethernet + DHCP/DNS, records traffic to a pcap. |
| **Share internet** | Adds IPv4 forwarding and NAT so the target reaches the internet through Cinder's Wi-Fi/Ethernet. |
| **Captive page** | Answers all DNS names with `10.55.0.1` and serves a local sign-in form. Submitted fields are logged to `loot/plug/`. |
| **WPAD proxy** | Advertises a PAC file via DHCP option 252 and DNS, and runs `mitmdump` on `10.55.0.1:8080`. HTTP requests and CONNECT hosts are recorded. |
| **HID payload** | Adds a USB keyboard function to the same gadget and types a selected DuckyScript on plug-in while the Ethernet interface comes up. |

ECM works with Linux and macOS.  RNDIS is for Windows.  Switch the mode on the
screen before starting.

## Start and stop

1. Open **Network → Cinder Plug**.
2. Choose the mode.
3. Choose **Start capture**, **Start + share internet** or **Start + captive
   page**.
4. Type `PLUG` to confirm.

Cinder creates a USB Ethernet interface, assigns `10.55.0.1/24`, starts
`dnsmasq`, and optionally `tcpdump`, NAT, the portal, WPAD/mitmdump or the
composite HID keyboard.  The screen shows the interface, address, leases and
capture names.

**Stop and clean up** terminates the processes, removes the address, deletes
the gadget and removes NAT rules.  **Ctrl+X** / **System → Stop all radio** also
calls the cleanup path.

## Loot

- `/var/lib/cinder/loot/plug/plug-*.pcap` — captured traffic.
- `/var/lib/cinder/loot/plug/portal-*.csv` — captive-page submissions.
- `/var/lib/cinder/loot/plug/proxy-*.mitm` — mitmproxy flows from WPAD mode.
- `/var/lib/cinder/plug/dnsmasq.leases` — DHCP leases.

Open the pcap in Wireshark on a laptop.  Portal submissions are local only and
are never uploaded automatically.

## Safety

Cinder Plug changes the target's network path and can capture its traffic.  Use
it only on systems you own or have written authorization to test.  It does not
install persistence, hide itself from the target, or exfiltrate data.

## Troubleshooting

| Symptom | Check |
|---|---|
| `no USB device controller` | Move the left switch up/top (DEVICE/SLAVE) and use a data cable in the right USB-C port. |
| No `usb*` interface | Check `dmesg` for the gadget; try the other mode (ECM/RNDIS). |
| Windows does not get an address | Use RNDIS; Windows may need a moment to bind the driver. |
| No internet in NAT mode | Cinder needs its own working default route; the screen reports `NAT via <iface>` when it succeeds. |
| Capture file stays empty | Install `tcpdump`; the capability line says when capture is disabled. |
| Portal port already in use | Stop Evil Portal/setup pages first; Plug uses TCP 80 on `10.55.0.1`. |
| WPAD does not start | Install/verify `mitmdump`; the status line reports `proxy_error` if it is missing. |
| HID payload does not type | The HID device takes a moment to enumerate; the run log reports the DuckyScript result. Some BIOSes ignore composite HID. |
