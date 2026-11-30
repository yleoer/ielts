# 桌面端测试

词间是个人自用的应用：上班在公司电脑、下班在家里电脑，路上用手机，轮流使用，不会同时在两台设备上练习。测试按这个场景覆盖业务规则和真实窗口，不为多端同时练习、多标签页或不稳定网络准备用例。删除实现时，同步删除只绑定该实现的断言；不以用例数量衡量覆盖。

## 分层

| 层 | 命令 | 覆盖 |
| --- | --- | --- |
| Rust core | 在 `desktop` 目录运行 `cargo test` | FSRS 与 py-fsrs 对照、出题与提交、两台设备的日志合并与重放、统计查询、媒体、参数优化 |
| Rust 桌面壳 | 同上（或 `cargo test -p cijian`） | 关闭偏好、托盘倒计时与颜色、自启动注册表项与旧启动项升级（Windows） |
| 前端逻辑 | 在仓库根目录运行 `node --test desktop/frontend/src/*.test.cjs` | 页面状态：结果页与等待页、到期检查、计时、保存失败重试、订正、错词重练、设置与同步面板、统计加载与明细、读音、软件更新 |
| 真实窗口 | 在 Linux 上运行 `python3 desktop/e2e/run.py` | 模板绑定、焦点与滚动、键盘操作、WebKitGTK 行为（如自定义协议的缓存）、原生关闭事件、真实 core 与后台同步 |
| Android 模拟器 | 在 Linux 上运行 `python3 desktop/e2e/android.py` | 真实 APK 与 Android WebView：接口经 IPC（请求体）、拼写键盘的触摸输入、返回手势、作答上传、采用主设备参数、统计页、切到后台安排提醒 |
| 版本脚本 | `python3 -m unittest discover -s desktop/scripts -p test_version.py` | 新版本判断（高于已发布标签、不能回退）、CHANGELOG 更新说明、版本号格式、Cargo 工作区与锁文件同步 |

同步服务（`server/`）的测试与镜像检查见 [服务端测试](../server/TESTING.md)。

## 按改动选择

| 改动 | 执行 |
| --- | --- |
| 纯文档 | 核对内容、链接和命令 |
| `frontend/src/*.js` 的逻辑 | 对应的 `*.test.cjs`；接口契约也变时补 `cargo test` |
| 模板、样式、页面流程（焦点、键盘、结果页与等待页、统计页加载） | 前端测试 + 真实窗口 |
| `core/` | `cargo test`；只改一个模块可用 `cargo test -p cijian-core --test <文件名>` |
| 协议处理（`app/src/lib.rs`）、Tauri 配置、`app/src/` | `cargo test -p cijian` + 真实窗口；改到 Android 共用部分或 `app/src/mobile.rs` 时再跑 Android 模拟器 |
| Android 页面（`[data-platform="android"]` 样式、`_keyboard.html`、`keyboard.js`、`mobile.js`）、`app/gen/android` | `android.test.cjs` + Android 模拟器 |
| 同步协议（`core/src/sync.rs`、`remote.rs` 或服务端 `ledger.py`，含参数同步） | 两端测试 |
| 发布前 | 全部（含 Android 模拟器），并在 Windows 和手机上按下文手工检查 |

同一轮改动完成后执行一次；失败修复、新增相关改动时再重跑。

## 真实窗口测试

```bash
sudo apt install xvfb webkitgtk-webdriver dbus
cargo install tauri-driver --locked
python3 desktop/e2e/run.py
```

只用 Python 标准库。脚本先构建页面和调试版应用，再启动以下环境，结束后全部清理：

- Xvfb 虚拟屏幕（自动选择空闲显示号），窗口不出现在桌面上，也不占用键鼠；
- 独立的 D-Bus 会话，测试应用的托盘图标不会出现在面板上，也不会因为只允许单实例而转交给本机已在运行的词间（手动启动测试实例时同样用 `dbus-run-session`）；
- 内置的模拟同步服务器：开始时提供 5 个新词，中途加入 1 个新词，模拟 Anki 新学的词，并可替另一台电脑写入作答；也实现参数接口（第一台提交的设备为主设备）；
- tauri-driver（自动选择端口）和一次性的数据目录，不读写真实数据。

一次约 3 分钟，大部分时间在等两件事：答错的词 1 分钟后到期，以及每分钟一次的完整同步（加入新词、合并模拟的另一台电脑的作答）。退出码 0 表示全部通过，1 表示有检查失败，2 表示缺少依赖。截图保存在 `desktop/target/e2e/`，出错时另存 `failure.png`。tauri-driver 偶尔会复用已经关闭的连接，客户端遇到“连接被断开”时会重试一次。

检查的流程（`desktop/e2e/flows.py`）：

