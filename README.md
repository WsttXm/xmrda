# xmrda

xmrda 是基于官方 **Frida 17.16.1** 的 Android arm64 server 构建项目。它通过源码补丁和链接后的 ELF 处理，调整部分进程、线程、文件、符号及内存字符串特征，产出 `xmrda-server`。

仓库只保存三个源码补丁、两个 Python 脚本、GitHub Actions 工作流和文档。构建时直接获取官方 Frida，不依赖其他补丁仓库。

## 获取构建产物

打开 [GitHub Actions](https://github.com/WsttXm/xmrda/actions/workflows/build.yml)，选择成功的运行，在 **Artifacts** 中下载 `xmrda-server-17.16.1-android-arm64`。其中包含：

- `xmrda-server-17.16.1-android-arm64.xz`
- `SHA256SUMS`

当前版本已通过 [Actions 编译、ELF64/AArch64 检查和打包](https://github.com/WsttXm/xmrda/actions/runs/44135813036)。尚未进行真机运行测试。

下载的 Artifact 是 ZIP 容器，解包后再用 `xz` 解压 server：

```bash
sha256sum -c SHA256SUMS
xz -dk xmrda-server-17.16.1-android-arm64.xz
```

也可以通过已登录的 GitHub CLI 触发、查看和下载构建：

```bash
gh workflow run build.yml --repo WsttXm/xmrda --ref main
gh run list --repo WsttXm/xmrda --workflow build.yml
gh run download <run-id> --repo WsttXm/xmrda \
  --name xmrda-server-17.16.1-android-arm64 --dir dist-android
```

修改并推送 `patches/`、`scripts/` 或 `.github/workflows/build.yml` 会自动触发构建；仅修改文档不会触发。

## 大致的隐藏思路

1. **源码层改名**：统一调整 server、agent、helper 的输出文件名、资源目录、部分进程和线程名称；把 Linux memfd 名称改为 `jit-cache`。
2. **减少部分静态字面量**：将部分 Vala 字符串改为运行时 XOR 解码，包括 RPC 标记和若干线程名称。RPC 解码后的值仍保持官方协议。
3. **链接后处理 ELF**：用 LIEF 修改符号和 SONAME，反转 `.rodata` 中四类指定字符串，并等长替换 `gum-js-loop`、`gmain`、`gdbus` 等字符串。`frida` 和 `xmrda` 都是五个 ASCII 字节。
4. **先处理 agent，再嵌入 server**：agent 自身链接完成后立即执行后处理，随后再作为资源嵌入 server，避免只改外层 server 而漏掉注入代码。

这些修改覆盖的是指定特征，并不意味着消除全部 Frida 痕迹。默认端口、D-Bus 接口和 RPC 协议仍保留；运行时 XOR 解码也不会让已经还原的字符串从内存中消失。技术细节和构建步骤见 [技术文档](doc/technical-guide.md)。

## 本地构建

构建环境与 CI 一致：Linux、Node.js 22、Python 3.11、LIEF 0.17.1、Android NDK r29（`29.0.14206865`）。Linux 主机需要 `make`、C/C++ 工具链、Ninja、pkg-config、32 位兼容开发库、flex、bison 和 xz。

```bash
git clone https://github.com/WsttXm/xmrda.git
cd xmrda

python3 -m pip install 'lief==0.17.1'
export ANDROID_NDK_ROOT=/path/to/android-ndk-r29
python3 scripts/build.py all
```

脚本依次获取官方源码、校验固定版本、应用补丁、配置 Android arm64、编译和打包。默认源码目录为 `frida/`，产物目录为 `dist-android/`，二者均被 Git 忽略。

也可以分阶段运行：

```bash
python3 scripts/build.py fetch --source-dir /tmp/frida-17.16.1
python3 scripts/build.py patch --source-dir /tmp/frida-17.16.1
python3 scripts/build.py build --source-dir /tmp/frida-17.16.1 \
  --output-dir dist-android --jobs 4
```

脚本要求新的源码和构建目录，不会自动删除现有目录或覆盖已有压缩包。最终产物只包含 arm64 server；构建系统按需编译的兼容 agent 会嵌入 server。工作流关闭 gadget 和 inject。

## 使用

将解压后的文件推送到已 root 的 Android arm64 设备，重命名为 `xmrda-server` 后运行：

```bash
adb push xmrda-server-17.16.1-android-arm64 /data/local/tmp/xmrda-server
adb shell su -c 'chmod 755 /data/local/tmp/xmrda-server'
adb shell su -c '/data/local/tmp/xmrda-server'
```

另开终端，使用与服务端版本匹配的官方 Frida 客户端连接。编译成功和 ELF 架构检查不等同于真机上的 spawn、attach、脚本执行与稳定性测试。

## 目录

```text
xmrda/
├── .github/workflows/build.yml
├── patches/
│   ├── superrepo.patch
│   ├── frida-core.patch
│   └── frida-gum.patch
├── scripts/
│   ├── build.py
│   └── topatch.py
├── doc/technical-guide.md
└── README.md
```

上游项目：[Frida](https://github.com/frida/frida)。当前构建入口：[build.yml](.github/workflows/build.yml)。
