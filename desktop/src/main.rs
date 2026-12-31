#![forbid(unsafe_code)]
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use eframe::egui;
use rfd::FileDialog;
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::mpsc::{self, Receiver, TryRecvError};
use std::thread;
use std::time::Duration;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Page { Overview, Recommendations, Practice, Data }

enum WorkerEvent {
    Analysis(Result<Value, String>),
    Action(Result<String, String>),
}

struct LaunchArgs {
    save_path: Option<String>,
    data_dir: Option<PathBuf>,
    limit: usize,
}

fn parse_args() -> LaunchArgs {
    let mut args = std::env::args().skip(1);
    let mut parsed = LaunchArgs { save_path: None, data_dir: None, limit: 5 };
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--save" => parsed.save_path = args.next(),
            "--data-dir" => parsed.data_dir = args.next().map(PathBuf::from),
            "--limit" => {
                if let Some(value) = args.next() {
                    if let Ok(limit) = value.parse::<usize>() { parsed.limit = limit.clamp(1, 20); }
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
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")).join("data")
}

fn core_executable() -> Result<PathBuf, String> {
    let current = std::env::current_exe().map_err(|error| format!("Could not locate GUI executable: {error}"))?;
    let directory = current.parent().ok_or_else(|| "GUI executable has no parent directory.".to_owned())?;
    let filename = if cfg!(windows) { "gdnext-core.exe" } else { "gdnext-core" };
    let candidate = directory.join(filename);
    if candidate.is_file() {
        Ok(candidate)
    } else {
        Err(format!("Python core sidecar not found: {}\nKeep gdnext-core beside gd-next-ui.", candidate.display()))
    }
}

fn run_core(args: &[String]) -> Result<String, String> {
    let executable = core_executable()?;
    let output = Command::new(&executable).args(args).output()
        .map_err(|error| format!("Could not start {}: {error}", executable.display()))?;
    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_owned())
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_owned();
        let stdout = String::from_utf8_lossy(&output.stdout).trim().to_owned();
        Err(if stderr.is_empty() { stdout } else { stderr })
    }
}

fn read_saved_path(data_dir: &Path) -> String {
    fs::read_to_string(data_dir.join("ui-settings.json")).ok()
        .and_then(|raw| serde_json::from_str::<Value>(&raw).ok())
        .and_then(|value| value.get("save_path")?.as_str().map(str::to_owned))
        .unwrap_or_default()
}

struct GdNextApp {
    page: Page,
    save_path: String,
    data_dir: PathBuf,
    limit: usize,
    report: Option<Value>,
    status: String,
    busy: bool,
    worker: Option<Receiver<WorkerEvent>>,
}

impl GdNextApp {
    fn new(context: &eframe::CreationContext<'_>, launch: LaunchArgs) -> Self {
        let data_dir = launch.data_dir.unwrap_or_else(default_data_dir);
        let _ = fs::create_dir_all(&data_dir);
        let save_path = launch.save_path.unwrap_or_else(|| read_saved_path(&data_dir));
        let mut app = Self {
            page: Page::Overview,
            save_path,
            data_dir,
            limit: launch.limit,
            report: None,
            status: "Choose your Geometry Dash save file to analyze your profile.".to_owned(),
            busy: false,
            worker: None,
        };
        if !app.save_path.trim().is_empty() || cfg!(windows) { app.start_analysis(context.egui_ctx.clone()); }
        app
    }

    fn save_settings(&self) {
        let _ = fs::create_dir_all(&self.data_dir);
        let settings = json!({ "save_path": self.save_path });
        if let Ok(value) = serde_json::to_string_pretty(&settings) {
            let _ = fs::write(self.data_dir.join("ui-settings.json"), value);
        }
    }

    fn start_analysis(&mut self, context: egui::Context) {
        if self.busy { return; }
        self.busy = true;
        self.status = "Analyzing local save and cached catalog…".to_owned();
        let data_dir = self.data_dir.clone();
        let save_path = self.save_path.clone();
        let limit = self.limit;
        let (sender, receiver) = mpsc::channel();
        self.worker = Some(receiver);
        thread::spawn(move || {
            let mut args = vec![
                "analyze".to_owned(), "--json".to_owned(),
                "--data-dir".to_owned(), data_dir.to_string_lossy().into_owned(),
                "--limit".to_owned(), limit.to_string(),
            ];
            if !save_path.trim().is_empty() { args.push(save_path); }
            let result = run_core(&args).and_then(|output| {
                serde_json::from_str::<Value>(&output)
                    .map_err(|error| format!("Analysis core returned invalid JSON: {error}"))
            });
            let _ = sender.send(WorkerEvent::Analysis(result));
            context.request_repaint();
        });
    }

