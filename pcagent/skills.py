# -*- coding: utf-8 -*-
"""Загрузка и выбор проектных SKILL.md-инструкций."""
import pathlib
import re

SKILLS_DIR = pathlib.Path(__file__).resolve().parent.parent / "skills"


def _parse_frontmatter(text):
    meta = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            body = parts[2].strip()
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip().lower()] = value.strip().strip("\"'")
    name = meta.get("name", "")
    description = meta.get("description", "")
    keywords = []
    raw = meta.get("keywords", "")
    if raw:
        keywords = [x.strip().strip("\"'") for x in re.split(r"[;,]", raw) if x.strip()]
    return name, description, keywords, body


def load_skill(path):
    p = pathlib.Path(path)
    if not p.is_file():
        return None
    text = p.read_text(encoding="utf-8-sig")
    name, description, keywords, body = _parse_frontmatter(text)
    return {
        "name": name or p.parent.name,
        "description": description,
        "keywords": keywords,
        "body": body[:8000],
        "path": str(p),
    }


def discover_skills(skills_dir=None):
    root = pathlib.Path(skills_dir or SKILLS_DIR)
    out = []
    if not root.is_dir():
        return out
    for p in sorted(root.glob("*/SKILL.md")):
        skill = load_skill(p)
        if skill:
            out.append(skill)
    return out


def matches_skill(skill, task):
    text = str(task or "").strip()
    if not text:
        return False
    hay = text.lower()
    for keyword in skill.get("keywords", []):
        if re.search(keyword, hay, re.I):
            return True
    name = skill["name"].lower()
    return bool(name and re.search(r"\b" + re.escape(name) + r"\b", hay, re.I))


def route_skills(task, skills_dir=None):
    return [s for s in discover_skills(skills_dir) if matches_skill(s, task)]


def skill_prompt(task, skills_dir=None, limit=12000):
    selected = route_skills(task, skills_dir)
    if not selected:
        return ""
    blocks = []
    for skill in selected:
        title = skill["name"]
        if skill["description"]:
            title += " — " + skill["description"]
        blocks.append(f"### Скилл: {title}\n{skill['body']}")
    body = "\n\n".join(blocks)
    if len(body) > limit:
        body = body[:limit] + "\n…[скилл обрезан]"
    return "\n\nАКТИВНЫЕ SKILL.md ИНСТРУКЦИИ (применяй только к этой задаче):\n" + body
