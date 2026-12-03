# -*- coding: utf-8 -*-
"""Загрузка и выбор проектных SKILL.md-инструкций."""
import pathlib
import re

GAMEDEV_REPO = "awesome-gamedev-agent-skills"
GAME_TASK_RE = re.compile(r"\b(?:игр\w*|game\w*|gamedev|pygame|godot|phaser)\b|three\.js", re.I)
FRONTEND_TASK_RE = re.compile(
    r"\b(?:front[- ]?end|ui|ux|interface|website|web\s+page|landing\s+page|site)\b|"
    r"сайт\w*|страниц\w*|интерфейс\w*|дизайн\w*",
    re.I,
)
FRONTEND_SKILLS = (
    ("taste-skill", "design-taste-frontend"),
    ("impeccable", "impeccable"),
    ("skills", "emil-design-eng"),
    ("ui-ux-pro-max-skill", "ui-styling"),
)
DESCRIPTION_STOPWORDS = {
    "about", "after", "also", "and", "any", "app", "apps", "are", "build", "building", "can",
    "code", "create", "design", "does", "each", "file", "files", "find", "for", "from", "help",
    "into", "make", "making", "more", "need", "only", "other", "project", "read", "should",
    "that", "their", "then", "there", "these", "this", "those", "through", "when", "where",
    "which", "with", "work", "working", "you", "your",
}
GAME_ENGINE_SKILLS = {
    "pygame": {"pygame-core"},
    "phaser": {"phaser-core"},
    "three.js": {"threejs-scene-setup"},
}


def default_skills_dir():
    from . import state
    return state.CONF_DIR / "skills"


def _parse_frontmatter(text):
    lines = text.splitlines()
    meta = {}
    body = text
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is not None:
            body = "\n".join(lines[end + 1:]).strip()
            i = 1
            while i < end:
                match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", lines[i])
                if not match:
                    i += 1
                    continue
                key, raw = match.group(1).lower(), match.group(2).strip()
                if raw in ("|", ">", "|-", ">-"):
                    block = []
                    i += 1
                    while i < end and (not lines[i].strip() or lines[i][:1].isspace()):
                        block.append(lines[i].strip())
                        i += 1
                    meta[key] = (" " if raw.startswith(">") else "\n").join(x for x in block if x)
                    continue
                if key == "keywords" and not raw:
                    values = []
                    i += 1
                    while i < end:
                        item = re.match(r"^\s+-\s*(.*?)\s*$", lines[i])
                        if not item:
                            break
                        values.append(_yaml_scalar(item.group(1)))
                        i += 1
                    meta[key] = values
                    continue
                meta[key] = raw
                i += 1
    name = _yaml_scalar(meta.get("name", ""))
    description = _yaml_scalar(meta.get("description", ""))
    raw_keywords = meta.get("keywords", [])
    if isinstance(raw_keywords, list):
        keywords = [_yaml_scalar(value) for value in raw_keywords]
    else:
        raw_keywords = str(raw_keywords).strip()
        if raw_keywords.startswith("[") and raw_keywords.endswith("]"):
            keywords = [_yaml_scalar(value) for value in _split_yaml_list(raw_keywords[1:-1])]
        elif raw_keywords:
            keywords = [_yaml_scalar(value) for value in re.split(r"[;,]", raw_keywords) if value.strip()]
        else:
            keywords = []
    return name, description, keywords, body


def _yaml_scalar(value):
    value = str(value).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        quote = value[0]
        value = value[1:-1]
        if quote == "'":
            value = value.replace("''", "'")
        else:
            value = value.replace(r"\"", '"').replace(r"\\", "\\")
    return value


def _split_yaml_list(value):
    parts, current = [], []
    quote = None
    for char in value:
        if char in ("'", '"'):
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
        if char == "," and quote is None:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    if current:
        parts.append("".join(current).strip())
    return parts


def _vendor_repository(skill):
    parts = pathlib.Path(skill["path"]).resolve().parts
    try:
        return parts[parts.index("vendor") + 1]
    except (ValueError, IndexError):
        return None


def _game_engine(task):
    task = str(task or "").lower()
    if re.search(r"\bpygame(?:-ce)?\b", task):
        return "pygame"
    if re.search(r"\bphaser\b", task):
        return "phaser"
    if re.search(r"three\.js", task):
        return "three.js"
    if re.search(r"\bgodot\b", task):
        return "godot"
    return None


