#![forbid(unsafe_code)]
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use eframe::egui;
use rfd::FileDialog;
use reqwest::blocking::Client;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::VecDeque;
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc::{self, Receiver, Sender, TryRecvError};
use std::sync::OnceLock;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Page {
    Overview,
    Recommendations,
    Catalog,
    Feedback,
    Practice,
    DataSync,
    Settings,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum TaskKind {
    Analyze,
    VerifyCache,
    SyncCatalog,
    SyncGddl,
    FeedbackList,
    FeedbackShow,
    FeedbackMutation,
    TelemetryImport,
    TelemetrySummary,
}

impl TaskKind {
    fn label(self) -> &'static str {
        match self {
            Self::Analyze => "Profile analysis",
            Self::VerifyCache => "Cache verification",
            Self::SyncCatalog => "GDDP catalog synchronization",
            Self::SyncGddl => "GDDL synchronization",
            Self::FeedbackList => "Feedback list",
            Self::FeedbackShow => "Feedback lookup",
            Self::FeedbackMutation => "Feedback update",
            Self::TelemetryImport => "Attempt-history import",
            Self::TelemetrySummary => "Practice telemetry summary",
        }
    }

    fn suppress_live_output(self) -> bool {
        matches!(
            self,
            Self::Analyze
                | Self::VerifyCache
                | Self::FeedbackList
                | Self::FeedbackShow
                | Self::FeedbackMutation
                | Self::TelemetryImport
                | Self::TelemetrySummary
        )
    }

    fn sensitive_output(self) -> bool {
        matches!(
            self,
            Self::Analyze
                | Self::FeedbackList
                | Self::FeedbackShow
                | Self::FeedbackMutation
                | Self::TelemetryImport
                | Self::TelemetrySummary
        )
    }
}

struct CoreOutput {
    stdout: String,
    stderr: String,
    exit_code: i32,
}

enum WorkerEvent {
    Output { line: String, is_stderr: bool },
    Finished {
        kind: TaskKind,
        result: Result<CoreOutput, String>,
        elapsed_ms: u128,
    },
}

struct LaunchArgs {
    save_path: Option<String>,
    data_dir: Option<PathBuf>,
    limit: Option<usize>,
}

fn parse_args() -> LaunchArgs {
    let mut args = std::env::args().skip(1);
    let mut parsed = LaunchArgs {
        save_path: None,
        data_dir: None,
        limit: None,
    };
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--save" => parsed.save_path = args.next(),
            "--data-dir" => parsed.data_dir = args.next().map(PathBuf::from),
            "--limit" => {
                if let Some(value) = args.next() {
                    if let Ok(limit) = value.parse::<usize>() {
                        parsed.limit = Some(limit.clamp(1, 20));
                    }
                }
            }
            _ => {}
        }
    }
    parsed
}

fn default_data_dir() -> PathBuf {
    if cfg!(windows) {
        if let Some(local) = std::env::var_os("LOCALAPPDATA") {
            return PathBuf::from(local).join("GDNext").join("data");
        }
    }
    if let Some(xdg) = std::env::var_os("XDG_DATA_HOME") {
        return PathBuf::from(xdg).join("gd-next");
    }
    if let Some(home) = std::env::var_os("HOME") {
        return PathBuf::from(home).join(".local").join("share").join("gd-next");
    }
    std::env::current_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join("data")
}

fn core_executable() -> Result<PathBuf, String> {
    let current = std::env::current_exe()
        .map_err(|error| format!("Could not locate the GD Next executable: {error}"))?;
    let directory = current
        .parent()
        .ok_or_else(|| "The GD Next executable has no parent directory.".to_owned())?;
    let filename = if cfg!(windows) {
        "gdnext-core.exe"
    } else {
        "gdnext-core"
    };
    let candidate = directory.join(filename);
    if candidate.is_file() {
        Ok(candidate)
    } else {
        Err(format!(
            "Python analysis core was not found: {}\nReinstall GD Next and keep gdnext-core beside gd-next-ui.",
            candidate.display()
        ))
    }
}

fn read_child_stream<R>(
    stream: R,
    is_stderr: bool,
    kind: TaskKind,
    sender: Sender<WorkerEvent>,
) -> JoinHandle<String>
where
    R: Read + Send + 'static,
{
    thread::spawn(move || {
        let mut captured = String::new();
        for line in BufReader::new(stream).lines() {
            let Ok(line) = line else { continue };
            if !kind.suppress_live_output() {
                let _ = sender.send(WorkerEvent::Output {
                    line: line.clone(),
                    is_stderr,
                });
            }
            captured.push_str(&line);
            captured.push('\n');
        }
        captured
    })
}

fn run_core_async(args: Vec<String>, kind: TaskKind, sender: Sender<WorkerEvent>) {
    thread::spawn(move || {
        let started = Instant::now();
        let executable = match core_executable() {
            Ok(path) => path,
            Err(error) => {
                let _ = sender.send(WorkerEvent::Finished {
                    kind,
                    result: Err(error),
                    elapsed_ms: started.elapsed().as_millis(),
                });
                return;
            }
        };

        let mut command = Command::new(&executable);
        command
            .args(&args)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        // PyInstaller creates a console-subsystem executable. CREATE_NO_WINDOW
        // prevents a console flash for every GUI action while preserving the
        // child's redirected stdout/stderr pipes and machine-readable output.
        #[cfg(target_os = "windows")]
        command.creation_flags(CREATE_NO_WINDOW);

        let mut child = match command.spawn() {
            Ok(child) => child,
            Err(error) => {
                let _ = sender.send(WorkerEvent::Finished {
                    kind,
                    result: Err(format!(
                        "Could not start {}: {error}",
                        executable.display()
                    )),
                    elapsed_ms: started.elapsed().as_millis(),
                });
                return;
            }
        };

        let stdout_reader = child.stdout.take().map(|stream| {
            read_child_stream(stream, false, kind, sender.clone())
        });
        let stderr_reader = child.stderr.take().map(|stream| {
            read_child_stream(stream, true, kind, sender.clone())
        });

        let status = child.wait();
        let stdout = stdout_reader
            .and_then(|reader| reader.join().ok())
            .unwrap_or_default();
        let stderr = stderr_reader
            .and_then(|reader| reader.join().ok())
            .unwrap_or_default();

        let result = match status {
            Ok(status) => {
                let code = status.code().unwrap_or(-1);
                if status.success() {
                    Ok(CoreOutput {
                        stdout,
                        stderr,
                        exit_code: code,
                    })
                } else {
                    let detail = if stderr.trim().is_empty() {
                        stdout.trim().to_owned()
                    } else {
                        stderr.trim().to_owned()
                    };
                    Err(if detail.is_empty() {
                        format!("{} failed with exit code {code}.", kind.label())
                    } else {
                        format!("{} failed: {detail}", kind.label())
                    })
                }
            }
            Err(error) => Err(format!("Could not wait for the analysis core: {error}")),
        };

        let _ = sender.send(WorkerEvent::Finished {
            kind,
            result,
            elapsed_ms: started.elapsed().as_millis(),
        });
    });
}

fn tr(language: &str, key: &str) -> String {
    static ENGLISH: OnceLock<Value> = OnceLock::new();
    static RUSSIAN: OnceLock<Value> = OnceLock::new();
    static SPANISH: OnceLock<Value> = OnceLock::new();
    static FRENCH: OnceLock<Value> = OnceLock::new();
    static GERMAN: OnceLock<Value> = OnceLock::new();
    static JAPANESE: OnceLock<Value> = OnceLock::new();
    static KOREAN: OnceLock<Value> = OnceLock::new();
    static POLISH: OnceLock<Value> = OnceLock::new();
    let dictionary = match language {
        "ru" => RUSSIAN.get_or_init(|| serde_json::from_str(include_str!("../i18n/ru.json")).unwrap_or(Value::Null)),
        "es" => SPANISH.get_or_init(|| serde_json::from_str(include_str!("../i18n/es.json")).unwrap_or(Value::Null)),
        "fr" => FRENCH.get_or_init(|| serde_json::from_str(include_str!("../i18n/fr.json")).unwrap_or(Value::Null)),
        "de" => GERMAN.get_or_init(|| serde_json::from_str(include_str!("../i18n/de.json")).unwrap_or(Value::Null)),
        "ja" => JAPANESE.get_or_init(|| serde_json::from_str(include_str!("../i18n/ja.json")).unwrap_or(Value::Null)),
        "ko" => KOREAN.get_or_init(|| serde_json::from_str(include_str!("../i18n/ko.json")).unwrap_or(Value::Null)),
        "pl" => POLISH.get_or_init(|| serde_json::from_str(include_str!("../i18n/pl.json")).unwrap_or(Value::Null)),
        _ => ENGLISH.get_or_init(|| serde_json::from_str(include_str!("../i18n/en.json")).unwrap_or(Value::Null)),
    };
    dictionary.get(key).and_then(Value::as_str).unwrap_or(key).to_owned()
}

fn tr_format(language: &str, key: &str, values: &[String]) -> String {
    let mut translated = tr(language, key);
    for value in values {
        if let Some(position) = translated.find("{}") {
            translated.replace_range(position..position + 2, value);
        }
    }
    translated
}

fn accent_color(name: &str) -> egui::Color32 {
    match name {
        "purple" => egui::Color32::from_rgb(157, 111, 240),
        "green" => egui::Color32::from_rgb(66, 176, 120),
        "orange" => egui::Color32::from_rgb(232, 145, 62),
        "rose" => egui::Color32::from_rgb(224, 105, 142),
        _ => egui::Color32::from_rgb(75, 145, 235),
    }
}

fn read_ui_settings(data_dir: &Path) -> Value {
    fs::read_to_string(data_dir.join("ui-settings.json"))
        .ok()
        .and_then(|raw| serde_json::from_str::<Value>(&raw).ok())
        .unwrap_or_else(|| json!({}))
}

fn write_ui_settings(
    data_dir: &Path,
    save_path: &str,
    limit: usize,
    debug_logging: bool,
    language: &str,
    theme: &str,
    accent: &str,
    compact_layout: bool,
) -> Result<(), String> {
    fs::create_dir_all(data_dir)
        .map_err(|error| format!("Could not create the local data directory: {error}"))?;
    let value = json!({
        "save_path": save_path,
        "limit": limit,
        "debug_logging": debug_logging,
        "language": language,
        "theme": theme,
        "accent": accent,
        "compact_layout": compact_layout,
    });
    let serialized = serde_json::to_string_pretty(&value)
        .map_err(|error| format!("Could not serialize UI settings: {error}"))?;
    fs::write(data_dir.join("ui-settings.json"), serialized)
        .map_err(|error| format!("Could not write UI settings: {error}"))
}

fn debug_log_path(data_dir: &Path) -> PathBuf {
    data_dir.join("logs").join("gd-next-ui.log")
}

fn append_debug_log(data_dir: &Path, message: &str) {
    let path = debug_log_path(data_dir);
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if fs::metadata(&path).map(|metadata| metadata.len() > 2 * 1024 * 1024).unwrap_or(false) {
        let backup = path.with_extension("log.1");
        let _ = fs::remove_file(&backup);
        let _ = fs::rename(&path, backup);
    }
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
        let timestamp = chrono_like_timestamp();
        let _ = writeln!(file, "[{timestamp}] {message}");
    }
}

