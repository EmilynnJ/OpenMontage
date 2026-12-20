import hashlib
import json

from PIL import Image

from frameforge.product_photos import prepare_project
from tests.frameforge.conftest import make_photo


def test_photos_are_fitted_onto_a_clean_vertical_canvas(tmp_path):
    project = tmp_path / "p1"
    originals = project / "assets/images/product/originals"
    make_photo(originals / "Wide Shot.jpg", size=(1600, 900), color=(200, 10, 10))
    make_photo(originals / "tall.png", size=(300, 900), color=(10, 200, 10))

    manifest = prepare_project(project, background="#000000")

    ids = [p["photo_id"] for p in manifest["photos"]]
    assert ids == ["tall", "wide-shot"]
    for photo in manifest["photos"]:
        with Image.open(project / photo["prepared"]) as img:
            assert img.size == (1080, 1920)
            assert img.getpixel((2, 2)) == (0, 0, 0)  # clean background
            assert img.getpixel((540, 960)) != (0, 0, 0)  # product in the middle
        original = project / photo["original"]
        assert photo["original_sha256"] == hashlib.sha256(original.read_bytes()).hexdigest()
        assert photo["prepared_sha256"] == hashlib.sha256((project / photo["prepared"]).read_bytes()).hexdigest()
    saved = json.loads((project / "assets/images/product/photos.json").read_text())
    assert saved["photos"] == manifest["photos"]


def test_small_photos_are_not_blown_up_more_than_twice(tmp_path):
    project = tmp_path / "p2"
    make_photo(project / "assets/images/product/originals/tiny.jpg", size=(100, 100))
    photo = prepare_project(project)["photos"][0]
    assert photo["scale"] == 2.0
    assert photo["placed_size"] == [200, 200]


def test_photo_ids_never_collide(tmp_path):
    project = tmp_path / "p3"
    originals = project / "assets/images/product/originals"
    for name in ["a-2.jpg", "a.jpg", "a.png"]:
        make_photo(originals / name)
    photos = prepare_project(project)["photos"]
    ids = [p["photo_id"] for p in photos]
    assert len(set(ids)) == 3
    assert len({p["prepared"] for p in photos}) == 3
