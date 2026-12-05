#!/bin/bash
# Title: Cinder Spectrum Probe
# Description: Read-only capability report for the Cinder Spectrum Pager payload.
#              Checks radios, monitor/survey support, 6 GHz, recon DB, Python,
#              sqlite, screen/GUI runtime and available tools. Writes a report
#              under loot so it can be copied off the Pager.
# Author: Cinder
# Version: 0.1.0
# Category: reconnaissance
# Firmware: WiFi Pineapple Pager 2.0.0+
# Dependencies: iw, iwinfo, tcpdump (stock on Pager)
#
# This payload does not attack anything, does not change channels or bands,
# and does not stop PineAP/recon. It creates one temporary managed VIF
# (wlan1cli) for a scan/survey check and removes it again.

PAYLOAD_HOME="${_PAYLOAD_HOME:-${PAYLOAD_HOME:-$(cd "$(dirname "$0")" && pwd)}}"
export PATH="/usr/sbin:/usr/bin:/sbin:/bin:/mmc/usr/sbin:/mmc/usr/bin:/mmc/sbin:/mmc/bin:$PATH"

STAMP=$(date +%Y%m%d_%H%M%S 2>/dev/null || date +%Y%m%d_%H%M%S)
if [ -d /mmc/root/loot ] && [ -w /mmc/root/loot ]; then
    LOOT_BASE=/mmc/root/loot/cinder-spectrum
else
    LOOT_BASE=/root/loot/cinder-spectrum
fi
OUT="$LOOT_BASE/probe_$STAMP"
REPORT="$OUT/report.txt"
RAW="$OUT/raw"
mkdir -p "$RAW" || exit 1

CREATED_VIF=0

