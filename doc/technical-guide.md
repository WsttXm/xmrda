# xmrda 补丁原理与构建流程

本文对应官方 Frida **17.16.1**，构建目标为 Android arm64 server。源码基线固定在 `39b021c90b0eb83952dd53924e4d2c129ad74312`；固定版本和子模块检查由 `scripts/build.py` 执行。

## 1. 构建材料之间的关系

```text
官方 Frida tag 17.16.1
  ├── superrepo.patch → 顶层仓库
  ├── frida-core.patch → subprojects/frida-core
  └── frida-gum.patch  → subprojects/frida-gum
            ↓
复制 scripts/topatch.py 到 frida-core/src/topatch.py
            ↓
configure → make → agent 后处理 → 嵌入 agent → server 后处理
            ↓
ELF64/AArch64 检查 → xz → SHA256SUMS → Actions Artifact
```

三个补丁针对不同 Git 仓库，需要分别应用。`topatch.py` 是独立维护的 Python 文件，由构建脚本复制到官方源码树中；不要只应用补丁就直接编译，否则链接后处理会因脚本缺失而失败。

## 2. superrepo.patch：构建目录管理

该补丁只给官方顶层 `.gitignore` 增加 `/build-android-*/` 和 `/dist-android/`，避免构建输出被当成源码改动。

它不修改 Frida 版本号、不更新子模块指针，也不携带另一个构建系统。实际编译仍使用官方 `configure`、Make 和 Meson/Ninja 链路。

## 3. frida-core.patch：输出名称、资源与入口

### 3.1 输出文件和引用必须一起改

主要改动如下：

| 位置 | 修改 | 原因 |
| --- | --- | --- |
| `meson.build` | helper、agent、gadget 输出名改为 `xmrda-*`；资源目录改为 `xmrda-<api_version>` | 确保生成和查找资源使用同一名称 |
| `server/meson.build` | 输出 `xmrda-server`，调整构建身份字符串 | 统一服务端产物命名 |
| `inject/meson.build` | 调整 inject 输出名称 | 保持源码补丁中的命名一致；当前 CI 不构建 inject |
| `compat/build.py` | 同步兼容架构产物路径和文件名 | 主构建需要找到兼容 agent/helper |
| `src/linux/linux-host-session.vala` | 调整 agent 模板名和模拟架构资源名 | 资源描述与磁盘文件名保持一致 |
| `server/server.vala` | 工作目录标识改为 `re.xmrda.server` | 减少固定目录标识 |
| `src/droidy/droidy-host-session.vala` | Android helper 的 nice-name 改为 `re.xmrda.helper` | 调整可见进程名称；Java 类名仍保持官方定义 |

这里保留了一些 Meson **目标标识**，例如 `frida-agent`；改变的是目标的 `output` 文件名及消费端路径。目标标识、文件名和协议名承担不同作用，不能用一次全局文本替换全部改掉。

### 3.2 agent 入口改名需要两端配合

Linux host session 和 agent container 等调用点将入口名从 `frida_agent_main` 改为 `main`。agent ELF 在后处理阶段也会将导出符号同步改为 `main`。

只有调用端和 ELF 导出端一致，注入器才能找到正确入口。若只改调用端，编译仍可能成功，但实际注入会在查找符号时失败。

补丁中还包含其他平台的对应入口引用，以保持这些源码位置的命名一致；本项目的构建和验证范围是 Android arm64，不据此推断其他平台已可用。

### 3.3 memfd 和进程名称

`lib/base/linux.vala` 中创建 memfd 时统一使用 `jit-cache`。这改变的是 memfd 的名称，并不改变其承载的数据；相关映射不再直接使用原先传入的 agent 名称。

`src/frida-glue.c` 设置程序名为 `xmrda`，并将主循环线程名称改为 `xmrda-main-loop`。程序名、文件名、命令行和 `/proc` 下各项信息并不是同一字段，调整一个字段不会自动覆盖其他字段。

### 3.4 兼容行为的独立改动

`src/droidy/droidy-client.vala` 调整了 ADB 流解析中部分控制命令分支：从抛出 `Unexpected command` 改为结束当前分支。这属于 Droidy 主机侧的兼容行为，不是字符串隐藏措施；它也不能被解释为放宽 Android server 的认证。

`src/embed-agent.py` 中的注释用于说明：嵌入前的 agent 已经经过链接后处理，不需要在复制资源时再处理一次。

## 4. 运行时 XOR 字符串

补丁新增 `lib/base/obfuscate.vala`，并把它加入 base 源文件列表。`decode_hex_xor()` 依次读取十六进制字节，与 `0x55` 异或后拼接成字符串。

例如 `frida:rpc` 的编码字面量为：

```text
33273c31346f272536
```

