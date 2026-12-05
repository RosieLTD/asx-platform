from datetime import date

import pytest

from asxp import cli, release


def test_real_config_loads_and_covers_loaded_datasets():
    cfg = release.load_release_config()
    for key in ["ABS:CPI", "ABS:CPI_Q", "ABS:LF", "ABS:WPI", "RBA:F1", "RBA:F1.1", "RBA:F11", "RBA:F11.1", "RBA:I2"]:
        assert key in cfg["rules"]
    assert cfg["verified_releases"] and all(r["source"].startswith("https://") for r in cfg["verified_releases"])


def test_dataset_key_and_assumed_release():
    cfg = release.load_release_config()
    assert release.dataset_key("ABS:LF:M13.3.1599.20.AUS.M") == "ABS:LF"
    assert release.dataset_key("RBA:F1.1:FIRMMCRTD") == "RBA:F1.1"
    assert release.assumed_release(cfg, "ABS:LF:M13.3.1599.20.AUS.M", date(2026, 11, 30)) == date(2026, 12, 25)
    assert release.assumed_release(cfg, "NOPE:X:1", date(2026, 1, 1)) is None


def test_assumed_release_is_never_earlier_than_the_verified_release():
    """The conservative rule must not claim data was public before ABS actually published it."""
    cfg = release.load_release_config()
    ends = {"2026-11": date(2026, 11, 30), "2026-12": date(2026, 12, 31), "2027-01": date(2027, 1, 31)}
    for r in cfg["verified_releases"]:
        if r["dataset"] == "ABS:WPI":
            end = date(2026, 12, 31)
        else:
            end = ends[r["ref_period"]]
        assumed = release.assumed_release(cfg, r["dataset"] + ":x", end)
        assert assumed >= r["release"], (r["dataset"], r["ref_period"])


def test_upcoming_window_and_sorting():
    cfg = release.load_release_config()
    out = release.upcoming(cfg, date(2026, 12, 6), days=30)
    assert [r["release"] for r in out] == sorted(r["release"] for r in out)
    assert out[0]["release"] == date(2026, 12, 17)
    assert all(r["release"] <= date(2027, 1, 5) for r in out)


def test_bad_rule_is_rejected(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("rules:\n  ABS:LF: {lag_days: -1}\n")
    with pytest.raises(ValueError):
        release.load_release_config(p)


def test_calendar_command(capsys):
    assert cli.main(["calendar"]) == 0
    assert "ABS:LF" in capsys.readouterr().out
