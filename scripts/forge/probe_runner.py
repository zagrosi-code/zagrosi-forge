"""Call one Python probe inside a target copy for the differential check.

Forge passes this file's source to the copy's Python with -c, so imports resolve in the copy
first. It reads a request file and writes a result file named on the command line. Standard
library only, and nothing here imports Forge.

Inputs and the request use tagged JSON: a one-key object $tuple, $set, $frozenset, $bytes (hex),
$float (repr) or $dict (key-value pairs) stands for that Python value.
"""

from __future__ import annotations

import collections.abc
import contextlib
import dataclasses
import enum
import importlib
import inspect
import io
import itertools
import json
import math
import random
import string
import sys
import types
import typing

SAMPLES: dict[type, tuple] = {
    int: (0, 1, -1, 2, 7, -42, 255, 2 ** 31),
    float: (0.0, 1.0, -1.5, 0.1, 0.0025, 1e9),
    bool: (False, True),
    str: ("", " ", "  padded  ", "a", "Hello World", "MiXeD_case-01", "ünïcödé ✓", "line\nbreak", "42"),
    bytes: (b"", b"a", b"\x00\xff", b"hello world"),
    type(None): (None,),
}
ALPHABET = string.ascii_letters + string.digits + " _-.,:/"
SEQUENCES = {list, collections.abc.Sequence, collections.abc.MutableSequence, collections.abc.Iterable,
             collections.abc.Collection}
SETS = {set, frozenset, collections.abc.Set, collections.abc.MutableSet}
MAPPINGS = {dict, collections.abc.Mapping, collections.abc.MutableMapping}
MAX_LENGTH, MAX_DEPTH, MAX_NESTING, MAX_TEXT, MAX_ITEMS = 3, 3, 30, 10_000, 1000
TAGS = ("$tuple", "$set", "$frozenset", "$bytes", "$float", "$dict")


class Unsupported(TypeError):
    """A type hint this generator cannot fill."""


class Opaque(TypeError):
    """A result whose only state is its identity: a default repr with no attributes or slots to compare."""


def _primitive(kind: type, rng: random.Random, index: int | None):
    """Each edge sample in turn for a top-level parameter's first inputs, then a mix of samples and random values."""
    if index is not None and index < len(SAMPLES[kind]):
        return SAMPLES[kind][index]
    if rng.random() < 0.6 or kind in (bool, type(None)):
        return rng.choice(SAMPLES[kind])
    if kind is int:
        return rng.randint(-1000, 1000)
    if kind is float:
        return round(rng.uniform(-1000, 1000), 3)
    if kind is str:
        return "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 12)))
    return bytes(rng.randrange(256) for _ in range(rng.randint(0, 8)))


def generate(hint, rng: random.Random, depth: int = 0, index: int | None = None):
    """One value for a primitive or container type hint; Unsupported for anything else."""
    try:
        primitive = hint in SAMPLES
    except TypeError:  # an unhashable annotation
        primitive = False
    if primitive:
        return _primitive(hint, rng, index)
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if origin is typing.Literal:
        return rng.choice(args)
    if origin in (typing.Union, types.UnionType):
        return generate(rng.choice(args), rng, depth, index)
    if depth >= MAX_DEPTH or not args:
        raise Unsupported(f"cannot generate {hint!r}")
    size = rng.randint(0, MAX_LENGTH)
    if origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(generate(args[0], rng, depth + 1) for _ in range(size))
        return tuple(generate(arg, rng, depth + 1) for arg in args)
    if origin in SEQUENCES:
        return [generate(args[0], rng, depth + 1) for _ in range(size)]
    if origin in SETS:
        items = {generate(args[0], rng, depth + 1) for _ in range(size)}
        return frozenset(items) if origin is frozenset else items
    if origin in MAPPINGS and len(args) == 2:
        return {generate(args[0], rng, depth + 1): generate(args[1], rng, depth + 1) for _ in range(size)}
    raise Unsupported(f"cannot generate {hint!r}")


def inputs(function, count: int, seed: int) -> list[dict]:
    """Up to count distinct encoded inputs for the required parameters, from their type hints and a fixed seed;
    parameters with defaults keep them."""
    signature = inspect.signature(function)
    hints = typing.get_type_hints(function.__init__ if inspect.isclass(function) else function)
    required = [parameter for parameter in signature.parameters.values() if parameter.default is parameter.empty
                and parameter.kind not in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD)]
    if missing := [parameter.name for parameter in required if parameter.name not in hints]:
        raise Unsupported(f"no type hint for {', '.join(missing)}")
    rng, seen, found = random.Random(seed), set(), []
    for attempt in range(count * 10):
        if len(found) >= count:
            break
        args, kwargs = [], {}
        for parameter in required:
            value = generate(hints[parameter.name], rng, index=attempt)
            if parameter.kind is parameter.KEYWORD_ONLY:
                kwargs[parameter.name] = value
            else:
                args.append(value)
        item = {"args": encode(args), "kwargs": {name: encode(value) for name, value in kwargs.items()}}
        if (key := json.dumps(item, sort_keys=True)) not in seen:
            seen.add(key)
            found.append(item)
    return found


def _key(value) -> str:
    return json.dumps(value, sort_keys=True)


def encode(value):
    """Tagged JSON for a generated input."""
    kind = type(value)
    if value is None or kind in (bool, int, str):
        return value
    if kind is float:
        return value if math.isfinite(value) else {"$float": repr(value)}
    if kind is list:
        return [encode(item) for item in value]
    if kind is tuple:
        return {"$tuple": [encode(item) for item in value]}
    if kind in (set, frozenset):
        return {f"${kind.__name__}": sorted((encode(item) for item in value), key=_key)}
    if kind is bytes:
        return {"$bytes": value.hex()}
    if kind is dict:
        if all(type(name) is str for name in value) and not (len(value) == 1 and next(iter(value)) in TAGS):
            return {name: encode(item) for name, item in value.items()}
        return {"$dict": [[encode(name), encode(item)] for name, item in value.items()]}
    raise Unsupported(f"cannot encode {kind.__name__}")