def _game_skill_relevant(skill, task, engine):
    name = skill["name"].lower()
    if engine in GAME_ENGINE_SKILLS and name in GAME_ENGINE_SKILLS[engine]:
        return True
    if engine == "godot":
        if re.search(r"\b(?:3d|three-dimensional)\b", task, re.I) and name == "godot-3d-essentials":
            return True
        if re.search(r"\b(?:2d|platformer)\b|платформер", task, re.I) and name == "godot-2d-movement":
            return True
        if name == "godot-gdscript":
            return True
    task_terms = set(re.findall(r"[^\W_]+(?:[.+#][^\W_]+)*", str(task or "").lower()))
    excluded = {"pygame", "godot", "phaser", "three.js", "game", "игр", "игру", "игра", "игры"}
    task_terms = {
        term for term in task_terms
        if len(term) >= 4 and term not in DESCRIPTION_STOPWORDS and term not in excluded
    }
    name_terms = set(re.findall(r"[^\W_]+", name))
    description_terms = set(re.findall(r"[^\W_]+(?:[.+#][^\W_]+)*", skill["description"].lower()))
    return bool(task_terms & name_terms) or len(task_terms & description_terms) >= 2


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
    root = pathlib.Path(skills_dir) if skills_dir is not None else default_skills_dir()
    out = []
    if not root.is_dir():
        return out
    seen = set()
    for p in sorted(root.rglob("SKILL.md")):
        if any(
            part.lower() in ("test", "tests", "fixtures")
            or part.startswith((".vendor-", ".vendor-previous"))
            for part in p.parts
        ):
            continue
        skill = load_skill(p)
        if skill:
            repository = _vendor_repository(skill)
            identity = (repository, skill["name"]) if repository else (None, str(p.resolve()))
            if identity in seen:
                continue
            seen.add(identity)
            out.append(skill)
    return out


def matches_skill(skill, task):
    text = str(task or "").strip()
    if not text:
        return False
    hay = text.lower()
    name = skill.get("name", "")
    description = skill.get("description", "")
    for term in (name, description) + tuple(skill.get("keywords", [])):
        if term and re.search(re.escape(term), hay, re.I):
            return True
    name_terms = re.findall(r"[^\W_]+", name.lower())
    if any(re.search(r"\b" + re.escape(term) + r"\b", hay, re.I) for term in name_terms if len(term) >= 3):
        return True
    task_terms = set(re.findall(r"[^\W_]+(?:[.+#][^\W_]+)*", hay))
    description_terms = set(re.findall(r"[^\W_]+(?:[.+#][^\W_]+)*", description.lower()))
    relevant_terms = {
        term for term in task_terms
        if len(term) >= 4 and term not in DESCRIPTION_STOPWORDS
    }
    return len(relevant_terms & description_terms) >= 2


def route_skills(task, skills_dir=None):
    discovered = discover_skills(skills_dir)
    is_game = bool(GAME_TASK_RE.search(str(task or "")))
    selected = [
        s for s in discovered
        if _vendor_repository(s) != GAMEDEV_REPO and matches_skill(s, task)
    ]
    if is_game:
        engine = _game_engine(task)
        selected.extend(
            s for s in discovered
            if _vendor_repository(s) == GAMEDEV_REPO and _game_skill_relevant(s, task, engine)
        )
    root = pathlib.Path(skills_dir) if skills_dir is not None else default_skills_dir()
    if is_game:
        router_path = (root / "vendor" / GAMEDEV_REPO / "router" / "SKILL.md").resolve()
        router = next((s for s in discovered if pathlib.Path(s["path"]).resolve() == router_path), None)
        if router and router not in selected:
            selected.insert(0, router)
    if FRONTEND_TASK_RE.search(str(task or "")):
        frontend_selected = []
        for repository, name in FRONTEND_SKILLS:
            skill = next((
                s for s in discovered
                if _vendor_repository(s) == repository and s["name"].lower() == name
            ), None)
            if skill:
                frontend_selected.append(skill)
        selected = frontend_selected + [s for s in selected if s not in frontend_selected]
    return selected


def skill_prompt(task, skills_dir=None, limit=36000):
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