1. 练习一轮：作答前正确率显示“—”。5 个词全部答错并订正后进入结果页；切题时输入框不被移除重建、不出现加载状态，一条和两条义项的词之间输入框位置不变；作答几秒内已上传到服务器；结果页停在顶部，焦点在结果区域，空格只滚动不触发按钮；1 分钟后到期，“完成”变成“开始复习”。
2. 等待页：Enter 开始练习，Esc 零作答退出时不显示结果页；答完一轮后回到“暂无待复习”，没有进度条。
3. 统计页（`Ctrl+2`）：概览词数和时长、今天的日历格、学习近况图表、等级合计、当天单词明细、等级明细与答错记录高亮、参数优化记录。
4. 难点突破的作答已保存，久未练习的标题栏；后台同步加入新词后，等待页出现“开始学习”；新词显示在屏幕上时由另一台电脑答过，下一次同步后自动换掉并回到等待页；再打开统计页，数字随之更新（防止 WebKitGTK 缓存接口响应）。
5. 自由练习答一题后退出，结果页上点关闭按钮收进托盘，回到等待页。

真实窗口测试只覆盖 Linux 的 WebKitGTK。正式版运行在 Windows 的 WebView2 上，两者的差异需要按下文手工检查。

## Android

```bash
python3 desktop/e2e/android.py                     # 先构建 x86_64 调试版 APK，再冷启动清空数据的模拟器
python3 desktop/e2e/android.py --no-build          # 复用上次的 APK
python3 desktop/e2e/android.py --no-build --attach # 用已在运行的模拟器（调试时反复跑），只清空应用数据
```