fn chrono_like_timestamp() -> String {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|value| format!("unix:{}", value.as_secs()))
        .unwrap_or_else(|_| "time-unavailable".to_owned())
}

fn sanitize_line(line: &str, save_path: &str, data_dir: &Path) -> String {
    let mut value = line.to_owned();
    if !save_path.is_empty() {
        value = value.replace(save_path, "<selected-save>");
    }
    let data = data_dir.to_string_lossy();
    if !data.is_empty() {
        value = value.replace(data.as_ref(), "<local-data>");
    }
    value
}

fn open_path(path: &Path) -> Result<(), String> {
    if !path.exists() {
        return Err(format!("Path does not exist: {}", path.display()));
    }
    #[cfg(target_os = "windows")]
    let mut command = {
        let mut command = Command::new("explorer.exe");
        command.arg(path);
        command
    };
    #[cfg(target_os = "macos")]
    let mut command = {
        let mut command = Command::new("open");
        command.arg(path);
        command
    };
    #[cfg(target_os = "linux")]
    let mut command = {
        let mut command = Command::new("xdg-open");
        command.arg(path);
        command
    };
    #[cfg(target_os = "windows")]
    command.creation_flags(CREATE_NO_WINDOW);
    command
        .spawn()
        .map_err(|error| format!("Could not open {}: {error}", path.display()))?;
    Ok(())
}

fn current_unix_time() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

fn should_check_for_updates(data_dir: &Path) -> bool {
    let last_check = fs::read_to_string(data_dir.join("update-check-unix.txt"))
        .ok()
        .and_then(|value| value.trim().parse::<u64>().ok())
        .unwrap_or(0);
    current_unix_time().saturating_sub(last_check) >= 24 * 60 * 60
}

fn record_update_check(data_dir: &Path) {
    let _ = fs::create_dir_all(data_dir);
    let _ = fs::write(
        data_dir.join("update-check-unix.txt"),
        current_unix_time().to_string(),
    );
}

fn parse_release_version(value: &str) -> Result<[u64; 3], String> {
    let trimmed = value.trim();
    let normalized = trimmed.strip_prefix('v').unwrap_or(trimmed);
    let mut parts = normalized.split('.');
    let major = parts.next().and_then(|part| part.parse::<u64>().ok());
    let minor = parts.next().and_then(|part| part.parse::<u64>().ok());
    let patch = parts.next().and_then(|part| part.parse::<u64>().ok());
    if parts.next().is_some() {
        return Err(format!("Unsupported release version: {value}"));
    }
    match (major, minor, patch) {
        (Some(major), Some(minor), Some(patch)) => Ok([major, minor, patch]),
        _ => Err(format!("Unsupported release version: {value}")),
    }
}

fn check_latest_release() -> Result<Option<UpdateInfo>, String> {
    if std::env::consts::ARCH != "x86_64" {
        return Ok(None);
    }

    let current_version = env!("CARGO_PKG_VERSION");
    let client = Client::builder()
        .user_agent(format!("GD-Next/{current_version}"))
        .timeout(Duration::from_secs(25))
        .build()
        .map_err(|error| format!("Could not prepare the update checker: {error}"))?;

    let response = client
        .get("https://api.github.com/repos/D1spell-tech/gd-next/releases/latest")
        .header("Accept", "application/vnd.github+json")
        .send()
        .map_err(|error| format!("Could not reach GitHub Releases: {error}"))?
        .error_for_status()
        .map_err(|error| format!("GitHub Releases returned an error: {error}"))?;

    let release = response
        .json::<Value>()
        .map_err(|error| format!("Could not read the latest release metadata: {error}"))?;

    let tag = release
        .get("tag_name")
        .and_then(Value::as_str)
        .ok_or_else(|| "The latest release has no tag name.".to_owned())?;
    let version = tag.strip_prefix('v').unwrap_or(tag).to_owned();

    let latest_parts = parse_release_version(&version)?;
    let current_parts = parse_release_version(current_version)?;
    if latest_parts <= current_parts {
        return Ok(None);
    }

    let expected_asset_name = if cfg!(target_os = "windows") {
        format!("GD-Next-Setup-{version}.exe")
    } else if cfg!(target_os = "linux") {
        format!("GD-Next_{version}_amd64.deb")
    } else {
        return Ok(None);
    };

    let release_url = release
        .get("html_url")
        .and_then(Value::as_str)
        .filter(|url| url.starts_with("https://github.com/D1spell-tech/gd-next/releases/tag/"))
        .ok_or_else(|| "The release page URL was not trusted.".to_owned())?
        .to_owned();

    let assets = release
        .get("assets")
        .and_then(Value::as_array)
        .ok_or_else(|| "The latest release has no asset list.".to_owned())?;

    let asset = assets
        .iter()
        .find(|asset| {
            asset.get("name").and_then(Value::as_str) == Some(expected_asset_name.as_str())
        })
        .ok_or_else(|| format!("The latest release does not contain {expected_asset_name}."))?;

    let asset_url = asset
        .get("browser_download_url")
        .and_then(Value::as_str)
        .filter(|url| url.starts_with("https://github.com/D1spell-tech/gd-next/releases/download/"))
        .ok_or_else(|| "The update download URL was not trusted.".to_owned())?
        .to_owned();

    let digest = asset
        .get("digest")
        .and_then(Value::as_str)
        .and_then(|value| value.strip_prefix("sha256:"))
        .filter(|value| value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit()))
        .ok_or_else(|| "GitHub did not provide a valid SHA-256 digest for this update.".to_owned())?
        .to_ascii_lowercase();

    let size = asset
        .get("size")
        .and_then(Value::as_u64)
        .filter(|size| *size > 0 && *size <= 100 * 1024 * 1024)
        .ok_or_else(|| "The update package has an invalid or excessive size.".to_owned())?;

    Ok(Some(UpdateInfo {
        version,
        release_url,
        asset_name: expected_asset_name,
        asset_url,
        digest,
        size,
    }))
}

fn download_verified_update(info: &UpdateInfo, data_dir: &Path) -> Result<PathBuf, String> {
    let client = Client::builder()
        .user_agent(format!("GD-Next/{}", env!("CARGO_PKG_VERSION")))
        .timeout(Duration::from_secs(180))
        .build()
        .map_err(|error| format!("Could not prepare the download: {error}"))?;

    let response = client
        .get(&info.asset_url)
        .send()
        .map_err(|error| format!("Could not download the update: {error}"))?
        .error_for_status()
        .map_err(|error| format!("The update server returned an error: {error}"))?;

    if response.content_length().is_some_and(|length| length != info.size) {
        return Err("The update server reported a package size that does not match the release metadata.".to_owned());
    }

    let mut bytes = Vec::with_capacity(info.size as usize);
    response
        .take(info.size.saturating_add(1))
        .read_to_end(&mut bytes)
        .map_err(|error| format!("Could not read the update package: {error}"))?;

    if bytes.len() as u64 != info.size {
        return Err(format!(
            "The downloaded package size does not match the release metadata (expected {}, received {}).",
            info.size,
            bytes.len()
        ));
    }

    let actual_digest = format!("{:x}", Sha256::digest(&bytes));
    if actual_digest != info.digest {
        return Err("SHA-256 verification failed. The downloaded update was discarded.".to_owned());
    }

    if info.asset_name.contains('/') || info.asset_name.contains('\\') {
        return Err("The update package has an invalid file name.".to_owned());
    }

    let update_dir = data_dir.join("updates");
    fs::create_dir_all(&update_dir)
        .map_err(|error| format!("Could not create the update directory: {error}"))?;
    let destination = update_dir.join(&info.asset_name);
    let temporary = destination.with_extension("download");

    fs::write(&temporary, &bytes)
        .map_err(|error| format!("Could not save the verified update: {error}"))?;
    if destination.exists() {
        fs::remove_file(&destination)
            .map_err(|error| format!("Could not replace the previous downloaded package: {error}"))?;
    }
    fs::rename(&temporary, &destination)
        .map_err(|error| format!("Could not finalize the update package: {error}"))?;

    Ok(destination)
}

fn launch_update_installer(package: &Path) -> Result<(), String> {
    #[cfg(target_os = "windows")]
    {
        let mut command = Command::new(package);
        command.args([
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/CLOSEAPPLICATIONS",
        ]);
        command.creation_flags(CREATE_NO_WINDOW);
        command
            .spawn()
            .map_err(|error| format!("Could not start the Windows setup program: {error}"))?;
        return Ok(());
    }

    #[cfg(target_os = "linux")]
    {
        Command::new("pkexec")
            .arg("apt")
            .arg("install")
            .arg("-y")
            .arg(package)
            .spawn()
            .map_err(|error| {
                format!(
                    "Could not start the system package installer ({error}). The verified package is saved at {}. You can install it with: sudo apt install {}",
                    package.display(),
                    package.display()
                )
            })?;
        return Ok(());
    }

    #[allow(unreachable_code)]
    Err("Automatic installation is not supported on this platform.".to_owned())
}

#[derive(Clone)]
struct CatalogEntry {
    id: i64,
    name: String,
    tier: String,
    source: String,
    rating: Option<f64>,
    rating_count: Option<u64>,
    tags: Vec<String>,
    synced_at: String,
    available: bool,
}

impl CatalogEntry {
    fn searchable_text(&self) -> String {
        format!(
            "{} {} {} {} {}",
            self.id,
            self.name,
            self.tier,
            self.source,
            self.tags.join(" ")
        )
        .to_lowercase()
    }
}

fn load_catalog_entries(data_dir: &Path) -> Vec<CatalogEntry> {
    let main_path = data_dir.join("main-list.json");
    let gddl_path = data_dir.join("gddl-levels.json");
    let discovery_path = data_dir.join("gddl-discovery.json");

    let main_payload = fs::read_to_string(main_path)
        .ok()
        .and_then(|raw| serde_json::from_str::<Value>(&raw).ok())
        .unwrap_or(Value::Null);
    let gddl_payload = fs::read_to_string(gddl_path)
        .ok()
        .and_then(|raw| serde_json::from_str::<Value>(&raw).ok())
        .unwrap_or(Value::Null);
    let discovery_payload = fs::read_to_string(discovery_path)
        .ok()
        .and_then(|raw| serde_json::from_str::<Value>(&raw).ok())
        .unwrap_or(Value::Null);

    let mut levels = std::collections::BTreeMap::<i64, (String, Value)>::new();
    if let Some(tiers) = main_payload.get("main").and_then(Value::as_array) {
        for tier in tiers {
            let tier_name = tier
                .get("name")
                .and_then(Value::as_str)
                .unwrap_or("Unknown tier")
                .to_owned();
            if let Some(ids) = tier.get("levelIDs").and_then(Value::as_array) {
                for raw_id in ids {
                    if let Some(id) = raw_id.as_i64().filter(|id| *id > 0) {
                        levels.entry(id).or_insert((tier_name.clone(), Value::Null));
                    }
                }
            }
        }
    }

    let mut discovery = std::collections::BTreeSet::<i64>::new();
    if let Some(ids) = discovery_payload
        .get("candidate_ids")
        .and_then(Value::as_array)
    {
        for raw_id in ids {
            if let Some(id) = raw_id.as_i64().filter(|id| *id > 3) {
                discovery.insert(id);
                levels.entry(id).or_insert(("Discovery".to_owned(), Value::Null));
            }
        }
    }

    let cached = gddl_payload
        .get("levels")
        .and_then(Value::as_object);

    let mut result = Vec::with_capacity(levels.len());
    for (id, (tier, _)) in levels {
        let metadata = cached.and_then(|items| items.get(&id.to_string()));
        let mut tags = Vec::new();
        if let Some(tag_map) = metadata.and_then(|value| value.get("tags")).and_then(Value::as_object) {
            for (tag, weight) in tag_map {
                if weight.as_f64().unwrap_or(0.0) > 0.0 {
                    tags.push(tag.replace('_', " "));
                }
            }
        }
        tags.sort();

        let rating = metadata
            .and_then(|value| value.get("rating").or_else(|| value.get("default_rating")))
            .and_then(Value::as_f64)
            .filter(|value| *value > 0.0);
        let rating_count = metadata
            .and_then(|value| value.get("rating_count"))
            .and_then(Value::as_u64);
        let name = metadata
            .and_then(|value| value.get("name"))
            .and_then(Value::as_str)
            .map(str::to_owned)
            .unwrap_or_else(|| format!("Level {id}"));
        let synced_at = metadata
            .and_then(|value| value.get("synced_at"))
            .and_then(Value::as_str)
            .unwrap_or("Not synchronized")
            .to_owned();
        let available = metadata
            .and_then(|value| value.get("available"))
            .and_then(Value::as_bool)
            .unwrap_or(true);
        let source = if discovery.contains(&id) { "Discovery" } else { "GDDP" };

        result.push(CatalogEntry {
            id,
            name,
            tier,
            source: source.to_owned(),
            rating,
            rating_count,
            tags,
            synced_at,
            available,
        });
    }

    result.sort_by(|left, right| {
        left.tier
            .cmp(&right.tier)
            .then_with(|| left.name.to_lowercase().cmp(&right.name.to_lowercase()))
            .then_with(|| left.id.cmp(&right.id))
    });
    result
}

