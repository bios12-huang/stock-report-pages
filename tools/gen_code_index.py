#!/usr/bin/env python3
"""Generate docs/CODE_INDEX.md and docs/CODE_SYMBOLS.md for one repository.

Generic and dependency-free (stdlib only), so the same file can be copied into
every repository of the project. Per-repository settings live in
tools/code_index_config.json; the hand-written navigation part lives in the file
named by config["guide"] (default docs/code_index_guide.md) and is pasted into
CODE_INDEX.md verbatim.

Usage (run from the repository root):
    python tools/gen_code_index.py            # regenerate both files
    python tools/gen_code_index.py --check    # exit 1 if the index is stale
    python tools/gen_code_index.py --init     # write starter config + guide

This tool only reads the repository. It never imports project code, so it cannot
change program behaviour, source locks or hash pins.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

CONFIG_REL = "tools/code_index_config.json"
DEFAULT_CONFIG = {
    "repo": "",
    "guide": "docs/code_index_guide.md",
    "index_out": "docs/CODE_INDEX.md",
    "symbols_out": "docs/CODE_SYMBOLS.md",
    # Files under these globs get a full row (lines, docstring) and symbols.
    "code_globs": ["*.py", "**/*.py", "**/*.js", "*.js", "**/*.html", "*.html"],
    # Directories that are data only: summarised as counts, never listed file by file.
    "data_dirs": [],
    # Paths never indexed at all.
    "exclude_globs": ["**/__pycache__/**", "**/*.pyc"],
    # Directories whose files are listed in the file table but without symbols.
    "no_symbol_dirs": ["tests/fixtures"],
    # Glob of test files (scanned for hash pins and test counts).
    "test_globs": ["tests/**/*.py", "test_*.py"],
    # JSON lock manifests: every string value that names a repo file is listed.
    "lock_manifests": [],
    # Branch-only work areas: {"branch", "label", "pr"}; listed via git diff vs base.
    "branch_areas": [],
    "base_branch": "main",
    "include_private_symbols": True,
}

PIN_RE = re.compile(r"""["']([\w./-]+\.(?:py|json|js|html|csv|md|txt|sql))["']\s*:\s*["']([0-9A-Fa-f]{64})["']""")
TEST_REF_RE = re.compile(r"\btest_\w+")
JS_FUNC_RE = re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", re.M)
JS_CONST_FUNC_RE = re.compile(r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)", re.M)


def git(root: Path, *args: str, check: bool = True) -> str:
    res = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res.stdout if res.returncode == 0 else ""


def match_any(path: str, globs) -> bool:
    for g in globs:
        if fnmatch.fnmatch(path, g):
            return True
        if g.endswith("/**") and (path + "/").startswith(g[:-2]):
            return True
    return False


def under_any(path: str, dirs) -> bool:
    return any(path == d or path.startswith(d.rstrip("/") + "/") for d in dirs)


def load_config(root: Path) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    p = root / CONFIG_REL
    if p.is_file():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    if not cfg["repo"]:
        cfg["repo"] = root.name
    return cfg


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")


def first_line(doc) -> str:
    if not doc:
        return ""
    for line in doc.strip().splitlines():
        line = line.strip()
        if line:
            return line.replace("|", "\\|")[:140]
    return ""


def py_info(text: str, private: bool):
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return {"doc": f"(SyntaxError: {exc.msg})", "symbols": []}
    syms = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if private or not node.name.startswith("_"):
                syms.append(("def", node.name, node.lineno, node.end_lineno, first_line(ast.get_docstring(node))))
        elif isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and (private or not n.name.startswith("_") or n.name == "__init__")]
            syms.append(("class", node.name, node.lineno, node.end_lineno, first_line(ast.get_docstring(node)), methods))
    return {"doc": first_line(ast.get_docstring(tree)), "symbols": syms}


def js_info(text: str):
    syms = []
    for rx in (JS_FUNC_RE, JS_CONST_FUNC_RE):
        for m in rx.finditer(text):
            syms.append(("function", m.group(1), text.count("\n", 0, m.start()) + 1, None, ""))
    syms.sort(key=lambda s: s[2])
    return {"doc": "", "symbols": syms}


def html_info(text: str):
    m = re.search(r"<title>(.*?)</title>", text, re.S | re.I)
    return {"doc": first_line(m.group(1)) if m else "", "symbols": []}


