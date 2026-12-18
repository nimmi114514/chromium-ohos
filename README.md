# Chromium for OHOS

将 **Chromium 158.0.8116.0** 移植到 OpenHarmony / HarmonyOS (`arm64-v8a`) 的桌面与平板浏览器内核项目。

本仓库维护 Chromium 内核与第三方依赖的适配补丁、构建脚本及验证记录；配套 ArkTS 应用工程位于 [chromium-desktop-ohos](https://github.com/nimmi114514/chromium-desktop-ohos)。

---

## 核心配置与架构

| 项目                | 配置详情                                                     |
| :------------------ | :----------------------------------------------------------- |
| **Chromium 版本**   | `158.0.8116.0` (Commit: `566635fe3ce2912169a6ca76a00a7ee1d8e400e9`) |
| **目标架构 / SDK**  | `arm64-v8a` / API 26 (`26.0.0.105`)                          |
| **原生工具链**      | Google Clang 24、Rust、libc++ (随 DEPS 固定版本获取)         |
| **应用工具链**      | DevEco Studio 26、Hvigor `6.26.8`                            |
| **应用包名 / 版本** | `com.example.ohos.chromium` (`v1.1.1`)                       |

### 仓库职责划分

- **[chromium-ohos](https://github.com/nimmi114514/chromium-ohos)（本仓库）**：维护 C++ 平台适配层补丁、依赖库补丁、原生交叉编译脚本及构建校验。
- **[chromium-desktop-ohos](https://github.com/nimmi114514/chromium-desktop-ohos)**：负责 ArkTS UI 壳、系统能力桥接及 HAP 签名打包工程。

---

## 适配状态与支持范围

项目目前处于持续适配与回归测试阶段，核心模块状态如下：

| 模块                 | 状态 | 说明                                                         |
| :------------------- | :--: | :----------------------------------------------------------- |
| **桌面 UI 与多语言** |  ✅   | 适配桌面模式、横/纵向标签页及完整中文资源                    |
| **GPU 渲染与合成**   |  ✅   | 支持独立 GPU 进程（2in1 / API 14+ 平板）、DrDc 线程及 NativeBuffer 零拷贝共享 |
| **WebGPU (Dawn)**    |  ✅   | 接入 Vulkan 后端，支持 8bit 图像与视频帧的 GPU 直通共享      |
| **硬件视频解码**     |  ✅   | 接入系统 AVC / HEVC 硬解，支持跳转与后台恢复                 |
| **HDR 显示**         |  ⚠️   | 支持 HEVC PQ/HLG 元数据与 10bit EGL；流媒体选流与面板色准仍在调优 |
| **WebHID**           |  ⚠️   | 支持 USB HID 枚举、授权与报告通信；暂不支持蓝牙 HID 与手柄震动 |
| **安全与隐私**       |  ✅   | 支持密码自动填充前系统锁屏认证、受保护媒体窗口防截屏状态控制 |
| **DRM / Widevine**   |  ❌   | 暂未支持受保护流媒体播放（相关适配已暂停）                   |

> **说明**：V8 JIT 沿用上游安全门控策略，实际是否生效取决于设备固件与签名权限；Graphite、TreesInViz 与 WebNN 暂未启用。

---

## 目录结构

```text
├── patches/              # Chromium 主仓库可重放补丁及应用序列
├── dependency-patches/   # V8、Dawn、Skia、ANGLE、FFmpeg 等依赖库补丁
├── hap-patches/          # HAP 工程相对 132 基线的改动记录（仅供追溯）
├── overlay/              # 新增构建配置与源码的可读副本
├── scripts/              # 源码同步、补丁管理、编译及 HAP 打包脚本
├── tests/                # 本地功能回归测试页面与验证素材
├── docs/                 # 交付记录与构建可复现性文档
├── artifacts/            # 打包输出归档与产物校验清单 (manifest.json)
└── src/                  # 本地 Chromium 源码工作区（不纳入 Git 追踪）
```

---

## 快速构建指南

> **环境要求**：Windows + WSL2 (Ubuntu, Python 3.11+)、Windows 端已安装 DevEco Studio 26 (API 26 SDK)。建议预留 **150GB+ 磁盘空间** 与 **16GB+ 内存**，并具备访问 Google CIPD/GCS 的网络环境。

### 1. 克隆仓库并初始化工作区

在 WSL2 终端中执行（HAP 工程建议置于 Windows 盘符下以便 DevEco Studio 直接访问）：

```bash
mkdir -p /mnt/d/chromium && cd /mnt/d/chromium
git clone https://github.com/nimmi114514/chromium-ohos.git chromium158-ohos
git clone https://github.com/nimmi114514/chromium-desktop-ohos.git chromium-2in1-hap

cd chromium158-ohos
mkdir -p logs reports artifacts toolchain-resources
mkdir -p "$HOME/chromium-build/158.0.8116.0"
ln -s "$HOME/chromium-build/158.0.8116.0/src" src
```

### 2. 同步固定版本源码与依赖

使用内置脚本拉取 `versions.json` 指定的 Chromium 源码及预编译工具链（请勿使用 `git submodule` 替代）：

```bash
python3 scripts/bootstrap_depot_tools.py
export PATH="$PWD/tools/depot_tools:$PATH"
export DEPOT_TOOLS_UPDATE=0

# 同步源码与全部工具链依赖
python3 scripts/sync_chromium.py --mirror --full --deps

# 安装 Linux 宿主编译依赖并生成版本头文件
bash src/build/install-build-deps.sh --no-prompt
python3 scripts/prepare_build.py
```

### 3. 应用平台适配补丁

```bash
python3 scripts/apply_port.py --check
python3 scripts/apply_port.py
```

*(注：应用补丁后请勿再次运行 `gclient sync`，以免覆盖本地依赖改动；HAP 仓库已包含最新前端代码，无需手动应用 `hap-patches/`。)*

### 4. 导入 SDK 并编译原生内核

```bash
# 导入 DevEco Studio API 26 交叉编译目标文件
python3 scripts/import_deveco_sdk.py   --sdk-root "/mnt/c/Program Files/Huawei/DevEco Studio/sdk/default"

# 编译 Release 版本原生库（内存不足时请调小 --jobs 参数）
# 桌面通行密钥依赖 HarmonyOS SDK 的 Online Authentication Kit。
# DevEco Studio 安装位置非默认时，追加 --deveco 并指定 WSL 路径。
python3 scripts/build_native.py --stage chrome --jobs 4 --keep-going 1
```

### 5. 配置签名并打包 HAP

1. 使用 Windows 端 DevEco Studio 打开 `D:\chromium\chromium-2in1-hap`，在 **Project Structure → Signing Configs** 中为 `com.example.ohos.chromium` 配置个人调试签名。

2. 避免本地签名配置污染 Git 状态：

   ```bash
   git -C ../chromium-2in1-hap update-index --skip-worktree build-profile.json5
   ```

3. 在 WSL2 中执行打包与校验脚本：

   ```bash
   python3 scripts/build_hap.py --stage install
   python3 scripts/build_hap.py --stage hap --build-mode release
   ```

   构建产物将生成至 `artifacts/chromium-158.0.8116.0-ohos-api26-arm64-release-signed.hap`。

### 6. 安装与运行

在 Windows 终端通过 `hdc` 安装至设备（覆盖安装需保证签名一致）：

```powershell
hdc install -r D:\chromium\chromium-2in1-hap\chromium\build\default\outputs\default\chromium-default-signed.hap
hdc shell aa start -b com.example.ohos.chromium -a EntryAbility
```

---

## 参与开发与导出补丁

在 `src/` 或依赖目录修改代码后，可直接运行以下命令将改动导出为标准补丁（无需预先 `git add` 或提交）：

```bash
python3 scripts/export_port.py
```

导出完成后，请将更新的补丁文件提交至本仓库，并将前端修改提交至 `chromium-desktop-ohos`。

---

## 参考与致谢

本项目基于社区成熟的 Chromium 132 移植成果升级适配而来，特此感谢：

- [Chromium Project](https://chromium.googlesource.com/chromium/src/) 及其上游开源组件
- [OpenHarmony-TPC/chromium_src](https://github.com/OpenHarmony-TPC/chromium_src) 提供的 `pc_chromium_132` 平台实现参考
- [Nyaacho0v0/chromium-2in1-hap](https://github.com/Nyaacho0v0/chromium-2in1-hap) 提供的原始 HAP 工程基础
- 参与早期适配的 Haitai FangYuan 等开发者及社区贡献者