#[derive(Clone, Debug)]
struct UpdateInfo {
    version: String,
    release_url: String,
    asset_name: String,
    asset_url: String,
    digest: String,
    size: u64,
}

enum UpdateEvent {
    Checked(Result<Option<UpdateInfo>, String>),
    Downloaded(Result<PathBuf, String>),
}

struct GdNextApp {
    page: Page,
    save_path: String,
    data_dir: PathBuf,
    limit: usize,
    debug_logging: bool,
    language: String,
    theme: String,
    accent: String,
    compact_layout: bool,
    report: Option<Value>,
    audit: Option<Value>,
    catalog_entries: Vec<CatalogEntry>,
    catalog_query: String,
    catalog_tier_filter: String,
    catalog_source_filter: String,
    catalog_visible_limit: usize,
    recommendation_lane: String,
    feedback_records: Vec<Value>,
    feedback_loaded: bool,
    feedback_search: String,
    feedback_id: String,
    feedback_status: String,
    feedback_difficulty: String,
    feedback_preference: String,
    feedback_adjustment: i32,
    feedback_adjustment_enabled: bool,
    feedback_note: String,
    feedback_note_changed: bool,
    feedback_clear_note: bool,
    telemetry: Option<Value>,
    telemetry_level_filter: String,
    telemetry_loaded: bool,
    sync_limit: String,
    sync_max_age_days: i32,
    sync_force: bool,
    sync_include_completed: bool,
    sync_include_discovery: bool,
    sync_discovery_limit: i32,
    sync_refresh_discovery: bool,
    verify_max_age_days: i32,
    refresh_analysis_after_feedback: bool,
    refresh_analysis_after_telemetry: bool,
    status: String,
    last_error: String,
    activity: VecDeque<String>,
    busy: bool,
    worker: Option<Receiver<WorkerEvent>>,
    update_receiver: Option<Receiver<UpdateEvent>>,
    update_info: Option<UpdateInfo>,
    update_status: String,
    update_busy: bool,
}

impl GdNextApp {
    fn new(context: &eframe::CreationContext<'_>, launch: LaunchArgs) -> Self {
        let data_dir = launch.data_dir.unwrap_or_else(default_data_dir);
        let _ = fs::create_dir_all(&data_dir);
        let stored = read_ui_settings(&data_dir);

        let mut save_path = launch.save_path.unwrap_or_else(|| {
            stored
                .get("save_path")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_owned()
        });
        if save_path.is_empty() && cfg!(windows) {
            if let Some(local) = std::env::var_os("LOCALAPPDATA") {
                let candidate = PathBuf::from(local)
                    .join("GeometryDash")
                    .join("CCGameManager.dat");
                if candidate.is_file() {
                    save_path = candidate.to_string_lossy().into_owned();
                }
            }
        }

        let limit = launch.limit.unwrap_or_else(|| {
            stored
                .get("limit")
                .and_then(Value::as_u64)
                .unwrap_or(5) as usize
        }).clamp(1, 20);
        let debug_logging = stored
            .get("debug_logging")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let language = stored
            .get("language")
            .and_then(Value::as_str)
            .filter(|value| ["en", "ru", "es", "fr", "de", "ja", "ko", "pl"].contains(value))
            .unwrap_or("en")
            .to_owned();
        let theme = stored
            .get("theme")
            .and_then(Value::as_str)
            .filter(|value| *value == "dark" || *value == "light")
            .unwrap_or("dark")
            .to_owned();
        let accent = stored
            .get("accent")
            .and_then(Value::as_str)
            .filter(|value| ["blue", "purple", "green", "orange", "rose"].contains(value))
            .unwrap_or("blue")
            .to_owned();
        let compact_layout = stored
            .get("compact_layout")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let initial_status = tr(&language, "Select a Geometry Dash save file to inspect your profile.");
        let initial_update_status = tr(&language, "Updates are checked automatically once every 24 hours.");

        let mut app = Self {
            page: Page::Overview,
            save_path,
            data_dir,
            limit,
            debug_logging,
            language,
            theme,
            accent,
            compact_layout,
            report: None,
            audit: None,
            catalog_entries: Vec::new(),
            catalog_query: String::new(),
            catalog_tier_filter: "All tiers".to_owned(),
            catalog_source_filter: "All sources".to_owned(),
            catalog_visible_limit: 250,
            recommendation_lane: "All".to_owned(),
            feedback_records: Vec::new(),
            feedback_loaded: false,
            feedback_search: String::new(),
            feedback_id: String::new(),
            feedback_status: "unchanged".to_owned(),
            feedback_difficulty: "unchanged".to_owned(),
            feedback_preference: "unchanged".to_owned(),
            feedback_adjustment: 0,
            feedback_adjustment_enabled: false,
            feedback_note: String::new(),
            feedback_note_changed: false,
            feedback_clear_note: false,
            telemetry: None,
            telemetry_level_filter: String::new(),
            telemetry_loaded: false,
            sync_limit: String::new(),
            sync_max_age_days: 14,
            sync_force: false,
            sync_include_completed: false,
            sync_include_discovery: true,
            sync_discovery_limit: 250,
            sync_refresh_discovery: false,
            verify_max_age_days: 14,
            refresh_analysis_after_feedback: false,
            refresh_analysis_after_telemetry: false,
            status: initial_status,
            last_error: String::new(),
            activity: VecDeque::new(),
            busy: false,
            worker: None,
            update_receiver: None,
            update_info: None,
            update_status: initial_update_status,
            update_busy: false,
        };

        app.catalog_entries = load_catalog_entries(&app.data_dir);
        if !app.data_dir.join("main-list.json").is_file() {
            app.set_status(tr(&app.language, "The level catalog is missing. Downloading it now…"));
            app.start_sync_catalog(context.egui_ctx.clone());
        } else if !app.save_path.trim().is_empty() {
            app.start_analysis(context.egui_ctx.clone());
        }
        if should_check_for_updates(&app.data_dir) {
            app.start_update_check(context.egui_ctx.clone());
        }
        app
    }

    fn apply_customization(&self, context: &egui::Context) {
        let theme = if self.theme == "light" {
            egui::Theme::Light
        } else {
            egui::Theme::Dark
        };
        let mut style = (*context.style_of(theme)).clone();
        style.visuals = if self.theme == "light" {
            egui::Visuals::light()
        } else {
            egui::Visuals::dark()
        };
        let accent = accent_color(&self.accent);
        style.visuals.selection.bg_fill = accent;
        style.visuals.hyperlink_color = accent;
        style.visuals.widgets.active.bg_fill = accent;
        style.visuals.widgets.hovered.bg_fill = accent.linear_multiply(0.35);
        style.spacing.item_spacing = if self.compact_layout {
            egui::vec2(6.0, 4.0)
        } else {
            egui::vec2(8.0, 8.0)
        };
        context.set_style_of(theme, style);
        context.set_theme(theme);
    }

    fn save_settings(&mut self) {
        if let Err(error) = write_ui_settings(
            &self.data_dir,
            &self.save_path,
            self.limit,
            self.debug_logging,
            &self.language,
            &self.theme,
            &self.accent,
            self.compact_layout,
        ) {
            self.last_error = error.clone();
            self.set_status(error);
        }
    }

    fn set_status(&mut self, text: String) {
        self.status = text.clone();
        self.activity.push_front(text);
        while self.activity.len() > 40 {
            self.activity.pop_back();
        }
    }

    fn log_debug(&self, message: &str) {
        if self.debug_logging {
            let safe = sanitize_line(message, &self.save_path, &self.data_dir);
            append_debug_log(&self.data_dir, &safe);
        }
    }

    fn start_command<S: AsRef<str>>(
        &mut self,
        kind: TaskKind,
        args: Vec<String>,
        status: S,
        context: egui::Context,
    ) {
        if self.busy {
            self.set_status(tr(&self.language, "Another task is already running."));
            return;
        }
        self.busy = true;
        self.set_status(status.as_ref().to_owned());
        self.log_debug(&format!("START {}.", kind.label()));
        let (sender, receiver) = mpsc::channel();
        self.worker = Some(receiver);
        run_core_async(args, kind, sender);
        context.request_repaint();
    }

    fn start_analysis(&mut self, context: egui::Context) {
        if !self.data_dir.join("main-list.json").is_file() {
            self.set_status(tr(&self.language, "The level catalog is missing. Downloading it now…"));
            self.start_sync_catalog(context);
            return;
        }
        if self.save_path.trim().is_empty() {
            self.set_status(tr(&self.language, "Choose a Geometry Dash CCGameManager.dat file first."));
            return;
        }
        self.save_settings();
        self.start_command(
            TaskKind::Analyze,
            vec![
                "analyze".to_owned(),
                "--json".to_owned(),
                self.save_path.clone(),
                "--data-dir".to_owned(),
                self.data_dir.to_string_lossy().into_owned(),
                "--limit".to_owned(),
                self.limit.to_string(),
            ],
            tr(&self.language, "Analyzing the local player profile…"),
            context,
        );
    }

    fn start_verify_cache(&mut self, context: egui::Context) {
        let mut args = vec![
            "verify-cache".to_owned(),
            "--data-dir".to_owned(),
            self.data_dir.to_string_lossy().into_owned(),
            "--max-age-days".to_owned(),
            self.verify_max_age_days.to_string(),
            "--json".to_owned(),
        ];
        if !self.save_path.trim().is_empty() {
            args.push(self.save_path.clone());
        }
        self.start_command(
            TaskKind::VerifyCache,
            args,
            tr(&self.language, "Auditing GDDP/GDDL cache coverage…"),
            context,
        );
    }