需要 Android SDK（adb、emulator）、名为 `cijian-test` 的 AVD（可用 `CIJIAN_AVD` 指定）、`JAVA_HOME`、`NDK_HOME` 和 rustup 的 Android 目标，环境准备见 [Android 端](ANDROID.md#构建)。x86_64 模拟器必须用 KVM：当前用户要在 `kvm` 组里（一次性执行 `sudo gpasswd -a $USER kvm`，之后重新登录，或用 `sg kvm -c 'python3 desktop/e2e/android.py'` 运行）。工具链本身装在用户目录，不需要 sudo。创建 AVD：

```bash
sdkmanager "system-images;android-35;google_apis;x86_64"
avdmanager create avd -n cijian-test -k "system-images;android-35;google_apis;x86_64" -d pixel_7
```

脚本无界面启动模拟器（每次清空数据），安装 APK，用 `adb forward` 转发 WebView 的调试端口 `webview_devtools_remote_<pid>`（Android 不向其他应用公开 `/proc/net/unix` 里的这个名字，所以按进程号拼出），通过 `scripts/cdp.mjs` 执行脚本和发送真实触摸；返回、Home 用 `adb shell input keyevent`。软件渲染的模拟器偶尔弹出“System UI 无响应”，它会抢走按键，脚本先点“等待”再发键，并关闭系统错误弹窗；模拟器经 `10.0.2.2` 访问本机的模拟同步服务器（与 `run.py` 共用）。结束后关闭模拟器。截图保存在 `desktop/target/e2e-android/`。

检查的流程：首次启动要求填写服务器（Android 页面没有侧栏）；保存服务器（带请求体的 POST，只能经 `api` 命令）并同步出题；返回手势关闭同步面板；用触摸在拼写键盘上输入，系统键盘不弹出；答错订正、继续下一题；作答几秒内上传；“看答案”；返回手势依次退出本轮、关闭结果页；统计页经 IPC 加载，同步后采用主设备参数；返回手势回到练习；切到后台安排提醒，回到前台取消，且不弹出系统键盘。

## README 截图

`python3 desktop/e2e/screenshots.py` 用演示数据（`desktop/e2e/demo-vocabulary.txt` 中的真实词条，取自 [hefengxian/my-ielts](https://github.com/hefengxian/my-ielts)，加上模拟的三周作答记录）在同样的虚拟环境里重新生成 `docs/desktop/screenshots/` 下的截图。界面改动较大时重新生成并提交。

## 仍需手工检查

发布前在 Windows 上检查：

- WebView2 渲染与字体：练习页、订正、结果页、等待页、统计页，以及默认、窄（侧栏图标栏）和矮窗口；
- 托盘：单击恢复、右键“打开词间”和“退出”、到期前变橙、到期变红；
- 开机自启动：勾选后注册表启动项（带 `--autostart`）写入／删除、旧版启动项自动补参数，重新登录后只在托盘运行、不弹出窗口；托盘或再次打开应用时显示已有窗口，不启动第二个进程；
- 软件更新：用上一版实际升级；
- 标题栏拖动、双击最大化、窗口缩放；
- 导入真实资源包后的读音（练习页喇叭、英文答案、统计明细）。

在手机上检查（release APK）：

- 拼写键盘手感：误触率、按键气泡、滑动改键、⌫ 长按；状态栏和手势条不遮挡页面；
- 读音：英音后自动接美音（第二段不在点击手势内；模拟器上已确认不被 WebView 拦下，真机再听一次）；
- 到点通知：切到后台后按时出现，点通知回到词间；
- 资源包：从下载目录选择 ZIP 导入（模拟器上系统文件选择器可用，114MB 的读音包约 10 秒传完）；
- 软件更新：用上一版检查到新版，浏览器下载后覆盖安装，数据保留；
- 与电脑交替练习：手机上的作答在电脑上出现，反之亦然。

## 各测试文件

- `core/tests/golden.rs`：逐条比对 Rust 调度、评分与答案归一化结果。
- `core/tests/store.rs`：学习、重学、掌握，重试幂等，已复习词的旧题冲突，自由练习，队列顺序，北京时间新词计数，过期与非法时间，换参数后重开立即重放（不增加卡片版本）并从重放结果继续练习，路由路径与 JSON。
- `core/tests/difficult.rs`：难点突破的错误率排序、20 词上限与排除规则；久未练习按最后作答时间排序；两者签发题目，未到期也能保存作答并更新计划。
- `core/tests/media.rs`：按 SourceId 获取本地插图与英美读音、Anki note id 变化、缺失媒体、无哈希清单与资源包 URL 版本。
- `core/tests/media_install.rs`：资源包导入与替换、分块上传、取消与重试、安装记录损坏时仍可文字练习；缺少版本号或版本更旧时拒绝并保留原包、同版本可重装、版本校验前安装的旧包照常使用。
- `core/tests/stats.rs`：日历窗口与北京时间边界、到期分布、移出词库后的历史、近 30 天、连续天数、词库进度与平滑错误率排序、单词明细分页与参数校验、答错记录，并确认统计查询不写库。
- `core/tests/sync.rs`：主设备发布参数、其他电脑与手机跟随并停止优化、重启后仍跟随、主设备新参数传到跟随者且两端重放一致、之前按其他参数排好计划的设备跟随后与主设备逐词一致、主设备 30 天未提交时接任、只用默认参数的电脑不提交、无效或越界参数整次拒绝；两台设备经内存服务器同步（交错作答收敛为同一重放结果、重复同步不重传、只交换作答不下载词库、小分页、离线失败后补传、服务器词库替换本地、不同词库与时钟获取同一服务器历史、历史缓存、升级清空旧本机历史且保留作答、合并使未提交题目失效），以及首次设置（地址与令牌校验、错误令牌不保存、保存后同步、只改地址保留令牌、环境变量配置不可修改、损坏的 `server.json`）。
- `core/src/remote.rs` 的单元测试：用本机临时 HTTP 服务确认没有参数接口（404）的旧服务器按“尚无共享参数”处理，令牌错误等其他错误仍然报错。
- `core/tests/optimize.rs`：有效复习计数、时间留出不泄漏、1000 条门槛、每月跳过、启用后立即按新参数重放所有词并接受未提交题目、重启恢复、失败与异常一天后重试、无效结果、退出中断恢复、接口，另用 fsrs-rs 实际训练一次合成数据。`Cargo.toml` 在开发构建中为 `fsrs`、`ndarray` 开启优化，否则训练测试会慢很多。
- `app/src/desktop.rs`：关闭偏好默认值、保存后重启、写入失败保留原值，托盘倒计时、到期、仅有新词和空计划的提示。
- `app/src/tray_indicator.rs`：10 分钟边界、渐变进度、到期立即转红并保持、完成后恢复、无计划及无效时间；像素测试检查橙色与红色的色相差异、从上到下填充、透明度及白色书页。
- `frontend/src/app.test.cjs`：结果页与等待页（按钮、焦点、回到顶部、到期检查、收进托盘关闭结果页、零作答退出）、计时、保存失败重试、订正与错词重练、冲突跳过、各练习模式批次与保存、合并其他设备作答后替换未输入的题（不动已输入的题和结果页）、托盘隐藏期间换题不计时、登录自启隐藏启动不计时、从托盘恢复时换掉未看过的正式题（看过或输入过的保留）、正式练习只取一题、切题时保留当前题直到下一题取回（不出现加载状态，取题失败显示重试）、作答前听读音记为忘记但不显示答案、凭读音重拼（拼对切题、拼错或留空显示答案）、多义项展示，以及与统计页共用的设置、资源导入、自启动和同步面板首次连接与修改。
- `frontend/src/stats.test.cjs`：整页加载与刷新、失败整页重试、日历与当天明细、学习近况图表、等级与话题明细分页与筛选竞态、答错记录与输入高亮、参数优化记录、时间格式与概览数字。
- `frontend/src/android.test.cjs`：Android 页面的拼写键盘（输入与首次输入时间、空格规则、确认／看答案／订正、滑动改键、第二根手指提交、⌫ 长按、显示条件）、返回手势、页面切换不留历史、首次启动请求通知权限、APK 更新检查与下载、axios 经 IPC 的 adapter（JSON、查询参数、base64 二进制、非 2xx 抛出 `AxiosError`）。
- `frontend/src/updates.test.cjs`：发现新版本、无更新、下载进度、失败重试、未保存答案阻止安装。
- `frontend/src/window-controls.test.cjs`：窗口按钮调用原生操作，最大化／还原图标与名称随窗口状态更新。
- `frontend/src/pronunciation.test.cjs`：英音、间隔 500 毫秒后美音，重复点击重新开始，缺失口音跳过。
- `scripts/test_version.py`：对照已发布标签判断新版本（数字比较、不能回退）、读取 CHANGELOG 对应一节并写成 Actions 步骤输出、正式版格式与 Cargo 工作区／锁文件版本同步。
