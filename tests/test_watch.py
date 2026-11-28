import os

from frigate_camera_wanderer.watch import FileWatcher


def test_reports_a_change_once_it_has_settled(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("a: 1\n")
    w = FileWatcher(path)
    assert not w.poll()
    path.write_text("a: 22\n")
    assert not w.poll()  # just changed: wait one poll in case it's mid-write
    assert w.poll()
    assert not w.poll()  # reported once


def test_file_replaced_via_rename(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("a: 1\n")
    w = FileWatcher(path)
    tmp = tmp_path / "c.yaml.tmp"
    tmp.write_text("a: 2\n")
    os.replace(tmp, path)
    assert not w.poll()
    assert w.poll()


def test_missing_file_is_not_a_change_until_it_returns(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("a: 1\n")
    w = FileWatcher(path)
    path.unlink()
    assert not w.poll()
    assert not w.poll()
    path.write_text("a: 2\n")
    assert not w.poll()
    assert w.poll()
