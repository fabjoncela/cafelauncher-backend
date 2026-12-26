#!/usr/bin/env python3
"""Check that the backend viewer/API schema covers fields used by CafeLauncher."""

from __future__ import annotations

import argparse
import base64
import gzip
import io
import re
import sys
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from validation import (  # noqa: E402
    GRAPHICS_RULES,
    PROFILE_CFG_FILES,
    PROFILE_FIELDS,
    PROFILE_NUMERIC_RULES,
    VIEWER_FIELD_METADATA,
    VIEWER_GROUP_ORDER,
)


def fail(message: str) -> None:
    raise SystemExit(f"Profile schema parity check failed: {message}")


MAX_PACKED_GRAPHICS_BYTES = 256 * 1024


def _integer_sequence(text: str) -> tuple[int, ...]:
    if not re.fullmatch(r"-?[0-9]+(?:\s*,\s*-?[0-9]+)*", text.strip()):
        fail("invalid graphics integer rule")
    return tuple(int(value.strip()) for value in text.split(","))


def _normalize_rule(kind: str, values: tuple[int, ...]) -> tuple:
    if kind == "range":
        if len(values) != 2 or values[0] > values[1]:
            fail("invalid graphics range rule")
        return ("range", *values)
    if not values or len(set(values)) != len(values):
        fail("invalid graphics enum rule")
    ordered = tuple(sorted(values))
    if ordered[-1] - ordered[0] + 1 == len(ordered):
        return ("range", ordered[0], ordered[-1])
    return ("enum", ordered)


def _powershell_graphics_rules(source: str) -> dict[str, tuple]:
    matches = re.findall(r"(?ms)^\s*\$rules=\[ordered\]@\{(.*?)^\s*\}", source)
    if len(matches) != 1:
        fail("could not locate the launcher graphics validation rules")
    body = matches[0]
    pattern = re.compile(r"([A-Za-z][A-Za-z0-9_]*)\s*=\s*@\{(Min=-?[0-9]+;Max=-?[0-9]+|Allowed=@\(-?[0-9]+(?:,-?[0-9]+)*\))\}")
    rules: dict[str, tuple] = {}
    for match in pattern.finditer(body):
        name, rule = match.groups()
        if name in rules:
            fail(f"duplicate PowerShell graphics rule: {name}")
        if rule.startswith("Min="):
            rules[name] = _normalize_rule("range", tuple(map(int, re.findall(r"-?[0-9]+", rule))))
        else:
            rules[name] = _normalize_rule("enum", _integer_sequence(rule[10:-1]))
    if not rules or re.sub(r"[;\s]", "", pattern.sub("", body)):
        fail("unrecognized PowerShell graphics rule content")
    return rules


def _csharp_graphics_rules(source: str) -> dict[str, tuple]:
    blocks = re.findall(r"(?s)private static readonly SettingRule\[\] Rules\s*=\s*\{(.*?)\};", source)
    if len(blocks) != 1:
        fail("could not locate the packed C# graphics rules")
    rules: dict[str, tuple] = {}
    optional: set[str] = set()
    pattern = re.compile(r'new SettingRule\("([A-Za-z][A-Za-z0-9_]*)",\s*(-?[0-9]+(?:\s*,\s*-?[0-9]+)*)(,\s*false)?\)(?:,|(?=\s*$))')
    for match in pattern.finditer(blocks[0]):
        name, text, opt = match.groups()
        values = _integer_sequence(text)
        if name in rules or len(values) < 2:
            fail(f"invalid or duplicate C# graphics rule: {name}")
        if opt:
            optional.add(name)
            if len(values) != 2:
                fail(f"invalid optional C# graphics rule: {name}")
        rules[name] = _normalize_rule("range" if len(values) == 2 else "enum", values)
    if not rules or re.sub(r"\s", "", pattern.sub("", blocks[0])):
        fail("unrecognized C# graphics rule content")
    if optional != {"Width", "Height", "RefreshHz"}:
        fail("packed C# graphics optional fields changed")
    return rules


def _packed_graphics_fields(launcher_root: Path, graphics_function: str) -> set[str]:
    matches = re.findall(r"Expand-CafeFeatureSource '([A-Za-z0-9+/=]+)'", graphics_function)
    if len(matches) != 1 or len(matches[0]) > MAX_PACKED_GRAPHICS_BYTES:
        fail("missing, ambiguous or oversized packed graphics source")
    try:
        raw = base64.b64decode(matches[0], validate=True)
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            data = stream.read(MAX_PACKED_GRAPHICS_BYTES + 1)
        if len(data) > MAX_PACKED_GRAPHICS_BYTES:
            fail("packed graphics source exceeds limit")
        sources = data.decode("utf-8").split("\0")
    except (ValueError, OSError, EOFError) as exc:
        fail(f"invalid packed graphics source: {type(exc).__name__}")
    filenames = ("Invoke-GraphicsPresetValidation.ps1", "GraphicsPresetV1.cs")
    # Match the launcher's deterministic packer semantics: newline-normalized text,
    # no trailing whitespace, and exact order. Never trust a detached mirror alone.
    try:
        canonical = []
        for name in filenames:
            path = launcher_root / "shared-features" / name
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_PACKED_GRAPHICS_BYTES:
                fail("canonical packed graphics source is not a bounded regular file")
            canonical.append(path.read_text(encoding="utf-8").rstrip())
    except (OSError, UnicodeError):
        fail("canonical packed graphics source files are unavailable")
    if sources != canonical:
        fail("packed graphics bytes differ from canonical source")
    ps = _powershell_graphics_rules(sources[0])
    cs = _csharp_graphics_rules(sources[1])
    if list(ps.items()) != list(cs.items()):
        fail("packed C# and retained PowerShell graphics rules differ")
    backend = {name: _normalize_rule(rule[0], tuple(rule[1:]) if rule[0] == "range" else tuple(rule[1]))
               for name, rule in GRAPHICS_RULES.items()}
    if set(ps) != set(backend) or any(backend.get(name) != rule for name, rule in ps.items()):
        fail("packed graphics rules differ from backend validation")
    return set(ps)