    fn start_catalog_sync(&mut self, context: egui::Context) {
        if self.busy { return; }
        self.busy = true;
        self.status = "Refreshing public GDDP/GDDL metadata…".to_owned();
        let data_dir = self.data_dir.clone();
        let (sender, receiver) = mpsc::channel();
        self.worker = Some(receiver);
        thread::spawn(move || {
            let dir = data_dir.to_string_lossy().into_owned();
            let first = run_core(&[
                "sync-catalog".to_owned(), "--data-dir".to_owned(), dir.clone()
            ]);
            let result = first.and_then(|catalog| {
                let levels = run_core(&[
                    "sync-gddl".to_owned(), "--include-discovery".to_owned(),
                    "--discovery-limit".to_owned(), "250".to_owned(),
                    "--limit".to_owned(), "50".to_owned(),
                    "--data-dir".to_owned(), dir,
                ])?;
                Ok(format!("{catalog}\n\n{levels}"))
            });
            let _ = sender.send(WorkerEvent::Action(result));
            context.request_repaint();
        });
    }

    fn poll_worker(&mut self, context: &egui::Context) {
        let received = match &self.worker {
            Some(receiver) => match receiver.try_recv() {
                Ok(event) => Some(event),
                Err(TryRecvError::Disconnected) => Some(WorkerEvent::Action(Err("Background task ended without a result.".to_owned()))),
                Err(TryRecvError::Empty) => {
                    context.request_repaint_after(Duration::from_millis(150));
                    None
                }
            },
            None => None,
        };
        if let Some(event) = received {
            self.worker = None;
            self.busy = false;
            match event {
                WorkerEvent::Analysis(Ok(report)) => {
                    self.report = Some(report);
                    self.status = "Analysis complete. Private player data remains local.".to_owned();
                }
                WorkerEvent::Analysis(Err(error)) => {
                    self.report = None;
                    self.status = error;
                }
                WorkerEvent::Action(Ok(output)) => {
                    self.status = format!("Catalog sync completed.\n{output}");
                    self.start_analysis(context.clone());
                }
                WorkerEvent::Action(Err(error)) => self.status = format!("Catalog sync failed: {error}"),
            }
        }
    }

    fn choose_save(&mut self, context: egui::Context) {
        if let Some(path) = FileDialog::new().add_filter("Geometry Dash save", &["dat"]).pick_file() {
            self.save_path = path.to_string_lossy().into_owned();
            self.save_settings();
            self.start_analysis(context);
        }
    }

    fn import_telemetry(&mut self, context: egui::Context) {
        if self.busy { return; }
        if let Some(path) = FileDialog::new().add_filter("Practice Coach export", &["json"]).pick_file() {
            let data_dir = self.data_dir.clone();
            let (sender, receiver) = mpsc::channel();
            self.busy = true;
            self.status = "Importing local attempt history…".to_owned();
            self.worker = Some(receiver);
            thread::spawn(move || {
                let args = vec![
                    "telemetry".to_owned(), "import".to_owned(),
                    path.to_string_lossy().into_owned(),
                    "--data-dir".to_owned(), data_dir.to_string_lossy().into_owned(),
                ];
                let _ = sender.send(WorkerEvent::Action(run_core(&args)));
                context.request_repaint();
            });
        }
    }

    fn set_feedback(&mut self, id: i64, flag: &str, value: &str, context: egui::Context) {
        if self.busy || id <= 0 { return; }
        let args = vec![
            "feedback".to_owned(), "set".to_owned(), id.to_string(),
            "--data-dir".to_owned(), self.data_dir.to_string_lossy().into_owned(),
            flag.to_owned(), value.to_owned(),
        ];
        match run_core(&args) {
            Ok(output) => {
                self.status = output;
                self.start_analysis(context);
            }
            Err(error) => self.status = format!("Could not save feedback: {error}"),
        }
    }

