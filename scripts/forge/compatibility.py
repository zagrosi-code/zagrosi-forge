"""Source-bound, repeatable caller checks for explicitly declared mutable sections."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path, PurePath, PureWindowsPath
import re
import subprocess

from . import markdown, mutable_inputs, output, policy, storage

ORIGIN_CHANGED = "Compatibility origin has a changed contract, target, or malformed identity; it cannot be reset automatically."
AMENDMENT_FIELDS = frozenset({"from", "to", "finding", "amended_at"})
REANCHOR_FIELDS = frozenset({"reason", "reanchored_at", "superseded", "amendments", "declaration", "base"})
BROKEN_CHAIN = ("Compatibility amendments do not link the activation contract to the current one; they cannot be "
                "repaired automatically.")
MALFORMED_REANCHORS = "Compatibility reanchors is malformed; it cannot be reset automatically."
_PLACEHOLDER = re.compile(r"<[^<>]*>|\{[^{}]*\}")
UNBOUND_ACTION = ("rerun implement-progress --section {section} --stage amended, adding --reason only if the contract "
                  "changed again since: progress saved an amendment its compatibility pair does not bind yet, and "
                  "evidence waits until it does")


def _json_object(pairs) -> dict:
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"Compatibility JSON repeats {key!r}.")
        value[key] = item
    return value


def _paths_overlap(first: PurePath, second: PurePath) -> bool:
    return first.is_relative_to(second) or second.is_relative_to(first)


def parse_declaration(text: str) -> dict | None:
    bodies = [body for title, body in markdown.markdown_h2_sections(markdown.visible_markdown(text))
              if title.casefold() == "compatibility"]
    if not bodies:
        return None
    blocks, _ = markdown.split_markdown_fences_with_closure(bodies[0])
    # Older plans used this heading for prose, without opting into captured checks.
    json_lines = [line.lstrip() for line in bodies[0].splitlines() if line.lstrip().startswith(("{", "["))]
    markdown_link = re.compile(r"\[[^\]\n]*\](?:\([^\n]*\)|\[[^\]\n]*\]|:)")
    if len(bodies) == 1 and not blocks and all(markdown_link.match(line) for line in json_lines):
        return None
    if len(bodies) != 1 or len(blocks) != 1 or blocks[0][0] != "json" or not blocks[0][2]:
        raise ValueError("Compatibility requires one heading with one closed JSON block.")
    try:
        value = json.loads("\n".join(blocks[0][1]), object_pairs_hook=_json_object)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid Compatibility JSON: {exc}") from exc
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1:
        raise ValueError("Compatibility requires an object with version 1.")
    if value.get("mode") == "not_required":
        if set(value) != {"version", "mode", "reason"} or not markdown.substantive(value.get("reason")):
            raise ValueError("Compatibility not_required needs a substantive reason.")
        return value
    if value.get("mode") != "required" or set(value) - {"source_moves"} != {
        "version", "mode", "source_paths", "check_paths", "check_provenance",
    }:
        raise ValueError("Required Compatibility needs source_paths, check_paths, and check_provenance.")
    provenance = value["check_provenance"]
    if (not isinstance(provenance, dict) or set(provenance) != {"source", "author"}
            or not isinstance(provenance["source"], str)
            or provenance["source"] not in {"existing", "independent", "writer", "external"}
            or not markdown.substantive(provenance["author"])):
        raise ValueError("Compatibility check_provenance needs a derivation source and author attestation.")
    for field in ("source_paths", "check_paths"):
        paths = value[field]
        if not isinstance(paths, list) or not paths or not all(isinstance(name, str) and name.strip() for name in paths):
            raise ValueError(f"Compatibility {field} needs nonempty target-relative paths.")
        normalized = [Path(name).as_posix() for name in paths]
        if len(set(normalized)) != len(paths) or any(Path(name).anchor or ".." in Path(name).parts or "\0" in name for name in paths):
            raise ValueError(f"Compatibility {field} must use distinct paths within the target directory.")
        value[field] = normalized
    if any(_paths_overlap(Path(source), Path(check))
           for source in value["source_paths"] for check in value["check_paths"]):
        raise ValueError("Compatibility source and check paths must not overlap.")
    if "source_moves" in value:
        moves = value["source_moves"]
        if not isinstance(moves, dict) or not moves or not set(moves).issubset(value["source_paths"]):
            raise ValueError("Compatibility source moves must map declared originals to replacement files.")
        inputs = {name: PureWindowsPath(name) for name in [*value["source_paths"], *value["check_paths"]]}
        for old, new in moves.items():
            if (not isinstance(new, str) or not new or Path(new).as_posix() != new or "\\" in new
                    or PureWindowsPath(new).anchor or Path(new).anchor or ".." in Path(new).parts or "\0" in new):
                raise ValueError("Compatibility source move destinations must be literal target-relative file paths.")
            original, destination = inputs[old], PureWindowsPath(new)
            for name, path in inputs.items():
                if _paths_overlap(destination, path) or (name != old and _paths_overlap(original, path)):
                    raise ValueError("Compatibility source moves must have disjoint originals, destinations and checks.")
            inputs[new] = destination
    return value


def is_finding(text) -> bool:
    """One printable line a pair keeps for good: neither blank nor only a placeholder such as <finding>."""
    from . import decisions

    return (isinstance(text, str) and text.isprintable() and text.strip().lower() not in decisions.BLANK
            and not _PLACEHOLDER.fullmatch(text.strip()))


def instant(text) -> datetime | None:
    """A time as nicodeen writes it, ISO 8601 with its offset, or None."""
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def contract_digest(planning: Path, section: str) -> str:
    """The section's contract digest, as activation and each amendment bind it."""
    return mutable_inputs.digest(mutable_inputs.contract_inputs(planning, section)[0])