    fn start_sync_catalog(&mut self, context: egui::Context) {
        self.start_command(
            TaskKind::SyncCatalog,
            vec![
                "sync-catalog".to_owned(),
                "--data-dir".to_owned(),
                self.data_dir.to_string_lossy().into_owned(),
            ],
            tr(&self.language, "Downloading the public GDDP catalog…"),
            context,
        );
    }

    fn start_sync_gddl(&mut self, context: egui::Context) {
        if self.sync_include_completed && self.save_path.trim().is_empty() {
            self.set_status(tr(&self.language, "Select a save file before synchronizing completed levels."));
            return;
        }
        let mut args = vec![
            "sync-gddl".to_owned(),
            "--data-dir".to_owned(),
            self.data_dir.to_string_lossy().into_owned(),
            "--max-age-days".to_owned(),
            self.sync_max_age_days.max(0).to_string(),
        ];
        if let Ok(limit) = self.sync_limit.trim().parse::<usize>() {
            if limit > 0 {
                args.push("--limit".to_owned());
                args.push(limit.to_string());
            }
        }
        if self.sync_force {
            args.push("--force".to_owned());
        }
        if self.sync_include_completed {
            args.push("--include-completed".to_owned());
            if !self.save_path.trim().is_empty() {
                args.push("--save".to_owned());
                args.push(self.save_path.clone());
            }
        }
        if self.sync_include_discovery {
            args.push("--include-discovery".to_owned());
            args.push("--discovery-limit".to_owned());
            args.push(self.sync_discovery_limit.max(1).to_string());
            if self.sync_refresh_discovery {
                args.push("--refresh-discovery".to_owned());
            }
        }
        self.start_command(
            TaskKind::SyncGddl,
            args,
            tr(&self.language, "Synchronizing GDDL ratings and skill tags…"),
            context,
        );
    }

    fn start_feedback_list(&mut self, context: egui::Context) {
        let args = vec![
            "feedback".to_owned(),
            "list".to_owned(),
            "--json".to_owned(),
            "--limit".to_owned(),
            "500".to_owned(),
            "--data-dir".to_owned(),
            self.data_dir.to_string_lossy().into_owned(),
        ];
        self.start_command(
            TaskKind::FeedbackList,
            args,
            tr(&self.language, "Loading local feedback records…"),
            context,
        );
    }

    fn start_feedback_show(&mut self, context: egui::Context) {
        let Ok(level_id) = self.feedback_id.trim().parse::<i64>() else {
            self.set_status(tr(&self.language, "Enter a positive numeric level ID first."));
            return;
        };
        let args = vec![
            "feedback".to_owned(),
            "show".to_owned(),
            level_id.to_string(),
            "--json".to_owned(),
            "--data-dir".to_owned(),
            self.data_dir.to_string_lossy().into_owned(),
        ];
        self.start_command(
            TaskKind::FeedbackShow,
            args,
            &format!("Loading feedback for level {level_id}…"),
            context,
        );
    }

    fn start_feedback_mutation(&mut self, context: egui::Context) {
        let Ok(level_id) = self.feedback_id.trim().parse::<i64>() else {
            self.set_status(tr(&self.language, "Enter a positive numeric level ID first."));
            return;
        };
        if level_id <= 0 {
            self.set_status(tr(&self.language, "Level ID must be positive."));
            return;
        }

        let mut args = vec![
            "feedback".to_owned(),
            "set".to_owned(),
            level_id.to_string(),
            "--data-dir".to_owned(),
            self.data_dir.to_string_lossy().into_owned(),
        ];
        let mut changed = false;

        if self.feedback_status != "unchanged" {
            args.push("--status".to_owned());
            args.push(self.feedback_status.clone());
            changed = true;
        }
        if self.feedback_difficulty != "unchanged" {
            args.push("--difficulty".to_owned());
            args.push(self.feedback_difficulty.clone());
            changed = true;
        }
        if self.feedback_preference != "unchanged" {
            args.push("--preference".to_owned());
            args.push(self.feedback_preference.clone());
            changed = true;
        }
        if self.feedback_adjustment_enabled {
            args.push("--adjustment".to_owned());
            args.push(self.feedback_adjustment.clamp(-25, 25).to_string());
            changed = true;
        }
        if self.feedback_clear_note {
            args.push("--clear-note".to_owned());
            changed = true;
        } else if self.feedback_note_changed {
            args.push("--note".to_owned());
            args.push(self.feedback_note.clone());
            changed = true;
        }
        if !changed {
            self.set_status(tr(&self.language, "Choose at least one feedback field to update."));
            return;
        }

        self.refresh_analysis_after_feedback = true;
        self.start_command(
            TaskKind::FeedbackMutation,
            args,
            &format!("Saving feedback for level {level_id}…"),
            context,
        );
    }

    fn start_feedback_clear(&mut self, context: egui::Context) {
        let Ok(level_id) = self.feedback_id.trim().parse::<i64>() else {
            self.set_status(tr(&self.language, "Enter a positive numeric level ID first."));
            return;
        };
        self.refresh_analysis_after_feedback = true;
        self.start_command(
            TaskKind::FeedbackMutation,
            vec![
                "feedback".to_owned(),
                "clear".to_owned(),
                level_id.to_string(),
                "--data-dir".to_owned(),
                self.data_dir.to_string_lossy().into_owned(),
            ],
            &format!("Removing feedback for level {level_id}…"),
            context,
        );
    }

    fn start_telemetry_import(&mut self, context: egui::Context) {
        if let Some(path) = FileDialog::new()
            .add_filter("Practice Coach / Geode saved.json", &["json"])
            .pick_file()
        {
            self.refresh_analysis_after_telemetry = true;
            self.start_command(
                TaskKind::TelemetryImport,
                vec![
                    "telemetry".to_owned(),
                    "import".to_owned(),
                    path.to_string_lossy().into_owned(),
                    "--data-dir".to_owned(),
                    self.data_dir.to_string_lossy().into_owned(),
                ],
                tr(&self.language, "Importing local attempt history…"),
                context,
            );
        }
    }

    fn start_telemetry_summary(&mut self, context: egui::Context) {
        let mut args = vec![
            "telemetry".to_owned(),
            "summary".to_owned(),
            "--json".to_owned(),
            "--data-dir".to_owned(),
            self.data_dir.to_string_lossy().into_owned(),
        ];
        if let Ok(level_id) = self.telemetry_level_filter.trim().parse::<i64>() {
            if level_id > 0 {
                args.push("--level-id".to_owned());
                args.push(level_id.to_string());
            }
        }
        self.start_command(
            TaskKind::TelemetrySummary,
            args,
            tr(&self.language, "Reading local attempt history and training patterns…"),
            context,
        );
    }

    fn choose_save(&mut self, context: egui::Context) {
        if let Some(path) = FileDialog::new()
            .add_filter("Geometry Dash save", &["dat"])
            .pick_file()
        {
            self.save_path = path.to_string_lossy().into_owned();
            self.save_settings();
            self.start_analysis(context);
        }
    }

    fn handle_worker_finished(
        &mut self,
        kind: TaskKind,
        result: Result<CoreOutput, String>,
        elapsed_ms: u128,
        context: &egui::Context,
    ) {
        self.busy = false;
        match result {
            Ok(output) => {
                self.log_debug(&format!(
                    "DONE {}: exit={} elapsed={}ms.",
                    kind.label(),
                    output.exit_code,
                    elapsed_ms
                ));
                match kind {
                    TaskKind::Analyze => {
                        match serde_json::from_str::<Value>(&output.stdout) {
                            Ok(report) => {
                                self.report = Some(report);
                                self.set_status(tr(&self.language, "Profile analysis completed."));
                            }
                            Err(error) => {
                                let message = format!("Could not decode analysis JSON: {error}");
                                self.last_error = message.clone();
                                self.set_status(message.clone());
                                self.log_debug(&message);
                            }
                        }
                    }
                    TaskKind::VerifyCache => {
                        match serde_json::from_str::<Value>(&output.stdout) {
                            Ok(audit) => {
                                self.audit = Some(audit);
                                self.set_status(tr(&self.language, "Cache verification completed."));
                            }
                            Err(error) => {
                                let message = format!("Could not decode cache audit JSON: {error}");
                                self.last_error = message.clone();
                                self.set_status(message);
                            }
                        }
                    }
                    TaskKind::SyncCatalog => {
                        self.catalog_entries = load_catalog_entries(&self.data_dir);
                        self.set_status(if output.stderr.trim().is_empty() {
                            tr(&self.language, "GDDP catalog downloaded and cached.")
                        } else {
                            tr(&self.language, "GDDP catalog sync finished. {}").replace("{}", output.stderr.trim())
                        });
                        if !self.save_path.trim().is_empty() {
                            self.start_analysis(context.clone());
                        }
                    }
                    TaskKind::SyncGddl => {
                        self.catalog_entries = load_catalog_entries(&self.data_dir);
                        self.set_status(tr(&self.language, "GDDL ratings and skill tags synchronized."));
                        self.start_analysis(context.clone());
                    }
                    TaskKind::FeedbackList => {
                        match serde_json::from_str::<Value>(&output.stdout) {
                            Ok(payload) => {
                                self.feedback_records = payload
                                    .get("records")
                                    .and_then(Value::as_array)
                                    .cloned()
                                    .unwrap_or_default();
                                self.feedback_loaded = true;
                                self.set_status(tr_format(&self.language, "Loaded {} local feedback records.", &[self.feedback_records.len().to_string()]));
                                if self.refresh_analysis_after_feedback {
                                    self.refresh_analysis_after_feedback = false;
                                    self.start_analysis(context.clone());
                                }
                            }
                            Err(error) => {
                                let message = format!("Could not decode feedback JSON: {error}");
                                self.last_error = message.clone();
                                self.set_status(message);
                            }
                        }
                    }
                    TaskKind::FeedbackShow => {
                        match serde_json::from_str::<Value>(&output.stdout) {
                            Ok(payload) => {
                                if let Some(record) = payload.get("record").filter(|item| !item.is_null()) {
                                    self.populate_feedback_form(record);
                                    self.set_status(tr(&self.language, "Loaded the saved feedback for this level."));
                                } else {
                                    self.set_status(tr(&self.language, "No feedback is stored for this level yet."));
                                }
                            }
                            Err(error) => {
                                let message = format!("Could not decode feedback record: {error}");
                                self.last_error = message.clone();
                                self.set_status(message);
                            }
                        }
                    }
                    TaskKind::FeedbackMutation => {
                        self.feedback_loaded = false;
                        self.set_status(tr(&self.language, "Feedback updated locally."));
                        self.start_feedback_list(context.clone());
                    }
                    TaskKind::TelemetryImport => {
                        self.telemetry_loaded = false;
                        self.set_status(tr(&self.language, "Attempt history imported into the local database."));
                        self.start_telemetry_summary(context.clone());
                    }
                    TaskKind::TelemetrySummary => {
                        match serde_json::from_str::<Value>(&output.stdout) {
                            Ok(payload) => {
                                self.telemetry = Some(payload);
                                self.telemetry_loaded = true;
                                self.set_status(tr(&self.language, "Practice telemetry summary refreshed."));
                                if self.refresh_analysis_after_telemetry {
                                    self.refresh_analysis_after_telemetry = false;
                                    self.start_analysis(context.clone());
                                }
                            }
                            Err(error) => {
                                let message = format!("Could not decode telemetry JSON: {error}");
                                self.last_error = message.clone();
                                self.set_status(message);
                            }
                        }
                    }
                }
            }
            Err(error) => {
                let safe = sanitize_line(&error, &self.save_path, &self.data_dir);
                self.last_error = safe.clone();
                self.set_status(safe.clone());
                self.log_debug(&format!("ERROR {}: {safe}", kind.label()));
            }
        }
    }

