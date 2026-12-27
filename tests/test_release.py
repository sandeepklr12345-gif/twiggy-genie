import pytest
from ops.release import activate


def test_release_success_and_failed_health_rollback(tmp_path):
    for name in ("stable", "candidate"):
        path = tmp_path / "releases" / name
        path.mkdir(parents=True)
        if name == "candidate":
            (path / "twiggy").mkdir()
            path = path / "twiggy"
        (path / "identity.py").touch()
    pointer = tmp_path / "active"
    pointer.write_text("stable")
    attempts = []

    def unhealthy():
        attempts.append(pointer.read_text())
        if attempts[-1] == "candidate":
            raise RuntimeError("503")

    with pytest.raises(RuntimeError, match="Previous release restored"):
        activate(tmp_path, "candidate", unhealthy)
    assert attempts == ["candidate", "stable"]
    assert pointer.read_text() == "stable"
    with pytest.raises(ValueError):
        activate(tmp_path, "../other", unhealthy)
    activate(tmp_path, "candidate", lambda: None)
    assert pointer.read_text() == "candidate"
