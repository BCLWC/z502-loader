# Attribution and Licensing Notice

This repository (`z502-loader`) provides a one-time NOR SD card boot loader for
the **Nikon Z50II (firmware C 1.03)**, adapted from:

- **M6GA-Loader** (`Make-Z63-Great-Again/M6GA-Loader`, v0.1.4)
  - License: Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0)
  - See [LICENSE](LICENSE) for the full license text.
- **Fenestra** (`WonderLantern/Fenestra`, `release/v1.0` commit `00c83d8`)
  - Defines the FNB3 / FPI1 card payload ABI and `FxCardPayloadBoot` contract.
  - Note: Fenestra itself is licensed separately under PolyForm Noncommercial 1.0.0.
- **AnyZCam SAPLUGIN (.zplugin) v6/v7 wire format**
  - Implemented in `host/zplugin.py` per the public wire specification.

## Changes for Nikon Z50II (C 1.03)

- Replaced Z6III C2.01 profile and hardcoded native/UI/power addresses with
  parameterized macros populated from `profiles/z50ii-c103.toml`.
- Added `src/platform/z50ii_c103/` supporting Z50II's single SD card slot (`A:`)
  via `FX_BOOT_LAST_DRIVE`.
- Handled Nikon Z50II `eg2295_0103d0.bi` having no trailing CRC16
  (`has_crc16_trailer = false`).
- Added pure-Python ELF64 flat-binary and entry-symbol extraction in
  `host/compiler.py` with automatic `rust-lld -flavor gnu` discovery and
  single-TU size optimization fallback.
- Excluded all proprietary Nikon firmware images, keys, dumps, and Z6III-only
  `fm-tools`.
