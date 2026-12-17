"""Load only approved source, with no checkout search path or bytecode caches."""

import importlib.util
import sys
from hashlib import sha256
from types import ModuleType


class Package:
    """A private Python namespace for one package in one immutable selection."""

    def __init__(self, root, hashes):
        self.root = root
        self.hashes = hashes
        self.prefix = "_aos_" + sha256(str(root).encode()).hexdigest()

    def module(self, source):
        name = self.prefix + "." + source[:-3].replace("/", ".")
        if name in sys.modules:
            return sys.modules[name]
        path = self.root / source
        code = path.read_bytes()
        if sha256(code).hexdigest() != self.hashes[source]:
            raise ValueError("damaged extension, reactivate the reviewed package")
        module = ModuleType(name)
        module.__file__ = str(path)
        module.__package__ = name.rpartition(".")[0]
        module.__builtins__ = dict(
            vars(sys.modules["builtins"]), __import__=self._import
        )
        sys.modules[name] = module
        try:
            # Execute only the bytes just matched to the operator-approved index.
            exec(compile(code, str(path), "exec", dont_inherit=True), vars(module))  # noqa: S102
        except BaseException:
            del sys.modules[name]
            raise
        return module

    def _import(self, name, globals=None, locals=None, fromlist=(), level=0):
        if not level:
            return __import__(name, globals, locals, fromlist)
        resolved = importlib.util.resolve_name(
            "." * level + name, globals["__package__"]
        )
        route = resolved.split(".")[1:]
        path = "/".join(route)
        if path + ".py" in self.hashes:
            return self.module(path + ".py")
        package = ModuleType(resolved)
        for symbol in fromlist:
            source = "/".join([*route, symbol]) + ".py"
            if source not in self.hashes:
                raise ImportError(f"unknown extension import: {source}")
            setattr(package, symbol, self.module(source))
        return package