def launcher_schema(launcher_root: Path) -> tuple[dict[str, str], set[str], set[str]]:
    source = (launcher_root / "cafe.bat").read_text(encoding="utf-8-sig")
    profile_match = re.search(
        r"(?ms)^\$script:GamingProfiles\s*=\s*\[ordered\]@\{(.*?)^\}", source
    )
    if not profile_match:
        fail("could not locate $script:GamingProfiles in cafe.bat")
    profile_body = profile_match.group(1)
    profile_starts = list(re.finditer(r"(?m)^[ \t]{4}([A-Za-z][A-Za-z0-9_]*)\s*=\s*@\{", profile_body))
    if not profile_starts:
        fail("no profile definitions were found in cafe.bat")

    profiles: dict[str, str] = {}
    profile_fields: set[str] = set()
    for index, match in enumerate(profile_starts):
        end = profile_starts[index + 1].start() if index + 1 < len(profile_starts) else len(profile_body)
        block = profile_body[match.end():end]
        cfg_match = re.search(r"(?:^|[;\s])ConfigFile\s*=\s*'([^']+)'", block)
        if not cfg_match:
            fail(f"profile {match.group(1)} has no literal ConfigFile")
        profiles[match.group(1)] = cfg_match.group(1)
        profile_fields.update(re.findall(r"(?:^|[;\s])([A-Za-z][A-Za-z0-9_]*)\s*=", block))

    profile_fields.discard("ConfigFile")
    profile_fields.update(("SchemaVersion", "ProfileName"))

    graphics_start = source.find("function ConvertTo-CafeGraphicsPreset")
    graphics_end = source.find("function Get-CafeActiveSteamVideoFile", graphics_start)
    if graphics_start < 0 or graphics_end < 0:
        fail("could not locate ConvertTo-CafeGraphicsPreset in cafe.bat")
    graphics_function = source[graphics_start:graphics_end]
    if "Expand-CafeFeatureSource" in graphics_function:
        if "$rules=[ordered]@{" in graphics_function:
            fail("ambiguous inline and packed graphics rules")
        graphics_fields = _packed_graphics_fields(launcher_root, graphics_function)
    else:
        graphics_fields = set(_powershell_graphics_rules(graphics_function))
    return profiles, profile_fields, graphics_fields


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--launcher-root", type=Path, required=True)
    args = parser.parse_args()
    launcher_root = args.launcher_root.resolve()
    profiles, profile_fields, graphics_fields = launcher_schema(launcher_root)

    launcher_profiles = set(profiles)
    backend_profiles = set(PROFILE_CFG_FILES)
    if launcher_profiles - backend_profiles:
        fail(f"backend is missing launcher profiles: {sorted(launcher_profiles - backend_profiles)}")
    cfg_mismatches = {
        name: (cfg, PROFILE_CFG_FILES[name])
        for name, cfg in profiles.items()
        if PROFILE_CFG_FILES.get(name) != cfg
    }
    if cfg_mismatches:
        fail(f"profile CFG mappings differ (launcher, backend): {cfg_mismatches}")

    missing_profile_fields = profile_fields - PROFILE_FIELDS
    if missing_profile_fields:
        fail(f"backend validation is missing launcher profile fields: {sorted(missing_profile_fields)}")
    missing_graphics_fields = graphics_fields - set(GRAPHICS_RULES)
    if missing_graphics_fields:
        fail(f"backend validation is missing launcher graphics fields: {sorted(missing_graphics_fields)}")

    all_backend_fields = PROFILE_FIELDS | set(GRAPHICS_RULES) | {"DisplayPolicy", "RefreshPolicy"}
    missing_metadata = all_backend_fields - set(VIEWER_FIELD_METADATA)
    if missing_metadata:
        fail(f"viewer metadata is missing field labels/groups: {sorted(missing_metadata)}")
    unknown_groups = {
        metadata.get("group", "Other")
        for metadata in VIEWER_FIELD_METADATA.values()
    } - set(VIEWER_GROUP_ORDER)
    if unknown_groups:
        fail(f"viewer metadata uses groups missing from VIEWER_GROUP_ORDER: {sorted(unknown_groups)}")

    for field, rule in GRAPHICS_RULES.items():
        if rule[0] != "enum":
            continue
        allowed = rule[1]
        labels = VIEWER_FIELD_METADATA[field].get("values", {})
        missing_values = {str(value) for value in allowed} - set(labels)
        if missing_values:
            fail(f"viewer enum labels are missing {field} values: {sorted(missing_values)}")

    scaling_labels = VIEWER_FIELD_METADATA["ScalingMode"].get("values", {})
    missing_scaling_values = {str(value) for value in PROFILE_NUMERIC_RULES["ScalingMode"]} - set(scaling_labels)
    if missing_scaling_values:
        fail(f"viewer enum labels are missing profile ScalingMode values: {sorted(missing_scaling_values)}")

    print(
        "Profile schema parity passed: "
        f"{len(launcher_profiles)} launcher profiles, "
        f"{len(profile_fields)} launcher profile fields, "
        f"{len(graphics_fields)} launcher graphics fields."
    )


if __name__ == "__main__":
    main()
