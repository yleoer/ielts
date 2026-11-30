//! Android: the review reminder, app lifecycle, notification permission and update check.
//!
//! There is no tray. When the app goes to the background it schedules one local
//! notification at the next due time; coming back cancels it, tells the page it is
//! visible again (like a desktop window restored from the tray) and exchanges answers.

use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Mutex};

use cijian_core::api::App;
use cijian_core::time::parse_time;
use serde_json::{json, Value};
use tauri::plugin::PermissionState;
use tauri::{AppHandle, Emitter, Manager, WindowEvent};
use tauri_plugin_notification::{NotificationExt, Schedule};
use tauri_plugin_opener::OpenerExt;

const REMINDER_ID: i32 = 1;
/// Published next to the release's APK by the Android build (see docs/desktop/RELEASING.md).
const UPDATE_URL: &str = "https://github.com/yleoer/ielts/releases/latest/download/latest-android.json";
const RELEASES: &str = "https://github.com/yleoer/ielts/releases/";

/// Reminder changes run in order on one thread: mobile plugin calls block until Kotlin
/// answers on the main thread, so they must not run on it.
struct Reminder(Mutex<Sender<bool>>);

fn reminder(handle: &AppHandle) -> Sender<bool> {
    if let Some(reminder) = handle.try_state::<Reminder>() {
        return reminder.0.lock().unwrap().clone();
    }
    let (sender, requests) = mpsc::channel::<bool>();
    let worker = handle.clone();
    std::thread::spawn(move || {
        for schedule in requests {
            let notifications = worker.notification();
            let _ = notifications.cancel(vec![REMINDER_ID]);
            let _ = notifications.remove_active(vec![REMINDER_ID]);
            if schedule {
                if let Err(error) = schedule_reminder(&worker) {
                    eprintln!("cijian: could not schedule the reminder: {error}");
                }
            }
        }
    });
    handle.manage(Reminder(Mutex::new(sender.clone())));
    sender
}

/// One notification at the next due time; nothing when no word is scheduled.
fn schedule_reminder(handle: &AppHandle) -> Result<(), String> {
    let summary = handle.state::<Arc<App>>().store.summary().map_err(|e| e.to_string())?;
    let Some(due) = summary["next_due"].as_str().map(parse_time).transpose()? else { return Ok(()) };
    let date = time::OffsetDateTime::from_unix_timestamp(due.timestamp()).map_err(|e| e.to_string())?;
    handle.notification().builder()
        .id(REMINDER_ID)
        .title("词间")
        .body("复习时间到了，打开词间开始复习")
        .auto_cancel()
        .schedule(Schedule::At { date, repeating: false, allow_while_idle: true })
        .show()
        .map_err(|e| e.to_string())
}

/// A cold start gets no `Resumed` (Tauri skips the first `onResume`), so drop the reminder
/// scheduled when the app last went to the background.
pub fn setup(handle: &AppHandle) {
    let _ = reminder(handle).send(false);
}

pub fn on_window_event(window: &tauri::Window, event: &WindowEvent) {
    let handle = window.app_handle();
    match event {
        WindowEvent::Suspended => {
            let _ = handle.emit("cijian-window-hidden", ());
            let _ = reminder(handle).send(true);
        }
        WindowEvent::Resumed => {
            let _ = reminder(handle).send(false);
            let _ = handle.emit("cijian-window-shown", ());
            handle.state::<crate::SyncNudge>().send();
        }
        _ => {}
    }
}

fn permission_text(state: PermissionState) -> &'static str {
    match state {
        PermissionState::Granted => "granted",
        PermissionState::Denied => "denied",
        _ => "prompt",
    }
}

/// Notification permission (Android 13+ asks at runtime); `request` shows the system prompt.
#[tauri::command]
pub async fn notification_permission(handle: AppHandle, request: bool) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let notifications = handle.notification();
        let state = if request { notifications.request_permission() } else { notifications.permission_state() };
        state.map(|state| permission_text(state).to_string()).map_err(|e| e.to_string())
    }).await.map_err(|e| e.to_string())?
}

fn version(text: &str) -> Option<(u64, u64, u64)> {
    let mut parts = text.trim().trim_start_matches('v').split('.').map(|part| part.parse().ok());
    Some((parts.next()??, parts.next()??, parts.next()??))
}

/// The newer release, `{"version", "notes", "url"}`, or `null` when this one is current.
#[tauri::command]
pub async fn check_update(handle: AppHandle) -> Result<Value, String> {
    let current = handle.package_info().version.to_string();
    tauri::async_runtime::spawn_blocking(move || {
        let agent: ureq::Agent = ureq::Agent::config_builder().timeout_global(Some(std::time::Duration::from_secs(15))).build().into();
        let latest: Value = agent.get(UPDATE_URL).call().map_err(|e| e.to_string())?
            .body_mut().read_json().map_err(|e| e.to_string())?;
        let newer = version(latest["version"].as_str().unwrap_or_default()).zip(version(&current)).is_some_and(|(l, c)| l > c);
        Ok(if newer && latest["url"].as_str().is_some_and(|url| url.starts_with(RELEASES)) {
            json!({"version": latest["version"], "notes": latest["notes"], "url": latest["url"]})
        } else {
            Value::Null
        })
    }).await.map_err(|e| e.to_string())?
}

/// Opens the APK download in the browser; Android installs it over this version.
#[tauri::command]
pub async fn open_update(handle: AppHandle, url: String) -> Result<(), String> {
    if !url.starts_with(RELEASES) {
        return Err("无效的下载地址".into());
    }
    tauri::async_runtime::spawn_blocking(move || handle.opener().open_url(url, None::<&str>).map_err(|e| e.to_string()))
        .await.map_err(|e| e.to_string())?
}
