from ast import literal_eval

import pytest

from dcc_mcp_speedtree import runtime
from dcc_mcp_speedtree.runtime import SpeedTreeRuntimeError, bind_runtime


def test_doctor_help_describes_binding_without_inspection(monkeypatch, capsys):
    monkeypatch.setattr(runtime, "runtime_from_env", lambda: pytest.fail("inspected a window"))
    with pytest.raises(SystemExit) as exc:
        runtime.main(["--help"])

    assert exc.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "DCC Buddy for SpeedTree - " in text
    assert "DCC_MCP_SPEEDTREE_PID" in text
    assert "DCC_MCP_SPEEDTREE_WINDOW_HANDLE" in text


@pytest.mark.parametrize("missing", ["DCC_MCP_SPEEDTREE_PID", "DCC_MCP_SPEEDTREE_WINDOW_HANDLE"])
def test_doctor_requires_both_binding_values(monkeypatch, capsys, missing):
    monkeypatch.setenv("DCC_MCP_SPEEDTREE_PID", "42")
    monkeypatch.setenv("DCC_MCP_SPEEDTREE_WINDOW_HANDLE", "99")
    monkeypatch.delenv(missing)
    monkeypatch.setattr(runtime, "bind_runtime", lambda *args: pytest.fail("incomplete binding"))
    with pytest.raises(SystemExit) as exc:
        runtime.main([])

    assert exc.value.code == 2
    assert missing in capsys.readouterr().err


def test_doctor_validates_the_configured_process_and_window(monkeypatch, tmp_path, capsys):
    exe = tmp_path / "SpeedTree_Modeler.exe"
    exe.touch()
    monkeypatch.setenv("DCC_MCP_SPEEDTREE_EXECUTABLE", str(exe))
    monkeypatch.setenv("DCC_MCP_SPEEDTREE_PID", "42")
    monkeypatch.setenv("DCC_MCP_SPEEDTREE_WINDOW_HANDLE", "99")
    monkeypatch.setenv("DCC_MCP_SPEEDTREE_VERSION", "9.0")
    monkeypatch.setattr(runtime, "process_path", lambda pid: {42: exe.resolve()}[pid])
    checked = []
    monkeypatch.setattr(runtime, "validate_window", lambda pid, hwnd: checked.append((pid, hwnd)))

    runtime.main([])
    assert checked == [(42, 99)]
    output = literal_eval(capsys.readouterr().out)
    assert output["pid"] == 42 and output["window_handle"] == 99
    assert output["executable"] == str(exe.resolve())
    assert output["version"] == "9.0"

    def reject_window(pid, hwnd):
        raise SpeedTreeRuntimeError("HWND belongs to a different process")

    monkeypatch.setattr(runtime, "validate_window", reject_window)
    with pytest.raises(SystemExit) as exc:
        runtime.main([])
    assert exc.value.code != 0
    captured = capsys.readouterr()
    assert not captured.out
    assert "different process" in captured.err


class Inspector:
    def validate_window(self, pid, hwnd):
        assert pid == 42 and hwnd == 99

    def process_path(self, pid):
        from pathlib import Path

        return Path("C:/SpeedTree/SpeedTree.exe")


def test_bind_runtime():
    b = bind_runtime(42, 99, inspector=Inspector(), version="9.0")
    assert b.pid == 42 and b.version == "9.0"


def test_window_owner_failure_cannot_be_overridden_with_title():
    class WrongWindow(Inspector):
        def validate_window(self, pid, hwnd):
            raise SpeedTreeRuntimeError("HWND belongs to a different process")

    with pytest.raises(SpeedTreeRuntimeError, match="different process"):
        bind_runtime(42, 99, title="SpeedTree", inspector=WrongWindow())
