import shutil
import sqlite3

import pytest

from forgecut.core.settings import Settings
from forgecut.media.probe import probe
from forgecut.project.model import MediaInUse, Project
from forgecut.project.store import ProjectError, open_project, save_project

from .test_plan import full_plan


def saved(tmp_path, clips):
    project = Project(plan=full_plan())
    project.add_media(probe(clips / "normal's [1].mp4"))
    save_project(project, tmp_path / "Mga video ñ #1.forgecut")
    return project


def test_save_and_open_gives_the_same_project(tmp_path, clips):
    project = saved(tmp_path, clips)
    again = open_project(project.path)
    assert (again.media, again.plan, again.name) == (project.media, project.plan, "Mga video ñ #1")
    assert not project.dirty and not again.dirty


def test_saving_again_replaces_the_file_and_leaves_nothing_behind(tmp_path, clips):
    project = saved(tmp_path, clips)
    project.remove_media(project.media[0].id)
    save_project(project, project.path)
    assert open_project(project.path).media == []
    assert [p.name for p in tmp_path.glob("*") if p.is_file()] == [project.path.name]


def test_a_failed_save_keeps_the_old_file(tmp_path, clips, monkeypatch):
    project = saved(tmp_path, clips)
    before = project.path.read_bytes()
    project.dirty = True

    def refuse(*_):
        raise PermissionError("locked")

    monkeypatch.setattr("forgecut.project.store.os.replace", refuse)
    with pytest.raises(ProjectError, match="Could not save"):
        save_project(project, project.path)
    assert project.path.read_bytes() == before and project.dirty
    assert not list(tmp_path.glob("*.saving"))


def test_media_is_found_after_moving_the_whole_folder(tmp_path, clips):
    old = tmp_path / "old"
    old.mkdir()
    shutil.copy(clips / "silent.mp4", old)
    project = Project()
    project.add_media(probe(old / "silent.mp4"))
    save_project(project, old / "p.forgecut")
    new = old.rename(tmp_path / "new")
    assert open_project(new / "p.forgecut").media[0].path == new / "silent.mp4"


def test_media_that_is_gone_stays_in_the_project(tmp_path, clips):
    shutil.copy(clips / "silent.mp4", tmp_path)
    project = Project()
    project.add_media(probe(tmp_path / "silent.mp4"))
    save_project(project, tmp_path / "p.forgecut")
    (tmp_path / "silent.mp4").unlink()
    assert open_project(tmp_path / "p.forgecut").media == project.media


def test_other_files_are_refused_with_a_clear_message(tmp_path):
    junk = tmp_path / "junk.forgecut"
    junk.write_bytes(b"hello" * 100)
    other = tmp_path / "other.forgecut"
    sqlite3.connect(other).execute("CREATE TABLE t (a)").connection.close()
    for file, message in ((junk, "damaged"), (other, "not a ForgeCut project"), (tmp_path / "no.forgecut", "no longer at")):
        with pytest.raises(ProjectError, match=message):
            open_project(file)


def test_a_project_from_a_newer_version_is_refused(tmp_path, clips):
    project = saved(tmp_path, clips)
    db = sqlite3.connect(project.path)
    db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(ProjectError, match="newer ForgeCut"):
        open_project(project.path)


def test_media_used_by_the_edit_cannot_be_removed(clips):
    item = probe(clips / "silent.mp4").model_copy(update={"id": "m1"})
    project = Project(media=[item], plan=full_plan())
    with pytest.raises(MediaInUse):
        project.remove_media("m1")


def test_settings_and_recent_projects(tmp_path):
    settings = Settings(tmp_path / "s.db")
    settings.set("volume", [40, True])
    for name in [*"abcdefghijkl", "b"]:
        settings.add_recent(tmp_path / name)
    again = Settings(tmp_path / "s.db")
    assert again.get("volume") == [40, True] and again.get("nothing", 7) == 7
    assert [p.name for p in again.recent()] == list("blkjihgfed")
