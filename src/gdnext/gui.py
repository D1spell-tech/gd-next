"""Optional PySide6 desktop interface for GD Next."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QFileDialog,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .application import analyze_save
from .catalog import load_main_tiers
from .feedback import delete_feedback, load_feedback_map, set_feedback
from .gddl import load_gddl_catalog, load_gddl_discovery_ids
from .telemetry import TelemetryError, import_practice_coach_export


class CatalogDialog(QDialog):
    """Search the locally cached GDDP/GDDL catalog and copy level IDs."""

    def __init__(self, data_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("GD Next — level catalog")
        self.resize(900, 580)
        self._data_dir = data_dir

        root = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by level name, ID, tier…")
        self.source_filter = QComboBox()
        self.source_filter.addItems(
            ["All cached levels", "GDDP", "GDDL discovery", "Other cached"]
        )
        filters.addWidget(self.search, 1)
        filters.addWidget(self.source_filter)
        root.addLayout(filters)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["Level", "ID", "Tier / source", "GDDL rating", "Votes"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for column in (1, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        root.addWidget(self.table, 1)

        footer = QHBoxLayout()
        self.copy_button = QPushButton("Copy selected ID")
        self.open_button = QPushButton("Open GDDL page")
        self.open_button.setEnabled(False)
        close_button = QPushButton("Close")
        footer.addWidget(self.copy_button)
        footer.addWidget(self.open_button)
        footer.addStretch(1)
        footer.addWidget(close_button)
        root.addLayout(footer)

        self.copy_button.clicked.connect(self.copy_selected_id)
        self.open_button.clicked.connect(self.open_selected_page)
        self.table.itemSelectionChanged.connect(self._update_selection_actions)
        close_button.clicked.connect(self.accept)
        self.search.textChanged.connect(lambda _text: self.apply_filters())
        self.source_filter.currentTextChanged.connect(lambda _text: self.apply_filters())
        self._populate()

    def _populate(self) -> None:
        tiers = load_main_tiers(self._data_dir / "main-list.json")
        cache_path = self._data_dir / "gddl-levels.json"
        records = load_gddl_catalog(cache_path) if cache_path.exists() else {}
        discovery = set(load_gddl_discovery_ids(self._data_dir / "gddl-discovery.json"))
        tier_by_id: dict[int, str] = {}
        for tier in tiers:
            for level_id in tier["level_ids"]:
                tier_by_id[int(level_id)] = str(tier["name"])

        level_ids = set(tier_by_id) | discovery
        for raw_id in records:
            try:
                level_ids.add(int(raw_id))
            except (TypeError, ValueError, OverflowError):
                continue

        self.table.setSortingEnabled(False)
        for level_id in sorted(level_ids):
            record = records.get(str(level_id), {})
            if level_id in tier_by_id:
                source = "GDDP"
                tier_label = tier_by_id[level_id]
            elif level_id in discovery:
                source = "GDDL discovery"
                tier_label = source
            else:
                source = "Other cached"
                tier_label = source

            name = str(record.get("name") or f"Level {level_id}")
            rating = record.get("rating", record.get("default_rating"))
            try:
                rating_text = f"{float(rating):.1f}" if rating is not None else "—"
            except (TypeError, ValueError, OverflowError):
                rating_text = "—"
            votes_text = str(record.get("rating_count") or "—")
            if not record.get("available", True):
                rating_text = "Not found"

            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [name, str(level_id), tier_label, rating_text, votes_text]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 1:
                    item.setData(
                        Qt.ItemDataRole.UserRole,
                        bool(record) and bool(record.get("available", True)),
                    )
                self.table.setItem(row, column, item)
        self.table.setSortingEnabled(True)
        self.apply_filters()
        self._update_selection_actions()

    def apply_filters(self) -> None:
        query = self.search.text().strip().casefold()
        selected_source = self.source_filter.currentText()
        for row in range(self.table.rowCount()):
            matches_text = not query or any(
                query in self.table.item(row, column).text().casefold()
                for column in range(self.table.columnCount())
            )
            source = self.table.item(row, 2).text()
            matches_source = (
                selected_source == "All cached levels"
                or (selected_source == "GDDP" and source not in {"GDDL discovery", "Other cached"})
                or selected_source == source
            )
            self.table.setRowHidden(row, not (matches_text and matches_source))

    def _selected_id_item(self) -> QTableWidgetItem | None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return None
        return self.table.item(selected[0].row(), 1)

    def _update_selection_actions(self) -> None:
        item = self._selected_id_item()
        self.copy_button.setEnabled(item is not None)
        self.open_button.setEnabled(
            item is not None and bool(item.data(Qt.ItemDataRole.UserRole))
        )

    def copy_selected_id(self) -> None:
        item = self._selected_id_item()
        if item is not None:
            QApplication.clipboard().setText(item.text())

    def open_selected_page(self) -> None:
        item = self._selected_id_item()
        if item is None or not bool(item.data(Qt.ItemDataRole.UserRole)):
            return
        url = QUrl(f"https://gdladder.com/level/{item.text()}")
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(self, "Could not open level page", url.toString())


class MainWindow(QMainWindow):
    """Main profile and recommendation window."""

    TABS = [
        ("Finish first", "finish_first"),
        ("Comfort", "comfort"),
        ("Stretch", "stretch"),
        ("Reach", "reach"),
    ]
    FEEDBACK_ACTIONS = [
        ("Played", ("status", "played")),
        ("Completed", ("status", "completed")),
        ("Too easy", ("difficulty", "too_easy")),
        ("About right", ("difficulty", "about_right")),
        ("Too hard", ("difficulty", "too_hard")),
        ("Liked", ("preference", "liked")),
        ("Disliked", ("preference", "disliked")),
        ("Clear all feedback", ("clear", None)),
    ]

    def __init__(self, save_path: Path, data_dir: Path, limit: int = 5) -> None:
        super().__init__()
        self.save_path = save_path
        self.data_dir = data_dir
        self.limit = limit
        self.report: dict[str, Any] | None = None
        self.setWindowTitle("GD Next")
        self.resize(1120, 760)
        self.setMinimumSize(820, 560)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        header = QHBoxLayout()
        identity = QVBoxLayout()
        self.player_label = QLabel("Loading player profile…")
        self.player_label.setStyleSheet("font-size: 20px; font-weight: 600;")
        self.progress_label = QLabel("")
        identity.addWidget(self.player_label)
        identity.addWidget(self.progress_label)
        header.addLayout(identity, 1)

        self.refresh_button = QPushButton("Refresh")
        self.catalog_button = QPushButton("Search catalog")
        self.import_telemetry_button = QPushButton("Import practice data")
        header.addWidget(self.import_telemetry_button)
        header.addWidget(self.catalog_button)
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.status_label = QLabel("Profile and feedback data stay on this device.")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.refresh_button.clicked.connect(self.refresh)
        self.catalog_button.clicked.connect(self.open_catalog)
        self.import_telemetry_button.clicked.connect(self.import_telemetry)
        self.refresh()

    def refresh(self) -> None:
        try:
            self.report = analyze_save(self.save_path, self.data_dir, limit=self.limit)
        except Exception as exc:
            QMessageBox.critical(self, "GD Next — analysis failed", str(exc))
            self.status_label.setText("Analysis could not be completed. Check the save and local catalogs.")
            return

        report = self.report
        self.player_label.setText(report.get("player_name") or "Geometry Dash player")
        self.progress_label.setText(
            f"Current GDDP tier: {report['current_tier']} "
            f"({report['current_tier_completed']}/{report['current_tier_requirement']})"
            f"   •   Completed online: {report['completed_online_count']}"
        )
        feedback = report["feedback_summary"]
        cached = report["skill_catalog_coverage"]["cached_gddl_levels"]
        telemetry = report["telemetry_summary"]
        self.status_label.setText(
            f"Local feedback: {feedback['records']} records. "
            f"Practice history: {telemetry['levels']} levels / "
            f"{telemetry['lifetime_attempts']} attempts. "
            f"GDDL metadata cached: {cached}. All personal data stays local."
        )
        self._render_tabs(
            report["recommendations"],
            report["telemetry_levels"],
            report["telemetry_focus"],
            report["telemetry_consistency"],
            report["telemetry_training_goals"],
        )

    def _render_tabs(
        self,
        recommendations: dict[str, list[dict[str, Any]]],
        telemetry_levels: dict[str, dict[str, Any]],
        telemetry_focus: list[dict[str, Any]],
        telemetry_consistency: dict[str, Any],
        telemetry_training_goals: list[dict[str, Any]],
    ) -> None:
        self.tabs.clear()
        for label, key in self.TABS:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            container = QWidget()
            layout = QVBoxLayout(container)
            items = recommendations.get(key, [])
            if not items:
                empty = QLabel("No recommendations in this category yet.")
                empty.setWordWrap(True)
                layout.addWidget(empty)
            for record in items:
                layout.addWidget(self._recommendation_card(record))
            layout.addStretch(1)
            scroll.setWidget(container)
            self.tabs.addTab(scroll, label)
        self.tabs.addTab(
            self._telemetry_page(
                telemetry_levels,
                telemetry_focus,
                telemetry_consistency,
                telemetry_training_goals,
            ),
            "Practice data",
        )

    def _telemetry_page(
        self,
        telemetry_levels: dict[str, dict[str, Any]],
        telemetry_focus: list[dict[str, Any]],
        telemetry_consistency: dict[str, Any],
        telemetry_training_goals: list[dict[str, Any]],
    ) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        layout = QVBoxLayout(container)
        consistency_heading = QLabel("Normal-mode run consistency")
        consistency_heading.setStyleSheet("font-weight: 600; font-size: 15px;")
        layout.addWidget(consistency_heading)
        if telemetry_consistency["eligible_levels"]:
            consistency_summary = QLabel(
                f"Median repeatability: {telemetry_consistency['median_consistency_score']:.1f}/100 "
                f"across {telemetry_consistency['eligible_levels']} online levels. "
                f"Median full-run reach: {telemetry_consistency['median_reach_percent']:.1f}%. "
                f"Retained full runs in sample: {telemetry_consistency['normal_full_run_attempts']}."
            )
            consistency_summary.setWordWrap(True)
            layout.addWidget(consistency_summary)
            consistency_note = QLabel(
                "Score = 100 minus the interquartile range of each level's latest 5-20 "
                "normal-mode full-run reaches. A higher score means a narrower, more repeatable "
                "reach distribution; it does not mean greater skill or a higher completion rate."
            )
            consistency_note.setWordWrap(True)
            layout.addWidget(consistency_note)
            for item in telemetry_consistency["per_level"]:
                details = QLabel(
                    f"{item['name']} (ID {item['level_id']}) — "
                    f"{item['consistency_score']:.1f}/100, "
                    f"median reach {item['median_reach_percent']:.1f}%, "
                    f"IQR {item['reach_iqr']:.1f} pp, n={item['sample_size']}"
                )
                details.setWordWrap(True)
                layout.addWidget(details)
        else:
            no_consistency = QLabel(
                "Not enough evidence yet. A level needs at least 5 retained normal-mode "
                "full-run outcomes. Practice runs, abandoned attempts, and checkpoint starts are excluded."
            )
            no_consistency.setWordWrap(True)
            layout.addWidget(no_consistency)

        goals_heading = QLabel("Cross-level practice themes")
        goals_heading.setStyleSheet("font-weight: 600; font-size: 15px;")
        layout.addWidget(goals_heading)
        if telemetry_training_goals:
            goal_note = QLabel(
                "A theme appears only when the same dominant community GDDL tag occurs on "
                "at least 3 different online levels with repeated normal-mode hotspots. "
                "Tags describe whole levels, not the exact mechanic responsible for a section."
            )
            goal_note.setWordWrap(True)
            layout.addWidget(goal_note)
            for goal in telemetry_training_goals:
                goal_label = QLabel(
                    f"{goal['label']} — {goal['supporting_levels']} levels, "
                    f"{goal['deaths']}/{goal['reaches']} hotspot reaches"
                )
                goal_label.setStyleSheet("font-weight: 600;")
                layout.addWidget(goal_label)
                for segment in goal["segments"]:
                    segment_label = QLabel(
                        f"{segment['name']} (ID {segment['level_id']}) — "
                        f"{segment['start_percent']}-{segment['end_percent']}%"
                    )
                    segment_label.setWordWrap(True)
                    layout.addWidget(segment_label)
        else:
            no_goals = QLabel(
                "No cross-level tag pattern meets the evidence threshold yet: the same dominant "
                "GDDL tag must appear on 3 online levels that each have a repeated hotspot."
            )
            no_goals.setWordWrap(True)
            layout.addWidget(no_goals)

        focus_heading = QLabel("Repeated normal-mode death zones")
        focus_heading.setStyleSheet("font-weight: 600; font-size: 15px;")
        layout.addWidget(focus_heading)
        if telemetry_focus:
            explanation = QLabel(
                "Only sections with at least 3 retained normal-mode reaches and 2 deaths "
                "in the same 5% interval are shown. This is a practice signal, not a skill diagnosis."
            )
            explanation.setWordWrap(True)
            layout.addWidget(explanation)
            for item in telemetry_focus:
                label = QLabel(
                    f"{item['name']} (ID {item['level_id']}) — "
                    f"{item['start_percent']}-{item['end_percent']}%: "
                    f"{item['deaths']}/{item['reached']} normal-mode reaches"
                )
                label.setWordWrap(True)
                layout.addWidget(label)
        else:
            no_focus = QLabel(
                "No repeatable normal-mode hotspot has enough retained attempts yet."
            )
            no_focus.setWordWrap(True)
            layout.addWidget(no_focus)

        layout.addWidget(QLabel("Per-level attempt history"))
        if not telemetry_levels:
            empty = QLabel(
                "No practice history imported yet. Use 'Import practice data' to load a "
                "Practice Coach v1 saved.json file. The file stays local."
            )
            empty.setWordWrap(True)
            layout.addWidget(empty)
        records = sorted(
            telemetry_levels.values(),
            key=lambda item: (item["last_played_ms"], item["total_attempts"]),
            reverse=True,
        )
        for record in records[:100]:
            card = QFrame()
            card.setFrameShape(QFrame.Shape.StyledPanel)
            card_layout = QVBoxLayout(card)
            name = record["name"] or f"Level {record['level_id']}"
            heading = QLabel(f"{name}  ·  {record['level_type']}:{record['level_id']}")
            heading.setStyleSheet("font-weight: 600;")
            details = QLabel(
                f"Attempts: {record['total_attempts']} lifetime / {record['recorded_attempts']} retained"
                f"  ·  Deaths: {record['deaths']}"
                f"  ·  Practice: {record['practice_attempts']}"
                f"  ·  Best: {record['best_percent']:.1f}% overall / "
                f"{record['normal_best_percent']:.1f}% normal"
            )
            details.setWordWrap(True)
            card_layout.addWidget(heading)
            card_layout.addWidget(details)
            if record.get("normal_run_consistency_score") is not None:
                consistency_text = QLabel(
                    f"Normal full-run repeatability: {record['normal_run_consistency_score']:.1f}/100 "
                    f"from {record['normal_full_run_sample_size']} recent retained attempts; "
                    f"median reach {record['normal_full_run_median_reach_percent']:.1f}%."
                )
                consistency_text.setWordWrap(True)
                card_layout.addWidget(consistency_text)
            if record["hotspots"]:
                hotspot_text = "; ".join(
                    f"{item['start_percent']}-{item['end_percent']}% "
                    f"({item['deaths']}/{item['reached']})"
                    for item in record["hotspots"][:3]
                )
                hotspot_label = QLabel(f"Death hotspots: {hotspot_text}")
                hotspot_label.setWordWrap(True)
                card_layout.addWidget(hotspot_label)
            layout.addWidget(card)
        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _recommendation_card(self, record: dict[str, Any]) -> QFrame:
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        layout = QVBoxLayout(card)

        level_name = str(record.get("name") or f"Level {record['level_id']}")
        if "gddl_rating" in record:
            title = f"{level_name}  ·  GDDL {record['gddl_rating']:.1f}"
            details = (
                f"ID {record['level_id']}  ·  {record.get('tier', 'GDDL discovery')}  ·  "
                f"Skill match: {record.get('confidence', 'n/a')}"
            )
        else:
            title = level_name
            details = (
                f"ID {record['level_id']}  ·  {record.get('tier', '')}  ·  "
                f"Best progress: {record.get('best_progress', 0)}%"
            )
        heading = QLabel(title)
        heading.setStyleSheet("font-weight: 600; font-size: 15px;")
        subtitle = QLabel(details)
        subtitle.setStyleSheet("color: palette(mid);")
        reason = QLabel(str(record.get("reason", "")))
        reason.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(subtitle)
        if record.get("tags"):
            tags = ", ".join(tag.get("label", tag.get("tag", "")) for tag in record["tags"])
            tag_label = QLabel(f"Skills: {tags}")
            tag_label.setWordWrap(True)
            layout.addWidget(tag_label)
        layout.addWidget(reason)

        controls = QHBoxLayout()
        copy_button = QPushButton("Copy ID")
        copy_button.clicked.connect(
            lambda _checked=False, value=str(record["level_id"]):
                QApplication.clipboard().setText(value)
        )
        controls.addWidget(copy_button)
        if "gddl_rating" in record:
            open_button = QPushButton("Open GDDL page")
            open_button.clicked.connect(
                lambda _checked=False, level_id=int(record["level_id"]):
                    self.open_gddl_page(level_id)
            )
            controls.addWidget(open_button)

        action = QComboBox()
        action.addItem("Record feedback…", None)
        for label, value in self.FEEDBACK_ACTIONS:
            action.addItem(label, value)
        controls.addWidget(action, 1)

        apply_button = QPushButton("Apply")
        apply_button.clicked.connect(
            lambda _checked=False, combo=action, level_id=int(record["level_id"]):
                self.apply_feedback(level_id, combo.currentData())
        )
        controls.addWidget(apply_button)

        adjust_button = QPushButton("Rank tweak")
        adjust_button.clicked.connect(
            lambda _checked=False, level_id=int(record["level_id"]):
                self.adjust_level(level_id)
        )
        controls.addWidget(adjust_button)

        note_button = QPushButton("Note")
        note_button.clicked.connect(
            lambda _checked=False, level_id=int(record["level_id"]):
                self.edit_note(level_id)
        )
        controls.addWidget(note_button)
        layout.addLayout(controls)
        return card

    def open_gddl_page(self, level_id: int) -> None:
        url = QUrl(f"https://gdladder.com/level/{int(level_id)}")
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(self, "Could not open level page", url.toString())

    def apply_feedback(self, level_id: int, action: Any) -> None:
        if not action:
            return
        try:
            if action[0] == "clear":
                delete_feedback(self.data_dir / "feedback.sqlite3", level_id)
            else:
                set_feedback(
                    self.data_dir / "feedback.sqlite3",
                    level_id,
                    {str(action[0]): action[1]},
                )
        except Exception as exc:
            QMessageBox.warning(self, "Could not save feedback", str(exc))
            return
        self.status_label.setText(f"Feedback for level {level_id} saved locally.")
        self.refresh()

    def adjust_level(self, level_id: int) -> None:
        try:
            current = load_feedback_map(self.data_dir / "feedback.sqlite3").get(level_id, {})
            value, accepted = QInputDialog.getInt(
                self,
                "Manual ranking adjustment",
                "Adjustment (-25 to +25; positive raises this level):",
                int(current.get("adjustment") or 0),
                -25,
                25,
            )
            if not accepted:
                return
            set_feedback(self.data_dir / "feedback.sqlite3", level_id, {"adjustment": value})
        except Exception as exc:
            QMessageBox.warning(self, "Could not save adjustment", str(exc))
            return
        self.refresh()

    def edit_note(self, level_id: int) -> None:
        try:
            current = load_feedback_map(self.data_dir / "feedback.sqlite3").get(level_id, {})
            note, accepted = QInputDialog.getMultiLineText(
                self, "Level note", "Private note (up to 500 characters):",
                str(current.get("note") or ""),
            )
            if not accepted:
                return
            set_feedback(self.data_dir / "feedback.sqlite3", level_id, {"note": note})
        except Exception as exc:
            QMessageBox.warning(self, "Could not save note", str(exc))
            return
        self.refresh()

    def import_telemetry(self) -> None:
        source_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import local Practice Coach export",
            "",
            "Practice Coach export (saved.json);;JSON files (*.json)",
        )
        if not source_path:
            return
        answer = QMessageBox.question(
            self,
            "Import practice history",
            "Import this file into GD Next's local telemetry database? "
            "The source file and Geometry Dash save are only read; no data is uploaded.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = import_practice_coach_export(
                source_path, self.data_dir / "telemetry.sqlite3"
            )
        except TelemetryError as exc:
            QMessageBox.warning(self, "Telemetry import failed", str(exc))
            return
        QMessageBox.information(
            self,
            "Practice history imported",
            f"Levels: {result['levels_seen']}\\n"
            f"New attempt records: {result['attempts_added']}\\n"
            f"Already present: {result['attempts_already_present']}\\n"
            "All imported data remains on this device.",
        )
        self.refresh()

    def open_catalog(self) -> None:
        try:
            CatalogDialog(self.data_dir, self).exec()
        except Exception as exc:
            QMessageBox.warning(self, "Catalog unavailable", str(exc))


def run_gui(
    save_path: str | Path,
    data_dir: str | Path = "data",
    limit: int = 5,
) -> int:
    """Launch the optional PySide6 desktop interface."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1] or ["gdnext"])
    window = MainWindow(Path(save_path), Path(data_dir), limit=limit)
    window.show()
    return int(app.exec())