def declaration(planning: Path, section: str) -> dict | None:
    if not isinstance(section, str) or not policy.SECTION_RE.fullmatch(section):
        raise ValueError("Compatibility requires a valid section name.")
    return parse_declaration(storage.read_text(planning / "sections" / f"{section}.md"))


def receipt_path(planning: Path, section: str) -> Path:
    if not isinstance(section, str) or not policy.SECTION_RE.fullmatch(section):
        raise ValueError("Compatibility requires a valid section name.")
    return planning / "implementation" / "verification" / f"{section}-compatibility.json"


def _identity(planning: Path, target: Path, section: str, declared: dict) -> dict:
    return {"version": 1, "planning_dir": str(planning.resolve()), "target_dir": str(target.resolve()),
            "section": section, "declaration": declared, "contract_digest": contract_digest(planning, section)}


def _source_paths(declared: dict, candidate: bool) -> list[str]:
    moves = declared.get("source_moves", {}) if candidate else {}
    return [moves.get(path, path) for path in declared["source_paths"]]


def _observations(target: Path, declared: dict, *, candidate=False, allow_missing_checks=False) -> tuple[dict, dict]:
    moves = declared.get("source_moves", {})
    if moves:
        absent = list(moves) if candidate else list(moves.values())
        for path in absent:
            # Check every component for symlinks, even for missing destinations.
            location = target / path
            if location.is_symlink() or any(part.is_symlink() for part in location.parents if part.is_relative_to(target)):
                raise ValueError(f"Compatibility source move contains a symlink: {path}")
            if location.exists():
                reason = "original must be absent" if candidate else "destination already exists"
                raise ValueError(f"Compatibility source move {reason}: {path}")
        for path in (moves.values() if candidate else moves):
            if not (target / path).is_file():
                raise ValueError(f"Compatibility source move file is missing or not a regular file: {path}")
    source, source_inodes = mutable_inputs.regular_tree_observations(target, _source_paths(declared, candidate))
    checks, check_inodes = mutable_inputs.regular_tree_observations(target, declared["check_paths"], allow_missing=allow_missing_checks)
    if source_inodes & check_inodes:
        raise ValueError("Compatibility source and check paths overlap through file aliases.")
    if not source_inodes or (not allow_missing_checks and not check_inodes):
        raise ValueError("Compatibility source and check inputs must contain regular files.")
    return source, checks


