"""3D: the files of the user, thick letters, and the same picture in the preview and the export."""

import json
import struct

import cv2
import numpy as np
import pytest

from forgecut.fx import KINDS, defaults
from forgecut.fx.kinds import Now
from forgecut.media.probe import MediaError, probe
from forgecut.media.thumbs import model_picture
from forgecut.plan.effects import effect_at
from forgecut.plan.schema import Clip, EditPlan, EffectSettings, Format
from forgecut.plan.timing import Arrangement
from forgecut.space import models
from forgecut.space.mesh import centered, letters, spread
from forgecut.space.models import ModelError, copy_of, load, read
from forgecut.space.render import Body, at, over, turned

from . import fake_models as fake
from .test_look import shown
from .test_render import frames_in, make

pytestmark = pytest.mark.usefixtures("app")
WIDE = Format(width=320, height=180, fps=30)
GRAY = np.full((180, 320, 3), 60, np.uint8)


def seen(mesh, turn=0.0, **more):
    """The picture, without its own movement."""
    s = EffectSettings(**defaults("model_3d") | {"speed": 0.0, "strength": 0.0, "size": 0.6, "turn_x": 0.0, "turn_y": turn, "x": 0.5, "y": 0.5} | more)
    return KINDS["model_3d"].draw(GRAY, s, Now(2, 2, film=mesh))


def there(picture):
    return np.abs(picture.astype(int) - GRAY).max(2) > 12


# Files

FILES = {
    "packed.glb": lambda p: fake.gltf(p), "beside é.gltf": lambda p: fake.gltf(p, packed=False), "box.obj": lambda p: fake.obj(p),
    "one.stl": lambda p: fake.stl(p, fake.cube()[0], fake.cube()[3]), "text.stl": lambda p: fake.stl(p, *fake.ball(), text=True),
    "text.ply": lambda p: fake.ply(p), "little.ply": lambda p: fake.ply(p, "binary_little_endian"), "big.ply": lambda p: fake.ply(p, "binary_big_endian", mixed=True),
}  # fmt: skip


@pytest.mark.parametrize("name", FILES)
def test_every_format(name, tmp_path):
    item = probe(FILES[name](tmp_path / name))
    assert (item.kind, item.duration, item.plays, item.flat) == ("model", 0, False, False) and copy_of(item).is_file()
    mesh = load(item)
    assert mesh.size.max() == pytest.approx(1, abs=0.01) and np.abs(mesh.points.max(0) + mesh.points.min(0)).max() < 0.02
    assert np.linalg.norm(mesh.normals, axis=1) == pytest.approx(1, abs=0.02)
    out = np.einsum("ij,ij->i", np.cross(*(mesh.points[mesh.faces[:, k]] - mesh.points[mesh.faces[:, 0]] for k in (1, 2))), mesh.points[mesh.faces].mean(1))
    assert (out > -1e-6).mean() > 0.8  # the outside is outside
    picture = seen(mesh, 25)
    share = there(picture).mean()
    assert 0.05 < share < 0.6
    small = model_picture(item, 96, 72)
    assert small.shape == (72, 96, 3) and small.std() > 8


def test_colors_and_pictures_of_a_model(tmp_path):
    chess = seen(read(fake.gltf(tmp_path / "a.glb")))
    middle = chess[60:130, 125:195].reshape(-1, 3).astype(int)
    red, white = ((middle[:, 2] - middle[:, 0]) > 70).mean(), (middle.min(1) > 110).mean()
    assert red > 0.2 and white > 0.2  # the chess board
    box = seen(read(fake.obj(tmp_path / "b.obj")), 0, turn_x=60.0)
    assert ((box[..., 0].astype(int) - box[..., 2]) > 70).mean() > 0.01  # the blue side on top
    sides = seen(read(fake.ply(tmp_path / "c.ply")))[60:120]
    left, right = sides[:, 130:145].reshape(-1, 3).mean(0), sides[:, 176:190].reshape(-1, 3).mean(0)
    assert left[2] > 1.5 * left[1] and right[1] > 1.5 * right[2]
    gold = seen(read(fake.ply(tmp_path / "c.ply")), skin="gold")
    assert not np.array_equal(gold[60:120], sides)