cleanup() {
    if [ "$CREATED_VIF" = "1" ]; then
        ip link set wlan1cli down 2>/dev/null || true
        iw dev wlan1cli del 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

log() {
    if command -v LOG >/dev/null 2>&1; then
        LOG "$@" 2>/dev/null || true
    else
        echo "$@"
    fi
}

say() {
    echo "" >> "$REPORT"
    echo "### $*" >> "$REPORT"
}

save_raw() {
    name=$1
    shift
    echo "" >> "$REPORT"
    echo "### raw/$name.txt : $*" >> "$REPORT"
    "$@" > "$RAW/$name.txt" 2>&1
    rc=$?
    bytes=$(wc -c < "$RAW/$name.txt" 2>/dev/null | tr -d ' ')
    echo "rc=$rc bytes=${bytes:-0}" >> "$REPORT"
    return $rc
}

{
    echo "Cinder Spectrum Probe"
    echo "date: $(date 2>/dev/null)"
    echo "payload_home: $PAYLOAD_HOME"
    echo "report: $REPORT"
    echo "model: $(tr -d '\0' < /proc/device-tree/model 2>/dev/null)"
    echo "kernel: $(uname -a 2>/dev/null)"
    echo "firmware: $(tr '\n' ' ' < /etc/openwrt_release 2>/dev/null)"
} > "$REPORT"

log cyan "Cinder Spectrum Probe"
log "Writing report to $REPORT"

say "tools"
for t in iw iwinfo tcpdump sqlite3 python3 airmon-ng opkg curl wget jq gpsp hostapd wpa_supplicant; do
    printf '%-16s %s\n' "$t" "$(command -v "$t" 2>/dev/null || echo MISSING)" >> "$REPORT"
done

say "python candidates"
for py in /usr/bin/python3 /mmc/usr/bin/python3 /usr/bin/python /mmc/usr/bin/python; do
    if [ -x "$py" ]; then
        echo "$py" >> "$REPORT"
    fi
done

say "system"
{
    echo "--- uname"
    uname -a 2>&1
    echo "--- release"
    cat /etc/openwrt_release 2>&1
    echo "--- cpu"
    grep -E "model name|Hardware|system type|Processor" /proc/cpuinfo 2>/dev/null | head -10
    echo "--- uptime"
    uptime 2>&1
    echo "--- memory"
    free -m 2>&1
    echo "--- storage"
    df -h 2>&1
    echo "--- mounts"
    mount 2>&1 | head -30
} >> "$REPORT"

say "radios and interfaces"
save_raw iw_dev timeout 10 iw dev
save_raw iw_phy timeout 20 iw phy
save_raw iw_list timeout 20 iw list
save_raw iwinfo timeout 20 iwinfo
save_raw ip_link timeout 5 ip -brief link
save_raw rfkill timeout 5 rfkill list

if [ -s "$RAW/iw_list.txt" ]; then
    say "iw list monitor/AP/band summary"
    grep -E "^[[:space:]]*\\*[[:space:]]*(monitor|AP|mesh|P2P)|Band [0-9]|Frequencies|^[[:space:]]*[0-9]{4}" \
        "$RAW/iw_list.txt" | head -160 >> "$REPORT"
fi

say "monitor interface wlan1mon"
if iw dev wlan1mon info >/dev/null 2>&1; then
    save_raw wlan1mon_info timeout 10 iw dev wlan1mon info
    save_raw wlan1mon_survey_iw timeout 15 iw dev wlan1mon survey dump
    save_raw wlan1mon_station_dump timeout 15 iw dev wlan1mon station dump
    save_raw wlan1mon_iwinfo timeout 15 iwinfo wlan1mon info
    save_raw wlan1mon_survey_iwinfo timeout 15 iwinfo wlan1mon survey
    if command -v tcpdump >/dev/null 2>&1; then
        save_raw wlan1mon_tcpdump timeout 8 tcpdump -i wlan1mon -nn -e -c 5
    fi
else
    echo "wlan1mon is missing" >> "$REPORT"
fi

say "temporary managed VIF wlan1cli (phy1)"
if command -v iw >/dev/null 2>&1 && iw phy phy1 info >/dev/null 2>&1; then
    if ! iw dev wlan1cli info >/dev/null 2>&1; then
        if iw phy phy1 interface add wlan1cli type managed >/dev/null 2>&1; then
            CREATED_VIF=1
        fi
    fi
    if iw dev wlan1cli info >/dev/null 2>&1; then
        ip link set wlan1cli up 2>/dev/null || true
        sleep 1
        save_raw wlan1cli_info timeout 10 iw dev wlan1cli info
        save_raw wlan1cli_scan_iw timeout 25 iw dev wlan1cli scan
        save_raw wlan1cli_scan_iwinfo timeout 25 iwinfo wlan1cli scan
        save_raw wlan1cli_survey_iw timeout 15 iw dev wlan1cli survey dump
        save_raw wlan1cli_survey_iwinfo timeout 15 iwinfo wlan1cli survey
        save_raw wlan1cli_freqlist timeout 15 iwinfo wlan1cli freqlist
    else
        echo "could not create/see wlan1cli" >> "$REPORT"
    fi
else
    echo "phy1 is missing or iw is unavailable" >> "$REPORT"
fi

say "native recon database"
RECON_DB=/root/recon/recon.db
if [ -f "$RECON_DB" ]; then
    COPY=/tmp/cinder-probe-recon.db
    cp "$RECON_DB" "$COPY" 2>/dev/null || true
    [ -f "$RECON_DB-wal" ] && cp "$RECON_DB-wal" "$COPY-wal" 2>/dev/null || true
    [ -f "$RECON_DB-shm" ] && cp "$RECON_DB-shm" "$COPY-shm" 2>/dev/null || true
    if command -v sqlite3 >/dev/null 2>&1; then
        save_raw recon_tables sqlite3 "$COPY" ".tables"
        save_raw recon_schema sqlite3 "$COPY" ".schema"
        {
            echo "--- counts"
            sqlite3 "$COPY" \
                "select 'scan',count(*) from scan; select 'ssid',count(*) from ssid; select 'wifi_device',count(*) from wifi_device;" 2>&1
            echo "--- band counts (type=8 APs)"
            sqlite3 "$COPY" \
                "select case when freq>=5925 then '6' when freq>=5000 then '5' else '2.4' end as band, count(*) from ssid where type=8 group by band;" 2>&1
            echo "--- recent AP sample"
            sqlite3 -header -column "$COPY" \
                "select bssid,ssid,freq,channel,signal,encryption,hidden from ssid where type=8 order by time desc limit 10;" 2>&1
            echo "--- recent client/probe sample"
            sqlite3 -header -column "$COPY" \
                "select s.type,w.mac,s.ssid,s.freq,s.channel,s.signal from ssid s left join wifi_device w on s.wifi_device=w.hash where s.type=4 order by s.time desc limit 10;" 2>&1
        } >> "$REPORT"
    elif command -v python3 >/dev/null 2>&1 && python3 -c 'import sqlite3' >/dev/null 2>&1; then
        python3 - "$COPY" >> "$REPORT" 2>&1 <<'PY'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
cur = db.cursor()
print("tables", [r[0] for r in cur.execute("select name from sqlite_master where type='table'")])
for table in ("scan", "ssid", "wifi_device"):
    try:
        print(table, cur.execute(f"select count(*) from {table}").fetchone()[0])
    except Exception as exc:
        print(table, "ERROR", exc)
try:
    print("bands", cur.execute("select case when freq>=5925 then '6' when freq>=5000 then '5' else '2.4' end, count(*) from ssid where type=8 group by 1").fetchall())
except Exception as exc:
    print("bands ERROR", exc)
try:
    print("columns", [r[1] for r in cur.execute("pragma table_info(ssid)")])
except Exception as exc:
    print("columns ERROR", exc)
PY
    else
        echo "recon DB exists but sqlite3 and Python sqlite3 are missing" >> "$REPORT"
    fi
else
    echo "recon DB not found at $RECON_DB" >> "$REPORT"
fi

say "python modules"
for py in /usr/bin/python3 /mmc/usr/bin/python3; do
    [ -x "$py" ] || continue
    {
        echo "--- $py"
        "$py" - <<'PY'
import sys, importlib
print(sys.version)
print("executable", sys.executable)
for name in ("sqlite3", "ssl", "json", "struct", "socket", "ctypes", "PIL", "pagerctl"):
    try:
        importlib.import_module(name)
        print(name, "OK")
    except Exception as exc:
        print(name, "MISSING", type(exc).__name__, str(exc)[:120])
PY
    } >> "$REPORT" 2>&1
done

say "display and Pager UI runtime"
{
    ls -l /dev/fb* 2>&1
    echo "virtual_size: $(cat /sys/class/graphics/fb0/virtual_size 2>/dev/null)"
    echo "bits_per_pixel: $(cat /sys/class/graphics/fb0/bits_per_pixel 2>/dev/null)"
    echo "stride: $(cat /sys/class/graphics/fb0/stride 2>/dev/null)"
    for cmd in UI_TAKEOVER UI_RELEASE PROMPT_IMAGE PROMPT ALERT LOG VIBRATE RINGTONE; do
        printf '%-16s %s\n' "$cmd" "$(command -v "$cmd" 2>/dev/null || echo MISSING)"
    done
    echo "--- pagerctl files"
    find /usr /mmc/usr /root -maxdepth 6 -iname '*pagerctl*' 2>/dev/null | head -30
    echo "--- pineapple tools"
    ls -1 /usr/bin/pineapple-* /usr/sbin/pineapple-* 2>/dev/null | head -40
} >> "$REPORT"

say "PineAP/recon processes and config"
{
    ps w 2>/dev/null | grep -iE "pineap|recon|hostapd|wpa_supplicant" | grep -v grep
    echo "--- /root/recon"
    ls -la /root/recon 2>&1
    echo "--- /root/loot"
    ls -la /root/loot 2>&1 | head -30
    echo "--- uci recon/band hints"
    uci show 2>/dev/null | grep -iE "recon|band|pineap" | head -80
} >> "$REPORT"

say "survey/scan output summary"
if [ -s "$RAW/wlan1mon_survey_iw.txt" ]; then
    echo "--- wlan1mon survey lines" >> "$REPORT"
    grep -E "frequency|noise|channel active time|channel busy time|channel receive time|channel transmit time" \
        "$RAW/wlan1mon_survey_iw.txt" | head -120 >> "$REPORT"
fi
if [ -s "$RAW/wlan1cli_survey_iw.txt" ]; then
    echo "--- wlan1cli survey lines" >> "$REPORT"
    grep -E "frequency|noise|channel active time|channel busy time|channel receive time|channel transmit time" \
        "$RAW/wlan1cli_survey_iw.txt" | head -120 >> "$REPORT"
fi
if [ -s "$RAW/wlan1cli_scan_iw.txt" ]; then
    echo "--- wlan1cli scan BSS/SSID/freq/channel samples" >> "$REPORT"
    grep -E "^BSS|SSID:|freq:|signal:|DS Parameter set|BSS Load|HT operation|VHT operation|HE operation|EHT operation" \
        "$RAW/wlan1cli_scan_iw.txt" | head -200 >> "$REPORT"
fi
if [ -s "$RAW/wlan1cli_scan_iwinfo.txt" ]; then
    echo "--- iwinfo scan sample" >> "$REPORT"
    head -120 "$RAW/wlan1cli_scan_iwinfo.txt" >> "$REPORT"
fi

say "probe complete"
echo "Report: $REPORT" >> "$REPORT"
log green "Probe complete: $REPORT"

if command -v PROMPT >/dev/null 2>&1; then
    PROMPT "Capability report saved to:
$REPORT

Copy it off the Pager with SCP or Virtual Pager and send it back." 2>/dev/null || true
fi

exit 0
