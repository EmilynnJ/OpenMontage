import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

HERE = Path(__file__).resolve().parent


def make_photo(path: Path, size=(600, 800), color=(60, 60, 60)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def make_video(path: Path, seconds: float, size="1080x1920", audio=True, silent=False) -> Path:
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg and ffprobe are needed")
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s={size}:r=2:d={seconds}"]
    if audio:
        source = "anullsrc=r=22050:cl=mono" if silent else "sine=frequency=220:sample_rate=22050"
        cmd += ["-f", "lavfi", "-i", source, "-t", str(seconds), "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = tmp_path / "state"
    projects = tmp_path / "projects"
    monkeypatch.setenv("FRAMEFORGE_STATE_DIR", str(state))
    monkeypatch.setenv("FRAMEFORGE_APPROVAL_SECRET", "test-approval-secret-0123456789")
    monkeypatch.setenv("FRAMEFORGE_DIRECTOR_CMD", shlex.join([sys.executable, str(HERE / "fake_director.py")]))
    monkeypatch.setenv("FAKE_LEAK_KEY", "fake-secret-SHOULDNOTLEAK123")
    monkeypatch.delenv("FAKE_MODE", raising=False)
    return {"state": state, "projects": projects, "tmp": tmp_path}


@pytest.fixture
def inputs(tmp_path):
    photos = tmp_path / "in" / "photos"
    make_photo(photos / "Black Wax Vial.jpg")
    make_photo(photos / "herb jar.png", size=(1200, 900), color=(30, 30, 30))
    sheet = tmp_path / "in" / "product_sheet.md"
    sheet.write_text("Matte gray-black wax with rough drips. Slim vials. No glossy wax. No glass beads.\n")
    text = tmp_path / "in" / "on_screen_text.md"
    text.write_text("Hand poured in Ohio\nSealed with intention\n")
    return {"photos": photos, "sheet": sheet, "text": text}
