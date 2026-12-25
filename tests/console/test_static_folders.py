"""The console's folder layout: every import resolves, and a page folder is reached only from
inside itself or from the router table in `app.js`."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "static"
SPECIFIER = re.compile(r"""\bfrom\s*["']([/.][^"'\s]+)["']|^\s*import\s*["']([/.][^"'\s]+)["']"""
                       r"""|\bimport\(\s*["'`]([/.][^"'`\s]+)["'`]\s*\)""", re.MULTILINE)
COMMENT = re.compile(r"/\*.*?\*/|^\s*//.*?$", re.DOTALL | re.MULTILINE)


def _targets(module: Path, static: Path) -> list[Path]:
    """The files `module` imports, as paths under `static` (existing or not)."""
    text = COMMENT.sub("", module.read_text(encoding="utf-8"))
    return [static.parent / spec.lstrip("/") if spec.startswith("/")
            else (module.parent / spec).resolve()
            for spec in (next(filter(None, m.groups())) for m in SPECIFIER.finditer(text))]


def layout_problems(static: Path) -> list[str]:
    """Each import that names no file, or that reaches into another page's folder."""
    problems = []
    for module in sorted(static.rglob("*.js")):
        here = module.relative_to(static)
        for target in _targets(module, static):
            if not target.is_file():
                problems.append(f"{here}: {target} does not exist")
            elif here.as_posix() != "app.js" and target.is_relative_to(static / "views"):
                page = target.relative_to(static).parts[:2]
                if here.parts[:2] != page:
                    problems.append(f"{here}: reaches into {'/'.join(page)}")
    return problems


def test_every_import_resolves_and_no_page_folder_is_reached_from_outside():
    """What two pages share lives under `components/`, `data/` or `lib/`."""
    assert sum(len(_targets(p, STATIC)) for p in STATIC.rglob("*.js")) > 500
    assert layout_problems(STATIC) == []


def test_a_missing_module_and_a_cross_page_import_are_both_named(tmp_path):
    static = tmp_path / "static"
    for rel, text in {
        "app.js": 'import "/static/views/run/page.js";\n',
        "views/run/page.js": 'import { a } from "/static/views/run/rail.js";\n',
        "views/run/rail.js": 'export const a = () => import("/static/views/gone.js");\n',
        "components/ui/b.js": 'import {\n  a,\n} from "/static/views/run/rail.js";\n',
    }.items():
        (static / rel).parent.mkdir(parents=True, exist_ok=True)
        (static / rel).write_text(text, encoding="utf-8")
    missing, crossing = sorted(layout_problems(static), reverse=True)
    assert missing.startswith("views/run/rail.js") and missing.endswith("does not exist")
    assert crossing == "components/ui/b.js: reaches into views/run"