def test_a_copy_is_kept(tmp_path, monkeypatch):
    item = probe(fake.gltf(tmp_path / "a.glb"))
    monkeypatch.setattr(models, "read", lambda path: pytest.fail("it was read again"))
    first = load(item)
    assert first.texture is not None and first.places is not None
    copy_of(item).write_bytes(b"broken")
    monkeypatch.undo()
    assert np.allclose(load(item).points, first.points)
    changed = item.model_copy(update={"modified": item.modified + 5})
    assert copy_of(changed) != copy_of(item)
    item.path.unlink()
    assert load(changed) is None and model_picture(changed, 64, 48) is None


def test_damaged_files_only_give_a_message(tmp_path):
    good = {name: maker(tmp_path / name).read_bytes() for name, maker in FILES.items()}
    dice = np.random.default_rng(4)
    count = 0
    for name, data in good.items():
        for n in range(24):
            now = bytearray(data)
            if n % 3 == 0:
                now = now[: int(dice.integers(0, len(now)))]
            else:
                for spot in dice.integers(0, len(now) if n % 2 else min(len(now), 900), 1 + n):
                    now[spot] = int(dice.integers(0, 256))
            file = tmp_path / f"bad {n} {name}"
            file.write_bytes(bytes(now))
            try:
                mesh = read(file)
            except ModelError as e:
                count += 1
                assert str(e).endswith(".") and len(str(e)) < 160
                continue
            assert np.isfinite(mesh.points).all() and mesh.faces.min() >= 0 and mesh.faces.max() < len(mesh.points)
            seen(mesh, 30)
    assert count > 40
    for name, data in (("empty.glb", b""), ("words.obj", b"hello"), ("zero.stl", bytes(84)), ("a.ply", b"ply\nformat ascii 1.0\nend_header\n")):
        (tmp_path / name).write_bytes(data)
        with pytest.raises(MediaError):
            probe(tmp_path / name)


def test_a_model_opens_only_files_in_its_own_folder(tmp_path):
    secret, folder = tmp_path / "secret", tmp_path / "models"
    secret.mkdir()
    folder.mkdir()
    cv2.imencode(".png", np.full((8, 8, 3), (0, 255, 0), np.uint8))[1].tofile(secret / "green.png")
    (secret / "all numbers.bin").write_bytes(b"\0" * 4000)
    for name in ("../secret/green.png", str(secret / "green.png"), "\\\\server\\share\\green.png", "http://127.0.0.1:9/green.png"):
        mesh = read(fake.obj(folder / "a.obj", picture=name))
        picture = seen(mesh).astype(int)
        assert not ((picture[..., 1] - picture[..., 2]) > 40).any(), name
    file = fake.gltf(folder / "a.gltf", packed=False)
    (folder / "all numbers.bin").unlink()
    for name in ("../secret/all%20numbers.bin", "all%20numbers.bin", (secret / "all numbers.bin").as_uri()):
        doc = json.loads(file.read_text())
        doc["buffers"][0]["uri"] = name
        file.write_text(json.dumps(doc))
        with pytest.raises(ModelError, match="missing"):
            read(file)


