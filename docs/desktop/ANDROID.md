# Android 端

手机上的词间与桌面端共用 `cijian-core`（判题、FSRS、本地 SQLite、统计、同步）和同一套 Vue 页面，用 Tauri 2 的 Android 目标打包。同步服务不区分设备类型，手机只是又一台设备（自己的 `device_id`）。

除参数优化外，桌面端的功能都在：正式、自由、难点突破、久未练习与错词重练，订正，听读音再拼，自动评分，学习统计，作答同步，插图与读音资源包，软件更新。参数优化只在一台电脑（主设备）上进行，手机和其他电脑同步时采用它发布的参数，见 [FSRS 与参数优化](SRS-PLAN.md#多设备参数同主设备一致)。

## 与桌面端的差异

| 桌面端 | Android |
| --- | --- |
| 侧栏、标题栏、窗口按钮 | 顶栏：练习／统计切换、本轮提示、同步与设置按钮；切换用 `location.replace`，返回手势不会在两页之间来回 |
| 托盘倒计时与变色 | 切到后台时，按下次到期时间安排一条本地通知；回到前台取消。首次启动请求一次通知权限，之后在“设置 → 复习提醒”开启 |
| 窗口恢复或获得焦点时取回作答 | 回到前台（Activity `onResume`）时取回作答，并像从托盘恢复一样处理屏幕上的题；切到后台暂停计时、停止读音、关闭结果页 |
| 启动时与每 10 分钟完整同步 | 相同，但只在应用运行时；后台不同步 |
| Esc | 返回手势：关闭弹窗；练习中退出本轮；结果页回到等待页；统计页回到练习；等待页交给系统（退到后台） |
| Tauri updater 程序内安装 | 检查 Release 的 `latest-android.json`，有新版时用浏览器下载 APK，系统覆盖安装，数据保留 |
| 开机自启动、关闭到托盘、单实例、侧栏折叠、Ctrl 快捷键 | 不适用；接蓝牙键盘时 Enter／Space／Esc 照常可用 |
| 后台参数优化 | 不运行，也不编译 fsrs-rs 训练代码（`cijian-core` 的 `optimizer` feature） |

## 结构

- **壳**：`desktop/app` 同时是桌面程序和 Android 库（`src/lib.rs` 的 `run()`，`#[cfg_attr(mobile, tauri::mobile_entry_point)]`）。协议处理、`open_app`、同步线程两端共用；托盘、自启动、单实例、updater 只在 `cfg(desktop)` 编译，`src/mobile.rs` 只在 Android 编译（提醒、生命周期、通知权限、更新检查）。权限分两份：`capabilities/main-window.json`（桌面）与 `mobile.json`（Android）。
- **接口**：Android WebView 拦截自定义协议时拿不到请求体（wry 把 Android 上的请求体置空），提交作答、保存服务器等 POST 都会变成空请求。所以 Android 页面在 `frontend/src/mobile.js` 里把 axios 的 adapter 换成 Tauri `invoke('api', …)`：方法、相对 URL 和请求体经 IPC 交给同一个 `App::handle`，返回状态码与 JSON 文本，再由 axios 照常解析；状态码不在 2xx 时抛出与网络请求相同的 `AxiosError`，页面的错误处理不变。二进制请求体（资源包分块）用 base64 传。读音仍按 URL 直接加载（GET 不需要请求体）。`api` 命令也注册在桌面端，但桌面页面不用它。
- **页面**：`scripts/build_frontend.py --platform android` 渲染 Android 版：`<html data-platform="android">`、手机顶栏、软键盘、`mobile.js`、`keyboard.js`，去掉 `window-controls.js`、“启动与窗口”设置。Tauri 构建 APK 时给构建钩子设置 `TAURI_ENV_PLATFORM=android`，`scripts/prepare.mjs` 据此传入参数。JS 用 `workspaceControls.android` 判断平台；样式写在 `style.css` 末尾的 `[data-platform="android"]` 下。
- **工程**：`desktop/app/gen/android` 由 `tauri android init` 生成后提交，改动有：应用名“词间”、只竖屏、`windowSoftInputMode="stateAlwaysHidden|adjustResize"`（否则回到前台时 Android 会给聚焦的答案框自动弹出系统键盘，`inputmode="none"` 拦不住；点服务器地址等普通输入框仍会弹出）、去掉 Android TV 入口、浅色主题、`MainActivity` 按系统栏与刘海的 inset 给页面留白（targetSdk 35 起强制全屏绘制，状态栏和手势条显示窗口底色）、启动器图标（由 `app/icons/icon.png` 生成，自适应图标底色取图标纸色）、版本号从 `desktop/Cargo.toml` 读取、release 签名读取不提交的 `keystore.properties`。重新生成工程时要保留这些改动。

## 拼写键盘

练习页底部是自绘的拼写键盘（`templates/_keyboard.html`、`src/keyboard.js`）。答案框带 `inputmode="none"`：有光标，但不弹系统键盘，也就没有联想、自动纠错和输入记录，不会把拼写提示出来。

- 只放答案允许的字符：26 个小写字母、`'`、`-`、空格（判题不分大小写）。
- “确认”等于 Enter：提交；订正时显示“继续”。“看答案”是单独的键，等于输入框为空时按 Space；空格只在已有输入时插入，用于词组。
- 按下高亮并在键上方显示字母，松手才输入；按住滑到相邻键，以松手处为准。第二根手指按下时，第一根手指的键立即生效（双手快速输入）。⌫ 按下即删，按住 400 毫秒后连续删除。
- 键盘与实体键盘走同一套状态：字母经 `sanitizeInput`／`handleInput`（记录首次输入时间），保存中、切题中、已作答待切题时不接受输入。
- 只在练习页有题时显示；结果页、等待页、统计页和弹窗打开时隐藏。

评分规则与桌面相同（6／20 秒）。服务端作答按条记录 `device_id`，用一段时间后可以对比手机与电脑的用时，再决定是否给手机单独设阈值；评分在作答设备上确定、重放直接用记录的评分，按设备设阈值不影响同步一致。

## 数据

- 数据保存在应用私有目录（`/data/data/com.yleoer.cijian/`）：`cijian.db`、`server.json`、`media/`。卸载应用会一起删除。
- 资源包：先用浏览器从 GitHub Releases 下载 ZIP，再在“设置 → 读音”选择。页面用系统文件选择器读取文件，按块经 `api` 命令（base64）写入，安装规则与桌面相同；模拟器上 114MB 的读音包约 10 秒传完（带插图的旧包 300MB 约 70 秒）。
- 同步服务器地址必须能从手机访问；Rust 直接建立连接，不受 Android 明文 HTTP 限制，HTTPS 证书用 webpki-roots 校验，不依赖系统证书库。

## 构建

本机环境（Linux，不需要 sudo，均装在用户目录）：

| 组件 | 位置 |
| --- | --- |
| JDK 17（Temurin） | `~/.local/share/jdk/temurin-17`，设 `JAVA_HOME` |
| Android SDK（cmdline-tools、platform-tools、platforms;android-36、build-tools;36.0.0、emulator） | `~/Android/Sdk`，设 `ANDROID_HOME`；Gradle 会按需补装工程要求的 compileSdk |
| NDK 29.0.14206865 | `$ANDROID_HOME/ndk/...`，设 `NDK_HOME` |
| rustup 与 Android 目标 | `~/.cargo/bin`（`--no-modify-path` 安装，不影响系统自带的 cargo）；`rustup target add aarch64-linux-android x86_64-linux-android` |

构建时把 `~/.cargo/bin` 放在 `PATH` 最前面（Tauri 用 rustup 管理 Android 目标），在 `desktop` 目录：

```bash
npx tauri android build --debug --target x86_64 --apk    # 模拟器用
npx tauri android build --apk --target aarch64            # 手机用，需要签名
```

调试版 APK 在 `app/gen/android/app/build/outputs/apk/universal/debug/`，release 在 `.../universal/release/app-universal-release.apk`。

release 需要签名：在 `app/gen/android/keystore.properties`（已在 `.gitignore`）写入

```properties
storeFile=/绝对路径/cijian-release.jks
storePassword=...
keyAlias=cijian
keyPassword=...
```

签名密钥只保存在仓库之外，并配置为 Actions secrets（见 [发布](RELEASING.md#android-签名)）。所有版本必须用同一密钥签名，否则手机拒绝覆盖安装，只能卸载重装（会删除本机数据）。

## 测试

见 [桌面端测试](TESTING.md#android)：前端逻辑在 `frontend/src/android.test.cjs`，模拟器冒烟测试是 `python3 desktop/e2e/android.py`。
