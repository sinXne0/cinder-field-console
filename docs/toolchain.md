# Toolchain Health

Cinder's OTA feed updates the Cinder application, not the Kali packages and
external tools it drives. **System → Toolchain health** audits those tools and
offers confirmed apt updates.

## Audited tools

Grouped as Wireless, Cracking, Network, RF / Sensors and Bluetooth:
`hcxdumptool`, `hcxpcapngtool` (hcxtools), `hashcat`, `aircrack-ng`, `reaver`,
`hostapd`, `dnsmasq`, `bettercap`, `nmap`, `tshark`, `tcpdump`, `Responder`,
`nxc` (NetExec), `arp-scan`, `rtl_433`, `rtl_power`, `bluetoothctl` and
`btmgmt`.

## Why versions matter

- **hcxdumptool / hcxtools 8.1+** produce and understand `WPA*03` / `WPA*04`
  WPA-FT-PSK hash lines.
- **hashcat 8.0+** is required to load those lines in mode 22000. Older hashcat
  builds reject the whole hash file, so Cracking and SCALPEL check converted
  files before launching a crack and report the exact requirement.
- **BlueZ 5.64+** provides the modern management and GATT tooling Cinder uses.

## Actions

- **Install missing**: runs `apt-get update`, then `apt-get install -y
  --no-install-recommends <missing packages>`.
- **Upgrade outdated**: runs `apt-get install -y --no-install-recommends
  --only-upgrade <outdated packages>`.
- Both ask for confirmation, set `DEBIAN_FRONTEND=noninteractive`, stream
  output on the Output screen (600 s cap) and never remove packages.
- The simulator shows sample versions and disables apt actions.

## Self-tests and source builds (0.80)

Select a tool in **System → Toolchain health**:

- **`s` — Self-test**: runs the tool's focused version/behaviour probe and
  shows the command, exit code, first output line and version. A build below
  the required minimum fails with guidance to upgrade or build from source.
- **`b` — Source build**: for supported recipes (`hashcat`, `hcxdumptool`,
  `hcxpcapngtool`/hcxtools, `rtl_433`, `bettercap`), asks for an explicit
  active confirmation, then runs `apt-get update`, installs build
  dependencies, clones the official repository into a temporary directory,
  builds and installs with make/cmake, streams output to the Output screen and
  removes the source tree afterwards. Network access is required; in the
  simulator source builds are disabled.
- **Source-build helper** in the list shows every supported recipe, repository
  URL, build packages and steps. Recipe commands are fixed and never accept
  user-supplied shell fragments.

`toolchain.selftest(key)` and `toolchain.run_source_build(job, key, ...)` are
host-tested with injected probes/runners; no live source build was run in this
pass.