    fn poll_worker(&mut self, context: &egui::Context) {
        let mut received = Vec::new();
        if let Some(receiver) = &self.worker {
            loop {
                match receiver.try_recv() {
                    Ok(event) => received.push(event),
                    Err(TryRecvError::Empty) | Err(TryRecvError::Disconnected) => break,
                }
            }
        }

        for event in received {
            match event {
                WorkerEvent::Output { line, is_stderr } => {
                    let safe = sanitize_line(&line, &self.save_path, &self.data_dir);
                    self.set_status(safe.clone());
                    if self.debug_logging {
                        self.log_debug(&format!(
                            "{} {}",
                            if is_stderr { "STDERR" } else { "STDOUT" },
                            safe
                        ));
                    }
                }
                WorkerEvent::Finished {
                    kind,
                    result,
                    elapsed_ms,
                } => {
                    self.worker = None;
                    self.handle_worker_finished(kind, result, elapsed_ms, context);
                }
            }
        }

        if self.busy {
            context.request_repaint_after(Duration::from_millis(120));
        }
    }

    fn populate_feedback_form(&mut self, record: &Value) {
        self.feedback_id = record
            .get("level_id")
            .map(value_text)
            .unwrap_or_default();
        self.feedback_status = record
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or("unchanged")
            .to_owned();
        self.feedback_difficulty = record
            .get("difficulty")
            .and_then(Value::as_str)
            .unwrap_or("unchanged")
            .replace('_', "-");
        self.feedback_preference = record
            .get("preference")
            .and_then(Value::as_str)
            .unwrap_or("unchanged")
            .to_owned();
        self.feedback_adjustment = record
            .get("adjustment")
            .and_then(Value::as_i64)
            .unwrap_or(0) as i32;
        self.feedback_adjustment_enabled = true;
        self.feedback_note = record
            .get("note")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned();
        self.feedback_note_changed = false;
        self.feedback_clear_note = false;
    }

    fn quick_feedback(&mut self, level_id: i64, flag: &str, value: &str, context: egui::Context) {
        if level_id <= 0 {
            return;
        }
        self.feedback_id = level_id.to_string();
        self.refresh_analysis_after_feedback = true;
        self.start_command(
            TaskKind::FeedbackMutation,
            vec![
                "feedback".to_owned(),
                "set".to_owned(),
                level_id.to_string(),
                "--data-dir".to_owned(),
                self.data_dir.to_string_lossy().into_owned(),
                flag.to_owned(),
                value.to_owned(),
            ],
            &format!("Updating feedback for level {level_id}…"),
            context,
        );
    }

    fn draw_overview(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading(tr(&self.language, "Player overview"));
        ui.label(tr(&self.language, "Your save is read locally. Public level metadata is cached separately."));
        ui.add_space(8.0);
        if !self.data_dir.join("main-list.json").is_file() {
            egui::Frame::group(ui.style()).show(ui, |ui| {
                ui.heading(tr(&self.language, "First-time setup"));
                ui.label(tr(&self.language, "The level catalog has not been downloaded yet. GD Next downloads it automatically on first launch."));
                ui.label(tr(&self.language, "Catalog download starts automatically if this is your first launch."));
                if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Download catalog now"))).clicked() {
                    self.start_sync_catalog(context.clone());
                }
            });
            ui.add_space(10.0);
        }

        ui.horizontal(|ui| {
            if ui.button(tr(&self.language, "Choose save file…")).clicked() {
                self.choose_save(context.clone());
            }
            if ui.add_enabled(!self.busy && !self.save_path.is_empty(), egui::Button::new(tr(&self.language, "Analyze profile"))).clicked() {
                self.start_analysis(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Verify cache"))).clicked() {
                self.start_verify_cache(context.clone());
            }
        });
        if !self.save_path.is_empty() {
            ui.small(tr_format(&self.language, "Save file: {}", &[self.save_path.clone()]));
        }

        ui.add_space(14.0);
        let Some(report) = self.report.clone() else {
            ui.label(tr(&self.language, "No profile report is loaded yet. Choose your Geometry Dash CCGameManager.dat file."));
            return;
        };

        let player = report
            .get("player_name")
            .and_then(Value::as_str)
            .filter(|value| !value.is_empty())
            .unwrap_or("Player");
        ui.heading(tr(&self.language, "Welcome, {player}").replace("{player}", player));

        egui::Grid::new("overview-stats")
            .num_columns(2)
            .spacing([26.0, 10.0])
            .show(ui, |ui| {
                for (title, value) in [
                    (
                        "Online completions",
                        report.get("completed_online_count").map(value_text).unwrap_or_else(|| "0".to_owned()),
                    ),
                    (
                        "Current GDDP tier",
                        format!(
                            "{} ({}/{})",
                            report.get("current_tier").and_then(Value::as_str).unwrap_or("Unknown"),
                            report.get("current_tier_completed").map(value_text).unwrap_or_default(),
                            report.get("current_tier_requirement").map(value_text).unwrap_or_default()
                        ),
                    ),
                    (
                        "GDDL rating estimate",
                        report.pointer("/skill_profile/overall_rating").map(value_text).unwrap_or_else(|| "Not enough data".to_owned()),
                    ),
                    (
                        "Profile evidence",
                        report.pointer("/skill_profile/evidence_quality").and_then(Value::as_str).unwrap_or("Not available").to_owned(),
                    ),
                    (
                        "GDDL cache",
                        report.pointer("/skill_catalog_coverage/cached_gddl_levels").map(value_text).unwrap_or_else(|| "0".to_owned()),
                    ),
                    (
                        "Local feedback",
                        report.pointer("/feedback_summary/records").map(value_text).unwrap_or_else(|| "0".to_owned()),
                    ),
                    (
                        "Practice levels",
                        report.pointer("/telemetry_summary/levels").map(value_text).unwrap_or_else(|| "0".to_owned()),
                    ),
                    (
                        "Run repeatability",
                        report.pointer("/telemetry_consistency/median_consistency_score")
                            .map(|value| format!("{}/100", value_text(value)))
                            .unwrap_or_else(|| "Not enough data".to_owned()),
                    ),
                ] {
                    ui.strong(tr(&self.language, title));
                    ui.label(value);
                    ui.end_row();
                }
            });

        ui.add_space(14.0);
        ui.heading(tr(&self.language, "Current recommendation model"));
        ui.label(
            report
                .get("method")
                .and_then(Value::as_str)
                .unwrap_or("No recommendation method details are available.")
        );
        ui.horizontal_wrapped(|ui| {
            if ui.button(tr(&self.language, "Open recommendations")).clicked() {
                self.page = Page::Recommendations;
            }
            if ui.button(tr(&self.language, "Browse level catalog")).clicked() {
                self.page = Page::Catalog;
            }
            if ui.button(tr(&self.language, "View cache audit")).clicked() {
                self.page = Page::DataSync;
            }
        });

        if let Some(goals) = report.get("telemetry_training_goals").and_then(Value::as_array) {
            if !goals.is_empty() {
                ui.add_space(10.0);
                ui.heading(tr(&self.language, "Practice themes"));
                for goal in goals.iter().take(3) {
                    ui.label(tr_format(&self.language, "{} · {} supporting levels", &[
                        goal.get("label").and_then(Value::as_str).unwrap_or("Training theme").to_owned(),
                        goal.get("supporting_levels").map(value_text).unwrap_or_default()
                    ]));
                }
            }
        }
    }

