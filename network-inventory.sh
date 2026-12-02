#!/bin/sh
# DarkSecLabz network inventory. Read-only, no credentials or passwords.
# Linux / macOS. Saves a local report and prints it to the terminal.

REPORT="$HOME/darkseclabz-network-$(date +%Y%m%d-%H%M%S).txt"
GREEN=$(printf '\033[1;32m')
CYAN=$(printf '\033[1;36m')
MAGENTA=$(printf '\033[1;35m')
AMBER=$(printf '\033[1;33m')
RED=$(printf '\033[1;31m')
RESET=$(printf '\033[0m')

section() {
    printf '\n%s== %s ==%s\n' "$CYAN" "$1" "$RESET"
}

safe() {
    if command -v "$1" >/dev/null 2>&1; then
        shift
        "$@" 2>/dev/null
    else
        printf '%s[!] %s not installed%s\n' "$RED" "$1" "$RESET"
    fi
}

inventory() {
    printf '%s\n' "${MAGENTA}=====================================================${RESET}"
    printf '%s\n' "${CYAN}        D A R K S E C L A B Z   N E T W O R K${RESET}"
    printf '%s\n' "${MAGENTA}=====================================================${RESET}"
    printf '%s[*]%s host   : %s\n' "$GREEN" "$RESET" "$(hostname 2>/dev/null)"
    printf '%s[*]%s user   : %s\n' "$GREEN" "$RESET" "$(whoami 2>/dev/null)"
    printf '%s[*]%s kernel : %s\n' "$GREEN" "$RESET" "$(uname -srm 2>/dev/null)"
    printf '%s[*]%s time   : %s\n' "$GREEN" "$RESET" "$(date 2>/dev/null)"
    printf '%s[*]%s note   : no passwords, PSKs, tokens or keychain data\n' "$AMBER" "$RESET"

    section "interfaces"
    if command -v ip >/dev/null 2>&1; then
        ip -brief addr 2>/dev/null
    else
        ifconfig 2>/dev/null | grep -E '^[a-zA-Z0-9]+:|inet ' | head -40
    fi

    section "routes"
    if command -v ip >/dev/null 2>&1; then
        ip route 2>/dev/null
    else
        netstat -rn 2>/dev/null | head -30
    fi

    section "dns"
    if command -v scutil >/dev/null 2>&1; then
        scutil --dns 2>/dev/null | grep -E 'nameserver|search domain' | head -12
    else
        cat /etc/resolv.conf 2>/dev/null | grep -E '^nameserver|^search' | head -12
    fi

    section "wifi (cached / current only, redacted)"
    if command -v nmcli >/dev/null 2>&1; then
        nmcli -f IN-USE,SSID,BSSID,SIGNAL,CHAN,SECURITY dev wifi list --rescan no 2>/dev/null | head -25
    elif [ -x /System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport ]; then
        /System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport -I 2>/dev/null \
            | grep -E 'SSID|BSSID|channel|agrCtlRSSI|link auth' | head -12
        networksetup -getairportnetwork en0 2>/dev/null
    else
        printf '%s[!] no supported Wi-Fi query tool%s\n' "$RED" "$RESET"
    fi

    section "listening sockets"
    if command -v ss >/dev/null 2>&1; then
        ss -tuln 2>/dev/null | head -30
    else
        netstat -an 2>/dev/null | grep -E 'LISTEN|UDP' | head -30
    fi

    section "neighbours"
    if command -v ip >/dev/null 2>&1; then
        ip neigh 2>/dev/null | head -25
    else
        arp -an 2>/dev/null | head -25
    fi

    section "storage"
    df -h 2>/dev/null | head -12

    printf '\n%s[+] report saved:%s %s\n' "$GREEN" "$RESET" "$REPORT"
    printf '%s[+] authorized testing only%s\n' "$AMBER" "$RESET"
}

inventory | tee "$REPORT"
