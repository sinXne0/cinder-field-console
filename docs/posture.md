# Wi-Fi Posture Audit

**Field → Wi-Fi Posture** (also under **Wi-Fi → AP posture audit**) grades every
visible access point from its 802.11 information elements. It needs no monitor
adapter and sends no traffic unless you explicitly start an active scan.

## What it checks

- WPA3 / SAE, WPA2/WPA3 transition mode, OWE and WPA-Enterprise
- PMF (802.11w) required / optional / off from RSN capabilities
- WPS enabled or locked
- Legacy WPA, TKIP and WEP
- 802.11r/k/v hints and Wi-Fi 6/7 (HE, EHT, MLO)
- Cipher suites and AKMs as exposed by `iw`

Each AP gets a 0–100 score and an A–F grade with a findings list. The screen
sorts the riskiest APs first and shows the summary strip.

## Data sources

- **Refresh (`r`)**: passive. Reads `iw dev <iface> scan dump` and falls back to
  NetworkManager's cached row (which only exposes the security label, so PMF/WPS
  details may be limited).
- **Live scan (`s`)**: active and scope-gated. Sends probe requests; asks for
  confirmation before running.
- **Export (`e`)**: writes JSON to `loot/posture/audit-YYYYMMDD-HHMMSS.json`
  (directory 0700, file 0600).

## Grade guide

| Grade | Score | Meaning |
|---|---|---|
| A | 90–100 | WPA3/PMF required, no WPS, modern cipher |
| B | 75–89 | solid WPA2/WPA3 with minor findings |
| C | 60–74 | transition mode / PMF optional / other medium findings |
| D | 40–59 | several high-risk findings |
| F | < 40 | open, WEP, legacy WPA/TKIP or WPS with weak PMF |

Grades are heuristics based on broadcast IEs, not a penetration test result.