def workflow_info(text: str, test_names: set):
    name = re.search(r"^name:\s*(.+)$", text, re.M)
    on_block = re.search(r"^on:\s*\n((?:[ \t]+.*\n|\s*\n)+)", text, re.M)
    triggers = []
    if on_block:
        triggers = re.findall(r"^  ([a-z_]+):", on_block.group(1), re.M)
    else:
        inline = re.search(r"^on:\s*(.+)$", text, re.M)
        if inline:
            triggers = [t.strip(" []") for t in inline.group(1).split(",")]
    tests = sorted({t + ".py" for t in TEST_REF_RE.findall(text) if t + ".py" in test_names})
    return (name.group(1).strip().strip("'\"") if name else ""), triggers, tests


def manifest_paths(obj, files: set, out: list):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k in files:
                out.append(k)
            manifest_paths(v, files, out)
    elif isinstance(obj, list):
        for v in obj:
            manifest_paths(v, files, out)
    elif isinstance(obj, str) and obj in files:
        out.append(obj)


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def build(root: Path, cfg: dict):
    files = [f for f in git(root, "ls-files").splitlines() if f]
    outs = {cfg["index_out"], cfg["symbols_out"]}
    files = [f for f in files if f not in outs and not match_any(f, cfg["exclude_globs"])]
    fileset = set(files)
    data_dirs = cfg["data_dirs"]

    data_summary = defaultdict(lambda: [0, 0])
    code, other = [], []
    for f in files:
        dd = next((d for d in data_dirs if under_any(f, [d])), None)
        if dd:
            data_summary[dd][0] += 1
            try:
                data_summary[dd][1] += (root / f).stat().st_size
            except OSError:
                pass
        elif match_any(f, cfg["code_globs"]):
            code.append(f)
        else:
            other.append(f)

    infos = {}
    for f in code:
        p = root / f
        if not p.is_file():
            continue
        text = read_text(p)
        lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
        if under_any(f, cfg["no_symbol_dirs"]):
            info = {"doc": "", "symbols": []}
        elif f.endswith(".py"):
            info = py_info(text, cfg["include_private_symbols"])
        elif f.endswith(".js"):
            info = js_info(text)
        else:
            info = html_info(text)
        info["lines"] = lines
        infos[f] = info

    # hash pins in tests
    pins = defaultdict(list)
    test_counts = {}
    for f in files:
        if not match_any(f, cfg["test_globs"]) or not f.endswith(".py") or not (root / f).is_file():
            continue
        text = read_text(root / f)
        test_counts[f] = len(re.findall(r"^\s*(?:async\s+)?def (test_\w+)", text, re.M))
        for m in PIN_RE.finditer(text):
            if m.group(1) in fileset:
                pins[m.group(1)].append(f"{f}:{text.count(chr(10), 0, m.start()) + 1}")

    locks = {}
    for man in cfg["lock_manifests"]:
        p = root / man
        if p.is_file():
            found = []
            try:
                manifest_paths(json.loads(read_text(p)), fileset, found)
            except ValueError:
                pass
            locks[man] = sorted(set(found))

    workflows = []
    test_names = {Path(t).name for t in test_counts}
    test_names |= {Path(f).name for f in files if Path(f).name.startswith("test_")}
    for f in files:
        if f.startswith(".github/workflows/") and f.endswith((".yml", ".yaml")):
            workflows.append((f, *workflow_info(read_text(root / f), test_names)))

    branches = []
    for area in cfg["branch_areas"]:
        ref = f"origin/{area['branch']}"
        sha = git(root, "rev-parse", "--short", ref, check=False).strip()
        changed = []
        if sha:
            diff = git(root, "diff", "--name-status", f"origin/{cfg['base_branch']}...{ref}", check=False)
            for line in diff.splitlines():
                parts = line.split("\t")
                if len(parts) >= 2 and not parts[-1].startswith(("docs/", "tests/")):
                    changed.append((parts[0][0], parts[-1]))
        branches.append((area, sha, changed))

    return {"code": code, "other": other, "infos": infos, "data": dict(data_summary), "pins": dict(pins),
            "tests": test_counts, "locks": locks, "workflows": workflows, "branches": branches, "files": files}


def group_dir(f: str) -> str:
    return f.rsplit("/", 1)[0] if "/" in f else "(根目錄)"