def decode(value):
    """The Python value of tagged JSON."""
    if isinstance(value, list):
        return [decode(item) for item in value]
    if not isinstance(value, dict):
        return value
    if len(value) == 1 and (tag := next(iter(value))) in TAGS:
        item = value[tag]
        if tag == "$tuple":
            return tuple(decode(part) for part in item)
        if tag == "$set":
            return {decode(part) for part in item}
        if tag == "$frozenset":
            return frozenset(decode(part) for part in item)
        if tag == "$bytes":
            return bytes.fromhex(item)
        if tag == "$float":
            return float(item)
        return {decode(name): decode(part) for name, part in item}
    return {name: decode(item) for name, item in value.items()}


def _text(value: str) -> str:
    return value if len(value) <= MAX_TEXT else value[:MAX_TEXT] + f"... ({len(value)} characters)"


def canonical(value, depth: int = 0):
    """A JSON form of a result that keeps types, dict order and object state, and sorts sets."""
    kind = type(value)
    if value is None or kind in (bool, int, str):
        return value
    if depth > MAX_NESTING:
        return {"repr": _text(repr(value))}
    if kind is float:
        return {"float": repr(value)}
    if kind is list:
        return [canonical(item, depth + 1) for item in value]
    if kind is tuple:
        return {"tuple": [canonical(item, depth + 1) for item in value]}
    if kind is dict:
        return {"dict": [[canonical(name, depth + 1), canonical(item, depth + 1)] for name, item in value.items()]}
    if kind in (set, frozenset):
        return {kind.__name__: sorted((canonical(item, depth + 1) for item in value), key=_key)}
    if kind in (bytes, bytearray):
        return {kind.__name__: value.hex()}
    name = f"{kind.__module__}.{kind.__qualname__}"
    if isinstance(value, enum.Enum):
        return {"type": name, "enum": value.name}
    if dataclasses.is_dataclass(value):
        return {"type": name, "fields": [[field.name, canonical(getattr(value, field.name), depth + 1)]
                                         for field in dataclasses.fields(value)]}
    for builtin in (int, float, str, bytes, tuple, list, dict, frozenset, set):  # subclasses such as namedtuple
        if isinstance(value, builtin):
            return {"type": name, "value": canonical(builtin(value), depth + 1)}
    if isinstance(value, collections.abc.Iterator):  # generators, map and the like: their items, bounded
        items = list(itertools.islice(value, MAX_ITEMS + 1))
        return {"type": name, "items": [canonical(item, depth + 1) for item in items[:MAX_ITEMS]],
                "truncated": len(items) > MAX_ITEMS}
    if kind.__repr__ is object.__repr__:
        slots = [slot for cls in kind.__mro__ for slot in getattr(cls, "__slots__", ())
                 if isinstance(slot, str) and slot not in ("__dict__", "__weakref__") and hasattr(value, slot)]
        state = {**{slot: getattr(value, slot) for slot in slots}, **getattr(value, "__dict__", {})}
        if not state:
            raise Opaque(name)
        return {"type": name, "attrs": canonical(state, depth + 1)}
    return {"type": name, "repr": _text(repr(value))}


def call(function, item: dict) -> dict:
    """The return value or the exception type and message, plus anything printed."""
    args, kwargs = decode(item["args"]), {name: decode(value) for name, value in item["kwargs"].items()}
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed):
            value = function(*args, **kwargs)
    except (Exception, SystemExit) as exc:
        outcome = {"raised": {"type": f"{type(exc).__module__}.{type(exc).__qualname__}", "message": _text(str(exc))}}
    else:
        try:
            outcome = {"returned": canonical(value)}
        except Opaque:
            raise
        except Exception as exc:  # a __repr__ or attribute that raises is recorded, the same way on both sides
            outcome = {"unrepresentable": f"{type(exc).__module__}.{type(exc).__qualname__}: {_text(str(exc))}"}
    if text := printed.getvalue():
        outcome["stdout"] = _text(text)
    return outcome


def run(request: dict) -> dict:
    module_name, _, attribute = request["callable"].partition(":")
    try:
        module = importlib.import_module(module_name)
        function = module
        for part in attribute.split("."):
            function = getattr(function, part)
    except (Exception, SystemExit) as exc:
        return {"error": f"cannot load {request['callable']}: {type(exc).__name__}: {exc}"}
    origin = getattr(module, "__file__", None)
    items = request["inputs"]
    if items is None:
        try:
            items = inputs(function, request["count"], request["seed"])
        except (TypeError, ValueError, NameError) as exc:  # Unsupported is a TypeError
            return {"error": f"cannot generate inputs for {request['callable']}: {exc}; give examples", "module_file": origin}
    try:
        cases = [call(function, item) for item in items]
    except Opaque as exc:
        return {"error": f"{request['callable']} returned a {exc} with no state to compare, only an address; probe "
                         "something that returns data", "module_file": origin}
    except (TypeError, ValueError, KeyError) as exc:  # a malformed tagged input, before any call
        return {"error": f"unreadable input for {request['callable']}: {exc}", "module_file": origin}
    return {"module_file": origin, "inputs": items, "cases": cases}


def main(argv: list[str]) -> int:
    request_path, result_path = argv[1:3]
    with open(request_path, encoding="utf-8") as handle:
        request = json.load(handle)
    result = run(request)
    with open(result_path, "w", encoding="utf-8") as handle:
        json.dump(result, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
