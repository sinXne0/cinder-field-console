import csv
import io

import cinder_api as api


def main():
    target = api.target()
    if target:
        api.log(f"selected target {target.get('ssid') or '<hidden>'} "
                f"({target.get('bssid') or '?'})")
    api.log("reading cached scan results (no rescan)")
    rows = api.wifi_networks()
    if not rows:
        api.log("no cached networks; run Live scan or Quick rescan from Wi-Fi Recon first")
        return 1
    api.progress(50, f"{len(rows)} networks")
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["ssid", "bssid", "signal", "channel", "security", "in_use"])
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
        api.log(f"{row['signal']:>3}%  {row['ssid'] or '<hidden>'}  ch{row['channel']}  {row['security']}")
    api.write_text("wifi-inventory.csv", buf.getvalue())
    api.progress(100, "done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
