# z502-loader

> [!WARNING]
> **重要风险提示与免责声明 / Important Risk Notice & Disclaimer**
> - 本工具生成的 `.zplugin` 会修改相机 NOR 闪存中的约 8 KiB 引导代码，**仅支持 Nikon Z50II 固件 C 1.03**（精确匹配原厂镜像 SHA-256），严禁用于其他机型或其他固件版本！
> - 刷写 NOR 闪存存在设备异常、无法开机（变砖）或丧失官方保修的潜在风险。刷写前请保证电量充足（建议 >50%）、切勿断电或拔卡，并自行完整备份重要数据。
> - 本项目为独立非官方开源项目，与尼康公司（Nikon Corporation）无关，按**「现状」（AS IS）**提供，不附带任何明示或暗示担保；**刷写与使用产生的全部风险与责任均由使用者自行承担**。

Nikon **Z50II (C 1.03)** 的一次性 NOR SD 卡引导器（Loader ABI `3`，Payload ABI `1`，Loader 版本 `0.1.7`），基于 [M6GA-Loader](https://github.com/Make-Z63-Great-Again/M6GA-Loader) v0.1.7 (`ec0e786`) 与 [Fenestra](https://github.com/WonderLantern/Fenestra) 适配。

将约 `8 KiB` 的 Loader 注入 `eg2295_0103d0.bi` 的空闲零洞 (`0x401fd000..0x401ff000`) 并仅在 `dispatch` (`0x40d6338c`) 处放置一条跳转指令后，相机启动时可动态从单 SD 卡槽加载 `A:\FENESTRA\BOOT.BIN`（支持 FNB3 + FPI1 PIE DDR payload，最大 16 MiB）。本仓库**不包含**任何尼康原厂固件、密钥、转储或构建产物。

## 关键特性与 Z50II C1.03 适配

- **单 SD 卡槽 (`A:`)**：通过 `FX_BOOT_LAST_DRIVE = 'A'` 参数化卡槽轮询，适配 Z50II 无 CFexpress B 槽的硬件结构。
- **M6GA-Loader v0.1.7 全部稳定性与速度改进**：
  - **512 B 对齐零拷贝读入 (`fx_card_boot_read_chunk`)**：移除 16 KiB 临时中转拷贝，支持大块对齐直读并正确处理 `<=511 B` 短读重对齐，提升冷启动读取速度同时进一步压缩 NOR 体积。
  - **异步缓冲扩容 (`rx[32768]`)**：避免大文件/慢卡异步读回调缓冲区边界压力。
  - **USB 唤醒 / 空机开机 / 延迟插卡 / 空闲关机状态机强化**：支持 `dispatch_boot_event` / `record_boot_event` / `retry_late_mount`，阶梯退避确认挂卡（`50/50/100/100/250 ms`），空闲取消自动清零陈旧事件与挂卡锁存，新增控制页 `+68` 电源诊断字 (`power_diag`)。
  - **Loader 版本上报 (`FX_CARD_BOOT_FLAG_LOADER_VERSION`, bit 7)**：控制页 `flags = 0xfc` 并在 `boot_context.reserved` 写入 `0.1.7.0`，便于 Fenestra Core / UI 识别 Loader 版本。
  - **主机侧严格校验**：`host/card_payload.py` 强制 16 MiB 完整文件上限与严格递增 8 字节对齐重定位表检查。
- **无末尾 CRC16**：`eg2295_0103d0.bi`（`80,017,781` B）以 ASCII `"Ver.01.03.d0\0"` 结尾，不含 Z6III 那样的 2 字节 CRC16；profile 设 `has_crc16_trailer = false`，交接身份标签为 **`P_824B1C`**。
- **全参数化平台地址**：移除全部 Z6III 硬编码地址，`POWER_STATE` (`0x0a0357a000`)、UI 设定菜单入口 (`0x0a02906ff8`, `hi16 = 663`, `+0x50 = 0x0a028cb858`)、字体根 (`0x0a03036e98`)、多根 MMU 与文件 I/O 均来自已审核锁定的 [profiles/z50ii-c103.toml](profiles/z50ii-c103.toml)。
- **macOS 原生构建支持**：`host/compiler.py` 支持自动发现 `ld.lld` 或 `rust-lld -flavor gnu`，并使用纯 Python 解析 ELF64 导出扁平二进制与符号地址，无需 `llvm-objcopy` / `llvm-nm`。

## 构建指标（Z50II C1.03 v0.1.7 参考构建）

使用 `clang` (`-Oz -flto -fomit-frame-pointer -moutline`) + `ld.lld` + Python 3.12 构建：

| 产物 | 大小 | 说明 / 摘要 |
|---|---:|---|
| 原厂 `eg2295_0103d0.bi` | 80,017,781 B | SHA-256 `824b1cfbaca58e29351bf997eb385bc04eb84da8006074968dff5764dd7ef7a8` |
| `bootstrap.bin` | **8,112 / 8,192 B** | 剩余 80 B，`.data = 0 B`，`.bss = 0 B`，`target = P_824B1C`，SHA-256 `c7d509c5620066bb30a9679e56c846e1addfa44e071e96d9a154328f3454b5f7` |
| `z502-c103-loader.zplugin` | **32,074 B** | SAPLUGIN v6，769 条记录，仅触及 NOR 擦除块 `[15, 107]`，SHA-256 `5a0ee8b78d4f84a9ce47e0bc6c1bf7e3d60b9b6c4a803695946bfc0c139b11ae` |
| `eg_from_raw.bi` / `eg_from_zplugin.bi` | 80,017,781 B | 双路径逐字节一致，SHA-256 `a27b5969691f6cdd7ab4dd0b06fd5a80b1b7a143773c8458a39c5e3cade4546d` |

`loader_va = 0x401fd000`，`control = 0x401ff000`，`hook_va = 0x40d6338c`，`branch_le = 1d67d217`。

## 常用命令

需要 Python 3.11+（依赖标准库 `tomllib`）、`clang` 与 `ld.lld`（或 `rust-lld`）。请将原厂输入和构建输出放在仓库目录之外。

```sh
# 1. 运行宿主机单元测试（含 C 语言 MMU 回滚、FNB3/FPI1 解析与单卡槽生命周期测试）
python3 -m unittest discover -s tests -v

# 2. 编译 bootstrap.bin 及 manifest
python3 loader.py build --profile profiles/z50ii-c103.toml --eg /path/to/eg2295_0103d0.bi --output /tmp/z502-run/build

# 3. 生成 SAPLUGIN v6 .zplugin 补丁
python3 loader.py zplugin --profile profiles/z50ii-c103.toml --eg /path/to/eg2295_0103d0.bi --loader /tmp/z502-run/build/bootstrap.bin --output /tmp/z502-run/z502-c103-loader.zplugin

# 4. 分别从裸二进制和 .zplugin 注入 EG 并比对
python3 loader.py inject --profile profiles/z50ii-c103.toml --eg /path/to/eg2295_0103d0.bi --loader /tmp/z502-run/build/bootstrap.bin --output /tmp/z502-run/eg_from_raw.bi
python3 loader.py inject --profile profiles/z50ii-c103.toml --eg /path/to/eg2295_0103d0.bi --zplugin /tmp/z502-run/z502-c103-loader.zplugin --output /tmp/z502-run/eg_from_zplugin.bi
python3 loader.py inspect /tmp/z502-run/z502-c103-loader.zplugin

# 5. 在 z50ii-qemu 中执行空卡或虚拟 FAT32 SD 卡端到端验证
python3 tools/qemu_boot_z50ii.py --qemu /path/to/qemu-system-aarch64 --fw-dir /path/to/z50ii-fw --eg /tmp/z502-run/eg_from_zplugin.bi --dwell 4 --check-keys
python3 tools/qemu_boot_z50ii.py --qemu /path/to/qemu-system-aarch64 --fw-dir /path/to/z50ii-fw --eg /tmp/z502-run/eg_from_zplugin.bi --sd /path/to/card_valid.raw --dwell 8 --check-keys

# 6. 公开仓库合规检查
python3 tools/check_public_export.py
```

## 验证状态与边界

| 验证项 | 状态 | 结果说明 |
|---|---|---|
| 宿主机单元测试 (`tests/`) | **已通过** | 19/19 PASS（覆盖 MMU 多根回滚、FNB3/FPI1 解析与重定位校验、短读重对齐、USB 唤醒/延迟插卡/空闲取消生命周期、profile 篡改拦截、SAPLUGIN v6/v7 校验） |
| 离线双路径 `.zplugin` 往返 | **已通过** | `eg_from_raw.bi` 与 `eg_from_zplugin.bi` SHA-256 完全一致，仅修改 `[0x401fd000..0x401ff000)` 与 `0x40d6338c` |
| `z50ii-qemu` 电源/UI 锚点实测 | **已通过** | 开机后 `0x0a0357a000` 为 `1/0/0`；UI `setup_entry` 为 `hi16=663` / `+0x50=0x0a028cb858`；字体根有效 |
| `z50ii-qemu` 无卡启动与控制页 (v0.1.7) | **已通过** | `abi=3`、`flags=0xfc`（含 `LOADER_VERSION` bit 7）、`alias=0x70000000`、`events=0x100000` (`APP_READY`)、`mount=0`、`phase=0 (IDLE)`、`result=0 (OK)`、`power_diag=0x0`，`menu` 按键响应 `[true, true]` |
| `z50ii-qemu` 虚拟 SD 卡完整 Fenestra 引导 (v0.1.7) | **已通过** | 搭配 [`BCLWC/z50ii-qemu`](https://github.com/BCLWC/z50ii-qemu) 挂载完整 FAT32 SD 卡（`BOOT.BIN` + `P_824B1C.BIN` + `BOOTPKG.BIN` + 13 插件），实测 `events=0x2100000` (`APP_READY \| CARD_MOUNT`)、`mount=1`、`drive='A'`、`phase=4 (READY)`、`stage=8 (COMPLETE)`、`result=0 (OK)`、`flags=0xfc`、`power_diag=0x2000001`，返回后 `menu` 按键响应 `[true, true]` |
| `z50ii-qemu` 虚拟 SD 卡损坏 CRC 拒载 (v0.1.7) | **已通过** | 翻转 `A:\FENESTRA\BOOT.BIN` 末字节后实测：`events=0x2100000`、`mount=1`、`phase=2 (SKIPPED)`、`stage=1 (LOADER_READ)`、`result=10 (INTEGRITY)`、`flags=0xfc`，载荷未跳转执行，`menu` 按键响应 `[true, true]` |
| `z50ii-qemu` 虚拟空 FAT32 卡安全回退 (v0.1.7) | **已通过** | 挂载不含 `BOOT.BIN` 的 FAT32 虚拟卡实测：`events=0x2100000`、`mount=1`、`phase=1 (ABSENT)`、`progress=1`、`result=0 (OK)`、`flags=0xfc`、`power_diag=0x2000001`，`menu` 按键响应 `[true, true]` |
| `z50ii-qemu` `power=off` 关机转换 | **未验证** | `z50ii-qemu` 的 `nikon-z63-mcukeys.h` 电源开关引脚尚未映射到 Z50II `ex2295` MCU |
| Z50II 真机刷写与实机启动 | **v0.1.4 已实机验证 / v0.1.7 待实机复验** | v0.1.4 已在物理 Nikon Z50II (C 1.03) 上刷入并正常引导；v0.1.7 已通过宿主机 19/19 单测 + 离线双路径往返 + `z50ii-qemu` 四场景完整 Fenestra 引导验证，尚未刷入物理 Z50II 复验。刷写 NOR 仍具风险，请谨慎评估并做好备份 |

## 目录结构

| 路径 | 职责 |
|---|---|
| `loader.py` | 命令行入口（`build` / `zplugin` / `inject` / `inspect`） |
| `profiles/z50ii-c103.toml` | Z50II C1.03 已审核地址、摘要与 ABI 配置 |
| `src/`、`include/` | AArch64 引导器、卡 I/O、FNB3/FPI1 解析与交接 ABI |
| `src/platform/z50ii_c103/` | Z50II 单卡槽生命周期、多根 MMU 与分块读取实现 |
| `host/` | 编译链接（`clang` + `ld.lld`/`rust-lld`）、SAPLUGIN v6/v7 与管线校验 |
| `tests/` | 宿主机单元测试与 C 语言夹具 |
| `tools/` | `qemu_boot_z50ii.py` 回归脚本与 `check_public_export.py` 合规检查 |

## 许可、致谢与免责声明 / License, Acknowledgments & Disclaimer

- **许可证**：本项目沿用 [CC BY-NC-SA 4.0](LICENSE) 许可，详见 [NOTICE.md](NOTICE.md)。严禁用于商业售卖或有偿代刷服务。
- **致谢**：感谢 [Make-Z63-Great-Again/M6GA-Loader](https://github.com/Make-Z63-Great-Again/M6GA-Loader)（v0.1.7 上游原型）、[WonderLantern/Fenestra](https://github.com/WonderLantern/Fenestra)（FNB3/FPI1 交接契约）以及 AnyZCam / Nikon Hacker 社区（SAPLUGIN 规范）。
- **合规边界与免责声明**：本仓库不包含任何 Nikon 原厂固件、密钥或解密工具；与尼康公司（Nikon Corporation）无任何隶属或背书关系。本软件按「现状」（"AS IS"）提供，不附带任何明示或暗示担保；任何刷写、修改或使用行为产生的全部风险（包括但不限于死机、数据丢失、丧失保修或硬件损坏）均由使用者自行承担。
