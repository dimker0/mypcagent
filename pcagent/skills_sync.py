# -*- coding: utf-8 -*-
"""Download and atomically install the upstream skills shipped with the app."""
import io
import os
import pathlib
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile


SKILLS_DIR = pathlib.Path(__file__).resolve().parent.parent / "skills"
VENDOR_DIR = SKILLS_DIR / "vendor"
UPSTREAMS = (
    ("gamedev-skills", "awesome-gamedev-agent-skills", ("router", "skills")),
    ("Leonxlnx", "taste-skill", ("skills/taste-skill",)),
    ("pbakaus", "impeccable", (".agents/skills/impeccable",)),
    ("emilkowalski", "skills", ("skills",)),
    ("nextlevelbuilder", "ui-ux-pro-max-skill", ("cli/assets/skills",)),
)
ARCHIVE_URL = "https://codeload.github.com/{}/{}/zip/refs/heads/main"


class SkillsSyncError(RuntimeError):
    """A download or archive could not be installed as a skills source."""


def _extract_repository(archive_bytes, owner, repo, destination, include_paths):
    try:
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
    except zipfile.BadZipFile as exc:
        raise SkillsSyncError("GitHub вернул некорректный ZIP для {}/{}.".format(owner, repo)) from exc

    license_names = []
    with archive:
        members = archive.infolist()
        roots = {member.filename.split("/", 1)[0] for member in members if "/" in member.filename}
        if len(roots) != 1:
            raise SkillsSyncError("Не удалось определить корень архива {}/{}.".format(owner, repo))
        archive_root = next(iter(roots)) + "/"
        for member in members:
            relative = member.filename[len(archive_root):] if member.filename.startswith(archive_root) else ""
            if not relative:
                continue
            relative_path = relative.rstrip("/")
            is_root_legal_file = (
                "/" not in relative_path
                and pathlib.PurePosixPath(relative_path).name.lower().startswith(("license", "copying", "notice"))
                and not member.is_dir()
            )
            included = any(
                relative_path == prefix or relative_path.startswith(prefix + "/")
                for prefix in include_paths
            )
            if not (is_root_legal_file or included):
                continue
            target = (destination / relative).resolve()
            if not target.is_relative_to(destination.resolve()):
                raise SkillsSyncError("В архиве {}/{} найден небезопасный путь.".format(owner, repo))
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            if "/" not in relative_path and pathlib.PurePosixPath(relative_path).name.lower().startswith(("license", "copying")):
                license_names.append(target)
    if not license_names:
        raise SkillsSyncError("В репозитории {}/{} не найдена лицензия.".format(owner, repo))
    if not any(destination.rglob("SKILL.md")):
        raise SkillsSyncError("В выбранных каталогах {}/{} не найдены SKILL.md.".format(owner, repo))
    canonical_license = destination / "LICENSE"
    if not canonical_license.exists():
        shutil.copyfile(license_names[0], canonical_license)


def sync_skills():
    """Fetch all configured upstreams, then atomically replace the checked-in vendor tree."""
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    stage = pathlib.Path(tempfile.mkdtemp(prefix=".vendor-", dir=str(SKILLS_DIR)))
    backup = SKILLS_DIR / ".vendor-previous"
    installed = False
    try:
        for owner, repo, include_paths in UPSTREAMS:
            request = urllib.request.Request(
                ARCHIVE_URL.format(owner, repo),
                headers={"User-Agent": "PC-Agent-skills-sync"},
            )
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    archive_bytes = response.read()
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise SkillsSyncError("Не удалось скачать {}/{}: {}".format(owner, repo, exc)) from exc
            _extract_repository(archive_bytes, owner, repo, stage / repo, include_paths)

        if backup.exists():
            shutil.rmtree(backup)
        if VENDOR_DIR.exists():
            os.replace(str(VENDOR_DIR), str(backup))
        try:
            os.replace(str(stage), str(VENDOR_DIR))
        except OSError:
            if backup.exists() and not VENDOR_DIR.exists():
                os.replace(str(backup), str(VENDOR_DIR))
            raise
        installed = True
        if backup.exists():
            shutil.rmtree(backup)
        return [repo for _, repo, _ in UPSTREAMS]
    except SkillsSyncError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise SkillsSyncError("Не удалось установить upstream skills: {}".format(exc)) from exc
    finally:
        if not installed and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def main():
    try:
        repositories = sync_skills()
    except SkillsSyncError as exc:
        print("Ошибка синхронизации скиллов: {}".format(exc), file=sys.stderr)
        return 1
    print("Скиллы обновлены: {}".format(", ".join(repositories)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