def _digest(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _hashes(value, paths) -> bool:
    return isinstance(value, dict) and set(value) == set(paths) and all(map(_digest, value.values()))


class DeclarationChanged(ValueError):
    """Only the Compatibility declaration differs from the pair's: a re-anchor, not an amendment, follows it."""

    code = "declaration-changed"

    def __init__(self, section: str):
        super().__init__(f"The Compatibility declaration of {section} changed since its pair was anchored, so the pair "
                         "no longer binds what the section protects. If review changed what it must preserve, run "
                         f"implement-reanchor --section {section} --reason '<finding>', adding --base <commit> when it "
                         "declares new source paths, then capture a fresh baseline and candidate; otherwise restore the "
                         "declaration.")


def _chain_end(pair, identity: dict) -> str:
    """The contract digest a pair's chain reaches: its activation contract's, or its last amendment's.

    Each amendment follows the one before it, changes the contract and keeps its finding and the time nicodeen wrote
    it, so the chain links activation, or the latest re-anchor, to now."""
    if not isinstance(pair, dict) or type(pair.get("version")) is not int or not _digest(pair.get("contract_digest")):
        raise ValueError(ORIGIN_CHANGED)
    changed = {key for key, value in identity.items() if key != "contract_digest" and pair.get(key) != value}
    if changed == {"declaration"} and isinstance(pair["declaration"], dict):
        raise DeclarationChanged(identity["section"])
    if changed:
        raise ValueError(ORIGIN_CHANGED)
    if "amendments" not in pair:
        return pair["contract_digest"]
    if pair["amendments"] == []:
        raise ValueError(BROKEN_CHAIN)
    return _follow(pair["contract_digest"], pair["amendments"])


def _steps(amendments) -> bool:
    return isinstance(amendments, list) and all(
        isinstance(entry, dict) and set(entry) == AMENDMENT_FIELDS and _digest(entry["from"]) and _digest(entry["to"])
        and is_finding(entry["finding"]) and instant(entry["amended_at"]) is not None for entry in amendments)


def _follow(end: str, amendments) -> str:
    """The contract digest a chain of amendments reaches from `end`, refused unless each changes the contract it
    follows."""
    if not _steps(amendments):
        raise ValueError(BROKEN_CHAIN)
    for entry in amendments:
        if entry["from"] != end or entry["to"] == end:
            raise ValueError(BROKEN_CHAIN)
        end = entry["to"]
    return end


class UnboundSteps(ValueError):
    """Progress saved an amended step the section's pair lacks, so evidence waits until a rerun binds it."""

    code = "amendment-unbound"

    def __init__(self, section: str):
        super().__init__(f"Progress holds an amendment of {section} that its compatibility pair does not bind yet: a "
                         "run saved it and stopped, or is binding it now, or the pair was restored from an older copy. "
                         f"Rerun implement-progress --section {section} --stage amended to bind it, adding --reason "
                         "only if the contract changed again since.")


def superseded_amendments(pair: dict) -> list[dict]:
    """The amendments the section's re-anchors superseded, in order: its own chain starts after them."""
    entries = pair.get("reanchors", [])
    if entries != [] and not _valid_reanchors(entries):
        raise ValueError(MALFORMED_REANCHORS)
    return [step for entry in entries for step in entry["amendments"]]


def _validate_pair(pair, identity: dict, *, events: list | None = None, hint: str = "") -> None:
    """A pair binds the current contract through a well-formed chain and keeps well-formed records. Given progress
    events, it also binds every amended step they saved: those its re-anchors superseded, then its own."""
    end = _chain_end(pair, identity)
    if events is not None and (len(step_events(identity["section"], events))
                               > len(superseded_amendments(pair)) + len(pair.get("amendments", []))):
        raise UnboundSteps(identity["section"])
    if end != identity["contract_digest"]:
        raise ValueError(ORIGIN_CHANGED + hint)
    _validate_records(pair, identity)


def _validate_live_pair(planning: Path, pair, identity: dict) -> None:
    """The section's own pair also binds the amended steps progress saved and keeps every receipt it superseded, and a
    contract it does not bind names the amendment command; a copied pair needs a new candidate and record instead."""
    _validate_pair(pair, identity, events=progress_events(planning), hint=(
        f" If review changed the design, record the contract change with implement-progress --section "
        f"{identity['section']} --stage amended --reason '<finding>'."))
    check_superseded(planning, pair)


def history_folder(planning: Path, section: str) -> Path:
    """Where the receipts of a section's compatibility pair stay, named by their SHA-256, once replaced."""
    path = receipt_path(planning, section)
    return path.parent / "history" / path.stem


def check_superseded(planning: Path, pair: dict) -> dict[str, str]:
    """Each receipt a re-anchor superseded stays byte for byte in history, holding the declaration and amendments the
    re-anchor replaced and the origin the pair carries: every receipt keeps its captured_at and agrees on the hash of
    each source path more than one of them recorded. Returns every source hash the receipts recorded."""
    from .verification import _check_managed_path

    entries, section = pair.get("reanchors", []), pair["section"]
    folder, recorded = history_folder(planning, section), dict(pair["origin"]["source"])
    for number, entry in enumerate(entries, 1):
        path = folder / f"{entry['superseded']}.json"
        raw = path.read_bytes() if _check_managed_path(planning, path) else None
        if raw is None or hashlib.sha256(raw).hexdigest() != entry["superseded"]:
            raise ValueError(f"The receipt that re-anchor {number} of {section} superseded is missing from {folder} "
                             "or changed there; restore it, since the pair cannot show its origin without it.")
        if not _carries(_read_pair(path, raw), entry, entries[:number - 1], pair["origin"], recorded):
            raise ValueError(f"The receipt that re-anchor {number} of {section} superseded does not hold the "
                             "declaration and amendments it replaced or the origin it carried; restore the receipts it "
                             "cannot be reset from.")
    return recorded


def _carries(before, entry: dict, earlier: list, origin: dict, recorded: dict) -> bool:
    """Whether a superseded receipt holds what its re-anchor replaced, chains the amendments the re-anchor kept from
    its own contract, and agrees with the origin the pair carries; its source hashes join `recorded`."""
    if not isinstance(before, dict):
        return False
    try:
        _validate_records(before, {"declaration": entry["declaration"]})
        _follow(before["contract_digest"], entry["amendments"])
    except (KeyError, TypeError, ValueError):
        return False
    bound = before.get("amendments", [])
    return (before.get("declaration") == entry["declaration"] and before.get("reanchors", []) == earlier
            and _steps(bound) and entry["amendments"][:len(bound)] == bound
            and before["origin"]["captured_at"] == origin["captured_at"]
            and all(recorded.setdefault(name, value) == value for name, value in before["origin"]["source"].items()))


def _validate_records(pair: dict, identity: dict) -> None:
    """The origin, prior attempts and captured stages a pair keeps beside its contract binding."""
    origin = pair.get("origin")
    if (not isinstance(origin, dict) or not markdown.substantive(origin.get("captured_at"))
            or not _hashes(origin.get("source"), identity["declaration"]["source_paths"])):
        raise ValueError("Compatibility origin is malformed; it cannot be reset automatically.")
    history = pair.get("prior_attempts")
    if not isinstance(history, list) or not all(isinstance(item, dict) and isinstance(item.get("stage"), str)
                                             and item["stage"] in {"baseline", "candidate"}
                                             and isinstance(item.get("result"), dict) for item in history):
        raise ValueError("Compatibility prior_attempts is malformed.")
    for stage in ("baseline", "candidate"):
        if stage in pair and not isinstance(pair[stage], dict):
            raise ValueError(f"Compatibility {stage} is malformed.")
    if "reanchors" in pair and not _valid_reanchors(pair["reanchors"]):
        raise ValueError(MALFORMED_REANCHORS)


def _valid_reanchors(entries) -> bool:
    """Re-anchors in order, each with its finding, time, superseded receipt's SHA-256, the amendments it superseded
    (those the receipt bound, then any a stopped run left unbound), the declaration it replaced and the base commit
    that proved new source paths, if any."""
    return isinstance(entries, list) and bool(entries) and all(
        isinstance(entry, dict) and set(entry) == REANCHOR_FIELDS and is_finding(entry["reason"])
        and instant(entry["reanchored_at"]) is not None and _digest(entry["superseded"])
        and _steps(entry["amendments"]) and _declared(entry["declaration"])
        and (entry["base"] is None or (isinstance(entry["base"], str)
                                       and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", entry["base"]) is not None))
        for entry in entries)


def _declared(value) -> bool:
    return isinstance(value, dict) and all(
        isinstance(value.get(field), list) and all(isinstance(name, str) for name in value[field])
        for field in ("source_paths", "check_paths"))


def reanchor_changes(pair) -> list[dict]:
    """Each re-anchor a pair records, with what it changed in the declaration: the source and check paths it added and
    dropped, and any other field it changed, such as the checks' provenance. Copied records are read as saved, so a
    malformed one fails."""
    if not isinstance(pair, dict):
        raise ValueError(MALFORMED_REANCHORS)
    entries = pair.get("reanchors", [])
    if entries == []:
        return []
    if not _valid_reanchors(entries) or not _declared(pair.get("declaration")):
        raise ValueError(MALFORMED_REANCHORS)
    shown = []
    for entry, after in zip(entries, [*(item["declaration"] for item in entries[1:]), pair["declaration"]]):
        before = entry["declaration"]
        shown.append({"reason": entry["reason"], "reanchored_at": entry["reanchored_at"], "base": entry["base"],
                      **{f"{kind}_{change}": [name for name in new[field] if name not in old[field]]
                         for kind, field in (("source", "source_paths"), ("checks", "check_paths"))
                         for change, old, new in (("added", before, after), ("dropped", after, before))},
                      "other_changes": sorted(key for key in {*before, *after} - {"source_paths", "check_paths"}
                                              if before.get(key) != after.get(key))})
    return shown


class OriginMissing(ValueError):
    """A required section lost its pair after work was saved: only the original receipt resumes it."""

    code = "origin-missing"


class NotActivated(ValueError):
    """A required section has neither its pair nor saved work: its evidence waits for activation."""

    code = "section-not-activated"


def _require_first_activation(planning: Path, section: str, saved: dict | None = None) -> None:
    """Missing evidence cannot make previously started work a fresh section."""
    from . import state

    saved = state.load_implementation_state(planning) if saved is None else saved
    events = progress_events(planning)
    if any(not isinstance(event, dict) or not isinstance(event.get("section"), str)
           or not event["section"].strip() for event in events):
        raise ValueError(f"Saved progress events need section names: {storage.progress_path(planning / 'implementation')}")
    verification = planning / "implementation/verification"
    histories = (verification / "history" / section, history_folder(planning, section))
    if (any(section in saved.get(field, {}) for field in ("pending_sections", "completed_sections"))
            or any(event["section"] == section for event in events)
            or (verification / f"{section}.json").exists()
            or (planning / "implementation/code_review" / f"{section}-review.md").exists()
            or any(history.exists() and any(history.iterdir()) for history in histories)):
        raise OriginMissing(f"Compatibility origin is missing for {section}; restore the original receipt at "
                            f"{receipt_path(planning, section)} before resuming. Retained work cannot establish a new "
                            "origin. If no receipt was ever written there, as for work saved before activation, keep "
                            "that work and plan the section's remaining work anew.")


def require_activation(planning: Path, section: str) -> None:
    """Refuse evidence for a required section until activation records its pair: a capture or progress event saved
    first would be retained work, over which activation never records an origin. A recorded section passes, since its
    completion record keeps the pair and already blocks a new origin."""
    if not isinstance(section, str) or not policy.SECTION_RE.fullmatch(section) \
            or not (planning / "sections" / f"{section}.md").is_file():
        return
    declared = declaration(planning, section)
    path = receipt_path(planning, section)
    if not declared or declared["mode"] != "required" or path.exists():
        return
    from . import state

    saved = state.load_implementation_state(planning)
    if section in saved.get("completed_sections", {}):
        return
    _require_first_activation(planning, section, saved)
    raise NotActivated(f"{section} declares required compatibility checks and has neither a compatibility receipt at "
                       f"{path} nor saved work: run implement-setup --section {section} first, so its original "
                       "source is recorded before any capture or progress.")


def activate(planning: Path, target: Path, section: str) -> dict | None:
    """Anchor the selected section once. The setup caller holds the mutable lock."""
    mutable_inputs.prepared_contract(planning, target)
    declared = declaration(planning, section)
    if not declared or declared["mode"] == "not_required":
        return declared
    identity = _identity(planning, target, section, declared)
    path = receipt_path(planning, section)
    if path.exists():
        pair = _read_pair(path)
        _validate_live_pair(planning, pair, identity)
        return pair
    _require_first_activation(planning, section)
    source, _ = _observations(target, declared, allow_missing_checks=True)
    pair = {**identity, "origin": {"source": source, "captured_at": storage.now_iso()}, "prior_attempts": []}
    mutable_inputs.prepared_contract(planning, target)
    storage.write_json(path, pair)
    return pair


def _load_pair(planning: Path, target: Path, section: str) -> dict:
    declared = declaration(planning, section)
    if not declared or declared["mode"] != "required":
        raise ValueError("This section has no required Compatibility declaration.")
    path = receipt_path(planning, section)
    if not path.is_file():
        _require_first_activation(planning, section)  # Saved work needs its original receipt, not a new origin.
        raise ValueError("Compatibility origin is missing; activate this section before changing source.")
    pair = _read_pair(path)
    _validate_live_pair(planning, pair, _identity(planning, target, section, declared))
    return pair


def kept_pair(planning: Path, section: str) -> dict | None:
    """The section's live pair as Finish lists the changes it keeps, or None when it is missing, unsafe, unreadable or
    keeps malformed amendments or re-anchors: status refuses such a pair itself."""
    from .verification import _check_managed_path

    path = receipt_path(planning, section)
    try:
        pair = _read_pair(path) if _check_managed_path(planning, path) else None
    except (OSError, ValueError):
        return None
    if (not isinstance(pair, dict) or not _steps(pair.get("amendments", []))
            or (pair.get("reanchors", []) != [] and not _valid_reanchors(pair["reanchors"]))):
        return None
    return pair


def _read_pair(path: Path, raw: bytes | None = None):
    """A saved pair, from its file or the bytes read from it; one that is not JSON fails naming its file."""
    try:
        return json.loads(storage.read_text(path) if raw is None else raw.decode("utf-8"), object_pairs_hook=_json_object)
    except ValueError as exc:
        raise ValueError(f"Compatibility receipt {path} is malformed ({exc}); restore it, since it cannot be reset "
                         "automatically.") from exc


def anchored(planning: Path, target: Path, section: str, path: Path, raw: bytes) -> tuple[AmendablePair, dict]:
    """The section's saved pair, from the bytes read from its file, as a re-anchor finds it: well-formed for the
    declaration it binds, which may differ from the current one, and keeping every receipt it superseded; with every
    source hash those receipts recorded."""
    pair = _read_pair(path, raw)
    if not isinstance(pair, dict) or not _declared(pair.get("declaration")):
        raise ValueError(ORIGIN_CHANGED)
    found = AmendablePair(path, pair, _identity(planning, target, section, pair["declaration"]))
    return found, check_superseded(planning, pair)


def reanchored_pair(planning: Path, target: Path, section: str, old: dict, declared: dict, origin: dict,
               entry: dict) -> dict:
    """The pair a re-anchor writes: bound to the current declaration and contract with the origin it carries, the
    replaced pair's captures kept as prior attempts in capture's shape, and no amendments or captures of its own, so
    evidence waits for a fresh baseline and candidate. The entry keeps the amendments it superseded."""
    identity = _identity(planning, target, section, declared)
    pair = {**identity, "origin": origin,
            "prior_attempts": [*old["prior_attempts"], *({"stage": stage, "result": old[stage]}
                                                         for stage in ("baseline", "candidate") if stage in old)],
            "reanchors": [*old.get("reanchors", []), entry]}
    _validate_pair(pair, identity)
    return pair


def progress_events(planning: Path) -> list:
    """Saved progress events; unreadable progress fails naming its file, so it can be repaired."""
    from . import state

    path = storage.progress_path(planning / "implementation")
    if not path.exists():
        return []
    try:
        saved = storage.load_json(path)
    except ValueError as exc:
        raise ValueError(f"Progress at {path} is not valid JSON ({exc}); repair it, then rerun this command.") from exc
    return state.validate_implementation_progress(saved, path).get("events", [])


def is_step(event, section: str) -> bool:
    """An amended event of the section that carries a compatibility step."""
    return (isinstance(event, dict) and event.get("section") == section and event.get("stage") == "amended"
            and isinstance(event.get("compatibility"), dict))


def step_events(section: str, events: list) -> list[dict]:
    """The section's amended events that carry a compatibility step, in the order progress saved them."""
    return [event for event in events if is_step(event, section)]


def _origin_digest(pair: dict) -> str:
    """Amendments stay out, so the baseline keeps its binding to the origin while the contract moves."""
    return mutable_inputs.digest({key: value for key, value in pair.items()
                                 if key not in {"baseline", "candidate", "prior_attempts", "amendments"}})


class NothingToAmend(ValueError):
    """Activation, not an amendment, binds the contract of a section without an origin yet."""


class AmendablePair:
    """A section's pair as an amendment finds it: the amendments it holds and those its re-anchors superseded, the
    contract digest its chain reaches and the current one."""

    def __init__(self, path: Path, pair: dict, identity: dict):
        self.path, self.pair, self.identity = path, pair, identity
        self.end = _chain_end(pair, identity)
        _validate_records(pair, identity)
        self.amendments: list[dict] = pair.get("amendments", [])
        self.contract: str = identity["contract_digest"]
        self.superseded_steps, self.reanchored = superseded_amendments(pair), bool(pair.get("reanchors"))

    def reach(self, steps: list[dict]) -> str:
        """The contract digest the chain reaches with these steps appended, refused unless they continue it."""
        return _chain_end({**self.pair, "amendments": [*self.amendments, *steps]}, self.identity) if steps else self.end

    def extended(self, steps: list[dict]) -> dict:
        """The pair with these steps appended, refused unless the chain then reaches the current contract."""
        pair = {**self.pair, "amendments": [*self.amendments, *steps]}
        _validate_pair(pair, self.identity)
        return pair

    def write(self, pair: dict) -> None:
        storage.write_json(self.path, pair)


def _amendable(planning: Path, target: Path, section: str, declared: dict | None, path: Path) -> AmendablePair:
    """The section's saved pair, refused when it is malformed or its declaration changed."""
    pair = _read_pair(path)
    if not isinstance(pair, dict) or not isinstance(pair.get("declaration"), dict):
        raise ValueError(ORIGIN_CHANGED)
    keeps = ("An amendment keeps the Compatibility declaration, so protected source and checks stay as activated; "
             "restore the declaration, then record the amendment.")
    if not declared or declared["mode"] != "required":
        raise ValueError(keeps)
    if pair["declaration"] != declared:
        raise ValueError(f"{keeps} If review changed what the section must preserve, re-anchor it instead: "
                         f"implement-reanchor --section {section} --reason '<finding>'.")
    return AmendablePair(path, pair, _identity(planning, target, section, declared))


def amendable(planning: Path, target: Path, section: str) -> AmendablePair | None:
    """The section's pair as an amendment run finds it before any lock, or None when the section keeps none;
    `amending` reads it again under the lock."""
    path = receipt_path(planning, section)
    return _amendable(planning, target, section, declaration(planning, section), path) if path.is_file() else None


@contextmanager
def amending(planning: Path, target: Path, section: str, admitted: str):
    """Hold the verification lock while a contract change is recorded, yielding the section's pair, or None when the
    section keeps no pair.

    Origin, baseline, declaration and checks stay as activated, so completion still needs a candidate captured
    against the amended contract. The caller checked the finding and the plan's admission against the contract digest
    it passes as admitted, so a contract edited while this run waited for the lock is refused."""
    from .verification import _verification_lock

    declared = declaration(planning, section)
    path = receipt_path(planning, section)
    if not path.exists():
        if declared and declared["mode"] == "required":
            _require_first_activation(planning, section)
            raise NothingToAmend(f"{section} has no compatibility origin yet, and activation binds the current "
                                 f"contract, so it needs no amendment: activate it with implement-setup --section "
                                 f"{section}.")
        yield None
        return
    mutable_inputs.prepared_contract(planning, target)
    with _verification_lock(planning):
        if not path.is_file():  # Removed while this run waited for the lock: lost, not absent.
            _require_first_activation(planning, section)
            raise ValueError(f"Compatibility origin is missing for {section}; restore the original receipt at {path}.")
        found = _amendable(planning, target, section, declared, path)
        if found.contract != admitted:
            raise ValueError(f"The contract of {section} changed while this run waited for the lock, so admission did "
                             "not check the contract it would bind; rerun this command.")
        yield found


def _stage_error(pair: dict, stage: str) -> str | None:
    from .verification import result_error

    result = pair.get(stage)
    if not isinstance(result, dict) or type(result.get("version")) is not int or result["version"] != 1:
        return f"Compatibility {stage} is missing or malformed; captured execution is required."
    if error := result_error(result):
        return f"Compatibility {stage}: {error}"
    if result.get("source") != "captured":
        return f"Compatibility {stage} requires captured execution; attestation cannot replace it."
    snapshot = result.get("snapshot")
    if (not isinstance(snapshot, dict) or type(snapshot.get("version")) is not int or snapshot["version"] != 1
            or any(snapshot.get(key) != pair[key] for key in ("planning_dir", "target_dir", "section"))
            or not all(_digest(snapshot.get(key)) for key in ("source_digest", "contract_digest"))
            or type(snapshot.get("source_file_count")) is not int or snapshot["source_file_count"] < 0
            or not _hashes(result.get("protected_source"), _source_paths(pair["declaration"], stage == "candidate"))
            or not _hashes(result.get("checks"), pair["declaration"]["check_paths"])
            or result.get("origin_digest") != _origin_digest(pair)):
        return f"Compatibility {stage} has malformed or unbound inputs."
    if stage == "baseline" and result["protected_source"] != pair["origin"]["source"]:
        return "Compatibility baseline does not match the original source."
    if stage == "candidate" and (
        result.get("baseline_digest") != mutable_inputs.digest(pair["baseline"])
        or result["command"] != pair["baseline"]["command"] or result["checks"] != pair["baseline"]["checks"]
    ):
        return "Compatibility candidate does not match the captured baseline command and checks."
    return None


def capture(planning: Path, target: Path, section: str, stage: str, command: list[str], timeout: float,
            *, allowance_seconds=None) -> dict:
    """Run only explicit argv, publishing pending first and retaining prior attempts."""
    from .verification import _capture, _capture_summary, _verification_lock, result_error
    from .verification_allowance import Allowance

    if stage not in {"baseline", "candidate"} or not isinstance(command, list) or not command or not all(isinstance(arg, str) and arg for arg in command):
        raise ValueError("Compatibility capture needs baseline|candidate and an explicit command array.")
    if not 0 < timeout <= 86400:
        raise ValueError("Compatibility timeout must be positive and at most 86400 seconds.")
    mutable_inputs.prepared_contract(planning, target)
    with _verification_lock(planning):
        pair = _load_pair(planning, target, section)
        source, checks = _observations(target, pair["declaration"], candidate=stage == "candidate")
        if stage == "baseline":
            if source != pair["origin"]["source"]:
                raise ValueError("Compatibility baseline requires unchanged original source; restore it explicitly before retrying.")
        else:
            if error := _stage_error(pair, "baseline"):
                raise ValueError(error)
            if checks != pair["baseline"]["checks"] or command != pair["baseline"]["command"]:
                raise ValueError("Compatibility candidate must use unchanged baseline checks and command.")
        snapshot = mutable_inputs.verification_snapshot(planning, target, section)
        allowance = Allowance(planning, target, allowance_seconds)
        timeout = allowance.reserve(timeout)
        with allowance.preparation():
            pending = {"version": 1, "source": "captured", "outcome": "pending", "command": command,
                       "snapshot": snapshot, "protected_source": source, "checks": checks,
                       "origin_digest": _origin_digest(pair)}
            if stage == "candidate":
                pending["baseline_digest"] = mutable_inputs.digest(pair["baseline"])
            for replaced in (("baseline", "candidate") if stage == "baseline" else ("candidate",)):
                if replaced in pair:
                    pair["prior_attempts"].append({"stage": replaced, "result": pair.pop(replaced)})
            pair[stage] = pending
            path = receipt_path(planning, section)
            storage.write_json(path, pair)
        result = pending
        try:
            with allowance.preparation():
                mutable_inputs.prepared_contract(planning, target)
            result = {**pending, **_capture(command, target, timeout), "completed_at": storage.now_iso()}
            allowance.settle(result)
            error = result_error(result)
            if (snapshot != mutable_inputs.verification_snapshot(planning, target, section)
                    or (source, checks) != _observations(target, pair["declaration"], candidate=stage == "candidate")):
                error = "Compatibility inputs changed during execution; the result cannot establish preservation."
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result, error = {**result, "outcome": "failed", "completed_at": storage.now_iso()}, str(exc)
        if error:
            result.update(error=error)
            if result["outcome"] in {"passed", "pending"}:
                result["outcome"] = "failed"
        pair[stage] = result
        storage.write_json(path, pair)
        return {"success": error is None, "receipt_path": str(path), "stage": stage, "error": error,
                "outcome": result["outcome"],
                **allowance.report(),
                **_capture_summary(result)}


def evidence_error(planning: Path, target: Path, section: str, evidence) -> str | None:
    """Validate a copied historical pair; later sections may legitimately change code. Completion and attestation
    both read records through this check."""
    try:
        declared = declaration(planning, section)
        if not declared:
            return None if evidence is None else "Legacy sections cannot claim captured compatibility without a declaration."
        if declared["mode"] == "not_required":
            return None if evidence == declared else "Compatibility not_required decision is missing or changed."
        try:
            _validate_pair(evidence, _identity(planning, target, section, declared))
        except DeclarationChanged as exc:
            return _superseded_record(planning, section, evidence) or str(exc)
        return (_superseded_record(planning, section, evidence) or _stage_error(evidence, "baseline")
                or _stage_error(evidence, "candidate"))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return str(exc)


def _superseded_record(planning: Path, section: str, evidence: dict) -> str | None:
    """Why a record's copied pair is superseded, if it is: it comes from another generation of the live pair.

    A pair's `reanchors` is its generation: each re-anchor appends one entry naming the receipt it superseded, and
    none is ever removed. A copy whose list differs from the live pair's was taken before a re-anchor, even when a
    later re-anchor restored the declaration and contract it binds. Without a readable live pair, the copy stands."""
    try:
        live = _read_pair(receipt_path(planning, section))
    except (OSError, ValueError):
        return None
    if not isinstance(live, dict) or live.get("reanchors", []) == evidence.get("reanchors", []):
        return None
    return (f"{section} was re-anchored after it was recorded, so its record keeps a superseded pair: capture a "
            "fresh baseline on its original source and a candidate, re-anchoring first if status asks, then record "
            "the section again.")


def completion_evidence(planning: Path, target: Path, section: str) -> dict | None:
    declared = declaration(planning, section)
    if not declared or declared["mode"] == "not_required":
        return declared
    pair = _load_pair(planning, target, section)
    if error := evidence_error(planning, target, section, pair):
        raise ValueError(error)
    source, checks = _observations(target, declared, candidate=True)
    result = pair["candidate"]
    if (result["snapshot"] != mutable_inputs.verification_snapshot(planning, target, section)
            or source != result["protected_source"] or checks != result["checks"]):
        raise ValueError("Compatibility candidate inputs changed; rerun unchanged baseline checks against the current candidate.")
    return pair


def status(planning: Path, target: Path, section: str) -> dict:
    """Describe the next explicit action without creating or refreshing an origin."""
    try:
        declared = declaration(planning, section)
        if not declared or declared["mode"] == "not_required":
            return {"mode": declared["mode"] if declared else "legacy", "stage": None, "error": None}
        if not receipt_path(planning, section).exists():
            _require_first_activation(planning, section)
            _observations(target, declared, allow_missing_checks=True)
            return {"mode": "required", "stage": "activate", "error": None}
        pair = _load_pair(planning, target, section)
        shown = {"reanchors": reanchor_changes(pair)} if pair.get("reanchors") else {}
        error = _stage_error(pair, "baseline")
        checks, _ = mutable_inputs.regular_tree_observations(target, declared["check_paths"], allow_missing=True)
        if not error and checks != pair["baseline"]["checks"]:
            error = "Compatibility checks changed after baseline capture."
        if error:
            try:
                source, _ = _observations(target, declared, allow_missing_checks=True)
                original = source == pair["origin"]["source"]
            except ValueError:
                original = False
            return {"mode": "required", "stage": "baseline" if original else "blocked", **shown,
                    "error": error if original else error + " Original source must be restored explicitly before a new baseline."}
        try:
            completion_evidence(planning, target, section)
        except ValueError as exc:
            return {"mode": "required", "stage": "candidate", "error": str(exc), "command": pair["baseline"]["command"],
                    **shown}
        return {"mode": "required", "stage": "complete", "error": None, "command": pair["baseline"]["command"], **shown}
    except UnboundSteps as exc:
        return {"mode": "required", "stage": "amend", **output.error_fields(exc)}
    except DeclarationChanged as exc:
        return {"mode": "required", "stage": "reanchor", **output.error_fields(exc)}
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        return {"mode": "required", "stage": "blocked", **output.error_fields(exc)}
