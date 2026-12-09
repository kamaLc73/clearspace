"""Project junk finder: rebuildable folders inside code projects.

A folder only counts as junk when its project shows the matching marker (for example
node_modules next to package.json, target next to Cargo.toml, a venv with pyvenv.cfg).
"""
import glob
import os
import shutil
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from clearspace.core import cleaner

# Folders never walked into: app data, tool installs, editor extensions, version control.
SKIP_NAMES = {
    "appdata", ".git", ".svn", ".hg", ".vscode", ".cursor", ".antigravity", ".nuget", ".cargo", ".rustup",
    ".m2", ".conda", "anaconda3", "miniconda3", "scoop", "$recycle.bin", "system volume information",
    "windows", "program files", "program files (x86)", "programdata", "onedrivetemp", ".cache", ".local",
    "site-packages", "dist-packages", "conda-meta", "pkgs",
}

PY_REQ = ("requirements.txt", "pyproject.toml", "Pipfile", "poetry.lock", "setup.py", "environment.yml", "uv.lock")
JS_PROJ = ("package.json",)


def _has(d, *names):
    return any(os.path.exists(os.path.join(d, n)) for n in names)


def _has_glob(d, *patterns):
    return any(glob.glob(os.path.join(glob.escape(d), p)) for p in patterns)


def _venv(junk_dir, project):
    return os.path.isfile(os.path.join(junk_dir, "pyvenv.cfg"))


# name -> list of (kind, matches(junk_dir, project_dir), rebuild hint, level)
#   level: "safe" = rebuilt by a normal install/build, "review" = check first
RULES = {
    "node_modules": [("Node packages", lambda j, p: _has(p, *JS_PROJ), "npm install", "safe")],
    ".venv": [("Python virtual env", _venv, "python -m venv .venv  then  pip install -r requirements.txt", "venv")],
    "venv": [("Python virtual env", _venv, "python -m venv venv  then  pip install -r requirements.txt", "venv")],
    "env": [("Python virtual env", _venv, "python -m venv env  then  pip install -r requirements.txt", "venv")],
    "__pycache__": [("Python bytecode", lambda j, p: True, "Created again automatically", "safe")],
    ".pytest_cache": [("Test cache", lambda j, p: True, "Created again automatically", "safe")],
    ".mypy_cache": [("Type-check cache", lambda j, p: True, "Created again automatically", "safe")],
    ".ruff_cache": [("Lint cache", lambda j, p: True, "Created again automatically", "safe")],
    ".tox": [("Tox environments", lambda j, p: True, "tox", "safe")],
    ".nox": [("Nox environments", lambda j, p: True, "nox", "safe")],
    ".ipynb_checkpoints": [("Notebook autosaves", lambda j, p: True, "Jupyter saves them again", "review")],
    "htmlcov": [("Coverage report", lambda j, p: True, "Run tests with coverage", "safe")],
    "coverage": [("Coverage report", lambda j, p: _has(p, *JS_PROJ), "Run tests with coverage", "safe")],
    ".next": [("Next.js build", lambda j, p: _has(p, *JS_PROJ), "npm run build", "safe")],
    ".nuxt": [("Nuxt build", lambda j, p: _has(p, *JS_PROJ), "npm run build", "safe")],
    ".svelte-kit": [("SvelteKit build", lambda j, p: _has(p, *JS_PROJ), "npm run build", "safe")],
    ".angular": [("Angular cache", lambda j, p: _has(p, *JS_PROJ), "Created again automatically", "safe")],
    ".parcel-cache": [("Parcel cache", lambda j, p: _has(p, *JS_PROJ), "Created again automatically", "safe")],
    ".turbo": [("Turborepo cache", lambda j, p: _has(p, *JS_PROJ), "Created again automatically", "safe")],
    ".expo": [("Expo cache", lambda j, p: _has(p, *JS_PROJ), "Created again automatically", "safe")],
    ".dart_tool": [("Dart tool cache", lambda j, p: _has(p, "pubspec.yaml"), "flutter pub get", "safe")],
    ".gradle": [("Gradle project cache", lambda j, p: _has(p, "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"), "gradle build", "safe")],
    "target": [("Rust build output", lambda j, p: _has(p, "Cargo.toml"), "cargo build", "safe"),
               ("Maven build output", lambda j, p: _has(p, "pom.xml"), "mvn package", "safe")],
    "build": [("Gradle build output", lambda j, p: _has(p, "build.gradle", "build.gradle.kts"), "gradle build", "safe"),
              ("Flutter build output", lambda j, p: _has(p, "pubspec.yaml"), "flutter build", "safe"),
              ("CMake build output", lambda j, p: _has(p, "CMakeLists.txt"), "cmake --build", "review"),
              ("JS build output", lambda j, p: _has(p, *JS_PROJ), "npm run build", "review"),
              ("Python build output", lambda j, p: _has(p, "setup.py", "pyproject.toml"), "pip install .  or  python -m build", "safe")],
    "dist": [("JS build output", lambda j, p: _has(p, *JS_PROJ), "npm run build", "review"),
             ("Python packages built", lambda j, p: _has(p, "setup.py", "pyproject.toml"), "python -m build", "review")],
    "bin": [(".NET build output", lambda j, p: _has_glob(p, "*.csproj", "*.fsproj", "*.vbproj"), "dotnet build", "safe")],
    "obj": [(".NET build temp", lambda j, p: _has_glob(p, "*.csproj", "*.fsproj", "*.vbproj"), "dotnet build", "safe")],
}
JUNK_NAMES = set(RULES)


