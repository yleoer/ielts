# 版本发布与更新（Windows 与 Android）

## 版本号

唯一的版本来源是 `desktop/Cargo.toml` 中的 `[workspace.package].version`。壳、core、Windows 安装包、APK 和程序显示均使用该值；不要另在 `tauri.conf.json` 或 `package.json` 添加版本。APK 的 `versionName` 与 `versionCode` 由 `app/gen/android/app/build.gradle.kts` 从这个版本读取（`versionCode` = 主版本 × 1000000 + 次版本 × 1000 + 修订号），随版本递增；Tauri 只在 `tauri.conf.json` 自带版本时才写入，这里不用。两个平台共用版本号，每次发布同时出 Windows 安装包和 APK。

使用正式版三段数字（如 `0.1.0`、`0.1.1`）：新增功能或改变使用方式时升第二段，只改样式或修复问题时升第三段。发布标签固定为 `desktop-v<版本>`，与后端镜像分开，由发布时自动创建，不手动打标签。

## 一个 PR 一次发布

每个改动桌面端的 PR 就是一次版本更新，PR 里同时带上：

1. 新版本号。在仓库根目录运行：

   ```powershell
   .\.venv\Scripts\python.exe desktop\scripts\version.py --set 0.7.1
   ```

   脚本同时通过 `cargo update --workspace --offline` 刷新 `Cargo.lock` 的本地包版本，不升级第三方依赖。需已安装 Rust 并下载过当前依赖。只读取版本可省略 `--set`。

2. 更新说明。在 [`desktop/CHANGELOG.md`](../../desktop/CHANGELOG.md) 最上面加一节 `## <版本号>`，写给使用者看。这一节就是 GitHub Release 的正文，也是程序内“设置 → 软件更新”显示的新版说明；那里按纯文本显示，所以只用列表，不加粗、不加标题。

合并前在本机核对（GitHub 上没有 PR 构建，不会提醒漏升版本号）：`python3 desktop/scripts/version.py --check-release` 会对照远程已发布的 `desktop-v*` 标签，打印版本、是否为新版本（`new=true`）以及读到的更新说明。版本低于已发布的最新版，或新版本在 CHANGELOG 中没有对应一节时直接报错。

发布前先按 [桌面端测试](TESTING.md) 完成本轮相关测试，包括 Linux 上的真实窗口测试和 Windows 上的手工检查。通过后把 PR 合并到 master，工作流随即构建并发布，不需要再开升版本号的 PR，也不需要手动打标签。

只改同步服务器或仓库其他部分、不触及 `desktop/` 的 PR 不会触发桌面工作流，也就不需要升版本。

## GitHub Actions

`.github/workflows/release-apps.yml` 有三个任务。构建只需 Rust、Node、Python 和 Jinja2（Android 另需 JDK 17 与 runner 自带的 Android SDK/NDK），不包含媒体资源，不运行独立测试任务；测试在本机完成。

- `windows`：Windows x64 runner 构建简体中文 NSIS 安装包。安装器与卸载器固定使用简体中文（NSIS `SimpChinese`），图标复用程序的 `app/icons/icon.ico`，由 `app/tauri.conf.json` 的 `bundle.windows.nsis` 配置。
- `android`：Ubuntu runner 用 `tauri android build --apk --target aarch64` 构建 arm64 APK，按 secrets 签名（缺少签名 secrets 时直接失败），产出 `Cijian_<版本>_android-arm64.apk` 和程序检查更新用的 `latest-android.json`（`version`、`notes`、`url`）。
- `release`：只在版本为新版本时运行，等前两个任务都成功后，把 APK 与 `latest-android.json` 上传到 `windows` 任务创建的 Release 草稿，再发布并设为 latest。

两个构建任务都先运行 `version.py --check-release`：版本高于所有已发布的 `desktop-v*` 标签即为新版本，并读出 CHANGELOG 中这一版的说明。

只有 PR 合并到 master 才会构建：工作流由推送 master 触发，而仓库规则 `protect-main` 禁止直接推送 master。推送分支、开 PR、关闭 PR 都不触发，也不能在 Actions 页面手动运行。不要改用 `pull_request: closed` 触发，那样的运行不能写入 Actions 缓存。

| 合并的 PR | 结果 |
| --- | --- |
| 改动桌面代码或本工作流，且版本是新版本 | 构建、创建 Release 草稿（正文为 CHANGELOG 这一节，后附自动生成的 PR 链接），上传安装包、签名、`latest.json`、APK 与 `latest-android.json`，全部成功后发布并设为 latest；发布时在该提交上创建 `desktop-v<版本>` 标签 |
| 改动桌面代码或本工作流，但版本已发布 | 只构建 artifact（保留 14 天），不发布 |
| 没有改动 `desktop/` 和本工作流 | 不触发 |

本工作流与 Docker 工作流独立。只有发布成功才会更新应用的下载源。失败构建留下的草稿不会成为公开更新，也不会创建标签。偶发失败（如网络）在 Actions 页面对那次运行点“Re-run jobs”；需要改代码或工作流时，再合并一个修复 PR，版本尚未发布就不用再升。