    fn draw_overview(&mut self, ui: &mut egui::Ui, report: Option<&Value>) {
        ui.heading("Player overview");
        if let Some(report) = report {
            let name = report.get("player_name").and_then(Value::as_str)
                .filter(|value| !value.is_empty()).unwrap_or("Player");
            ui.label(format!("Welcome, {name}"));
            ui.add_space(10.0);
            egui::Grid::new("profile-stats").num_columns(2).spacing([18.0, 10.0]).show(ui, |ui| {
                for (title, value) in [
                    ("Online completions", report.get("completed_online_count").map(value_text).unwrap_or_else(|| "0".to_owned())),
                    ("Current GDDP tier", report.get("current_tier").and_then(Value::as_str).unwrap_or("Unknown").to_owned()),
                    ("GDDL rating", report.pointer("/skill_profile/overall_rating").map(value_text).unwrap_or_else(|| "Not enough data".to_owned())),
                    ("Skill evidence", report.pointer("/skill_profile/evidence_quality").and_then(Value::as_str).unwrap_or("Not available").to_owned()),
                ] {
                    ui.strong(title);
                    ui.label(value);
                    ui.end_row();
                }
            });
            ui.add_space(12.0);
            ui.heading("Recommendation method");
            ui.label(report.get("method").and_then(Value::as_str).unwrap_or("No summary available."));
            if let Some(coverage) = report.get("skill_catalog_coverage") {
                ui.label(format!(
                    "GDDL cache: {} records from {} GDDP candidates.",
                    coverage.get("cached_gddl_levels").map(value_text).unwrap_or_default(),
                    coverage.get("gddp_level_ids").map(value_text).unwrap_or_default()
                ));
            }
        } else {
            ui.label("Choose a Geometry Dash CCGameManager.dat file to build your local profile.");
            if ui.button("Choose save file…").clicked() { self.choose_save(ui.ctx().clone()); }
        }
    }

    fn draw_recommendations(&mut self, ui: &mut egui::Ui, report: Option<&Value>) {
        ui.heading("Next levels");
        let Some(report) = report else { ui.label("Analyze a save file first."); return; };
        let recommendations = report.get("recommendations").cloned().unwrap_or(Value::Null);
        egui::ScrollArea::vertical().show(ui, |ui| {
            for (title, key) in [
                ("Finish First", "finish_first"), ("Comfort", "comfort"),
                ("Stretch", "stretch"), ("Reach", "reach"),
            ] {
                ui.add_space(8.0);
                ui.heading(title);
                let items = recommendations.get(key).and_then(Value::as_array).cloned().unwrap_or_default();
                if items.is_empty() { ui.label("No candidates in this lane yet."); continue; }
                for item in items { self.draw_level_card(ui, &item); }
            }
        });
    }

    fn draw_level_card(&mut self, ui: &mut egui::Ui, item: &Value) {
        let id = item.get("level_id").and_then(Value::as_i64).unwrap_or(0);
        let name = item.get("name").and_then(Value::as_str)
            .map(str::to_owned).unwrap_or_else(|| format!("Level {id}"));
        let tier = item.get("tier").and_then(Value::as_str).unwrap_or("Unknown");
        let reason = item.get("reason").and_then(Value::as_str).unwrap_or("");
        let rating = item.get("gddl_rating").and_then(Value::as_f64);
        let confidence = item.get("confidence").and_then(Value::as_str).unwrap_or("baseline");
        egui::Frame::group(ui.style()).show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.strong(name);
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if let Some(rating) = rating { ui.label(format!("GDDL {rating:.1}")); }
                    ui.label(format!("ID {id}"));
                });
            });
            ui.label(format!("Tier: {tier} · Match confidence: {confidence}"));
            if !reason.is_empty() { ui.label(reason); }
            if id > 0 {
                let context = ui.ctx().clone();
                ui.horizontal_wrapped(|ui| {
                    for (label, flag, value) in [
                        ("Played", "--status", "played"),
                        ("Completed", "--status", "completed"),
                        ("Like", "--preference", "liked"),
                        ("Dislike", "--preference", "disliked"),
                    ] {
                        if ui.add_enabled(!self.busy, egui::Button::new(label)).clicked() {
                            self.set_feedback(id, flag, value, context.clone());
                        }
                    }
                });
            }
        });
    }

    fn draw_practice(&mut self, ui: &mut egui::Ui, report: Option<&Value>) {
        ui.heading("Practice history");
        if ui.add_enabled(!self.busy, egui::Button::new("Import Practice Coach saved.json…")).clicked() {
            self.import_telemetry(ui.ctx().clone());
        }
        let Some(summary) = report.and_then(|value| value.get("telemetry_summary")) else {
            ui.label("Analyze a save file to view local practice history.");
            return;
        };
        egui::Grid::new("practice-stats").num_columns(2).spacing([18.0, 8.0]).show(ui, |ui| {
            for (title, key) in [
                ("Levels tracked", "levels"), ("Lifetime attempts", "lifetime_attempts"),
                ("Retained attempts", "recorded_attempts"), ("Deaths recorded", "deaths"),
                ("Completions", "completions"), ("Abandoned runs", "abandons"),
                ("Practice attempts", "practice_attempts"),
            ] {
                ui.strong(title);
                ui.label(summary.get(key).map(value_text).unwrap_or_else(|| "0".to_owned()));
                ui.end_row();
            }
        });
        if let Some(consistency) = report.and_then(|value| value.get("telemetry_consistency")) {
            ui.add_space(10.0);
            ui.heading("Normal-mode repeatability");
            ui.label(format!(
                "{} eligible levels · median score {} / 100",
                consistency.get("eligible_levels").map(value_text).unwrap_or_default(),
                consistency.get("median_consistency_score").map(value_text).unwrap_or_else(|| "—".to_owned())
            ));
            ui.label("This measures how tightly recent full-run reach percentages cluster; it is not a skill score or completion probability.");
        }
        if let Some(goals) = report.and_then(|value| value.get("telemetry_training_goals")).and_then(Value::as_array) {
            ui.add_space(10.0);
            ui.heading("Cross-level training themes");
            for goal in goals {
                ui.label(format!(
                    "{} · {} levels",
                    goal.get("label").and_then(Value::as_str).unwrap_or("Practice theme"),
                    goal.get("supporting_levels").map(value_text).unwrap_or_default()
                ));
                if let Some(text) = goal.get("interpretation").and_then(Value::as_str) { ui.label(text); }
            }
        }
    }

    fn draw_data(&mut self, ui: &mut egui::Ui) {
        ui.heading("Data and privacy");
        ui.label("Geometry Dash save file");
        ui.horizontal(|ui| {
            ui.add_sized([ui.available_width() - 112.0, 28.0], egui::TextEdit::singleline(&mut self.save_path));
            if ui.button("Browse…").clicked() { self.choose_save(ui.ctx().clone()); }
        });
        if ui.button("Analyze selected save").clicked() {
            self.save_settings();
            self.start_analysis(ui.ctx().clone());
        }
        ui.add_space(10.0);
        ui.strong("Local data directory");
        ui.monospace(self.data_dir.to_string_lossy());
        ui.add_space(10.0);
        if ui.add_enabled(!self.busy, egui::Button::new("Sync public GDDP / GDDL catalog")).clicked() {
            self.start_catalog_sync(ui.ctx().clone());
        }
        ui.add_space(10.0);
        ui.label("Catalog sync contacts public metadata services. It does not upload the save file, player name, feedback database, telemetry archive, or completed-level IDs.");
        ui.label("Save parsing, recommendation ranking, feedback, and attempt history are processed locally. The original Geometry Dash save is read-only.");
    }
}