def test_limits(tmp_path, monkeypatch):
    points, faces = fake.ball(120, 240)
    large = fake.stl(tmp_path / "large.stl", points, faces)
    monkeypatch.setattr(models, "DRAWN_FACES", 5000)
    mesh = read(large)
    assert 1000 < len(mesh.faces) <= 5000 and mesh.size == pytest.approx(1, abs=0.03)
    assert there(seen(mesh)).sum() == pytest.approx(there(seen(read(fake.stl(tmp_path / "small.stl", *fake.ball())))).sum(), rel=0.04)  # still a ball
    monkeypatch.setattr(models, "MOST_FACES", 2000)
    for file in (large, fake.stl(tmp_path / "words.stl", points[:], faces[:3000], text=True)):
        with pytest.raises(ModelError, match="too large"):
            read(file)
    monkeypatch.setattr(models, "MOST_BYTES", 100)
    with pytest.raises(ModelError, match="too large"):
        read(fake.gltf(tmp_path / "a.glb"))
    (tmp_path / "count.stl").write_bytes(bytes(80) + struct.pack("<I", 2**32 - 1))
    monkeypatch.undo()
    with pytest.raises(ModelError):
        read(tmp_path / "count.stl")


def test_what_belongs_to_a_packed_or_old_model(tmp_path):
    with pytest.raises(ModelError, match="compression"):
        read(fake.gltf(tmp_path / "a.glb", extensionsRequired=["KHR_draco_mesh_compression"]))
    data = bytearray(fake.gltf(tmp_path / "a.glb").read_bytes())
    data[4] = 1
    (tmp_path / "old.glb").write_bytes(data)
    with pytest.raises(ModelError, match="old format"):
        read(tmp_path / "old.glb")


# Letters and light


def test_thick_letters():
    parts = letters("Ab8é", "Arial", 0.2, 0.1)
    assert len(parts) == 4 and spread(parts)[0] > 1.5
    for part in parts:
        mesh = part.mesh
        assert len(mesh.faces) and mesh.size[2] == pytest.approx(0.2, abs=0.03) and np.isfinite(mesh.normals).all()
    assert not letters("  ", "Arial", 0.2, 0.1)


def test_the_nearer_one_is_in_front():
    mesh = centered(letters("I", "Arial", 0.3, 0.0)[0].mesh)
    red, blue = (Body(mesh, at(0, 0, z) @ turned(0, 10, 0) @ at(size=0.7), ("plastic", color), ("plastic", color)) for z, color in ((0.3, "#FF0000"), (-0.3, "#0000FF")))
    for order in ((red, blue), (blue, red)):
        middle = over(GRAY, order, shadow=0)[80:100, 155:165].reshape(-1, 3).mean(0)
        assert middle[2] > middle[0] + 60


# In a video


def test_3d_is_the_same_in_the_preview_and_the_export(clips, tmp_path):
    item, model = probe(clips / "silent.mp4"), probe(fake.gltf(tmp_path / "ship.glb"))
    plan = EditPlan(video=(Clip(id="a", media_id=item.id, start=0, end=1.6),))
    for kind, start, long, more in (("model_3d", 0.1, 0.6, {"media_id": model.id}), ("text_3d", 0.8, 0.6, {"text": "HI"}), ("cube_3d", 1.2, 0.4, {}), ("chart_rows", 0.3, 0.5, {}), ("title_pop", 0.5, 0.6, {})):
        plan = effect_at(plan, start, kind, long, defaults(kind) | more)[0]
    media = [item, model]
    seen_now, preview = frames_in(make(plan, media, tmp_path / "x", WIDE), 320, 180).astype(float), shown(plan, media, range(48), WIDE)
    grey = 16 + (preview[..., 2] * 0.2126 + preview[..., 1] * 0.7152 + preview[..., 0] * 0.0722) * 219 / 255
    assert len(seen_now) == 48 and np.abs(seen_now - grey).mean(axis=(1, 2)).max() < 5
    without = shown(EditPlan(video=plan.video), media, (10,), WIDE)
    assert np.abs(preview[10].astype(int) - without[0]).mean() > 2 and Arrangement(plan).length == pytest.approx(1.6)
    alone = shown(plan, [item], (10,), WIDE)  # the file is gone: a stand-in, and no crash
    assert not np.array_equal(alone[0], preview[10])
