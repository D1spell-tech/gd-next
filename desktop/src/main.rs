#![forbid(unsafe_code)]
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use eframe::egui;
use rfd::FileDialog;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc::{self, Receiver, Sender, TryRecvError};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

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
) -> Result<(), String> {
    fs::create_dir_all(data_dir)
        .map_err(|error| format!("Could not create the local data directory: {error}"))?;
    let value = json!({
        "save_path": save_path,
        "limit": limit,
        "debug_logging": debug_logging,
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

struct GdNextApp {
    page: Page,
    save_path: String,
    data_dir: PathBuf,
    limit: usize,
    debug_logging: bool,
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

        let mut app = Self {
            page: Page::Overview,
            save_path,
            data_dir,
            limit,
            debug_logging,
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
            status: "Select a Geometry Dash save file to inspect your profile.".to_owned(),
            last_error: String::new(),
            activity: VecDeque::new(),
            busy: false,
            worker: None,
        };

        app.catalog_entries = load_catalog_entries(&app.data_dir);
        if !app.save_path.trim().is_empty() {
            app.start_analysis(context.egui_ctx.clone());
        }
        app
    }

    fn save_settings(&mut self) {
        if let Err(error) = write_ui_settings(
            &self.data_dir,
            &self.save_path,
            self.limit,
            self.debug_logging,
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

    fn start_command(
        &mut self,
        kind: TaskKind,
        args: Vec<String>,
        status: &str,
        context: egui::Context,
    ) {
        if self.busy {
            self.set_status("Another task is already running.".to_owned());
            return;
        }
        self.busy = true;
        self.set_status(status.to_owned());
        self.log_debug(&format!("START {}.", kind.label()));
        let (sender, receiver) = mpsc::channel();
        self.worker = Some(receiver);
        run_core_async(args, kind, sender);
        context.request_repaint();
    }

    fn start_analysis(&mut self, context: egui::Context) {
        if self.save_path.trim().is_empty() {
            self.set_status("Choose a Geometry Dash CCGameManager.dat file first.".to_owned());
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
            "Analyzing the local player profile…",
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
            "Auditing GDDP/GDDL cache coverage…",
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
            "Downloading the public GDDP catalog…",
            context,
        );
    }

    fn start_sync_gddl(&mut self, context: egui::Context) {
        if self.sync_include_completed && self.save_path.trim().is_empty() {
            self.set_status("Select a save file before synchronizing completed levels.".to_owned());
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
            "Synchronizing GDDL ratings and skill tags…",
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
            "Loading local feedback records…",
            context,
        );
    }

    fn start_feedback_show(&mut self, context: egui::Context) {
        let Ok(level_id) = self.feedback_id.trim().parse::<i64>() else {
            self.set_status("Enter a positive numeric level ID first.".to_owned());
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
            self.set_status("Enter a positive numeric level ID first.".to_owned());
            return;
        };
        if level_id <= 0 {
            self.set_status("Level ID must be positive.".to_owned());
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
            self.set_status("Choose at least one feedback field to update.".to_owned());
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
            self.set_status("Enter a positive numeric level ID first.".to_owned());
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
                "Importing local attempt history…",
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
            "Reading local attempt history and training patterns…",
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
                                self.set_status("Profile analysis completed.".to_owned());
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
                                self.set_status("Cache verification completed.".to_owned());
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
                            "GDDP catalog downloaded and cached.".to_owned()
                        } else {
                            format!("GDDP catalog sync finished. {}", output.stderr.trim())
                        });
                    }
                    TaskKind::SyncGddl => {
                        self.catalog_entries = load_catalog_entries(&self.data_dir);
                        self.set_status("GDDL ratings and skill tags synchronized.".to_owned());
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
                                self.set_status(format!(
                                    "Loaded {} local feedback records.",
                                    self.feedback_records.len()
                                ));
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
                                    self.set_status("Loaded the saved feedback for this level.".to_owned());
                                } else {
                                    self.set_status("No feedback is stored for this level yet.".to_owned());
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
                        self.set_status("Feedback updated locally.".to_owned());
                        self.start_feedback_list(context.clone());
                    }
                    TaskKind::TelemetryImport => {
                        self.telemetry_loaded = false;
                        self.set_status("Attempt history imported into the local database.".to_owned());
                        self.start_telemetry_summary(context.clone());
                    }
                    TaskKind::TelemetrySummary => {
                        match serde_json::from_str::<Value>(&output.stdout) {
                            Ok(payload) => {
                                self.telemetry = Some(payload);
                                self.telemetry_loaded = true;
                                self.set_status("Practice telemetry summary refreshed.".to_owned());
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
        ui.heading("Player overview");
        ui.label("Your save is read locally. Public level metadata is cached separately.");
        ui.add_space(8.0);

        ui.horizontal(|ui| {
            if ui.button("Choose save file…").clicked() {
                self.choose_save(context.clone());
            }
            if ui.add_enabled(!self.busy && !self.save_path.is_empty(), egui::Button::new("Analyze profile")).clicked() {
                self.start_analysis(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new("Verify cache")).clicked() {
                self.start_verify_cache(context.clone());
            }
        });
        if !self.save_path.is_empty() {
            ui.small(format!("Save file: {}", self.save_path));
        }

        ui.add_space(14.0);
        let Some(report) = self.report.clone() else {
            ui.label("No profile report is loaded yet. Choose your Geometry Dash CCGameManager.dat file.");
            return;
        };

        let player = report
            .get("player_name")
            .and_then(Value::as_str)
            .filter(|value| !value.is_empty())
            .unwrap_or("Player");
        ui.heading(format!("Welcome, {player}"));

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
                    ui.strong(title);
                    ui.label(value);
                    ui.end_row();
                }
            });

        ui.add_space(14.0);
        ui.heading("Current recommendation model");
        ui.label(
            report
                .get("method")
                .and_then(Value::as_str)
                .unwrap_or("No recommendation method details are available.")
        );
        ui.horizontal_wrapped(|ui| {
            if ui.button("Open recommendations").clicked() {
                self.page = Page::Recommendations;
            }
            if ui.button("Browse level catalog").clicked() {
                self.page = Page::Catalog;
            }
            if ui.button("View cache audit").clicked() {
                self.page = Page::DataSync;
            }
        });

        if let Some(goals) = report.get("telemetry_training_goals").and_then(Value::as_array) {
            if !goals.is_empty() {
                ui.add_space(10.0);
                ui.heading("Practice themes");
                for goal in goals.iter().take(3) {
                    ui.label(format!(
                        "{} · {} supporting levels",
                        goal.get("label").and_then(Value::as_str).unwrap_or("Training theme"),
                        goal.get("supporting_levels").map(value_text).unwrap_or_default()
                    ));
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
            ui.label(format!("Tier: {tier} · Match confidence: {confidence}"));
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
                    ui.small(format!("Skill tags: {labels}"));
                }
            }

            ui.horizontal_wrapped(|ui| {
                if ui.button("Copy ID").clicked() {
                    ui.ctx().copy_text(id.to_string());
                }
                ui.hyperlink_to("Open GDDL", format!("https://gdladder.com/level/{id}"));
                if ui.add_enabled(!self.busy, egui::Button::new("Played")).clicked() {
                    self.quick_feedback(id, "--status", "played", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new("Completed")).clicked() {
                    self.quick_feedback(id, "--status", "completed", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new("Like")).clicked() {
                    self.quick_feedback(id, "--preference", "liked", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new("Dislike")).clicked() {
                    self.quick_feedback(id, "--preference", "disliked", context.clone());
                }
            });
        });
    }

    fn draw_recommendations(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading("Recommended next levels");
        let Some(report) = self.report.clone() else {
            ui.label("Analyze a save file first.");
            return;
        };

        ui.horizontal_wrapped(|ui| {
            for lane in ["All", "Finish First", "Comfort", "Stretch", "Reach"] {
                if ui.selectable_label(self.recommendation_lane == lane, lane).clicked() {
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
                ui.heading(title);
                let items = recommendations
                    .get(key)
                    .and_then(Value::as_array)
                    .cloned()
                    .unwrap_or_default();
                if items.is_empty() {
                    ui.label("No candidate levels are available in this lane yet.");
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
                        ui.label("Not rated");
                    }
                    ui.label(format!("ID {}", item.id));
                });
            });
            ui.small(format!("{} · {} · {}", item.source, item.tier, if item.available { "Available" } else { "Not found on GDDL" }));
            if !item.tags.is_empty() {
                ui.small(format!("Tags: {}", item.tags.join(", ")));
            }
            ui.horizontal_wrapped(|ui| {
                if ui.button("Copy ID").clicked() {
                    ui.ctx().copy_text(item.id.to_string());
                }
                ui.hyperlink_to("GDDL page", format!("https://gdladder.com/level/{}", item.id));
                if ui.add_enabled(!self.busy, egui::Button::new("Mark played")).clicked() {
                    self.quick_feedback(item.id, "--status", "played", context.clone());
                }
                if ui.add_enabled(!self.busy, egui::Button::new("Mark completed")).clicked() {
                    self.quick_feedback(item.id, "--status", "completed", context.clone());
                }
            });
        });
    }

    fn draw_catalog(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading("Local level catalog");
        ui.label("Searches the synchronized GDDP/GDDL cache. This page does not make network requests by itself.");
        ui.horizontal(|ui| {
            ui.label("Search");
            ui.add(egui::TextEdit::singleline(&mut self.catalog_query).desired_width(240.0));
            if ui.button("Reload cache").clicked() {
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
            egui::ComboBox::from_label("Source")
                .selected_text(&self.catalog_source_filter)
                .show_ui(ui, |ui| {
                    for choice in ["All sources", "GDDP", "Discovery"] {
                        ui.selectable_value(&mut self.catalog_source_filter, choice.to_owned(), choice);
                    }
                });
            egui::ComboBox::from_label("Tier")
                .selected_text(&self.catalog_tier_filter)
                .show_ui(ui, |ui| {
                    ui.selectable_value(&mut self.catalog_tier_filter, "All tiers".to_owned(), "All tiers");
                    for tier in &tiers {
                        ui.selectable_value(&mut self.catalog_tier_filter, tier.clone(), tier);
                    }
                });
            ui.label(format!("{} cached candidates", self.catalog_entries.len()));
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
        ui.label(format!("Showing {} results (maximum {}).", filtered.len(), self.catalog_visible_limit));
        egui::ScrollArea::vertical().show(ui, |ui| {
            for item in &filtered {
                self.draw_catalog_entry(ui, item, context);
            }
        });
    }

    fn draw_feedback(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading("Player feedback");
        ui.label("Feedback is stored locally in feedback.sqlite3 and affects recommendations without editing the Geometry Dash save.");
        if !self.feedback_loaded && !self.busy {
            self.start_feedback_list(context.clone());
        }

        ui.horizontal_wrapped(|ui| {
            ui.label("Find by level ID");
            ui.add(egui::TextEdit::singleline(&mut self.feedback_id).desired_width(120.0));
            if ui.add_enabled(!self.busy, egui::Button::new("Load")).clicked() {
                self.start_feedback_show(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new("Refresh list")).clicked() {
                self.start_feedback_list(context.clone());
            }
        });

        ui.separator();
        ui.heading("Edit record");
        ui.horizontal_wrapped(|ui| {
            egui::ComboBox::from_label("Status")
                .selected_text(&self.feedback_status)
                .show_ui(ui, |ui| {
                    for item in ["unchanged", "played", "completed", "clear"] {
                        ui.selectable_value(&mut self.feedback_status, item.to_owned(), item);
                    }
                });
            egui::ComboBox::from_label("Difficulty")
                .selected_text(&self.feedback_difficulty)
                .show_ui(ui, |ui| {
                    for item in ["unchanged", "too-easy", "about-right", "too-hard", "clear"] {
                        ui.selectable_value(&mut self.feedback_difficulty, item.to_owned(), item);
                    }
                });
            egui::ComboBox::from_label("Preference")
                .selected_text(&self.feedback_preference)
                .show_ui(ui, |ui| {
                    for item in ["unchanged", "liked", "disliked", "clear"] {
                        ui.selectable_value(&mut self.feedback_preference, item.to_owned(), item);
                    }
                });
        });

        ui.horizontal_wrapped(|ui| {
            ui.checkbox(&mut self.feedback_adjustment_enabled, "Set rank adjustment");
            ui.add_enabled(
                self.feedback_adjustment_enabled,
                egui::Slider::new(&mut self.feedback_adjustment, -25..=25).text("Adjustment")
            );
        });
        ui.horizontal(|ui| {
            ui.checkbox(&mut self.feedback_note_changed, "Update note");
            ui.checkbox(&mut self.feedback_clear_note, "Clear note");
        });
        ui.add_enabled(
            self.feedback_note_changed && !self.feedback_clear_note,
            egui::TextEdit::multiline(&mut self.feedback_note).desired_rows(2).hint_text("Private note (up to 500 characters)"),
        );

        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(!self.busy, egui::Button::new("Save feedback")).clicked() {
                self.start_feedback_mutation(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new("Clear all feedback for this ID")).clicked() {
                self.start_feedback_clear(context.clone());
            }
        });

        ui.separator();
        ui.heading("Saved records");
        ui.horizontal(|ui| {
            ui.label("Search feedback");
            ui.add(egui::TextEdit::singleline(&mut self.feedback_search).desired_width(220.0));
        });
        let query = self.feedback_search.to_lowercase();
        let records = self.feedback_records.clone();
        egui::ScrollArea::vertical().show(ui, |ui| {
            for record in records.iter() {
                let id = record.get("level_id").map(value_text).unwrap_or_default();
                let label = format!(
                    "ID {} · {} · {} · {}",
                    id,
                    record.get("status").and_then(Value::as_str).unwrap_or("—"),
                    record.get("difficulty").and_then(Value::as_str).unwrap_or("—"),
                    record.get("preference").and_then(Value::as_str).unwrap_or("—")
                );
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
        ui.heading("Practice history and attempt telemetry");
        ui.label("Import a local Practice Coach / Geode saved.json export. The source file is read only.");
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(!self.busy, egui::Button::new("Import saved.json…")).clicked() {
                self.start_telemetry_import(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new("Refresh summary")).clicked() {
                self.start_telemetry_summary(context.clone());
            }
            ui.label("Filter level ID");
            ui.add(egui::TextEdit::singleline(&mut self.telemetry_level_filter).desired_width(110.0));
        });
        if !self.telemetry_loaded && !self.busy {
            self.start_telemetry_summary(context.clone());
        }

        let Some(payload) = self.telemetry.clone() else {
            ui.label("No telemetry summary has been loaded yet.");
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
        ui.heading("Normal-mode repeatability");
        ui.label(format!(
            "{} eligible levels · median {} / 100 · median reach {}%",
            consistency.get("eligible_levels").map(value_text).unwrap_or_else(|| "0".to_owned()),
            consistency.get("median_consistency_score").map(value_text).unwrap_or_else(|| "—".to_owned()),
            consistency.get("median_reach_percent").map(value_text).unwrap_or_else(|| "—".to_owned())
        ));
        ui.small("This describes consistency of recent normal full-run attempts. It is not a skill score or a completion probability.");

        if let Some(goals) = payload.get("training_goals").and_then(Value::as_array) {
            ui.add_space(10.0);
            ui.heading("Cross-level training themes");
            for goal in goals {
                ui.label(format!(
                    "{} · {} levels · {} deaths / {} reaches",
                    goal.get("label").and_then(Value::as_str).unwrap_or("Theme"),
                    goal.get("supporting_levels").map(value_text).unwrap_or_default(),
                    goal.get("deaths").map(value_text).unwrap_or_default(),
                    goal.get("reaches").map(value_text).unwrap_or_default()
                ));
                if let Some(interp) = goal.get("interpretation").and_then(Value::as_str) {
                    ui.small(interp);
                }
            }
        }

        ui.add_space(12.0);
        ui.heading("Levels");
        if let Some(levels) = payload.get("levels").and_then(Value::as_array) {
            egui::ScrollArea::vertical().show(ui, |ui| {
                for record in levels {
                    let id = record.get("level_id").map(value_text).unwrap_or_default();
                    let name = record.get("name").and_then(Value::as_str).unwrap_or("Unknown level");
                    ui.collapsing(format!("{name} [{id}]"), |ui| {
                        ui.label(format!(
                            "{} attempts · {} deaths · {} completions · best {}%",
                            record.get("total_attempts").map(value_text).unwrap_or_default(),
                            record.get("deaths").map(value_text).unwrap_or_default(),
                            record.get("normal_completions").map(value_text).unwrap_or_default(),
                            record.get("best_percent").map(value_text).unwrap_or_default()
                        ));
                        if let Some(hotspots) = record.get("normal_hotspots").and_then(Value::as_array) {
                            for hotspot in hotspots {
                                ui.label(format!(
                                    "Normal hotspot {}–{}%: {} deaths / {} reaches",
                                    hotspot.get("start_percent").map(value_text).unwrap_or_default(),
                                    hotspot.get("end_percent").map(value_text).unwrap_or_default(),
                                    hotspot.get("deaths").map(value_text).unwrap_or_default(),
                                    hotspot.get("reached").map(value_text).unwrap_or_default()
                                ));
                            }
                        }
                    });
                }
            });
        }
    }

    fn draw_data_sync(&mut self, ui: &mut egui::Ui, context: &egui::Context) {
        ui.heading("Catalog synchronization and cache audit");
        ui.label("All network calls retrieve public level metadata. The player save is read only; completed level IDs are sent only when you explicitly enable that option.");
        ui.horizontal_wrapped(|ui| {
            if ui.add_enabled(!self.busy, egui::Button::new("Download / update GDDP catalog")).clicked() {
                self.start_sync_catalog(context.clone());
            }
            if ui.add_enabled(!self.busy, egui::Button::new("Synchronize GDDL")).clicked() {
                self.start_sync_gddl(context.clone());
            }
        });

        ui.separator();
        ui.heading("GDDL synchronization options");
        ui.horizontal_wrapped(|ui| {
            ui.label("Max records per run (blank = all pending)");
            ui.add(egui::TextEdit::singleline(&mut self.sync_limit).desired_width(90.0));
            ui.add(egui::Slider::new(&mut self.sync_max_age_days, 0..=90).text("Cache age (days)"));
        });
        ui.checkbox(&mut self.sync_force, "Force refresh all cached entries");
        ui.checkbox(&mut self.sync_include_completed, "Include completed levels from the selected save");
        ui.checkbox(&mut self.sync_include_discovery, "Include public GDDL discovery candidates");
        ui.horizontal(|ui| {
            ui.add_enabled(
                self.sync_include_discovery,
                egui::Slider::new(&mut self.sync_discovery_limit, 1..=2000).text("Discovery limit")
            );
            ui.add_enabled(
                self.sync_include_discovery,
                egui::Checkbox::new(&mut self.sync_refresh_discovery, "Restart discovery search")
            );
        });
        if self.sync_include_completed && self.save_path.is_empty() {
            ui.colored_label(egui::Color32::YELLOW, "Select a Geometry Dash save file before enabling completed-level synchronization.");
        }
        ui.small("The discovery option performs a public search; it does not read or upload your save file.");

        ui.separator();
        ui.heading("Cache verification");
        ui.horizontal(|ui| {
            ui.add(egui::Slider::new(&mut self.verify_max_age_days, 0..=90).text("Freshness threshold (days)"));
            if ui.add_enabled(!self.busy, egui::Button::new("Run verify-cache")).clicked() {
                self.start_verify_cache(context.clone());
            }
        });

        if let Some(audit) = self.audit.clone() {
            ui.add_space(8.0);
            ui.heading("Latest cache audit");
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
                            ui.strong(label);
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

    fn draw_settings(&mut self, ui: &mut egui::Ui) {
        ui.heading("Settings");
        ui.heading("General");
        ui.horizontal(|ui| {
            ui.label("Recommendation list size");
            ui.add(egui::Slider::new(&mut self.limit, 1..=20));
            if ui.button("Save settings").clicked() {
                self.save_settings();
            }
        });
        ui.label(format!("Selected Geometry Dash save: {}", if self.save_path.is_empty() { "not selected" } else { &self.save_path }));
        ui.label(format!("Local data directory: {}", self.data_dir.display()));
        ui.horizontal_wrapped(|ui| {
            if ui.button("Choose save file…").clicked() {
                self.choose_save(ui.ctx().clone());
            }
            if ui.button("Open data folder").clicked() {
                if let Err(error) = open_path(&self.data_dir) {
                    self.last_error = error.clone();
                    self.set_status(error);
                }
            }
        });

        ui.separator();
        ui.heading("Debug and diagnostics");
        let old_debug = self.debug_logging;
        ui.checkbox(&mut self.debug_logging, "Enable debug logging");
        if old_debug != self.debug_logging {
            self.save_settings();
            self.log_debug(if self.debug_logging {
                "Debug logging enabled."
            } else {
                "Debug logging disabled."
            });
        }
        let log_path = debug_log_path(&self.data_dir);
        ui.small(format!("Log file: {}", log_path.display()));
        ui.horizontal_wrapped(|ui| {
            if ui.button("Open log").clicked() {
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
            if ui.button("Copy diagnostics").clicked() {
                ui.ctx().copy_text(self.diagnostics_text());
                self.set_status("Diagnostic summary copied to clipboard. Review it before sharing.".to_owned());
            }
            if ui.button("Export diagnostics…").clicked() {
                if let Some(path) = FileDialog::new()
                    .set_file_name("gd-next-diagnostics.txt")
                    .save_file()
                {
                    match fs::write(path, self.diagnostics_text()) {
                        Ok(()) => self.set_status("Sanitized diagnostic report exported.".to_owned()),
                        Err(error) => {
                            let message = format!("Could not export diagnostics: {error}");
                            self.last_error = message.clone();
                            self.set_status(message);
                        }
                    }
                }
            }
            if ui.button("Clear log").clicked() {
                let result = fs::remove_file(&log_path);
                match result {
                    Ok(()) => self.set_status("Debug log cleared.".to_owned()),
                    Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                        self.set_status("No debug log exists yet.".to_owned())
                    }
                    Err(error) => {
                        let message = format!("Could not clear debug log: {error}");
                        self.last_error = message.clone();
                        self.set_status(message);
                    }
                }
            }
        });

        ui.label("Diagnostics include app version, platform, task results and recent sanitized log lines. They do not include the save file, player profile, feedback notes or telemetry databases.");
        if !self.last_error.is_empty() {
            ui.separator();
            ui.colored_label(egui::Color32::LIGHT_RED, "Last error");
            ui.label(&self.last_error);
        }
        ui.separator();
        ui.heading("About");
        ui.label(format!("GD Next {}", env!("CARGO_PKG_VERSION")));
        ui.hyperlink_to("Source code", "https://github.com/D1spell-tech/gd-next");
        ui.hyperlink_to("Geode companion mod source", "https://github.com/D1spell-tech/gd-next/tree/main/geode-companion");
        ui.label("GNU GPL-3.0-only");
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
        self.poll_worker(&context);

        egui::Panel::top("header").show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.heading("GD Next");
                ui.separator();
                ui.label("Local-first Geometry Dash progression");
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.add_enabled(!self.busy, egui::Button::new("Analyze")).clicked() {
                        self.start_analysis(context.clone());
                    }
                    if self.busy {
                        ui.spinner();
                        ui.label("Working…");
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
                    (Page::Overview, "Overview"),
                    (Page::Recommendations, "Recommendations"),
                    (Page::Catalog, "Level catalog"),
                    (Page::Feedback, "Feedback"),
                    (Page::Practice, "Practice history"),
                    (Page::DataSync, "Data & synchronization"),
                    (Page::Settings, "Settings / Debug"),
                ] {
                    if ui.selectable_label(self.page == page, label).clicked() {
                        self.page = page;
                    }
                }
                ui.with_layout(egui::Layout::bottom_up(egui::Align::Min), |ui| {
                    ui.separator();
                    ui.hyperlink_to("Source code", "https://github.com/D1spell-tech/gd-next");
                    if self.debug_logging {
                        ui.small("Debug logging enabled");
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
