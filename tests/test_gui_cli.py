import sys

from gdnext.cli import build_parser


def test_gui_subcommand_is_available_without_importing_the_rust_runtime():
    args = build_parser().parse_args(["gui", "--data-dir", "local-data"])
    assert args.func.__name__ == "command_gui"
    assert str(args.data_dir) == "local-data"
    assert "gdnext.gui" not in sys.modules



def test_machine_readable_feedback_and_telemetry_options_are_available():
    parser = build_parser()

    feedback_list = parser.parse_args(["feedback", "list", "--json"])
    assert feedback_list.json is True
    assert feedback_list.func.__name__ == "command_feedback_list"

    feedback_show = parser.parse_args(["feedback", "show", "123456", "--json"])
    assert feedback_show.json is True
    assert feedback_show.level_id == 123456

    telemetry = parser.parse_args(["telemetry", "summary", "--level-id", "123456", "--json"])
    assert telemetry.json is True
    assert telemetry.level_id == 123456