`lib/base/rpc.vala` 在发送和解析消息时调用解码函数，因此实际传输的 RPC 标记仍为 `frida:rpc`。带引号的快速匹配和 JSON 元素比较也必须使用同一个解码值，才能保留官方客户端协议。

同一机制覆盖部分 agent 线程名、P2P 证书生成线程名、gadget 线程名和错误域字符串。它减少的是对应源码中的明文字面量；若解码结果仍是原始名称，该名称在运行后仍可能出现在内存或线程信息中。XOR 是静态字面量处理手段，不是加密，也不是运行时不可见保证。

## 5. frida-gum.patch：底层程序名与入口引用

`gum/gum.c` 在 embedded 初始化路径中把 `g_set_prgname("frida")` 改为 `g_set_prgname("xmrda")`。这与 core 层的程序名设置保持一致。

`tests/core/mapper.c` 中的 Darwin mapper 示例将入口查找改为 `main`，对应 agent 入口命名。该位置的调整不表示当前 Android CI 执行了 Darwin 测试。

## 6. topatch.py：链接后的 ELF 处理

### 6.1 为什么需要这一层

静态链接进入产物的 GLib/GObject 数据，以及 Vala 生成的类型名称，不都直接出现在本项目可编辑的业务源码中。链接完成后统一处理最终 ELF，可以覆盖这些指定字符串。

脚本使用固定版本 LIEF 0.17.1 解析 ELF，修改后再序列化；它不调用 `sed`，也不通过 shell 拼接文件路径。

### 6.2 符号和 SONAME

符号处理规则为：

- 精确的 `frida_agent_main` 改为 `main`。
- 除下述保留接口外，其他符号中的 `frida` 改为 `xmrda`，`FRIDA` 改为 `XMRDA`。
- ELF 动态表中的 SONAME 通过 `DynamicSharedObject.name` 同步改名。

编译后端的三个插件 ABI 接口保留官方名称：`_frida_compiler_backend_build`、`_frida_compiler_backend_watch`、`_frida_compiler_backend_watch_session_dispose`。`src/compiler/compiler.vala` 使用这些完整字符串调用 `resolve_symbol()`；只改后端导出名会使动态入口查找失败，即使编译和打包都通过。这与保留 D-Bus/RPC 协议名称一样，是需要维护的接口约束。

符号名涉及动态字符串表和符号查找数据，修改后由 LIEF 写回 ELF。不能仅根据一个字符串是否等长，就认为任意符号表修改都不需要维护符号查找结构。

`frida` 与 `xmrda` 均为五个 ASCII 字节；`frida_agent_main → main` 则不是等长修改，因此它始终走 ELF 元数据修改路径，不对整份文件做缩短字符串的裸替换。

### 6.3 只在 .rodata 中反转指定字符串

| 原始字符串 | 替换结果 |
| --- | --- |
| `FridaScriptEngine` | `enignEtpircSadirF` |
| `GLib-GIO` | `OIG-biLG` |
| `GDBusProxy` | `yxorPsuBDG` |
| `GumScript` | `tpircSmuG` |

脚本读取 `.rodata` 的 section content，进行等长反转后写回，不把文件偏移误当成虚拟地址。字符串长度不变，处理范围也限定在该 section。

这些替换会改变特定类型名和日志域的字面量，但不会自动清理所有 `Frida*`、`Gum*` 类型、源码路径或内嵌 JavaScript 字符串。

### 6.4 原始字节替换必须等长

ELF 序列化后，脚本再进行三组固定长度替换：

| 原始值 | 新值 | 字节数 |
| --- | --- | --- |
| `gum-js-loop` | `xmrda-js-lp` | 11 |
| `gmain` | `xmain` | 5 |
| `gdbus` | `xdbus` | 5 |

脚本在替换前检查长度，不允许通过该路径插入或删除字节。这样不会因为这一步操作而移动后续文件数据。处理结束后还会确认 ELF 仍可解析。

### 6.5 链接与嵌入的顺序

`frida-core/tools/post-process.py` 的挂接点位于 strip、Android ELF cleaner 之后，最终移动临时文件到输出路径之前。

1. agent 链接并执行官方后处理。
2. 调用 `topatch.py`，得到处理后的 agent ELF。
3. Frida 的资源生成步骤把该 agent 嵌入 core/server。
4. server 链接完成后也调用 `topatch.py`。

这保证嵌入资源使用的是已经处理过的 agent。对外层 server 的字符串扫描不能代替对所有运行时行为的验证，但该顺序避免了只处理 server 外壳的问题。

后处理使用 `subprocess.run(..., check=True)`；脚本缺失或执行失败会使构建失败。错误处理同时兼容没有捕获输出的子进程，不会因为 `e.output` 为 `None` 而覆盖原始错误。

## 7. build.py 的阶段和约束

