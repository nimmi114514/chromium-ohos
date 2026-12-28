# 原生渲染进程强制隔离实验

仅供主机离线验证。普通包、手机 fork 实验包和桌面包均未启用。

在内核移植仓库根目录执行 `bash phone/fork/isolated/host.sh`。脚本从未应用手机补丁的
`src` 复制相关文件至临时目录，依次回放 `isolated-launch.patch` 和
`isolated/host-child-main.patch`，用本地 SDK 头文件、原生 API 加载器、配置与参数封装及
`ChildMain` 编译测试。需要声明独立 UID 接口的 SDK 头文件。

`isolated-launch.patch` 可单独叠加在已应用 `adapter.patch` 的副本上检查兼容性。
`host-child-main.patch` 仅用于上述主机夹具。手机 fork 的入口由 `adapter.patch`
维护，不能再叠加夹具入口补丁。
默认测试使用六个独立的临时文件，以只读方式打开后交给原生参数封装，并用套接字和管道
模拟 Mojo 与控制描述符。也可传入可信 HAP、暂存的 `resfile` 目录和实际语言包名称
（省略 `.pak`），由 Python 核对六项资源后将同一批只读描述符交给夹具。见下文命令。
测试用不同的描述符编号和反序链表模拟子进程收到的参数。模拟启动成功时，主机在
同一进程调用补丁后的 `ChildMain`，检查逻辑 ID 映射先于渲染入口交接，参数逐项一致，
且入口只调用一次。平台符号、日志、跟踪、映射交接和内核入口由测试桩提供。

`StartIsolatedRenderer` 只接受浏览器已选定系统原生子进程的 Renderer 请求。
命令行须包含独立的程序名参数。单进程、同 UID fork、参数冲突或序列化丢失均拒绝。
当接收端会裁剪参数首尾空白、重写崩溃处理参数或改变进程类型时，也拒绝启动。
动态绑定只检查配置式启动与独立 UID 所需的符号，设备是否支持仍须实际验证。
普通启动描述符映射须非空，源描述符须有效且不得指向目录。调用方另外传入恰好六项资源，按角色分别对应
ICU、V8 快照、当前语言包、通用资源包和两档缩放资源包。预检要求每个角色恰好出现一次，
每项均为独立、非空、可读的只读打开普通文件，实测大小须与调用方提供的可信大小一致。
两组目标 ID 统一校验，必须非负且互不冲突。合并后校验参数拆分得到的映射开关和
原生描述符链表与输入一致。任一预检失败都在创建配置前拒绝。

两组描述符合计最多 16 项。`fdName` 最多 20 个字符，封装生成十进制 ASCII 数字名，
按终止符之前的字节数校验。`entryParams` 按实际序列化字节数校验，包含分隔符、追加的
描述符映射和末尾的 NUL。实验以十进制 150 KB（150,000 字节）作为保守上限。
主机测试覆盖 16 与 17 项描述符、最大 32 位目标 ID，以及序列化后 150,000 与 150,001
字节的启动请求。[鸿蒙 Native 子进程开发指南](https://developer.huawei.com/consumer/cn/doc/harmonyOS-guides/capi-nativechildprocess-development-guideline/)、[NativeChildProcess_Args 参考](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/capi-nativechildprocess-args/)。

先设置隔离模式，再请求独立 UID，两项均成功后才调用一次配置式启动。失败时保留错误码，
不走普通启动和旧 API。测试特意保留可用的旧 API，一旦误调用就失败。

`kStartAccepted` 只表示系统接口返回成功及正 PID。上层须为选定的内核构建和语言从可信
安装资源或构建清单取得每项预期大小，校验来源、版本、内容及允许传递的范围，并持有源描述符
直至启动调用返回。主机夹具从收到的描述符读取大小来验证预检和封装。可选的 HAP 检查先核对内容，并把
同一批仍打开的描述符传给主机夹具。只读打开限制该描述符的操作，其他进程仍可能修改文件。
生产接入须保证资源来自可信安装目录或清单，并保证验证和使用期间内容稳定。将来接入前还需验证受控的
跨 UID 资源描述符传递、子进程身份与权限、Mojo 就绪、退出监测及清理。严格请求须在普通启动器
可能改写隔离标志前分流，失败后禁止重试普通启动。仅回放补丁不会改变启动选择。

实验补丁使 `NativeChildProcessArgsWrapper::Parse` 每次先清空两个输出，再同时返回
命令行和描述符映射。`ChildMain` 直接复用解析结果。空参数或无效的描述符名称不会把
上轮数据或半份映射交给内核。实验路径已去掉命令行、描述符编号和名称的调试日志。
主机测试未调用鸿蒙系统服务，未装载 Chromium 内核。接入设备前仍须复核目标工具链的
间接调用类型检查、实际子进程入口和后续日志。

## 核对已暂存的资源

先独立确认 HAP 的可信来源、所需构建版本和签名。然后从内核仓库根目录运行以下命令。
`RESOURCE_DIR` 指向暂存的 `resfile` 目录，`LOCALE` 须与所选语言包名称一致（省略 `.pak`）。

```bash
python3 -B phone/fork/isolated/check_resources.py "$HAP" "$RESOURCE_DIR" "$LOCALE"
bash phone/fork/isolated/host.sh "$HAP" "$RESOURCE_DIR" "$LOCALE"
python3 -B -m unittest discover -s phone/fork/isolated -p test_check_resources.py
```

工具仅流式读取 HAP 中对应的六项资源，逐项核对暂存文件的实际大小和 SHA-256。
缺项、重复条目、空文件和摘要不一致均使整组失败。暂存目录自身、`locales` 及文件本身
禁止为符号链接，暂存目录的父路径须可信。当前检查适用于使用 `snapshot_blob.bin` 的
两种手机实验包。更换 V8 快照配置时，须先按编译配置确认快照文件。命令行只报告角色和计数，
成功时 Python 接口提供六项资源的大小和摘要。工具不读取签名字段，也不能建立 HAP
的可信来源或替代签名验证。主机已用合成文件和普通 fork、V8 39 位两个未签名 HAP
各自对应的暂存目录验证，实际包均核对 `zh-CN` 六项资源。