首个已发布版本为 `0.1.0`，标签为 `desktop-v0.1.0`；0.7.1 起改为合并即发布，此前的版本靠手动推送标签发布；0.8.0 起同时发布 Android APK，标签仍为 `desktop-v<版本>`。每次发布递增版本；不要重新打包覆盖已经公开的同版本安装包。

## 更新签名

程序使用 Tauri updater 的签名验证，公钥写在 `app/tauri.conf.json`。安装包签名与媒体清单校验是两件事；媒体仍直接导入 ZIP。

仓库已配置两个 Actions secrets：`TAURI_SIGNING_PRIVATE_KEY` 和 `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`。当前机器的备份保存在 `%USERPROFILE%\.tauri\cijian.key`、`cijian.key.pub` 与 `cijian-password.txt`，均在仓库之外。保留私钥与密码的备份，后续版本继续使用同一密钥，旧版程序才能验证新版。

本机生成带更新签名的安装包，在 `desktop` 目录执行：

```powershell
$env:TAURI_SIGNING_PRIVATE_KEY = Join-Path $env:USERPROFILE '.tauri\cijian.key'
$env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = [IO.File]::ReadAllText((Join-Path $env:USERPROFILE '.tauri\cijian-password.txt'))
npm ci
npm run tauri -- build --bundles nsis -- --locked
```

产物为 `target/release/bundle/nsis/Cijian_<版本>_x64-setup.exe` 及同名 `.sig`。`latest.json` 由 `tauri-apps/tauri-action` 在发布时生成，包含版本、安装包地址和签名。开发时直接 `cargo run -p cijian` 不生成安装包，不需要签名私钥。

## Android 签名

APK 用固定的密钥签名，所有版本必须一致，否则手机拒绝覆盖安装，只能卸载重装（会删除本机数据库和资源包）。密钥只保存在仓库之外，并配置为 4 个 Actions secrets：

| Secret | 内容 |
| --- | --- |
| `ANDROID_KEYSTORE_BASE64` | keystore 文件的 base64（`base64 -w0 cijian-release.jks`） |
| `ANDROID_KEYSTORE_PASSWORD` | keystore 密码 |
| `ANDROID_KEY_ALIAS` | 密钥别名，固定为 `cijian` |
| `ANDROID_KEY_PASSWORD` | 密钥密码（与 keystore 密码相同） |

密钥已于 2026-11-29 生成（RSA 4096，别名 `cijian`，有效期 100 年，SHA-256 指纹 `F7:5E:46:F5:…:BB:EB:0B`），保存在 Linux 开发机的 `~/.config/cijian/cijian-release.jks`，密码在同目录的 `cijian-release-password.txt`，目录仅本人可读。保留这两个文件的备份；丢失后无法再发布能覆盖安装的新版本。

把它配置为 Actions secrets（在仓库目录执行）：

```bash
gh secret set ANDROID_KEYSTORE_BASE64 < <(base64 -w0 ~/.config/cijian/cijian-release.jks)
gh secret set ANDROID_KEYSTORE_PASSWORD < ~/.config/cijian/cijian-release-password.txt
gh secret set ANDROID_KEY_ALIAS --body cijian
gh secret set ANDROID_KEY_PASSWORD < ~/.config/cijian/cijian-release-password.txt
```

当初的生成命令（PKCS12 的 keystore 与密钥共用一个密码）：

```bash
keytool -genkeypair -keystore ~/.config/cijian/cijian-release.jks -storetype PKCS12 -alias cijian -keyalg RSA -keysize 4096 -validity 36500 -dname "CN=Cijian"
```

本机构建 release APK 时，`desktop/app/gen/android/keystore.properties`（已在 `.gitignore`，不提交）写入密钥位置与密码，这台开发机已经写好，见 [Android 端](ANDROID.md#构建)。

## 程序内更新

每次打开练习页或统计页会后台检查 GitHub 的最新正式 Release；检查失败不打断练习。有更新时设置图标显示小圆点，辅助名称提示有可用更新。

在“设置 → 软件更新”中查看当前版本，手动检查、查看新版说明，点击“下载并重启”。下载展示进度，校验签名后启动安装器，应用退出，安装完成自动启动。安装过程使用 NSIS 的 passive 模式，无需逐步点击。失败保留当前程序，可重试。还有答案未保存时禁止安装；更新只替换程序文件，数据库、服务器设置和已导入媒体仍保存在原数据目录。

软件更新只在设置窗口展示，首次连接服务器的同步面板不展示更新区。软件更新固定来自 GitHub，与词库同步服务器及资源包导入无关。尚未发布首个 Release 时，自动检查安静失败，手动检查提示失败；发布第一个正式版后更新源才可用。

更新链路为：`GitHub Release latest.json → 检查版本 → 下载 NSIS → 验证签名 → 安装并重启`。发布后检查 Release 同时存在 `.exe`、`.sig` 与 `latest.json`，再用上一版实际升级验证；本机打包成功不代表远程 Actions 已运行。

Android 没有 Tauri updater。打开页面时后台读取最新 Release 的 `latest-android.json`（`app/src/mobile.rs`），版本更高时设置图标显示小圆点；“设置 → 软件更新”显示新版说明，点“下载新版本”用浏览器打开 APK 地址（只接受本仓库 Releases 下的地址），下载后由系统安装器覆盖安装，签名一致时数据保留。发布后检查 Release 同时存在 APK 与 `latest-android.json`。
