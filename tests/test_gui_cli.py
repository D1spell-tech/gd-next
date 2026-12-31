import sys

from gdnext.cli import build_parser


def test_gui_subcommand_is_available_without_importing_qt():
    args = build_parser().parse_args(["gui", "--data-dir", "local-data"])
    assert args.func.__name__ == "command_gui"
    assert str(args.data_dir) == "local-data"
    assert "gdnext.gui" not in sys.modules
