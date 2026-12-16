import pytest


@pytest.fixture(autouse=True)
def _own_ledger(tmp_path, monkeypatch):
    """tests never touch the real file-id ledger (gcode_ids.tsv)"""
    import gcode
    monkeypatch.setattr(gcode, "LEDGER", tmp_path / "gcode_ids.tsv")
