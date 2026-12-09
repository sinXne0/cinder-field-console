# Vendored runtime packages

## bumble

`bumble-0.0.236-py3-none-any.whl` is the pure-Python Google Bumble Bluetooth
stack, used by **Cinder BlueKey** to expose a Bluetooth HID keyboard.

- Upstream: <https://github.com/google/bumble>
- Version: 0.0.236
- License: Apache-2.0 (see `BUMBLE-LICENSE`)

Cinder adds the wheel to `sys.path` at runtime when `import bumble` fails, so
BlueKey works on an offline Cinder OS card without a pip install. Runtime
dependencies (`cryptography`, `pyee`, `click`, `typing_extensions`, `pyserial`,
`websockets`, `prompt_toolkit`, `platformdirs`) are already part of the Kali
base image.

Do not edit the wheel. Replace it as a unit when updating Bumble.