def render_index(cfg: dict, data: dict, guide: str) -> str:
    out = []
    w = out.append
    w("## A. 自動產生：目錄總覽\n")
    counts = defaultdict(lambda: [0, 0])
    for f in data["code"] + data["other"]:
        d = f.split("/", 1)[0] if "/" in f else "(根目錄)"
        counts[d][0] += 1
        counts[d][1] += data["infos"].get(f, {}).get("lines", 0)
    w("| 目錄 | 檔案數 | 程式行數 |\n|---|---:|---:|")
    for d in sorted(counts):
        w(f"| `{d}` | {counts[d][0]} | {counts[d][1]} |")
    if data["data"]:
        w("\n資料目錄（只計數，不逐檔列出）：\n\n| 目錄 | 檔案數 | 大小 |\n|---|---:|---:|")
        for d in sorted(data["data"]):
            n, s = data["data"][d]
            w(f"| `{d}` | {n} | {human_size(s)} |")

    w("\n## B. 自動產生：程式檔清單（行數＋模組說明首行）\n")
    w("符號（函式／類別與行號）在 CODE_SYMBOLS.md；搜尋：`grep -n \"名稱\" " + cfg["symbols_out"] + "`。\n")
    by_dir = defaultdict(list)
    for f in data["code"]:
        if f in data["infos"] and not under_any(f, cfg["no_symbol_dirs"]) and not match_any(f, cfg["test_globs"]):
            by_dir[group_dir(f)].append(f)
    for d in sorted(by_dir):
        rows = by_dir[d]
        w(f"### `{d}`（{len(rows)}）\n\n| 檔案 | 行 | 說明 |\n|---|---:|---|")
        for f in sorted(rows):
            i = data["infos"][f]
            w(f"| `{Path(f).name}` | {i['lines']} | {i['doc']} |")
        w("")

    w("## C. 自動產生：鎖定檔與 SHA-256 釘選\n")
    w("改動下列檔案會讓對應測試失敗；動之前要有明確授權，並同步更新釘選（理由寫進測試註解）。\n")
    if data["pins"]:
        w("| 被釘選檔案 | 釘選位置（測試:行） |\n|---|---|")
        for f in sorted(data["pins"]):
            w(f"| `{f}` | {', '.join('`' + x + '`' for x in data['pins'][f])} |")
    else:
        w("（測試中未偵測到 \"路徑\": \"64位hex\" 形式的釘選。）")
    for man, paths in data["locks"].items():
        w(f"\n來源鎖清單 `{man}`（{len(paths)} 檔）：" + ("、".join(f"`{p}`" for p in paths) or "（無）"))

    w("\n## D. 自動產生：測試與 CI\n")
    total = sum(data["tests"].values())
    w(f"測試檔 {len(data['tests'])} 個，`def test_*` 共 {total} 個。完整清單見 CODE_SYMBOLS.md 的 tests 段。\n")
    if data["workflows"]:
        w("| Workflow | 名稱 | 觸發 | 引用的測試檔 |\n|---|---|---|---|")
        for f, name, trig, tests in sorted(data["workflows"]):
            t = ", ".join(tests[:12]) + (f" …共{len(tests)}" if len(tests) > 12 else "")
            w(f"| `{Path(f).name}` | {name} | {', '.join(trig)} | {t} |")

    if data["branches"]:
        w("\n## E. 自動產生：尚未合併的分支工作區\n")
        w("這些程式碼不在預設分支，上面 A–D 不含。清單是 `git diff base...branch`（排除 docs/、tests/），需先 `git fetch origin <branch>`。\n")
        for area, sha, changed in data["branches"]:
            pr = f"，PR #{area['pr']}" if area.get("pr") else ""
            head = f"`{area['branch']}` @ {sha}" if sha else f"`{area['branch']}`（本機未 fetch，未列出）"
            w(f"### {area['label']}（{head}{pr}）\n")
            if not changed:
                w("- （預設分支以外沒有程式檔變動，只有資料／docs／tests）")
            else:
                dirs = defaultdict(list)
                for st, f in changed:
                    dirs[group_dir(f)].append(("+" if st == "A" else "~") + Path(f).name)
                for d in sorted(dirs):
                    names = dirs[d]
                    shown = " ".join(f"`{n}`" for n in names[:60])
                    more = f" …共 {len(names)} 檔" if len(names) > 60 else ""
                    w(f"- `{d}/`（{len(names)}）：{shown}{more}")
            w("")
        w("（+ 新增、~ 修改）")

    return guide.rstrip() + "\n\n---\n\n" + "\n".join(out).rstrip() + "\n"


