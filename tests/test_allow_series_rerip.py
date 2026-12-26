import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.api.schemas import DriveInfo
from backend.core.drive_manager import DriveManager, DriveState


def test_clear_completed_disc_fingerprints_for_series(tmp_path: Path):
    dm = DriveManager()
    fp_file = tmp_path / "completed_disc_fingerprints.json"
    seed = {
        "FUTURAMA_S2D3:12333064": {
            "job_id": "df78a52d",
            "disc_label": "FUTURAMA_S2D3",
            "canonical_show": "Futurama",
            "fingerprint": "FUTURAMA_S2D3:12333064",
        },
        "FUTURAMA_S2D4:12333099": {
            "job_id": "ab12cd34",
            "disc_label": "FUTURAMA_S2D4",
            "canonical_show": None,
            "fingerprint": "FUTURAMA_S2D4:12333099",
        },
        "SIMPSONS_S6_D1:9999999": {
            "job_id": "6649d793",
            "disc_label": "SIMPSONS_S6_D1",
            "canonical_show": "The Simpsons",
            "fingerprint": "SIMPSONS_S6_D1:9999999",
        },
    }
    fp_file.write_text(json.dumps(seed))
    dm._fingerprints_file = fp_file
    dm._drive_last_ripped_fingerprint["/dev/sr2"] = "FUTURAMA_S2D3:12333064"

    removed = dm.clear_completed_disc_fingerprints_for_series(
        ["Futurama"],
        title_cleaner=lambda lbl: ("Futurama" if "FUTURAMA" in lbl.upper() else lbl, 2, 1),
    )
    assert removed == 2
    assert "/dev/sr2" not in dm._drive_last_ripped_fingerprint

    persisted = json.loads(fp_file.read_text())
    assert list(persisted.keys()) == ["SIMPSONS_S6_D1:9999999"]

    # Subsequent match must NOT resurrect cleared Futurama fingerprint
    with patch.object(dm, "_read_live_disc_sectors", return_value=12333064):
        assert dm.get_completed_disc_match("/dev/sr2", "FUTURAMA_S2D3") is None
    with patch.object(dm, "_read_live_disc_sectors", return_value=9999999):
        assert dm.get_completed_disc_match("/dev/sr4", "SIMPSONS_S6_D1") is not None


@pytest.mark.asyncio
async def test_allow_series_rerip_clears_fingerprint_and_triggers_rip(tmp_path: Path):
    dm = DriveManager()
    fp_file = tmp_path / "completed_disc_fingerprints.json"
    fp_file.write_text(
        json.dumps(
            {
                "FUTURAMA_S2D3:12333064": {
                    "job_id": "df78a52d",
                    "disc_label": "FUTURAMA_S2D3",
                    "canonical_show": "Futurama",
                    "track_count": 6,
                    "fingerprint": "FUTURAMA_S2D3:12333064",
                }
            }
        )
    )
    dm._fingerprints_file = fp_file
    drv = DriveInfo(
        device_path="/dev/sr2",
        model="TEST DVD",
        state=DriveState.DISC_DETECTED.value,
        disc_label="FUTURAMA_S2D3",
        disc_type="DVD",
        already_ripped=True,
        already_ripped_info={"job_id": "df78a52d", "canonical_show": "Futurama", "track_count": 6},
    )
    dm._drives = {"/dev/sr2": drv}

    client = TestClient(api_main.app)
    orig_allowed = list(api_main.settings.allowed_rerip_series)
    orig_auto = api_main.settings.auto_rip_on_insert
    api_main.settings.allowed_rerip_series = []
    api_main.settings.auto_rip_on_insert = True

    def _consume_spawn(coro, **_kw):
        if hasattr(coro, "close"):
            coro.close()

    try:
        with (
            patch.object(api_main, "drive_manager", dm),
            patch.object(api_main, "active_pipeline_drives", set()),
            patch.object(api_main, "save_settings"),
            patch.object(api_main, "emit_log", new=AsyncMock()),
            patch.object(api_main, "broadcast_ws", new=AsyncMock()) as ws_mock,
            patch.object(api_main.metadata_fetcher, "clean_disc_title", return_value=("Futurama", 2, 3)),
            patch.object(dm, "_read_live_disc_sectors", return_value=12333064),
            patch("backend.api.routers.drives.spawn", side_effect=_consume_spawn) as spawn_mock,
        ):
            res = client.post("/api/series/allow-rerip", json={"series": ["Futurama"], "allowed": True})
            assert res.status_code == 200
            assert "Futurama" in res.json()["allowed_rerip_series"]
            assert drv.already_ripped is False
            assert drv.already_ripped_info is None
            assert json.loads(fp_file.read_text()) == {}
            ws_mock.assert_awaited()
            spawn_mock.assert_called_once()
    finally:
        api_main.settings.allowed_rerip_series = orig_allowed
        api_main.settings.auto_rip_on_insert = orig_auto


def test_drive_manager_annotations_resolve_under_python312():
    """Guards against missing typing imports masked by Python 3.14 deferred annotations."""
    import ast
    import builtins
    import inspect
    from backend.core import drive_manager as dm_mod

    source = inspect.getsource(dm_mod)
    tree = ast.parse(source)
    has_future_annotations = any(
        isinstance(n, ast.ImportFrom)
        and n.module == "__future__"
        and any(a.name == "annotations" for a in n.names)
        for n in tree.body
    )
    if has_future_annotations:
        return

    namespace = {**vars(builtins), **vars(dm_mod)}
    missing = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ann_nodes = [
                a.annotation
                for a in (
                    list(node.args.posonlyargs)
                    + list(node.args.args)
                    + list(node.args.kwonlyargs)
                )
                if a.annotation is not None
            ]
            if node.args.vararg and node.args.vararg.annotation is not None:
                ann_nodes.append(node.args.vararg.annotation)
            if node.args.kwarg and node.args.kwarg.annotation is not None:
                ann_nodes.append(node.args.kwarg.annotation)
            if node.returns is not None:
                ann_nodes.append(node.returns)
            for ann in ann_nodes:
                for sub in ast.walk(ann):
                    if isinstance(sub, ast.Name) and sub.id not in namespace:
                        missing.append((node.name, sub.lineno, sub.id))
    assert missing == [], f"Undefined annotation name(s) in drive_manager.py: {missing}"
