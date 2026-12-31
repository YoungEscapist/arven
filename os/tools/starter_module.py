"""Read the literal subset used by NixithOS starter modules, without evaluating Nix."""
import re


MAX_BYTES = 256 << 10
MAX_DEPTH = 16
MAX_BINDINGS = 1024
MAX_PACKAGES = 128
PACKAGES = ("environment", "systemPackages")
SPACE = re.compile(r"(?:[ \t\n]+|#[^\n]*|/\*.*?\*/)*", re.DOTALL)
TOKEN = re.compile(r'\.\.\.|[{}:=;.,\[\]"]|[a-zA-Z_][a-zA-Z0-9_-]*')
KEYWORDS = frozenset("if then else assert with let in rec inherit or builtins import".split())
# Bare identifiers in 'with pkgs' can be shadowed by lexical bindings or Nix globals.
SHADOWED = frozenset("""pkgs lib abort baseNameOf derivation dirOf false fetchGit fetchMercurial
                      fetchTarball fetchTree isNull map null placeholder removeAttrs scopedImport
                      throw toString true""".split())


class _Module:
    def __init__(self, source):
        self.source = source
        self.end = 0
        self.bindings = set()
        self.parents = set()
        self.leaves = set()
        self.names = []
        self.arguments = set()
        self.advance()

    def fail(self, reason):
        line = self.source.count("\n", 0, self.start) + 1
        column = self.start - self.source.rfind("\n", 0, self.start)
        raise ValueError(f"{line}:{column}: {reason}")

    def advance(self):
        self.start = SPACE.match(self.source, self.end).end()
        if self.start == len(self.source):
            self.token = ""
            return
        match = TOKEN.match(self.source, self.start)
        if not match:
            self.fail("unsupported starter module syntax")
        self.token, self.end = match.group(), match.end()
        if self.token == '"':
            # Values of unconverted settings are neither returned nor included in errors.
            end = self.source.find('"', self.end)
            if end == -1:
                self.fail("unterminated string")
            value = self.source[self.end:end]
            if "\\" in value or "\n" in value or "${" in value:
                self.fail("expected a plain string without escapes or interpolation")
            self.end = end + 1

    def eat(self, token):
        if self.token != token:
            return False
        self.advance()
        return True

    def need(self, token):
        if not self.eat(token):
            self.fail(f"expected '{token}'")

    def identifier(self):
        name = self.token
        if not name or not (name[0].isalpha() or name[0] == "_"):
            self.fail("expected an identifier")
        if name in KEYWORDS or len(name) > 128:
            self.fail("unsupported or oversized identifier")
        self.advance()
        return name

    def packages(self):
        bare = self.eat("with")
        if bare:
            self.need("pkgs")
            self.need(";")
        self.need("[")
        while self.token != "]":
            if len(self.names) >= MAX_PACKAGES:
                self.fail("expected at most 128 packages")
            if not bare:
                self.need("pkgs")
                self.need(".")
            if self.token.startswith("_") or (bare and self.token in SHADOWED):
                self.fail("expected an unambiguous top-level package name")
            if self.token in self.names:
                self.fail("duplicate package name")
            self.names.append(self.identifier())
        if not self.names:
            self.fail("empty system package list")
        self.need("]")

    def scalar(self):
        if self.token == "lib" and "lib" in self.arguments:
            self.advance()
            self.need(".")
            self.need("mkDefault")
        if self.token not in ('"', "true", "false"):
            self.fail("unsupported option expression")
        self.advance()

    def group(self, parent=()):
        self.need("{")
        if self.token == "}":
            self.fail("empty attribute set")
        while self.token != "}":
            key = parent
            while True:
                if len(key) >= MAX_DEPTH:
                    self.fail("option path exceeds 16 levels")
                key += (self.identifier(),)
                if not self.eat("."):
                    break
            if key[0] in ("imports", "options", "config", "disabledModules", "_module", "require"):
                self.fail("module composition is unsupported")
            if len(self.bindings) >= MAX_BINDINGS:
                self.fail("too many option bindings")
            self.need("=")
            nested = self.token == "{"
            prefixes = {key[:i] for i in range(1, len(key))}
            if (key in self.bindings or self.leaves.intersection(prefixes)
                    or (not nested and key in self.parents)):
                self.fail("duplicate or conflicting option paths")
            self.parents.update(prefixes)
            self.bindings.add(key)
            if key == PACKAGES:
                self.packages()
                self.leaves.add(key)
            elif nested:
                self.group(key)
            else:
                self.scalar()
                self.leaves.add(key)
            self.need(";")
        self.need("}")

    def read(self):
        self.need("{")
        while self.token != "...":
            if self.token not in ("pkgs", "lib") or self.token in self.arguments:
                self.fail("expected starter arguments pkgs and optionally lib")
            self.arguments.add(self.identifier())
            self.need(",")
        if "pkgs" not in self.arguments:
            self.fail("starter module needs a pkgs argument")
        self.need("...")
        self.need("}")
        self.need(":")
        self.group()
        if self.token:
            self.fail("unexpected data after module")
        if not self.names:
            self.fail("missing environment.systemPackages")
        return tuple(self.names), tuple(sorted(".".join(path) for path in self.leaves if path != PACKAGES))


def inspect(source: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return original package names and sorted paths of settings skipped by migration."""
    if not isinstance(source, str) or len(source) > MAX_BYTES:
        raise ValueError("expected UTF-8 starter module of at most 256 KiB")
    try:
        if len(source.encode("utf-8")) > MAX_BYTES:
            raise ValueError("starter module exceeds 256 KiB")
    except UnicodeEncodeError:
        raise ValueError("invalid UTF-8 starter module") from None
    source = source.replace("\r\n", "\n")
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", source):
        raise ValueError("unsupported control character in starter module")
    return _Module(source).read()