def long_path(p):
    p = os.path.abspath(p)
    return p if p.startswith("\\\\?\\") else "\\\\?\\" + p


def _dir_size(path):
    size = files = 0
    stack = [long_path(path)]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                    if st.st_file_attributes & 0x400:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        size += st.st_size
                        files += 1
                except OSError:
                    continue
    return size, files


PROJECT_MARKERS = PY_REQ + JS_PROJ + ("Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle",
                                     "settings.gradle.kts", "pubspec.yaml", "CMakeLists.txt", "go.mod", ".git")


def _project_root(d, stop, cache):
    """Nearest folder at or above d (not above the search root) that looks like a project."""
    start = d
    chain = []
    while True:
        if d in cache:
            found = cache[d]
            break
        chain.append(d)
        if _has(d, *PROJECT_MARKERS):
            found = d
            break
        parent = os.path.dirname(d)
        if os.path.normcase(d) == os.path.normcase(stop) or parent == d:
            found = None
            break
        d = parent
    for c in chain:
        cache[c] = found
    return found or start


def _last_activity(project):
    """Newest modification among the project's own top-level items (junk folders ignored)."""
    newest = 0.0
    try:
        with os.scandir(project) as it:
            for e in it:
                if e.name.lower() in JUNK_NAMES or e.name.startswith(".git"):
                    continue
                try:
                    newest = max(newest, e.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    pass
    except OSError:
        pass
    return newest


class ProjectJunkFinder:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.state, self.stage = "idle", ""
        self.root = None
        self.dirs_walked = 0
        self.found = 0
        self.measured = 0
        self.started = self.finished = 0.0
        self.items = []
        self._cancel = False

    def start(self, path):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            raise ValueError(f"Not a folder: {path}")
        if self.state == "running":
            raise RuntimeError("A project search is already running")
        self.reset()
        self.root, self.state, self.started = path, "running", time.time()
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self):
        self._cancel = True

    def status(self):
        end = self.finished or time.time()
        return {"state": self.state, "stage": self.stage, "root": self.root, "dirs": self.dirs_walked,
                "found": self.found, "measured": self.measured,
                "elapsed": round(end - self.started, 1) if self.started else 0}

    def results(self):
        projects = {}
        for it in self.items:
            p = projects.setdefault(it["project"], {
                "path": it["project"], "name": os.path.basename(it["project"]) or it["project"],
                "last_active": it["last_active"], "size": 0, "junk": []})
            p["junk"].append(it)
            p["size"] += it["size"]
        out = sorted(projects.values(), key=lambda p: p["size"], reverse=True)
        for p in out:
            p["junk"].sort(key=lambda j: j["size"], reverse=True)
        return {"root": self.root, "projects": out, "total": sum(p["size"] for p in out)}

    # ------------------------------------------------------------ search
    def _run(self):
        try:
            self.stage = "Looking for projects"
            found = self._walk()
            if self._cancel:
                return self._finish("cancelled")
            self.stage = "Measuring folders"
            with ThreadPoolExecutor(max_workers=8) as pool:
                for item, (size, files) in zip(found, pool.map(lambda f: self._measure(f["path"]), found)):
                    item["size"], item["files"] = size, files
            if self._cancel:
                return self._finish("cancelled")
            self.items = [f for f in found if f["size"] > 0]
            self._finish("done")
        except Exception as e:
            self.stage = f"Error: {e}"
            self._finish("done")

    def _measure(self, path):
        if self._cancel:
            return 0, 0
        r = _dir_size(path)
        with self.lock:
            self.measured += 1
        return r

    def _finish(self, state):
        self.finished, self.state = time.time(), state

    def _walk(self):
        found = []
        activity, roots = {}, {}
        protected = cleaner.PROTECTED_TREES
        stack = [self.root]
        while stack and not self._cancel:
            d = stack.pop()
            self.dirs_walked += 1
            try:
                it = os.scandir(d)
            except OSError:
                continue
            with it:
                for e in it:
                    try:
                        if not e.is_dir(follow_symlinks=False):
                            continue
                        if e.stat(follow_symlinks=False).st_file_attributes & 0x400:
                            continue  # junction / symlink
                    except OSError:
                        continue
                    low = e.name.lower()
                    if low in SKIP_NAMES:
                        continue
                    lp = os.path.normcase(e.path)
                    if any(lp == t or lp.startswith(t + os.sep) for t in protected):
                        continue
                    if os.path.isdir(os.path.join(e.path, "conda-meta")):
                        continue  # conda environment: managed by conda, never walked or deleted
                    rule = self._match(low, e.path, d)
                    if not rule and os.path.isfile(os.path.join(e.path, "pyvenv.cfg")):
                        # virtual env with a custom name (e.g. asr-venv)
                        rule = ("Python virtual env",
                                f"python -m venv {e.name}  then  pip install -r requirements.txt", "venv")
                    if rule:
                        kind, hint, level = rule
                        if level == "venv":
                            level = "safe" if _has(d, *PY_REQ) else "review"
                            if level == "review":
                                hint = "No requirements file found: run 'pip freeze > requirements.txt' first"
                        proj = _project_root(d, self.root, roots)
                        if proj not in activity:
                            activity[proj] = _last_activity(proj)
                        found.append({"id": len(found), "path": e.path, "name": e.name, "kind": kind,
                                      "hint": hint, "level": level, "project": proj,
                                      "rel": os.path.relpath(e.path, proj),
                                      "last_active": activity[proj], "size": 0, "files": 0})
                        self.found += 1
                    else:
                        stack.append(e.path)
        return found

    @staticmethod
    def _match(name_lower, path, parent):
        for kind, cond, hint, level in RULES.get(name_lower, []):
            try:
                if cond(path, parent):
                    return kind, hint, level
            except OSError:
                continue
        return None

    # ------------------------------------------------------------ delete
    def delete(self, paths):
        """Permanently delete junk folders from the last search (they are rebuilt by install/build)."""
        known = {os.path.normcase(i["path"]): i for i in self.items}
        results = []
        for p in paths:
            item = known.get(os.path.normcase(p))
            reason = None
            if not item:
                reason = "Not part of the last search"
            elif (os.path.basename(p).lower() not in JUNK_NAMES
                  and not os.path.isfile(os.path.join(p, "pyvenv.cfg"))):
                reason = "Not a junk folder name"
            elif cleaner.is_protected(p):
                reason = cleaner.is_protected(p)
            elif not os.path.isdir(p):
                reason = "Not found"
            else:
                try:
                    if os.stat(p, follow_symlinks=False).st_file_attributes & 0x400:
                        reason = "Folder is a link"
                except OSError:
                    reason = "Not accessible"
            if reason:
                results.append({"path": p, "ok": False, "reason": reason, "freed": 0})
                continue
            failed = []

            def on_error(func, path, exc):
                try:
                    os.chmod(path, stat.S_IWRITE)
                    func(path)
                except OSError:
                    failed.append(path)

            cleaner.wipe_tree(long_path(p))  # parallel pass: about 3x faster on large node_modules
            if os.path.lexists(long_path(p)):
                shutil.rmtree(long_path(p), onexc=on_error)  # links and read-only leftovers
            gone = not os.path.exists(p)
            freed = item["size"] if gone else max(item["size"] - _dir_size(p)[0], 0)
            results.append({"path": p, "ok": gone, "freed": freed,
                            "reason": None if gone else f"{len(failed)} files in use or locked"})
            cleaner.log_action("project_clean", path=p, name=f"{item['kind']}: {os.path.basename(item['project'])}",
                               freed=freed, failed=len(failed))
        done = {os.path.normcase(r["path"]) for r in results if r["ok"]}
        self.items = [i for i in self.items if os.path.normcase(i["path"]) not in done]
        return results