def render_symbols(cfg: dict, data: dict) -> str:
    out = []
    w = out.append
    w("格式：`L起-迄 名稱` — 說明首行。類別下列方法名。只含頂層定義。\n")
    for f in sorted(data["infos"]):
        i = data["infos"][f]
        if not i["symbols"] or match_any(f, cfg["test_globs"]):
            continue
        w(f"### `{f}`（{i['lines']} 行）")
        for s in i["symbols"]:
            span = f"L{s[2]}" + (f"-{s[3]}" if s[3] else "")
            desc = f" — {s[4]}" if s[4] else ""
            if s[0] == "class":
                meth = (" ｜方法：" + ", ".join(s[5][:40]) + (" …" if len(s[5]) > 40 else "")) if s[5] else ""
                w(f"- {span} class `{s[1]}`{desc}{meth}")
            else:
                w(f"- {span} `{s[1]}`{desc}")
        w("")
    w("## tests\n")
    w("| 測試檔 | test 數 |\n|---|---:|")
    for f in sorted(data["tests"]):
        w(f"| `{f}` | {data['tests'][f]} |")
    return "\n".join(out).rstrip() + "\n"


def header(cfg: dict, root: Path, kind: str) -> str:
    sha = git(root, "rev-parse", "HEAD", check=False).strip() or "unknown"
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
    return (f"# {cfg['repo']} {kind}\n\n"
            f"<!-- AUTO-GENERATED by tools/gen_code_index.py. Edit {cfg['guide']} or {CONFIG_REL}, not this file. -->\n"
            f"> 產生自 commit `{sha[:12]}`（分支 `{branch}`）。程式碼改動後此索引可能過時："
            f"`python tools/gen_code_index.py --check` 檢查、`python tools/gen_code_index.py` 重產。\n\n")


def strip_header(text: str) -> str:
    parts = text.split("\n\n", 2)
    body = parts[2] if len(parts) == 3 else text
    # Section E depends on which branches are fetched locally; --check ignores it.
    return body.split("\n## E. ", 1)[0]


STARTER_GUIDE = """## 0. 怎麼用這份索引

1. 先讀本段（人工導覽）找到功能對應的檔案。
2. 要找函式行號：`grep -n "函式名" docs/CODE_SYMBOLS.md`。
3. 動檔前看 C 段（鎖定檔與 SHA-256 釘選）。

## 1. 功能 → 檔案對照

| 功能 | 入口 | 主要模組 | 測試 |
|---|---|---|---|
| （待填） | | | |

## 2. 測試本機跑法

（待填）

## 3. 跨 repo 資料流

（待填）
"""


def cmd_init(root: Path):
    cfgp = root / CONFIG_REL
    cfgp.parent.mkdir(parents=True, exist_ok=True)
    if not cfgp.exists():
        cfg = {k: v for k, v in DEFAULT_CONFIG.items() if k not in ("index_out", "symbols_out")}
        cfg["repo"] = root.name
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {CONFIG_REL}")
    guide = root / load_config(root)["guide"]
    if not guide.exists():
        guide.parent.mkdir(parents=True, exist_ok=True)
        guide.write_text(STARTER_GUIDE, encoding="utf-8")
        print(f"wrote {guide.relative_to(root)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=".", help="repository root (default: current directory)")
    ap.add_argument("--check", action="store_true", help="exit 1 when the generated files are stale")
    ap.add_argument("--init", action="store_true", help="write starter config and guide, then exit")
    args = ap.parse_args(argv)
    root = Path(git(Path(args.root).resolve(), "rev-parse", "--show-toplevel").strip())
    if args.init:
        cmd_init(root)
        return 0
    cfg = load_config(root)
    gp = root / cfg["guide"]
    guide = read_text(gp) if gp.is_file() else STARTER_GUIDE
    data = build(root, cfg)
    results = {
        cfg["index_out"]: render_index(cfg, data, guide),
        cfg["symbols_out"]: render_symbols(cfg, data),
    }
    kinds = {cfg["index_out"]: "程式碼索引（CODE_INDEX）", cfg["symbols_out"]: "符號表（CODE_SYMBOLS）"}
    stale = []
    for rel, body in results.items():
        p = root / rel
        if args.check:
            if not p.is_file() or strip_header(read_text(p)) != strip_header(header(cfg, root, kinds[rel]) + body):
                stale.append(rel)
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(header(cfg, root, kinds[rel]) + body, encoding="utf-8", newline="\n")
        print(f"wrote {rel} ({len(body.encode('utf-8')) // 1024} KB)")
    if args.check:
        if stale:
            print("stale: " + ", ".join(stale) + " — run python tools/gen_code_index.py")
            return 1
        print("index up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
