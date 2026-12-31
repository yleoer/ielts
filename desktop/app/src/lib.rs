//! 词间壳（桌面与 Android 共用）：`cijian://` 自定义协议把页面和 `/api/*` 请求交给 `cijian-core`。
//!
//! 现有前端按相对路径 `/api` 调用接口。Android 的 WebView 拦截自定义协议时拿不到请求体，
//! 所以 Android 页面改用 `api` 命令（IPC 能带请求体）调用同一个 `App::handle`，见 `frontend/src/mobile.js`。
//! 页面与脚本来自内嵌的 `dist/`；接口与读音由本地 SQLite 与媒体清单提供。
//! 桌面端后台线程每天检查一次是否需要优化 FSRS 参数（见 `cijian_core::optimize`），手机不优化，
//! 只在完整同步时读取主设备发布的参数；
//! 配置了同步服务器时，启动后及每隔一段时间完整同步（词库、参数与作答日志），每次保存作答、
//! 窗口恢复（Android 回到前台）或获得焦点后立即只交换作答日志（见 `cijian_core::remote`）；
//! 未配置时页面在首次启动时要求填写服务器地址与访问令牌（保存到数据目录的 `server.json`）。

#[cfg(desktop)]
mod autostart;
#[cfg(desktop)]
mod desktop;
#[cfg(mobile)]
mod mobile;
#[cfg(desktop)]
mod tray_indicator;

use std::path::PathBuf;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::Arc;
use std::time::{Duration, SystemTime};

use base64::Engine as _;
use cijian_core::api::{App, AppConfig, Request, ServerSource};
use cijian_core::optimize::OptimizationConfig;
use cijian_core::remote::{sync_all, sync_answers, ServerConfig};
use cijian_core::srs::MemoryConfig;
use cijian_core::store::Store;
use tauri::http::{header::{CACHE_CONTROL, CONTENT_TYPE}, Response};
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder};

const SCHEME: &str = "cijian";

