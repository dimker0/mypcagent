# -*- coding: utf-8 -*-
"""Download, verify, and atomically install upstream skills in the user's cache."""
import hashlib
import hmac
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile


SOURCES_FILE = pathlib.Path(__file__).with_name("skills_sources.json")
UPSTREAMS = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))


class SkillsSyncError(RuntimeError):
    """A download or archive could not be installed as a skills source."""


def vendor_dir():
    from . import state
    return state.CONF_DIR / "skills" / "vendor"


def _verify_archive(archive_bytes, expected_sha256, owner, repo):
    actual = hashlib.sha256(archive_bytes).hexdigest()
    if not hmac.compare_digest(actual, expected_sha256.lower()):
        raise SkillsSyncError("SHA-256 архива {}/{} не совпадает.".format(owner, repo))
    return archive_bytes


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
    """Fetch pinned upstreams, verify them, then atomically replace the user's skills cache."""
    destination = vendor_dir()
    skills_root = destination.parent
    skills_root.mkdir(parents=True, exist_ok=True)
    stage = pathlib.Path(tempfile.mkdtemp(prefix=".vendor-", dir=str(skills_root)))
    backup = skills_root / ".vendor-previous"
    installed = False
    try:
        for source in UPSTREAMS:
            owner, repo = source["owner"], source["repo"]
            request = urllib.request.Request(
                "https://codeload.github.com/{}/{}/zip/{}".format(owner, repo, source["commit"]),
                headers={"User-Agent": "PC-Agent-skills-sync"},
            )
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    archive_bytes = response.read()
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise SkillsSyncError("Не удалось скачать {}/{}: {}".format(owner, repo, exc)) from exc
            _verify_archive(archive_bytes, source["sha256"], owner, repo)
            _extract_repository(archive_bytes, owner, repo, stage / repo, tuple(source["include_paths"]))

        if backup.exists():
            shutil.rmtree(backup)
        if destination.exists():
            os.replace(str(destination), str(backup))
        try:
            os.replace(str(stage), str(destination))
        except OSError:
            if backup.exists() and not destination.exists():
                os.replace(str(backup), str(destination))
            raise
        installed = True
        if backup.exists():
            shutil.rmtree(backup)
        return [source["repo"] for source in UPSTREAMS]
    except SkillsSyncError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise SkillsSyncError("Не удалось установить upstream skills: {}".format(exc)) from exc
    finally:
        if not installed and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def ensure_skills():
    """Download skills on first startup; leave an existing cache untouched."""
    destination = vendor_dir()
    if destination.is_dir() and any(destination.rglob("SKILL.md")):
        return []
    return sync_skills()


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