fn value_text(value: &Value) -> String {
    if let Some(text) = value.as_str() { text.to_owned() }
    else if let Some(number) = value.as_f64() { format!("{number:.1}") }
    else { value.to_string() }
}

impl eframe::App for GdNextApp {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let context = ui.ctx().clone();
        self.poll_worker(&context);
        let report = self.report.clone();

        egui::TopBottomPanel::top("header").show(&context, |ui| {
            ui.horizontal(|ui| {
                ui.heading("GD Next");
                ui.separator();
                ui.label("Local-first Geometry Dash progression");
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.add_enabled(!self.busy, egui::Button::new("Analyze")).clicked() {
                        self.save_settings();
                        self.start_analysis(context.clone());
                    }
                    if self.busy { ui.spinner(); ui.label("Working…"); }
                });
            });
        });

        egui::TopBottomPanel::bottom("status").show(&context, |ui| { ui.label(&self.status); });

        egui::SidePanel::left("navigation").resizable(false).exact_width(170.0).show(&context, |ui| {
            ui.add_space(8.0);
            for (page, label) in [
                (Page::Overview, "Overview"), (Page::Recommendations, "Recommendations"),
                (Page::Practice, "Practice history"), (Page::Data, "Data & privacy"),
            ] {
                if ui.selectable_label(self.page == page, label).clicked() { self.page = page; }
            }
            ui.with_layout(egui::Layout::bottom_up(egui::Align::Min), |ui| {
                ui.separator();
                ui.label(format!("Version {}", env!("CARGO_PKG_VERSION")));
                ui.hyperlink_to("Source code", "https://github.com/D1spell-tech/gd-next");
            });
        });

        egui::CentralPanel::default().show(&context, |ui| match self.page {
            Page::Overview => self.draw_overview(ui, report.as_ref()),
            Page::Recommendations => self.draw_recommendations(ui, report.as_ref()),
            Page::Practice => self.draw_practice(ui, report.as_ref()),
            Page::Data => self.draw_data(ui),
        });
    }
}

fn main() -> eframe::Result {
    let launch = parse_args();
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1120.0, 760.0])
            .with_min_inner_size([820.0, 560.0]),
        ..Default::default()
    };
    eframe::run_native(
        "GD Next",
        options,
        Box::new(move |context| Ok(Box::new(GdNextApp::new(context, launch)))),
    )
}