fn env_path(name: &str) -> Option<PathBuf> {
    std::env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

fn open_app(handle: &AppHandle) -> Result<App, Box<dyn std::error::Error>> {
    // CIJIAN_DATA_DIR moves the database and server.json together (development, testing).
    let data_dir = match env_path("CIJIAN_DATA_DIR") {
        Some(dir) => dir,
        None => handle.path().app_data_dir()?,
    };
    std::fs::create_dir_all(&data_dir)?;
    let db_path = env_path("CIJIAN_DB_PATH").unwrap_or_else(|| data_dir.join("cijian.db"));
    let store = Store::open(&db_path, MemoryConfig::default(), Box::new(chrono::Utc::now))?;
    let config = AppConfig {
        dist_dir: PathBuf::new(),
        media_dir: Some(env_path("CIJIAN_MEDIA_DIR").unwrap_or_else(|| data_dir.join("media"))),
        server_file: Some(data_dir.join("server.json")),
    };
    // Only desktops optimize; the phone follows the parameters the owner desktop publishes.
    let optimization = OptimizationConfig {
        enabled: cfg!(desktop) && std::env::var("CIJIAN_OPTIMIZATION").map_or(true, |v| v != "0"),
        ..OptimizationConfig::default()
    };
    let server_file = config.server_file.clone().unwrap_or_default();
    let app = App::new(store, config, optimization);
    // Environment variables win; otherwise the file saved by the first-run dialog.
    let from_env = std::env::var("CIJIAN_SERVER_URL").ok().filter(|v| !v.trim().is_empty());
    if let Some(url) = from_env {
        let server = ServerConfig::new(&url, &std::env::var("CIJIAN_SERVER_TOKEN").unwrap_or_default())?;
        app.set_server(server, ServerSource::Environment);
    } else {
        match ServerConfig::load(&server_file) {
            Ok(Some(server)) => app.set_server(server, ServerSource::File),
            Ok(None) => {}
            // A damaged file is reported and the setup dialog asks again.
            Err(error) => eprintln!("cijian: ignoring server settings: {error}"),
        }
    }
    eprintln!("cijian: db={} media={:?} server={}", db_path.display(), app.config.media_dir,
              app.remote().map_or("none".into(), |r| r.label()));
    Ok(app)
}

/// Checks at startup and then every `check_interval_seconds`; training runs on this
/// thread so practice requests are never blocked by it.
#[cfg(desktop)]
fn start_optimizer(app: Arc<App>) {
    use cijian_core::optimize::evaluate_with_fsrs_rs;
    if !app.optimization.enabled {
        return;
    }
    let spawned = std::thread::Builder::new().name("fsrs-optimizer".into()).spawn(move || loop {
        match app.store.check_optimization(&app.optimization, &evaluate_with_fsrs_rs) {
            Ok(Some(run)) => eprintln!("cijian: FSRS evaluation {} {}", run["id"], run["status"]),
            Ok(None) => {}
            Err(error) => eprintln!("cijian: FSRS evaluation check failed: {error}"),
        }
        std::thread::sleep(std::time::Duration::from_secs(app.optimization.check_interval_seconds));
    });
    if let Err(error) = spawned {
        eprintln!("cijian: could not start the optimizer: {error}");
    }
}

/// Asks the sync thread for an answers-only exchange: after each saved answer, so other
/// devices get it right away, and when the window comes back, to show their answers.
pub struct SyncNudge(Sender<()>);

impl SyncNudge {
    pub fn send(&self) {
        // The receiver lives as long as the sync thread; without it there is nothing to wake.
        let _ = self.0.send(());
    }
}

/// The plan may have changed (an answer, a sync): the desktop tray re-reads it. The phone
/// schedules its reminder when it goes to the background instead (see `mobile`).
fn plan_changed(handle: &AppHandle) {
    #[cfg(desktop)]
    desktop::refresh(handle);
    #[cfg(mobile)]
    let _ = handle;
}

/// Full sync (vocabulary, parameters and answers) at startup and every `CIJIAN_SYNC_MINUTES`
/// (default 10), answers only after each nudge. The interval follows the wall clock, so a computer
/// waking from sleep catches up within a minute. Failures, e.g. while offline, are only logged.
fn start_sync(app: Arc<App>, handle: AppHandle, nudges: Receiver<()>) {
    let minutes = std::env::var("CIJIAN_SYNC_MINUTES").ok().and_then(|v| v.parse::<u64>().ok()).filter(|m| *m > 0).unwrap_or(10);
    let interval = Duration::from_secs(minutes * 60);
    let spawned = std::thread::Builder::new().name("log-sync".into()).spawn(move || {
        let mut last_full: Option<SystemTime> = None;
        loop {
            // A clock set backwards also makes the full sync due.
            let since = last_full.and_then(|at| at.elapsed().ok());
            let full = since.is_none_or(|since| since >= interval);
            if full {
                last_full = Some(SystemTime::now());
            } else {
                // Monotonic waits may not count time asleep, so recheck the clock every minute.
                let wait = (interval - since.unwrap_or_default()).min(Duration::from_secs(60));
                match nudges.recv_timeout(wait) {
                    // Answers saved meanwhile go up together.
                    Ok(()) => while nudges.try_recv().is_ok() {},
                    Err(RecvTimeoutError::Timeout) => continue,
                    Err(RecvTimeoutError::Disconnected) => return,
                }
            }
            let Some(remote) = app.remote() else { continue };
            let result = if full { sync_all(&app.store, remote.as_ref()) } else { sync_answers(&app.store, remote.as_ref()) };
            match result {
                Ok(status) => {
                    eprintln!("cijian: {}", status["message"].as_str().unwrap_or_default());
                    // Another device may have answered the word on screen; the page replaces it.
                    if status["merged_attempts"].as_u64().is_some_and(|n| n > 0) {
                        if let Err(error) = handle.emit("cijian-answers-merged", ()) {
                            eprintln!("cijian: could not notify merged answers: {error}");
                        }
                    }
                }
                Err(error) => eprintln!("cijian: sync skipped: {error}"),
            }
            plan_changed(&handle);
        }
    });
    if let Err(error) = spawned {
        eprintln!("cijian: could not start sync: {error}");
    }
}

/// One `/api/*` request, from the custom protocol or the `api` command.
fn handle_api(handle: &AppHandle, request: &Request) -> cijian_core::api::Response {
    let app = handle.state::<Arc<App>>();
    let response = app.handle(request);
    if response.status < 300 && request.path == "/api/practice/attempts" {
        handle.state::<SyncNudge>().send();
    }
    if response.status < 300 && matches!(request.path.as_str(),
        "/api/practice/attempts" | "/api/sync/now" | "/api/settings/server" |
        "/api/memory/summary" | "/api/practice/queue") {
        plan_changed(handle);
    }
    response
}

#[derive(serde::Serialize)]
struct ApiReply {
    status: u16,
    content_type: String,
    body: String,
}

/// The custom protocol: `/api/*`, otherwise an embedded page or script.
fn serve(handle: &AppHandle, request: &Request) -> Response<Vec<u8>> {
    let (status, content_type, body) = if request.path.starts_with("/api/") {
        let r = handle_api(handle, request);
        (r.status, r.content_type, r.body)
    } else {
        // Static pages are embedded; unknown pages fall back to the practice page.
        let resolver = handle.asset_resolver();
        let path = match request.path.as_str() {
            "/" => "/index.html",
            p => p,
        };
        match resolver.get(path.to_string()).or_else(|| resolver.get("/index.html".into())) {
            Some(asset) => (200, asset.mime_type, asset.bytes),
            None => (404, "text/plain".into(), b"not found".to_vec()),
        }
    };
    let mut response = Response::builder().status(status).header(CONTENT_TYPE, content_type);
    // WebKitGTK treats non-HTTP subresources as fresh forever, so a repeated GET such as
    // the plan summary would be served from its memory cache. Media URLs are versioned.
    if request.path.starts_with("/api/") && !request.path.starts_with("/api/media/") {
        response = response.header(CACHE_CONTROL, "no-store");
    }
    response.body(body).unwrap()
}

/// `/api/*` over IPC, used by the Android page (see the module comment). The body is JSON text,
/// or base64 for binary uploads such as media package chunks. Runs off the main thread.
#[tauri::command]
async fn api(handle: AppHandle, method: String, url: String, body: Option<String>, body_base64: Option<String>) -> Result<ApiReply, String> {
    let body = match body_base64 {
        Some(encoded) => base64::engine::general_purpose::STANDARD.decode(encoded).map_err(|e| format!("无效的请求体：{e}"))?,
        None => body.unwrap_or_default().into_bytes(),
    };
    tauri::async_runtime::spawn_blocking(move || {
        let response = handle_api(&handle, &Request::new(&method, &url, body));
        ApiReply { status: response.status, content_type: response.content_type, body: String::from_utf8_lossy(&response.body).into_owned() }
    }).await.map_err(|e| e.to_string())
}

/// Windows WebView2 and Android map custom schemes to `http://<scheme>.localhost`.
fn start_url() -> &'static str {
    if cfg!(any(windows, target_os = "android")) { "http://cijian.localhost/" } else { "cijian://localhost/" }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default();
    #[cfg(desktop)]
    let builder = builder
        // Must come first. Opening the app again, e.g. while it sits in the tray, shows the
        // running window instead of starting a second copy on the same database.
        .plugin(tauri_plugin_single_instance::init(|handle, args, _cwd| {
            if !args.iter().any(|arg| arg == autostart::LAUNCH_ARG) {
                desktop::show_window(handle);
            }
        }))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            api,
            desktop::get_close_to_tray, desktop::set_close_to_tray,
            desktop::get_autostart, desktop::set_autostart,
        ]);
    #[cfg(mobile)]
    let builder = builder
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![
            api, mobile::notification_permission, mobile::check_update, mobile::open_update,
        ]);
    builder
        .on_window_event(|window, event| {
            #[cfg(desktop)]
            desktop::on_window_event(window, event);
            #[cfg(mobile)]
            mobile::on_window_event(window, event);
        })
        .register_asynchronous_uri_scheme_protocol(SCHEME, |ctx, request, responder| {
            let handle = ctx.app_handle().clone();
            let request = Request::new(request.method().as_str(), &request.uri().to_string(), request.body().clone());
            // Called on the main thread, where a manual sync waiting for the server would freeze the window.
            tauri::async_runtime::spawn_blocking(move || responder.respond(serve(&handle, &request)));
        })
        .setup(move |app| {
            let state = Arc::new(open_app(app.handle())?);
            app.manage(state.clone());
            let (nudge, nudges) = mpsc::channel();
            app.manage(SyncNudge(nudge));
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::CustomProtocol(start_url().parse()?));
            #[cfg(desktop)]
            {
                // Login startup (see `autostart`) stays in the tray until the user opens the window.
                let hidden = std::env::args().any(|arg| arg == autostart::LAUNCH_ARG);
                let settings_path = state.config.server_file.as_ref().unwrap().with_file_name("desktop.json");
                app.manage(desktop::DesktopSettings::load(settings_path));
                desktop::setup(app.handle())?;
                let mut window = window
                    .title("词间")
                    .decorations(false)
                    .inner_size(1100.0, 780.0)
                    .min_inner_size(760.0, 560.0)
                    .visible(!hidden);
                // Tauri passes its own WebView2 arguments, which replace WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS;
                // repeat Tauri's defaults and add the debugging port for scripts/cdp.mjs.
                if let Some(port) = std::env::var("CIJIAN_DEVTOOLS_PORT").ok().filter(|v| v.parse::<u16>().is_ok()) {
                    window = window.additional_browser_args(&format!(
                        "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --autoplay-policy=no-user-gesture-required --remote-debugging-port={port}"
                    ));
                }
                window.build()?;
                if let Err(error) = autostart::upgrade() {
                    eprintln!("cijian: could not update the login startup entry: {error}");
                }
                start_optimizer(state.clone());
            }
            #[cfg(mobile)]
            {
                window.build()?;
                mobile::setup(app.handle());
            }
            start_sync(state, app.handle().clone(), nudges);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running 词间");
}
