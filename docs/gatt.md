# BLE GATT Lab

**Tools → BLE GATT Lab** (also from **Bluetooth**) connects to a BLE peripheral
and explores its GATT database.

## Flow

1. **Scan BLE devices** (active, confirmed, 8 s). In the simulator the scan
   immediately loads two fixture devices.
2. Pick a device → **Connect & enumerate**. Cinder stops `bluetoothd` while the
   bundled Bumble HCI central stack owns the adapter and restores it on
   disconnect, panic stop or exit.
3. The device screen lists every characteristic as
   `Service · Characteristic` with UUID, properties and current value.
4. Select a characteristic to **Read**, **Write hex** (confirmed), **Subscribe**
   / **Unsubscribe** to notify/indicate values (confirmed) or inspect
   **Details**.
5. **Save profile** writes `loot/gatt/gatt-<address>-<stamp>.json` (0600) with
   services, characteristics and recent notifications.

## Controls

| Key | Action |
|---|---|
| Up/Down + Enter | Select device/characteristic/action |
| `r` | Refresh screen |
| Esc | Back; leaving the device screen disconnects and restores Bluetooth |

## Safety

- Connections, writes and subscriptions are active and require confirmation.
- Pairing/bonding and link-layer attacks are not implemented.
- Only use on devices you own or have written authorization to test.