    fn draw_recommendation_card(&mut self, ui: &mut egui::Ui, item: &Value, context: &egui::Context) {
        let id = item.get("level_id").and_then(Value::as_i64).unwrap_or(0);
        let name = item
            .get("name")
            .and_then(Value::as_str)
            .map(str::to_owned)
            .unwrap_or_else(|| format!("Level {id}"));
        let tier = item.get("tier").and_then(Value::as_str).unwrap_or("Unknown");
        let reason = item.get("reason").and_then(Value::as_str).unwrap_or("");
        let rating = item.get("gddl_rating").and_then(Value::as_f64);
        let confidence = item.get("confidence").and_then(Value::as_str).unwrap_or("baseline");

        egui::Frame::group(ui.style()).show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.strong(name);
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if let Some(rating) = rating {
                        ui.label(format!("GDDL {rating:.1}"));
                    }
                    ui.label(format!("ID {id}"));
                });
            });
            ui.label(tr(&self.language, "Tier: {tier} · Match confidence: {confidence}")
                .replace("{tier}", tier).replace("{confidence}", confidence));
            if !reason.is_empty() {
                ui.label(reason);
            }
            if let Some(tags) = item.get("tags").and_then(Value::as_array) {
                let labels = tags.iter()
                    .filter_map(|tag| tag.get("label").or_else(|| tag.get("tag")))
                    .filter_map(Value::as_str)
                    .collect::<Vec<_>>()
                    .join(", ");
                if !labels.is_empty() {
                    ui.small(tr(&self.language, "Skill tags: {labels}").replace("{labels}", &labels));
                }
            }

            ui.horizontal_wrapped(|ui| {
                if ui.button(tr(&self.language, "Copy ID")).clicked() {
                    ui.ctx().copy_text(id.to_string());
                }
                ui.hyperlink_to(tr(&self.language, "Open GDDL"), format!("https://gdladder.com/level/{id}"));
                if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Played"))).clicked() {
                    self.quick_feedback(id, "--status", "played", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Completed"))).clicked() {
                    self.quick_feedback(id, "--status", "completed", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Like"))).clicked() {
                    self.quick_feedback(id, "--preference", "liked", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Dislike"))).clicked() {
                    self.quick_feedback(id, "--preference", "disliked", context.clone());
                }
            });
        });
    }

    fn draw_recommendations(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading(tr(&self.language, "Recommended next levels"));
        let Some(report) = self.report.clone() else {
            ui.label(tr(&self.language, "Analyze a save file first."));
            return;
        };

        ui.horizontal_wrapped(|ui| {
            for lane in ["All", "Finish First", "Comfort", "Stretch", "Reach"] {
                if ui.selectable_label(self.recommendation_lane == lane, tr(&self.language, lane)).clicked() {
                    self.recommendation_lane = lane.to_owned();
                }
            }
        });

        let recommendations = report.get("recommendations").cloned().unwrap_or(Value::Null);
        let lanes = [
            ("Finish First", "finish_first"),
            ("Comfort", "comfort"),
            ("Stretch", "stretch"),
            ("Reach", "reach"),
        ];

        egui::ScrollArea::vertical().show(ui, |ui| {
            for (title, key) in lanes {
                if self.recommendation_lane != "All" && self.recommendation_lane != title {
                    continue;
                }
                ui.add_space(8.0);
                ui.heading(tr(&self.language, title));
                let items = recommendations
                    .get(key)
                    .and_then(Value::as_array)
                    .cloned()
                    .unwrap_or_default();
                if items.is_empty() {
                    ui.label(tr(&self.language, "No candidate levels are available in this lane yet."));
                    continue;
                }
                for item in items {
                    self.draw_recommendation_card(ui, &item, context);
                }
            }
        });
    }

    fn draw_catalog_entry(&mut self, ui: &mut egui::Ui, item: &CatalogEntry, context: &egui::Context) {
        egui::Frame::group(ui.style()).show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.strong(&item.name);
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if let Some(rating) = item.rating {
                        ui.label(format!("GDDL {rating:.1}"));
                    } else {
                        ui.label(tr(&self.language, "Not rated"));
                    }
                    ui.label(tr_format(&self.language, "ID {}", &[item.id.to_string()]));
                });
            });
            ui.small(tr_format(&self.language, "{} · {} · {}", &[item.source.clone(), item.tier.clone(), if item.available { tr(&self.language, "Available") } else { tr(&self.language, "Not found on GDDL") }]));
            if !item.tags.is_empty() {
                ui.small(tr(&self.language, "Tags: {}").replace("{}", &item.tags.join(", ")));
            }
            ui.horizontal_wrapped(|ui| {
                if ui.button(tr(&self.language, "Copy ID")).clicked() {
                    ui.ctx().copy_text(item.id.to_string());
                }
                ui.hyperlink_to(tr(&self.language, "GDDL page"), format!("https://gdladder.com/level/{}", item.id));
                if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Mark played"))).clicked() {
                    self.quick_feedback(item.id, "--status", "played", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Mark completed"))).clicked() {
                    self.quick_feedback(item.id, "--status", "completed", context.clone());
                }
            });
        });
    }

    fn draw_catalog(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading(tr(&self.language, "Local level catalog"));
        ui.label(tr(&self.language, "Searches the synchronized GDDP/GDDL cache. This page does not make network requests by itself."));
        ui.horizontal(|ui| {
            ui.label(tr(&self.language, "Search"));
            ui.add(egui::TextEdit::singleline(&mut self.catalog_query).desired_width(240.0));
            if ui.button(tr(&self.language, "Reload cache")).clicked() {
                self.catalog_entries = load_catalog_entries(&self.data_dir);
            }
        });

        let tiers = {
            let mut values = self.catalog_entries.iter().map(|item| item.tier.clone()).collect::<Vec<_>>();
            values.sort();
            values.dedup();
            values
        };
        ui.horizontal(|ui| {
            egui::ComboBox::from_label(tr(&self.language, "Source"))
                .selected_text(if self.catalog_source_filter == "All sources" { tr(&self.language, "All sources") } else { self.catalog_source_filter.clone() })
                .show_ui(ui, |ui| {
                    for choice in ["All sources", "GDDP", "Discovery"] {
                        ui.selectable_value(&mut self.catalog_source_filter, choice.to_owned(), tr(&self.language, choice));
                    }
                });
            egui::ComboBox::from_label(tr(&self.language, "Tier"))
                .selected_text(if self.catalog_tier_filter == "All tiers" { tr(&self.language, "All tiers") } else { self.catalog_tier_filter.clone() })
                .show_ui(ui, |ui| {
                    ui.selectable_value(&mut self.catalog_tier_filter, "All tiers".to_owned(), tr(&self.language, "All tiers"));
                    for tier in &tiers {
                        ui.selectable_value(&mut self.catalog_tier_filter, tier.clone(), tier);
                    }
                });
            ui.label(tr_format(&self.language, "{} cached candidates", &[self.catalog_entries.len().to_string()]));
        });

        let query = self.catalog_query.to_lowercase();
        let filtered = self.catalog_entries.iter()
            .filter(|item| self.catalog_source_filter == "All sources" || item.source == self.catalog_source_filter)
            .filter(|item| self.catalog_tier_filter == "All tiers" || item.tier == self.catalog_tier_filter)
            .filter(|item| query.is_empty() || item.searchable_text().contains(&query))
            .take(self.catalog_visible_limit)
            .cloned()
            .collect::<Vec<_>>();

        ui.add_space(6.0);
        ui.label(tr_format(&self.language, "Showing {} results (maximum {}).", &[filtered.len().to_string(), self.catalog_visible_limit.to_string()]));
        egui::ScrollArea::vertical().show(ui, |ui| {
            for item in &filtered {
                self.draw_catalog_entry(ui, item, context);
            }
        });
    }

    fn draw_feedback(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading(tr(&self.language, "Player feedback"));
        ui.label(tr(&self.language, "Feedback is stored locally in feedback.sqlite3 and affects recommendations without editing the Geometry Dash save."));
        if !self.feedback_loaded && !self.busy {
            self.start_feedback_list(context.clone());
        }

        ui.horizontal_wrapped(|ui| {
            ui.label(tr(&self.language, "Find by level ID"));
            ui.add(egui::TextEdit::singleline(&mut self.feedback_id).desired_width(120.0));
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Load"))).clicked() {
                self.start_feedback_show(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Refresh list"))).clicked() {
                self.start_feedback_list(context.clone());
            }
        });

        ui.separator();
        ui.heading(tr(&self.language, "Edit record"));
        ui.horizontal_wrapped(|ui| {
            egui::ComboBox::from_label(tr(&self.language, "Status"))
                .selected_text(&self.feedback_status)
                .show_ui(ui, |ui| {
                    for item in ["unchanged", "played", "completed", "clear"] {
                        ui.selectable_value(&mut self.feedback_status, item.to_owned(), tr(&self.language, item));
                    }
                });
            egui::ComboBox::from_label(tr(&self.language, "Difficulty"))
                .selected_text(&self.feedback_difficulty)
                .show_ui(ui, |ui| {
                    for item in ["unchanged", "too-easy", "about-right", "too-hard", "clear"] {
                        ui.selectable_value(&mut self.feedback_difficulty, item.to_owned(), tr(&self.language, item));
                    }
                });
            egui::ComboBox::from_label(tr(&self.language, "Preference"))
                .selected_text(&self.feedback_preference)
                .show_ui(ui, |ui| {
                    for item in ["unchanged", "liked", "disliked", "clear"] {
                        ui.selectable_value(&mut self.feedback_preference, item.to_owned(), tr(&self.language, item));
                    }
                });
        });

        ui.horizontal_wrapped(|ui| {
            ui.checkbox(&mut self.feedback_adjustment_enabled, tr(&self.language, "Set rank adjustment"));
            ui.add_enabled(
                self.feedback_adjustment_enabled,
                egui::Slider::new(&mut self.feedback_adjustment, -25..=25).text(tr(&self.language, "Adjustment"))
            );
        });
        ui.horizontal(|ui| {
            ui.checkbox(&mut self.feedback_note_changed, tr(&self.language, "Update note"));
            ui.checkbox(&mut self.feedback_clear_note, tr(&self.language, "Clear note"));
        });
        ui.add_enabled(
            self.feedback_note_changed && !self.feedback_clear_note,
            egui::TextEdit::multiline(&mut self.feedback_note).desired_rows(2).hint_text(tr(&self.language, "Private note (up to 500 characters)")),
        );

        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Save feedback"))).clicked() {
                self.start_feedback_mutation(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Clear all feedback for this ID"))).clicked() {
                self.start_feedback_clear(context.clone());
            }
        });

        ui.separator();
        ui.heading(tr(&self.language, "Saved records"));
        ui.horizontal(|ui| {
            ui.label(tr(&self.language, "Search feedback"));
            ui.add(egui::TextEdit::singleline(&mut self.feedback_search).desired_width(220.0));
        });
        let query = self.feedback_search.to_lowercase();
        let records = self.feedback_records.clone();
        egui::ScrollArea::vertical().show(ui, |ui| {
            for record in records.iter() {
                let id = record.get("level_id").map(value_text).unwrap_or_default();
                let label = tr_format(&self.language, "ID {} · {} · {} · {}", &[
                    id.clone(),
                    tr(&self.language, record.get("status").and_then(Value::as_str).unwrap_or("—")),
                    tr(&self.language, record.get("difficulty").and_then(Value::as_str).unwrap_or("—")),
                    tr(&self.language, record.get("preference").and_then(Value::as_str).unwrap_or("—"))
                ]);
                if !query.is_empty() && !label.to_lowercase().contains(&query) {
                    continue;
                }
                if ui.selectable_label(self.feedback_id == id, label).clicked() {
                    self.populate_feedback_form(record);
                }
                if let Some(note) = record.get("note").and_then(Value::as_str).filter(|note| !note.is_empty()) {
                    ui.small(format!("Note: {note}"));
                }
            }
        });
    }

    fn draw_practice(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading(tr(&self.language, "Practice history and attempt telemetry"));
        ui.label(tr(&self.language, "Import a local Practice Coach / Geode saved.json export. The source file is read only."));
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Import saved.json…"))).clicked() {
                self.start_telemetry_import(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Refresh summary"))).clicked() {
                self.start_telemetry_summary(context.clone());
            }
            ui.label(tr(&self.language, "Filter level ID"));
            ui.add(egui::TextEdit::singleline(&mut self.telemetry_level_filter).desired_width(110.0));
        });
        if !self.telemetry_loaded && !self.busy {
            self.start_telemetry_summary(context.clone());
        }

        let Some(payload) = self.telemetry.clone() else {
            ui.label(tr(&self.language, "No telemetry summary has been loaded yet."));
            return;
        };
        let summary = payload.get("summary").cloned().unwrap_or(Value::Null);
        egui::Grid::new("telemetry-summary")
            .num_columns(2)
            .spacing([24.0, 8.0])
            .show(ui, |ui| {
                for (title, key) in [
                    ("Levels tracked", "levels"),
                    ("Lifetime attempts", "lifetime_attempts"),
                    ("Retained attempts", "recorded_attempts"),
                    ("Deaths", "deaths"),
                    ("Completions", "completions"),
                    ("Abandoned runs", "abandons"),
                    ("Practice-mode attempts", "practice_attempts"),
                ] {
                    ui.strong(title);
                    ui.label(summary.get(key).map(value_text).unwrap_or_else(|| "0".to_owned()));
                    ui.end_row();
                }
            });

        let consistency = payload.get("consistency").cloned().unwrap_or(Value::Null);
        ui.add_space(12.0);
        ui.heading(tr(&self.language, "Normal-mode repeatability"));
        ui.label(tr_format(&self.language, "{} eligible levels · median {} / 100 · median reach {}%", &[
            consistency.get("eligible_levels").map(value_text).unwrap_or_else(|| "0".to_owned()),
            consistency.get("median_consistency_score").map(value_text).unwrap_or_else(|| "—".to_owned()),
            consistency.get("median_reach_percent").map(value_text).unwrap_or_else(|| "—".to_owned())
        ]));
        ui.small(tr(&self.language, "This describes consistency of recent normal full-run attempts. It is not a skill score or a completion probability."));

        if let Some(goals) = payload.get("training_goals").and_then(Value::as_array) {
            ui.add_space(10.0);
            ui.heading(tr(&self.language, "Cross-level training themes"));
            for goal in goals {
                ui.label(tr_format(&self.language, "{} · {} levels · {} deaths / {} reaches", &[
                    goal.get("label").and_then(Value::as_str).unwrap_or("Theme").to_owned(),
                    goal.get("supporting_levels").map(value_text).unwrap_or_default(),
                    goal.get("deaths").map(value_text).unwrap_or_default(),
                    goal.get("reaches").map(value_text).unwrap_or_default()
                ]));
                if let Some(interp) = goal.get("interpretation").and_then(Value::as_str) {
                    ui.small(interp);
                }
            }
        }

        ui.add_space(12.0);
        ui.heading(tr(&self.language, "Levels"));
        if let Some(levels) = payload.get("levels").and_then(Value::as_array) {
            egui::ScrollArea::vertical().show(ui, |ui| {
                for record in levels {
                    let id = record.get("level_id").map(value_text).unwrap_or_default();
                    let name = record.get("name").and_then(Value::as_str).unwrap_or("Unknown level");
                    ui.collapsing(format!("{name} [{id}]"), |ui| {
                        ui.label(tr_format(&self.language, "{} attempts · {} deaths · {} completions · best {}%", &[
                            record.get("total_attempts").map(value_text).unwrap_or_default(),
                            record.get("deaths").map(value_text).unwrap_or_default(),
                            record.get("normal_completions").map(value_text).unwrap_or_default(),
                            record.get("best_percent").map(value_text).unwrap_or_default()
                        ]));
                        if let Some(hotspots) = record.get("normal_hotspots").and_then(Value::as_array) {
                            for hotspot in hotspots {
                                ui.label(tr_format(&self.language, "Normal hotspot {}–{}%: {} deaths / {} reaches", &[
                                    hotspot.get("start_percent").map(value_text).unwrap_or_default(),
                                    hotspot.get("end_percent").map(value_text).unwrap_or_default(),
                                    hotspot.get("deaths").map(value_text).unwrap_or_default(),
                                    hotspot.get("reached").map(value_text).unwrap_or_default()
                                ]));
                            }
                        }
                    });
                }
            });
        }
    }

    fn draw_data_sync(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading(tr(&self.language, "Catalog synchronization and cache audit"));
        ui.label(tr(&self.language, "All network calls retrieve public level metadata. The player save is read only; completed level IDs are sent only when you explicitly enable that option."));
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Download / update GDDP catalog"))).clicked() {
                self.start_sync_catalog(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Synchronize GDDL"))).clicked() {
                self.start_sync_gddl(context.clone());
            }
        });

        ui.separator();
        ui.heading(tr(&self.language, "GDDL synchronization options"));
        ui.horizontal_wrapped(|ui| {
            ui.label(tr(&self.language, "Max records per run (blank = all pending)"));
            ui.add(egui::TextEdit::singleline(&mut self.sync_limit).desired_width(90.0));
            ui.add(egui::Slider::new(&mut self.sync_max_age_days, 0..=90).text(tr(&self.language, "Cache age (days)")));
        });
        ui.checkbox(&mut self.sync_force, tr(&self.language, "Force refresh all cached entries"));
        ui.checkbox(&mut self.sync_include_completed, tr(&self.language, "Include completed levels from the selected save"));
        ui.checkbox(&mut self.sync_include_discovery, tr(&self.language, "Include public GDDL discovery candidates"));
        ui.horizontal(|ui| {
            ui.add_enabled(
                self.sync_include_discovery,
                egui::Slider::new(&mut self.sync_discovery_limit, 1..=2000).text(tr(&self.language, "Discovery limit"))
            );
            ui.add_enabled(
                self.sync_include_discovery,
                egui::Checkbox::new(&mut self.sync_refresh_discovery, tr(&self.language, "Restart discovery search"))
            );
        });
        if self.sync_include_completed && self.save_path.is_empty() {
            ui.colored_label(egui::Color32::YELLOW, tr(&self.language, "Select a Geometry Dash save file before enabling completed-level synchronization."));
        }
        ui.small(tr(&self.language, "The discovery option performs a public search; it does not read or upload your save file."));

        ui.separator();
        ui.heading(tr(&self.language, "Cache verification"));
        ui.horizontal(|ui| {
            ui.add(egui::Slider::new(&mut self.verify_max_age_days, 0..=90).text(tr(&self.language, "Freshness threshold (days)")));
            if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Run verify-cache"))).clicked() {
                self.start_verify_cache(context.clone());
            }
        });

        if let Some(audit) = self.audit.clone() {
            ui.add_space(8.0);
            ui.heading(tr(&self.language, "Latest cache audit"));
            if let Some(gddp) = audit.get("gddp") {
                egui::Grid::new("audit-gddp")
                    .num_columns(2)
                    .spacing([20.0, 7.0])
                    .show(ui, |ui| {
                        for (label, key) in [
                            ("Unique GDDP IDs", "total_unique"),
                            ("Fresh records", "fresh"),
                            ("Rated records", "rated"),
                            ("Records with tags", "tagged"),
                            ("Missing", "missing"),
                            ("Stale", "stale"),
                            ("Explicit GDDL 404s", "not_found"),
                        ] {
                            ui.strong(tr(&self.language, label));
                            ui.label(gddp.get(key).map(value_text).unwrap_or_default());
                            ui.end_row();
                        }
                    });
            }
            if let Some(lanes) = audit.get("lanes").and_then(Value::as_object) {
                for (lane, data) in lanes {
                    let cache = data.get("cache").cloned().unwrap_or(Value::Null);
                    ui.label(format!(
                        "{}: {} fresh / {} eligible · {} personalized recommendations",
                        lane.to_uppercase(),
                        cache.get("fresh").map(value_text).unwrap_or_default(),
                        data.get("eligible_gddp_candidates").map(value_text).unwrap_or_default(),
                        data.get("personalized_recommendations").map(value_text).unwrap_or_default()
                    ));
                }
            }
        }
    }

    fn diagnostics_text(&self) -> String {
        let mut output = format!(
            "GD Next diagnostics\nVersion: {}\nOS: {}\nArchitecture: {}\nDebug logging: {}\nData directory: <local-data>\n",
            env!("CARGO_PKG_VERSION"),
            std::env::consts::OS,
            std::env::consts::ARCH,
            self.debug_logging
        );
        if !self.last_error.is_empty() {
            output.push_str("\nLast error:\n");
            output.push_str(&sanitize_line(&self.last_error, &self.save_path, &self.data_dir));
            output.push('\n');
        }

        let log_path = debug_log_path(&self.data_dir);
        if let Ok(raw) = fs::read_to_string(log_path) {
            let tail = raw.lines().rev().take(150).collect::<Vec<_>>();
            output.push_str("\nRecent debug log (last 150 lines):\n");
            for line in tail.into_iter().rev() {
                output.push_str(&sanitize_line(line, &self.save_path, &self.data_dir));
                output.push('\n');
            }
        }
        output.push_str("\nPrivate save contents, player profile JSON, feedback notes and telemetry databases are not included.\n");
        output
    }

    fn start_update_check(&mut self, context: egui::Context) {
        if self.update_busy {
            return;
        }

        self.update_busy = true;
        self.update_info = None;
        self.update_status = tr(&self.language, "Checking for updates…");
        record_update_check(&self.data_dir);

        let (sender, receiver) = mpsc::channel();
        self.update_receiver = Some(receiver);
        thread::spawn(move || {
            let result = check_latest_release();
            let _ = sender.send(UpdateEvent::Checked(result));
            context.request_repaint();
        });
    }

    fn start_update_download(&mut self, context: egui::Context) {
        if self.update_busy || self.busy {
            return;
        }
        let Some(info) = self.update_info.clone() else {
            return;
        };

        self.update_busy = true;
        self.update_status = tr(&self.language, "Downloading and verifying the update…");
        let data_dir = self.data_dir.clone();
        let (sender, receiver) = mpsc::channel();
        self.update_receiver = Some(receiver);
        thread::spawn(move || {
            let result = download_verified_update(&info, &data_dir);
            let _ = sender.send(UpdateEvent::Downloaded(result));
            context.request_repaint();
        });
    }

    fn poll_update_worker(&mut self, context: &egui::Context) {
        let mut events = Vec::new();
        let mut disconnected = false;
        if let Some(receiver) = &self.update_receiver {
            loop {
                match receiver.try_recv() {
                    Ok(event) => events.push(event),
                    Err(TryRecvError::Empty) => break,
                    Err(TryRecvError::Disconnected) => {
                        disconnected = true;
                        break;
                    }
                }
            }
        }

        if disconnected || !events.is_empty() {
            self.update_receiver = None;
        }
        if disconnected && events.is_empty() {
            self.update_busy = false;
            self.update_status = tr(&self.language, "The update task stopped unexpectedly.");
        }

        for event in events {
            match event {
                UpdateEvent::Checked(Ok(Some(info))) => {
                    self.update_busy = false;
                    self.update_status = tr(&self.language, "A new version is available: {}")
                        .replace("{}", &info.version);
                    self.update_info = Some(info);
                }
                UpdateEvent::Checked(Ok(None)) => {
                    self.update_busy = false;
                    self.update_info = None;
                    self.update_status = tr(&self.language, "You're using the latest version.");
                }
                UpdateEvent::Checked(Err(error)) => {
                    self.update_busy = false;
                    self.update_info = None;
                    self.update_status = tr(&self.language, "Could not check for updates: {}")
                        .replace("{}", &error);
                    self.log_debug(&format!("Update check failed: {error}"));
                }
                UpdateEvent::Downloaded(Ok(package)) => {
                    self.update_busy = false;
                    self.update_status = tr(&self.language, "Update verified. Starting the installer…");
                    self.log_debug(&format!(
                        "Verified update package: {}",
                        package.file_name().and_then(|name| name.to_str()).unwrap_or("update package")
                    ));
                    match launch_update_installer(&package) {
                        Ok(()) => {
                            self.update_status = tr(&self.language, "Installer started. GD Next will close.");
                            std::process::exit(0);
                        }
                        Err(error) => {
                            self.update_status = tr(&self.language, "Could not start automatic installation: {}")
                                .replace("{}", &error);
                            self.last_error = self.update_status.clone();
                        }
                    }
                }
                UpdateEvent::Downloaded(Err(error)) => {
                    self.update_busy = false;
                    self.update_status = tr(&self.language, "Update download failed: {}").replace("{}", &error);
                    self.last_error = self.update_status.clone();
                    self.log_debug(&format!("Update download failed: {error}"));
                }
            }
        }

        if self.update_busy {
            context.request_repaint_after(Duration::from_millis(160));
        }
    }

    fn draw_settings(&mut self, ui: &mut egui::Ui) {
        ui.heading(tr(&self.language, "Settings"));
        ui.heading(tr(&self.language, "General"));
        ui.horizontal(|ui| {
            ui.label(tr(&self.language, "Recommendation list size"));
            ui.add(egui::Slider::new(&mut self.limit, 1..=20));
            if ui.button(tr(&self.language, "Save settings")).clicked() {
                self.save_settings();
            }
        });
        ui.separator();
        ui.heading(tr(&self.language, "Appearance & language"));
        ui.label(tr(&self.language, "Choose how GD Next looks and which language it uses. Changes are applied immediately."));
        let previous_language = self.language.clone();
        let previous_theme = self.theme.clone();
        let previous_accent = self.accent.clone();
        let previous_compact = self.compact_layout;
        let locale_en = tr(&self.language, "English");
        let locale_ru = tr(&self.language, "Русский");
        let locale_es = tr(&self.language, "Spanish");
        let locale_fr = tr(&self.language, "French");
        let locale_de = tr(&self.language, "German");
        let locale_ja = tr(&self.language, "Japanese");
        let locale_ko = tr(&self.language, "Korean");
        let locale_pl = tr(&self.language, "Polish");
        let selected_language = match self.language.as_str() {
            "ru" => locale_ru.clone(), "es" => locale_es.clone(), "fr" => locale_fr.clone(),
            "de" => locale_de.clone(), "ja" => locale_ja.clone(), "ko" => locale_ko.clone(),
            "pl" => locale_pl.clone(), _ => locale_en.clone(),
        };
        egui::ComboBox::from_label(tr(&self.language, "Language"))
            .selected_text(selected_language)
            .show_ui(ui, |ui| {
                ui.selectable_value(&mut self.language, "en".to_owned(), locale_en);
                ui.selectable_value(&mut self.language, "ru".to_owned(), locale_ru);
                ui.selectable_value(&mut self.language, "es".to_owned(), locale_es);
                ui.selectable_value(&mut self.language, "fr".to_owned(), locale_fr);
                ui.selectable_value(&mut self.language, "de".to_owned(), locale_de);
                ui.selectable_value(&mut self.language, "ja".to_owned(), locale_ja);
                ui.selectable_value(&mut self.language, "ko".to_owned(), locale_ko);
                ui.selectable_value(&mut self.language, "pl".to_owned(), locale_pl);
            });
        let dark_label = tr(&self.language, "Dark");
        let light_label = tr(&self.language, "Light");
        egui::ComboBox::from_label(tr(&self.language, "Theme"))
            .selected_text(if self.theme == "light" { light_label.clone() } else { dark_label.clone() })
            .show_ui(ui, |ui| {
                ui.selectable_value(&mut self.theme, "dark".to_owned(), dark_label);
                ui.selectable_value(&mut self.theme, "light".to_owned(), light_label);
            });
        let accent_options = [
            ("blue", tr(&self.language, "Blue")),
            ("purple", tr(&self.language, "Purple")),
            ("green", tr(&self.language, "Green")),
            ("orange", tr(&self.language, "Orange")),
            ("rose", tr(&self.language, "Rose")),
        ];
        egui::ComboBox::from_label(tr(&self.language, "Accent color"))
            .selected_text(accent_options.iter().find(|(value, _)| *value == self.accent.as_str()).map(|(_, label)| label.clone()).unwrap_or_else(|| tr(&self.language, "Blue")))
            .show_ui(ui, |ui| {
                for (value, label) in accent_options {
                    ui.selectable_value(&mut self.accent, value.to_owned(), label);
                }
            });
        ui.checkbox(&mut self.compact_layout, tr(&self.language, "Use compact layout"));
        if previous_language != self.language || previous_theme != self.theme || previous_accent != self.accent || previous_compact != self.compact_layout {
            self.save_settings();
        }
        ui.separator();
        ui.label(tr_format(&self.language, "Selected Geometry Dash save: {}", &[if self.save_path.is_empty() { tr(&self.language, "not selected") } else { self.save_path.clone() }]));
        ui.label(tr_format(&self.language, "Local data directory: {}", &[self.data_dir.display().to_string()]));
        ui.horizontal_wrapped(|ui| {
            if ui.button(tr(&self.language, "Choose save file…")).clicked() {
                self.choose_save(ui.ctx().clone());
            }
            if ui.button(tr(&self.language, "Open data folder")).clicked() {
                if let Err(error) = open_path(&self.data_dir) {
                    self.last_error = error.clone();
                    self.set_status(error);
                }
            }
        });

        ui.separator();
        ui.heading(tr(&self.language, "Software updates"));
        ui.label(tr_format(&self.language, "Installed version: {}", &[env!("CARGO_PKG_VERSION").to_owned()]));
        ui.label(&self.update_status);
        ui.hyperlink_to(tr(&self.language, "Browse all releases"), "https://github.com/D1spell-tech/gd-next/releases/latest");
        ui.small(tr(&self.language, "Automatic update checks run once every 24 hours."));
        ui.small(tr(&self.language, "Only stable GitHub releases are offered."));
        ui.small(tr(&self.language, "Update packages are checked against the SHA-256 digest published by GitHub Releases."));
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(!self.update_busy, egui::Button::new(tr(&self.language, "Check for updates"))).clicked() {
                self.start_update_check(ui.ctx().clone());
            }
            if let Some(info) = self.update_info.clone() {
                if ui.add_enabled(!self.update_busy && !self.busy, egui::Button::new(tr(&self.language, "Download and install"))).clicked() {
                    self.start_update_download(ui.ctx().clone());
                }
                ui.hyperlink_to(tr(&self.language, "Release notes"), info.release_url);
            }
            if self.update_busy {
                ui.spinner();
            }
        });
        ui.separator();
        ui.heading(tr(&self.language, "Debug and diagnostics"));
        let old_debug = self.debug_logging;
        ui.checkbox(&mut self.debug_logging, tr(&self.language, "Enable debug logging"));
        if old_debug != self.debug_logging {
            self.save_settings();
            self.log_debug(if self.debug_logging {
                "Debug logging enabled."
            } else {
                "Debug logging disabled."
            });
        }
        let log_path = debug_log_path(&self.data_dir);
        ui.small(tr_format(&self.language, "Log file: {}", &[log_path.display().to_string()]));
        ui.horizontal_wrapped(|ui| {
            if ui.button(tr(&self.language, "Open log")).clicked() {
                let target = if log_path.is_file() {
                    log_path.clone()
                } else {
                    log_path.parent().unwrap_or(&self.data_dir).to_path_buf()
                };
                if let Err(error) = open_path(&target) {
                    self.last_error = error.clone();
                    self.set_status(error);
                }
            }
            if ui.button(tr(&self.language, "Copy diagnostics")).clicked() {
                ui.ctx().copy_text(self.diagnostics_text());
                self.set_status(tr(&self.language, "Diagnostic summary copied to clipboard. Review it before sharing."));
            }
            if ui.button(tr(&self.language, "Export diagnostics…")).clicked() {
                if let Some(path) = FileDialog::new()
                    .set_file_name("gd-next-diagnostics.txt")
                    .save_file()
                {
                    match fs::write(path, self.diagnostics_text()) {
                        Ok(()) => self.set_status(tr(&self.language, "Sanitized diagnostic report exported.")),
                        Err(error) => {
                            let message = format!("Could not export diagnostics: {error}");
                            self.last_error = message.clone();
                            self.set_status(message);
                        }
                    }
                }
            }
            if ui.button(tr(&self.language, "Clear log")).clicked() {
                let result = fs::remove_file(&log_path);
                match result {
                    Ok(()) => self.set_status(tr(&self.language, "Debug log cleared.")),
                    Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                        self.set_status(tr(&self.language, "No debug log exists yet."))
                    }
                    Err(error) => {
                        let message = format!("Could not clear debug log: {error}");
                        self.last_error = message.clone();
                        self.set_status(message);
                    }
                }
            }
        });

        ui.label(tr(&self.language, "Diagnostics include app version, platform, task results and recent sanitized log lines. They do not include the save file, player profile, feedback notes or telemetry databases."));
        if !self.last_error.is_empty() {
            ui.separator();
            ui.colored_label(egui::Color32::LIGHT_RED, tr(&self.language, "Last error"));
            ui.label(&self.last_error);
        }
        ui.separator();
        ui.heading(tr(&self.language, "About"));
        ui.label(format!("GD Next {}", env!("CARGO_PKG_VERSION")));
        ui.hyperlink_to(tr(&self.language, "Source code"), "https://github.com/D1spell-tech/gd-next");
        ui.hyperlink_to(tr(&self.language, "Geode companion mod source"), "https://github.com/D1spell-tech/gd-next/tree/main/geode-companion");
        ui.label(tr(&self.language, "GNU GPL-3.0-only"));
    }
}

