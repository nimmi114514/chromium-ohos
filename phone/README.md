# 手机端原生补丁

`phone-media.patch` 仅供 [桌面和手机 HAP 工程](https://github.com/nimmi114514/chromium-desktop-ohos) 的手机版构建使用。桌面构建仍按根目录的补丁序列执行。

在 HAP 工程运行 `python3 phone/build.py --port /path/to/chromium158-ohos`。脚本在临时挂载中应用 HAP 工程已有的 `phone/native/phone-ui.patch`，随后应用本目录的补丁。后者依赖前者提供的 `ShowPhoneSiteDialog` 和 `UpdatePhoneSiteDialog`。更新本补丁后需要重编手机内核。

- 视频画中画沿用 Chromium 的网站权限判断和鸿蒙原生 PiP 窗口。只有视频浮窗传入控制器及其所属主窗口，其他窗口沿用既有创建流程。
- 图片长按菜单由 Chromium 确认可执行的操作。渲染器对当前图片生成最大边长 1440 像素的 JPEG，超过 2 MiB 的结果会被丢弃。菜单的 `imageUrl` 和随后同一对话框的 `imagePreviewData` 分别提供原图地址和预览数据。ArkUI 不需要重新请求原图。

涉及两侧的改动应保留旧版界面对新增字段的兼容性，并在配套 HAP 中核对普通网页、无痕保护和系统窗口行为。
