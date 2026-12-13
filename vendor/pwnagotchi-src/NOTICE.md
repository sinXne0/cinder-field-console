# Vendored Pwnagotchi runtime

This directory contains the maintained **Pwnagotchi** project:

- Upstream: https://github.com/jayofelony/pwnagotchi
- Upstream commit: see `UPSTREAM-COMMIT`
- License: GNU GPL v3 (see `LICENSE.md`)

CINDER does not link this code into the MIT-licensed Cinder application. It is
started as a separate process (`python3 -m pwnagotchi.cli`) and drives
`bettercap`. The vendored hardware display drivers have been removed because
Cinder runs Pwnagotchi with the upstream `dummydisplay` backend and mirrors its
rendered `/ui` PNG on the CardputerZero panel.

Keep `LICENSE.md` and the upstream source with any distribution of this
directory.
