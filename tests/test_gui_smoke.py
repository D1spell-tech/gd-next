import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from gdnext.gui import CatalogDialog


def test_catalog_dialog_loads_local_levels_and_applies_search_filters(tmp_path):
    app = QApplication.instance() or QApplication([])
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    (data_dir / "main-list.json").write_text(
        json.dumps({
            "main": [
                {
                    "name": "Beginner",
                    "reqLevels": 1,
                    "saveID": "beginner",
                    "levelIDs": [123456],
                }
            ]
        }),
        encoding="utf-8",
    )
    (data_dir / "gddl-levels.json").write_text(
        json.dumps({
            "levels": {
                "123456": {
                    "name": "Smoke Test Level",
                    "rating": 5.2,
                    "rating_count": 24,
                    "available": True,
                }
            }
        }),
        encoding="utf-8",
    )

    dialog = CatalogDialog(data_dir)
    try:
        assert dialog.table.rowCount() == 1
        assert dialog.table.item(0, 0).text() == "Smoke Test Level"
        assert dialog.table.item(0, 1).text() == "123456"
        assert dialog.table.item(0, 2).text() == "Beginner"
        dialog.table.selectRow(0)
        assert dialog.open_button.isEnabled() is True

        dialog.search.setText("123456")
        assert dialog.table.isRowHidden(0) is False

        dialog.search.setText("not-a-level")
        assert dialog.table.isRowHidden(0) is True
    finally:
        dialog.close()
        app.processEvents()