fn value_text(value: &Value) -> String {
    if let Some(text) = value.as_str() {
        text.to_owned()
    } else if let Some(number) = value.as_f64() {
        if number.fract() == 0.0 {
            format!("{number:.0}")
        } else {
            format!("{number:.1}")
        }
    } else {
        value.to_string()
    }
}

impl eframe::App for GdNextApp {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let context = ui.ctx().clone();
        self.apply_customization(&context);
        self.poll_worker(&context);
        self.poll_update_worker(&context);

        egui::Panel::top("header").show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.heading(tr(&self.language, "GD Next"));
                ui.separator();
                ui.label(tr(&self.language, "Local-first Geometry Dash progression"));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.add_enabled(!self.busy, egui::Button::new(tr(&self.language, "Analyze"))).clicked() {
                        self.start_analysis(context.clone());
                    }
                    if self.busy {
                        ui.spinner();
                        ui.label(tr(&self.language, "Working…"));
                    }
                });
            });
        });

        egui::Panel::bottom("status").show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.label(&self.status);
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(format!("v{}", env!("CARGO_PKG_VERSION")));
                });
            });
        });

        egui::Panel::left("navigation")
            .resizable(false)
            .exact_size(190.0)
            .show(ui, |ui| {
                ui.add_space(8.0);
                for (page, label) in [
                    (Page::Overview, tr(&self.language, "Overview")),
                    (Page::Recommendations, tr(&self.language, "Recommendations")),
                    (Page::Catalog, tr(&self.language, "Level catalog")),
                    (Page::Feedback, tr(&self.language, "Feedback")),
                    (Page::Practice, tr(&self.language, "Practice history")),
                    (Page::DataSync, tr(&self.language, "Data & synchronization")),
                    (Page::Settings, tr(&self.language, "Settings / Debug")),
                ] {
                    if ui.selectable_label(self.page == page, label).clicked() {
                        self.page = page;
                    }
                }
                ui.with_layout(egui::Layout::bottom_up(egui::Align::Min), |ui| {
                    ui.separator();
                    ui.hyperlink_to(tr(&self.language, "Source code"), "https://github.com/D1spell-tech/gd-next");
                    if self.debug_logging {
                        ui.small(tr(&self.language, "Debug logging enabled"));
                    }
                });
            });

        egui::CentralPanel::default().show(ui, |ui| match self.page {
            Page::Overview => self.draw_overview(ui, &context),
            Page::Recommendations => self.draw_recommendations(ui, &context),
            Page::Catalog => self.draw_catalog(ui, &context),
            Page::Feedback => self.draw_feedback(ui, &context),
            Page::Practice => self.draw_practice(ui, &context),
            Page::DataSync => self.draw_data_sync(ui, &context),
            Page::Settings => self.draw_settings(ui),
        });
    }
}

#[cfg(test)]
mod update_version_tests {
    use super::parse_release_version;

    #[test]
    fn parses_stable_release_tags() {
        assert_eq!(parse_release_version("v0.8.1").unwrap(), [0, 8, 1]);
        assert_eq!(parse_release_version("1.12.3").unwrap(), [1, 12, 3]);
    }

    #[test]
    fn compares_release_components_numerically() {
        assert!(parse_release_version("v0.10.0").unwrap() > parse_release_version("v0.9.9").unwrap());
        assert!(parse_release_version("v1.0.0").unwrap() > parse_release_version("v0.99.99").unwrap());
    }

    #[test]
    fn rejects_non_stable_or_malformed_versions() {
        assert!(parse_release_version("v0.8").is_err());
        assert!(parse_release_version("v0.8.1-rc.1").is_err());
        assert!(parse_release_version("latest").is_err());
    }
}

fn main() -> eframe::Result {
    let launch = parse_args();
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1220.0, 820.0])
            .with_min_inner_size([900.0, 640.0]),
        ..Default::default()
    };
    eframe::run_native(
        "GD Next",
        options,
        Box::new(move |context| Ok(Box::new(GdNextApp::new(context, launch)))),
    )
}