| 阶段 | 行为 |
| --- | --- |
| `fetch` | 获取官方 tag，并初始化 releng、core、gum 及其递归子模块 |
| `patch` | 检查固定 commit、子模块和干净状态，预检查三个补丁，再应用并复制后处理脚本 |
| `build` | 检查 NDK、补丁已应用和后处理脚本一致性，配置、编译、检查架构并打包 |
| `all` | 顺序执行以上三个阶段 |

子模块版本与顶层官方 commit 中的 gitlink 对照，而不是跟踪子模块远端最新分支。三个补丁都通过 `git apply --check` 后才开始修改源码；脚本不使用模糊匹配，也不跳过失败 hunk。

构建前用 `git apply --reverse --check` 确认补丁处于已应用状态，并核对复制到源码树的 `topatch.py` 与仓库脚本完全相同。

构建命令等价于：

```bash
mkdir build-android-arm64
cd build-android-arm64
../configure --host=android-arm64 --enable-server --disable-gadget --disable-inject
make -j<jobs>
```

最终 server 必须是 little-endian ELF64，`e_machine` 必须为 `183`（AArch64）。随后用 `xz -T0` 压缩，并对压缩包生成 SHA256。架构检查只读 ELF 头，不调用另一个独立的验证脚本。

最终发布目标只有 arm64 server。Frida 按默认兼容策略编译的其他位宽 agent 是 server 的内部依赖，不会因此额外发布其他架构 server。

## 8. .github/workflows/build.yml 的执行步骤

### 8.1 触发条件与权限

`workflow_dispatch` 提供手动运行入口。`push.paths` 监听工作流、补丁和脚本目录；README、doc 的单独修改不触发重编译。

工作流只请求 `contents: read`，使用 GitHub 托管的 Ubuntu 24.04 runner。同一分支共享一个 concurrency group，新运行排队等待，不中断正在执行的构建；不同分支可以分别运行。

### 8.2 检出项目与准备工具

`actions/checkout` 获取本项目，关闭持久化 Git 凭据。`actions/setup-node` 安装 Node.js 22，供 Frida 的 JavaScript 构建步骤使用；`actions/setup-python` 安装 Python 3.11。

APT 安装 C/C++ 编译工具、Ninja、pkg-config、32 位开发兼容库、flex、bison 和 xz。pip 固定安装 `lief==0.17.1`，使 ELF 后处理使用同一版本的 API。

### 8.3 安装 NDK r29

通过 runner 上的 Android SDK manager 安装 `ndk;29.0.14206865`，将对应目录写入 `$GITHUB_ENV` 的 `ANDROID_NDK_ROOT`，供后续步骤继承。

`build.py` 会再次读取该 NDK 的 `source.properties`，核对完整 revision。环境变量指向其他 NDK 时，构建会直接停止。

### 8.4 获取和修改官方源码

工作流分别调用 `python3 scripts/build.py fetch` 和 `python3 scripts/build.py patch`。获取的仓库是官方 `frida/frida`，版本为固定的 17.16.1；之后才应用本项目三个补丁并安装 Python 后处理脚本。

分开的步骤让 Actions 页面能够区分下载失败、源码版本不符和补丁冲突。

### 8.5 编译与日志

`python3 scripts/build.py build` 的标准输出和错误输出经 `tee` 写入 `build-android-arm64.log`。启用 `pipefail`，避免编译失败却因 `tee` 成功而把该步骤标为成功。

job 的最长运行时间为 180 分钟。构建目录必须新建，已有的压缩包和校验文件也不会被覆盖，避免旧结果混入本次产物。

### 8.6 上传结果与诊断信息

编译成功后上传 `xmrda-server-17.16.1-android-arm64` Artifact，内含 `.xz` 和 `SHA256SUMS`。xz 已压缩，因此 Artifact 的 `compression-level` 设为 0，保留 30 天。

最后一步使用 `if: always()`，上传构建日志和存在的 Meson 日志，保留 7 天。编译失败时不会上传一个被标记为成功的 server 包，但通常仍可以下载诊断日志。

工作流生成 Actions Artifact，不会自动创建公开 Release。

## 9. 功能边界与验证范围

本方案保留官方 D-Bus 接口、对象路径以及 RPC 协议语义；不全局替换 `re.frida.*`、Java 类名或任意内嵌协议字符串。默认监听端口也没有修改。

指定特征替换、ELF 可解析、架构正确和编译通过分别说明不同事情，均不能证明所有检测方式都会失效。发布后的运行验证还应包含真机上的启动、客户端连接、spawn、attach、脚本执行和稳定性。

## 10. 参考资料

- [官方 Frida 17.16.1 源码](https://github.com/frida/frida/tree/17.16.1)
- [LIEF：修改 ELF 符号](https://github.com/lief-project/LIEF/blob/main/doc/sphinx/tutorials/03_elf_change_symbols.md)
- [GitHub Actions 工作流语法](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)
- [GitHub CLI：运行工作流](https://cli.github.com/manual/gh_workflow_run)
