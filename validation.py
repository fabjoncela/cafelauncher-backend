"""Validation and normalization rules mirrored from CafeLauncher current source."""

from __future__ import annotations

import math
import re
from urllib.parse import quote, urlsplit, urlunsplit


PROFILE_CFG_FILES = {
    "FabMode": "fab.cfg",
    "ArliMode": "arli.cfg",
    "BrileMode": "brile.cfg",
    "ArmlMode": "arml.cfg",
    "OliMode": "oli.cfg",
    "Provmode": "prov.cfg",
}

PROFILE_DEFAULTS = {
    "FabMode": dict(PointerSpeed=10, LogitechDPI=800, DisableAcceleration=True, ApplyNvidia=True, Width=1920, Height=1080, RefreshHz=360, Vibrance=75, Hue=-1, ScalingMode=2, VoicePushToTalkKey="", LaunchApps=True, LaunchWebsiteEnabled=True, LaunchWebsiteUrl="https://metastack.gg/"),
    "ArliMode": dict(PointerSpeed=10, LogitechDPI=800, DisableAcceleration=True, ApplyNvidia=True, Width=1920, Height=1080, RefreshHz=360, Vibrance=75, Hue=-1, ScalingMode=2, VoicePushToTalkKey="", LaunchApps=True, LaunchWebsiteEnabled=True, LaunchWebsiteUrl="https://metastack.gg/"),
    "BrileMode": dict(PointerSpeed=10, LogitechDPI=800, DisableAcceleration=True, ApplyNvidia=True, Width=1920, Height=1080, RefreshHz=360, Vibrance=75, Hue=-1, ScalingMode=2, VoicePushToTalkKey="", LaunchApps=True, LaunchWebsiteEnabled=True, LaunchWebsiteUrl="https://metastack.gg/"),
    "ArmlMode": dict(PointerSpeed=10, LogitechDPI=800, DisableAcceleration=True, ApplyNvidia=True, Width=1920, Height=1080, RefreshHz=360, Vibrance=75, Hue=-1, ScalingMode=2, VoicePushToTalkKey="", LaunchApps=True, LaunchWebsiteEnabled=True, LaunchWebsiteUrl="https://metastack.gg/"),
    "OliMode": dict(PointerSpeed=10, LogitechDPI=800, DisableAcceleration=True, ApplyNvidia=True, Width=1920, Height=1080, RefreshHz=360, Vibrance=75, Hue=-1, ScalingMode=2, VoicePushToTalkKey="", LaunchApps=True, LaunchWebsiteEnabled=True, LaunchWebsiteUrl="https://metastack.gg/"),
    "Provmode": dict(PointerSpeed=8, LogitechDPI=350, DisableAcceleration=True, ApplyNvidia=True, Width=1920, Height=1080, RefreshHz=300, Vibrance=75, Hue=-1, ScalingMode=2, VoicePushToTalkKey="", LaunchApps=True, LaunchWebsiteEnabled=True, LaunchWebsiteUrl="https://metastack.gg/"),
}

PROFILE_NUMERIC_RULES = {
    "PointerSpeed": (1, 20),
    "LogitechDPI": (100, 25600),
    "Width": (640, 7680),
    "Height": (480, 4320),
    "RefreshHz": (30, 600),
    "Vibrance": (0, 100),
    "Hue": (-1, 359),
    "ScalingMode": (2, 3, 5),
}
PROFILE_BOOL_FIELDS = ("DisableAcceleration", "ApplyNvidia", "LaunchApps", "LaunchWebsiteEnabled")
PROFILE_FIELDS = {
    "SchemaVersion", "ProfileName", "PointerSpeed", "LogitechDPI", "DisableAcceleration", "ApplyNvidia",
    "Width", "Height", "RefreshHz", "Vibrance", "Hue", "ScalingMode", "VoicePushToTalkKey",
    "CfgDownloadUrl", "LaunchApps", "LaunchWebsiteEnabled", "LaunchWebsiteUrl",
}
VOICE_KEY = re.compile(r"(?:[A-Z]|[0-9]|F(?:[1-9]|1[0-2])|MOUSE[1-5]|CAPSLOCK|ALT|SHIFT|CTRL|SPACE|TAB)\Z")
CFG_URL = re.compile(r"/v1/cfg/([a-z0-9_-]+\.cfg)\Z")
LEGACY_CFG_URL = re.compile(
    r"https://raw\.githubusercontent\.com/fabjoncela/Cs-script/main/([a-z0-9_-]+\.cfg)\Z",
    re.IGNORECASE,
)

GRAPHICS_RULES = {
    "Width": ("range", 640, 7680),
    "Height": ("range", 480, 4320),
    "RefreshHz": ("range", 24, 600),
    "AspectRatioMode": ("enum", (0, 1, 2)),
    "Fullscreen": ("enum", (0, 1)),
    "MSAASamples": ("enum", (0, 2, 4, 8, 16)),
    "ShadowQuality": ("enum", (0, 1, 2, 3)),
    "DynamicShadows": ("enum", (0, 1)),
    "TextureDetail": ("enum", (0, 1, 2, 3)),
    "ShaderQuality": ("enum", (0, 1, 2)),
    "ParticleDetail": ("enum", (0, 1, 2, 3)),
    "AmbientOcclusion": ("enum", (0, 1, 2, 3)),
    "HDRDetail": ("enum", (-1, 0, 1, 2, 3)),
    "NvidiaReflex": ("enum", (0, 1, 2)),
    "TextureFiltering": ("enum", (0, 1, 2, 3, 4, 5)),
    "FSRDetail": ("enum", (0, 1, 2, 3, 4)),
    "VSync": ("enum", (0, 1)),
    "CMAA": ("enum", (0, 1)),
}
GRAPHICS_REQUIRED_SETTINGS = {
    "AspectRatioMode", "Fullscreen", "MSAASamples", "ShadowQuality", "DynamicShadows", "TextureDetail",
    "ShaderQuality", "ParticleDetail", "AmbientOcclusion", "HDRDetail", "NvidiaReflex", "TextureFiltering",
    "FSRDetail", "VSync", "CMAA",
}

VIEWER_SECTIONS = [
    {
        "id": "profile",
        "title": "Launcher settings",
        "eyebrow": "PROFILE",
        "source": "profile",
        "omit": ["SchemaVersion", "ProfileName", "CfgDownloadUrl"],
        "fieldOverrides": {
            "Width": {"label": "Desktop Resolution Width", "unit": " px"},
            "Height": {"label": "Desktop Resolution Height", "unit": " px"},
            "RefreshHz": {"label": "Display Refresh Rate", "unit": " Hz"},
            "ScalingMode": {"label": "NVIDIA Scaling Mode"},
        },
    },
    {
        "id": "graphicsPolicy",
        "title": "Graphics policy",
        "eyebrow": "CS2 DISPLAY",
        "source": "graphics",
        "omit": ["SchemaVersion", "ProfileName", "Settings"],
        "fieldOverrides": {
            "ScalingMode": {"label": "CS2 Scaling Mode", "group": "Graphics policy"},
        },
    },
    {
        "id": "graphicsSettings",
        "title": "Graphics values",
        "eyebrow": "CS2 DISPLAY",
        "source": "graphics.Settings",
        "omit": [],
        "fieldOverrides": {
            "Width": {"label": "CS2 Resolution Width", "unit": " px"},
            "Height": {"label": "CS2 Resolution Height", "unit": " px"},
            "RefreshHz": {"label": "CS2 Refresh Rate", "unit": " Hz"},
        },
    },
]

VIEWER_FIELD_METADATA = {
    "SchemaVersion": {"label": "Schema Version", "group": "Metadata"},
    "ProfileName": {"label": "Profile Name", "group": "Metadata"},
    "PointerSpeed": {"label": "Windows Pointer Speed", "group": "Mouse"},
    "LogitechDPI": {"label": "Logitech DPI", "group": "Mouse"},
    "DisableAcceleration": {"label": "Disable Pointer Acceleration", "group": "Mouse"},
    "ApplyNvidia": {"label": "Apply NVIDIA Settings", "group": "NVIDIA and display"},
    "Width": {"label": "Resolution Width", "group": "Display", "unit": " px"},
    "Height": {"label": "Resolution Height", "group": "Display", "unit": " px"},
    "RefreshHz": {"label": "Refresh Rate", "group": "Display", "unit": " Hz"},
    "Vibrance": {"label": "Digital Vibrance", "group": "NVIDIA and display", "unit": "%"},
    "Hue": {"label": "NVIDIA Hue", "group": "NVIDIA and display", "values": {"-1": "Driver default"}, "unit": "°"},
    "ScalingMode": {
        "label": "Scaling Mode",
        "group": "NVIDIA and display",
        "values": {"2": "Stretch to fill", "5": "Keep aspect ratio", "3": "Center without scaling"},
    },
    "VoicePushToTalkKey": {"label": "Voice Push-to-Talk Key", "group": "Voice"},
    "CfgDownloadUrl": {"label": "CFG Download URL", "group": "CS2 config"},
    "LaunchApps": {"label": "Launch Apps", "group": "Launch actions"},
    "LaunchWebsiteEnabled": {"label": "Launch Website", "group": "Launch actions"},
    "LaunchWebsiteUrl": {"label": "Website URL", "group": "Launch actions"},
    "DisplayPolicy": {"label": "Display Policy", "group": "Graphics policy", "values": {"ApplyPreset": "Apply saved preset", "PreserveCurrent": "Preserve current display"}},
    "RefreshPolicy": {"label": "Refresh Policy", "group": "Graphics policy", "values": {"Highest": "Highest supported", "Exact": "Use specific Hz"}},
    "AspectRatioMode": {"label": "Aspect Ratio", "group": "Display", "values": {"0": "4:3", "1": "16:9", "2": "16:10"}},
    "Fullscreen": {"label": "Display Mode", "group": "Display", "values": {"0": "Windowed", "1": "Fullscreen"}},
    "MSAASamples": {"label": "Multisampling Anti-Aliasing", "group": "Presets", "values": {"0": "Disabled", "2": "2× MSAA", "4": "4× MSAA", "8": "8× MSAA", "16": "16× MSAA"}},
    "ShadowQuality": {"label": "Global Shadow Quality", "group": "Presets", "values": {"0": "Low", "1": "Medium", "2": "High", "3": "Very High"}},
    "DynamicShadows": {"label": "Dynamic Shadows", "group": "Presets", "values": {"0": "Sun Only", "1": "All"}},
    "TextureDetail": {"label": "Model / Texture Detail", "group": "Presets", "values": {"0": "Low", "1": "Medium", "2": "High", "3": "Very High"}},
    "ShaderQuality": {"label": "Shader Detail", "group": "Presets", "values": {"0": "Low", "1": "High", "2": "Very High"}},
    "ParticleDetail": {"label": "Particle Detail", "group": "Presets", "values": {"0": "Low", "1": "Medium", "2": "High", "3": "Very High"}},
    "AmbientOcclusion": {"label": "Ambient Occlusion", "group": "Presets", "values": {"0": "Disabled", "1": "Legacy value 1", "2": "Medium", "3": "High"}},
    "HDRDetail": {"label": "High Dynamic Range", "group": "Presets", "values": {"-1": "Quality", "0": "Legacy value 0", "1": "Legacy value 1", "2": "Legacy value 2", "3": "Performance"}},
    "NvidiaReflex": {"label": "NVIDIA Reflex Low Latency", "group": "Frame pacing", "values": {"0": "Disabled", "1": "Enabled", "2": "Enabled + Boost"}},
    "TextureFiltering": {"label": "Texture Filtering", "group": "Presets", "values": {"0": "Bilinear", "1": "Trilinear", "2": "Anisotropic 2×", "3": "Anisotropic 4×", "4": "Anisotropic 8×", "5": "Anisotropic 16×"}},
    "FSRDetail": {"label": "FidelityFX Super Resolution", "group": "Presets", "values": {"0": "Disabled", "1": "Performance", "2": "Balanced", "3": "Quality", "4": "Ultra Quality"}},
    "VSync": {"label": "Vertical Sync", "group": "Frame pacing", "values": {"0": "Disabled", "1": "Enabled"}},
    "CMAA": {"label": "CMAA2", "group": "Presets", "values": {"0": "Disabled", "1": "Enabled"}},
}

VIEWER_GROUP_ORDER = [
    "Mouse", "NVIDIA and display", "Display", "Voice", "CS2 config", "Launch actions",
    "Graphics policy", "Frame pacing", "Presets", "Metadata",
]


def viewer_schema() -> dict:
    """Return display metadata for the read-only browser viewer."""
    return {
        "version": 1,
        "profiles": [
            {"name": name, "cfg": cfg}
            for name, cfg in PROFILE_CFG_FILES.items()
        ],
        "sections": VIEWER_SECTIONS,
        "groups": VIEWER_GROUP_ORDER,
        "fields": VIEWER_FIELD_METADATA,
    }


SENSITIVITY_LINE = re.compile(r"^[ \t]*sensitivity\b[^\r\n]*", re.IGNORECASE)
SENSITIVITY_VALUE = re.compile(
    r'^[ \t]*sensitivity[ \t]+(?:"(?P<quoted>[^"\r\n]+)"|(?P<plain>[^ \t\r\n]+))[ \t]*(?://[^\r\n]*)?$',
    re.IGNORECASE,
)
SENSITIVITY_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?\Z")


def _is_int(value: object) -> bool:
    return type(value) is int


def _check_integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if not _is_int(value) or value < minimum or value > maximum:
        raise ValueError(f"{field} must be an integer from {minimum} through {maximum}.")
    return value


def _canonical_cfg_url(profile_name: str, value: object, *, allow_legacy: bool) -> str:
    expected = PROFILE_CFG_FILES[profile_name]
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ValueError("CfgDownloadUrl must identify this profile's CFG endpoint.")
    route_match = CFG_URL.fullmatch(value)
    if route_match:
        filename = route_match.group(1)
    else:
        legacy_match = LEGACY_CFG_URL.fullmatch(value) if allow_legacy else None
        if not legacy_match:
            raise ValueError("CfgDownloadUrl must use the backend /v1/cfg/{name} route.")
        filename = legacy_match.group(1)
    if filename != expected:
        raise ValueError("CfgDownloadUrl does not match this profile's CFG file.")
    return f"/v1/cfg/{expected}"


def _validate_website_url(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("LaunchWebsiteUrl must be a web URL no longer than 2048 characters.")
    value = value.strip()
    if not value or len(value) > 2048 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("LaunchWebsiteUrl must be a web URL no longer than 2048 characters.")
    try:
        value.encode("utf-8")
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
        ascii_host = host.encode("idna").decode("ascii").lower() if host else ""
    except (UnicodeError, ValueError) as error:
        raise ValueError("LaunchWebsiteUrl is invalid.") from error
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not ascii_host or parsed.username is not None or parsed.password is not None:
        raise ValueError("LaunchWebsiteUrl must be an absolute HTTP or HTTPS URL without credentials.")
    if ":" in ascii_host:
        ascii_host = f"[{ascii_host}]"
    if port is not None and port != (443 if scheme == "https" else 80):
        ascii_host += f":{port}"
    path = quote(parsed.path or "/", safe="/%:@-._~!$&'()*+,;=")
    query = quote(parsed.query, safe="/?%:@-._~!$&'()*+,;=")
    fragment = quote(parsed.fragment, safe="/?%:@-._~!$&'()*+,;=")
    return urlunsplit((scheme, ascii_host, path, query, fragment))


def normalize_profile(profile_name: str, value: object, *, allow_legacy_cfg_url: bool = True) -> dict:
    if profile_name not in PROFILE_CFG_FILES or not isinstance(value, dict):
        raise ValueError("Unknown profile or profile payload is not an object.")
    if type(value.get("SchemaVersion")) is not int or value["SchemaVersion"] != 1:
        raise ValueError("Profile SchemaVersion must be 1.")
    if value.get("ProfileName") != profile_name:
        raise ValueError("ProfileName does not match the requested profile.")
    unknown = set(value) - PROFILE_FIELDS
    if unknown:
        raise ValueError("Profile contains unsupported fields.")

    result = {
        "SchemaVersion": 1,
        "ProfileName": profile_name,
        **PROFILE_DEFAULTS[profile_name],
        "CfgDownloadUrl": f"/v1/cfg/{PROFILE_CFG_FILES[profile_name]}",
    }
    result.update(value)
    for field, rule in PROFILE_NUMERIC_RULES.items():
        if field == "ScalingMode":
            if type(result[field]) is not int or result[field] not in rule:
                raise ValueError("ScalingMode must be 2, 3, or 5.")
        else:
            _check_integer(result[field], field, rule[0], rule[1])
    for field in PROFILE_BOOL_FIELDS:
        if type(result[field]) is not bool:
            raise ValueError(f"{field} must be a boolean.")
    voice_key = result["VoicePushToTalkKey"]
    if not isinstance(voice_key, str) or (voice_key and not VOICE_KEY.fullmatch(voice_key)):
        raise ValueError("VoicePushToTalkKey is not a supported key name.")
    result["CfgDownloadUrl"] = _canonical_cfg_url(profile_name, result["CfgDownloadUrl"], allow_legacy=allow_legacy_cfg_url)
    result["LaunchWebsiteUrl"] = _validate_website_url(result["LaunchWebsiteUrl"])
    return result


def normalize_graphics(profile_name: str, value: object, profile: dict) -> dict:
    if profile_name not in PROFILE_CFG_FILES or not isinstance(value, dict):
        raise ValueError("Unknown profile or graphics payload is not an object.")
    unknown = set(value) - {"SchemaVersion", "ProfileName", "DisplayPolicy", "RefreshPolicy", "ScalingMode", "Settings"}
    if unknown:
        raise ValueError("Graphics payload contains unsupported fields.")
    if type(value.get("SchemaVersion")) is not int or value["SchemaVersion"] != 1:
        raise ValueError("Graphics SchemaVersion must be 1.")
    if value.get("ProfileName") != profile_name:
        raise ValueError("Graphics ProfileName does not match the requested profile.")
    settings_value = value.get("Settings")
    if not isinstance(settings_value, dict):
        raise ValueError("Graphics Settings must be an object.")

    display_policy = value.get("DisplayPolicy", "ApplyPreset")
    if display_policy not in ("ApplyPreset", "PreserveCurrent"):
        raise ValueError("DisplayPolicy must be ApplyPreset or PreserveCurrent.")
    # CafeLauncher ConvertTo-CafeGraphicsPreset canonicalizes every preset to
    # ApplyPreset, regardless of the stored DisplayPolicy value.
    display_policy = "ApplyPreset"
    refresh_policy = value.get("RefreshPolicy", "Highest")
    if refresh_policy not in ("Highest", "Exact"):
        raise ValueError("RefreshPolicy must be Highest or Exact.")
    scaling_mode = value.get("ScalingMode")
    if "ScalingMode" not in value:
        scaling_mode = profile["ScalingMode"]
    if type(scaling_mode) is not int or scaling_mode not in (2, 3, 5):
        raise ValueError("Graphics ScalingMode must be 2, 3, or 5.")

    settings = {}
    unknown_settings = set(settings_value) - GRAPHICS_RULES.keys()
    if unknown_settings:
        raise ValueError("Graphics Settings contains unsupported values.")
    for field, rule in GRAPHICS_RULES.items():
        if field not in settings_value:
            continue
        raw = settings_value[field]
        if not _is_int(raw):
            raise ValueError(f"Graphics {field} must be an integer.")
        if rule[0] == "range":
            if raw < rule[1] or raw > rule[2]:
                raise ValueError(f"Graphics {field} is outside its supported range.")
        elif raw not in rule[1]:
            raise ValueError(f"Graphics {field} has an unsupported value.")
        settings[field] = raw

    width_present = "Width" in settings
    height_present = "Height" in settings
    if width_present != height_present:
        raise ValueError("Graphics Width and Height must both be set or both be omitted.")
    if not width_present:
        settings["Width"], settings["Height"] = (1920, 1080) if profile_name == "BrileMode" else (1280, 960)

    missing = GRAPHICS_REQUIRED_SETTINGS - settings.keys()
    if missing:
        raise ValueError("Graphics Settings is missing required values: " + ", ".join(sorted(missing)) + ".")
    if refresh_policy == "Exact" and "RefreshHz" not in settings:
        raise ValueError("Exact RefreshPolicy requires RefreshHz.")

    return {
        "SchemaVersion": 1,
        "ProfileName": profile_name,
        "DisplayPolicy": display_policy,
        "RefreshPolicy": refresh_policy,
        "ScalingMode": scaling_mode,
        "Settings": settings,
    }


def validate_cfg(value: object, *, max_bytes: int = 2 * 1024 * 1024) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("CFG must be UTF-8 text without NUL bytes.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("CFG must contain valid Unicode text.") from error
    if len(encoded) > max_bytes:
        raise ValueError("CFG exceeds the 2 MiB size limit.")
    commands = [line for line in value.splitlines() if SENSITIVITY_LINE.match(line)]
    if len(commands) != 1:
        raise ValueError(f"CFG must contain exactly one active sensitivity command; found {len(commands)}.")
    match = SENSITIVITY_VALUE.fullmatch(commands[0])
    if not match:
        raise ValueError("CFG sensitivity command has an invalid format.")
    raw = match.group("quoted") if match.group("quoted") is not None else match.group("plain")
    if not SENSITIVITY_NUMBER.fullmatch(raw):
        raise ValueError("CS2 sensitivity must be a decimal number greater than 0 and at most 20.")
    if len(raw) > 32:
        raise ValueError("CS2 sensitivity number is too long.")
    number = float(raw)
    if not math.isfinite(number) or number <= 0 or number > 20:
        raise ValueError("CS2 sensitivity must be a decimal number greater than 0 and at most 20.")
    return value


# Typed own-profile viewmodel edits only. Raw player CFG stays opaque.
_EDITOR_VIEWMODEL_CUSTOM = {
    "viewmodel_fov": (60, 68),
    "viewmodel_offset_x": (-2, 2.5),
    "viewmodel_offset_y": (-2, 2),
    "viewmodel_offset_z": (-2, 2),
}
_EDITOR_VIEWMODEL_KEYS = set(_EDITOR_VIEWMODEL_CUSTOM) | {"viewmodel_presetpos", "cl_prefer_lefthanded"}
_EDITOR_VIEWMODEL_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?", re.ASCII)


def apply_editor_viewmodel_edits(cfg: str, patch: object) -> str:
    """Change only exact standalone allowlisted commands; fail closed on ambiguity."""
    if not isinstance(patch, dict) or set(patch) != {"viewmodel"}:
        raise ValueError("Unsupported typed CFG edit.")
    edits = patch["viewmodel"]
    if not isinstance(edits, dict) or not edits or not set(edits) <= _EDITOR_VIEWMODEL_KEYS:
        raise ValueError("Unsupported viewmodel fields.")
    parsed = {}
    for key, entry in edits.items():
        if not isinstance(entry, dict):
            raise ValueError("Invalid typed viewmodel edit.")
        if entry == {"kind": "restore-default"} and key in _EDITOR_VIEWMODEL_CUSTOM:
            parsed[key] = None
            continue
        if set(entry) != {"kind", "value"} or entry["kind"] != "set" or not isinstance(entry["value"], str):
            raise ValueError("Invalid typed viewmodel value.")
        raw = entry["value"]
        if key in _EDITOR_VIEWMODEL_CUSTOM:
            if len(raw) > 32 or not _EDITOR_VIEWMODEL_NUMBER.fullmatch(raw):
                raise ValueError("Invalid viewmodel number.")
            num = float(raw)
            low, high = _EDITOR_VIEWMODEL_CUSTOM[key]
            if not math.isfinite(num) or not low <= num <= high:
                raise ValueError("Viewmodel value outside supported range.")
        elif key == "viewmodel_presetpos":
            if raw not in ("0", "1", "2"):
                raise ValueError("Invalid viewmodel preset.")
        elif raw not in ("true", "false"):
            raise ValueError("Invalid handedness.")
        parsed[key] = raw
    preset = parsed.get("viewmodel_presetpos")
    custom = set(parsed) & set(_EDITOR_VIEWMODEL_CUSTOM)
    if preset in ("1", "2"):
        if custom != set(_EDITOR_VIEWMODEL_CUSTOM) or any(parsed[name] is not None for name in custom):
            raise ValueError("Built-in preset requires its exact reset set.")
    elif custom and (preset != "0" or any(parsed[name] is None for name in custom)):
        raise ValueError("Custom viewmodel requires preset zero and explicit values.")

    return _apply_editor_standalone(cfg, parsed)


def _validate_editor_cfg_boundaries(cfg: str) -> None:
    # Standalone-line rewriting is only admitted when CFG lexical boundaries
    # are unambiguous. A multiline quoted value, block comment or continued
    # command could otherwise make a visually standalone target line opaque.
    if any(c in cfg for c in ("\u0085", "\u2028", "\u2029")):
        raise ValueError("Ambiguous CFG line boundary.")
    raw_lines = cfg.split("\n")
    for index, raw_line in enumerate(raw_lines):
        # A trailing CR is canonical only when followed by an actual LF.
        line = raw_line.removesuffix("\r") if index < len(raw_lines) - 1 else raw_line
        if "\r" in line or any(ord(c) < 32 and c != "\t" for c in line):
            raise ValueError("Ambiguous CFG line boundary.")
        quoted = False
        i = 0
        while i < len(line):
            if not quoted and line.startswith("//", i):
                break
            if not quoted and line.startswith(("/*", "*/"), i):
                raise ValueError("Ambiguous CFG block comment.")
            if line[i] == "\\" and quoted:
                i += 2
                continue
            if line[i] == '"':
                quoted = not quoted
            i += 1
        if quoted or line[:i].rstrip().endswith("\\"):
            raise ValueError("Ambiguous CFG continuation.")


def _apply_editor_standalone(cfg: str, parsed: dict) -> str:
    _validate_editor_cfg_boundaries(cfg)
    newline = "\r\n" if "\r\n" in cfg else "\n"
    result = cfg
    for key in sorted(parsed):
        # Preserve untouched bytes, including line endings and comments.
        # Do not rewrite aliases, multi-command lines, invalid or duplicated
        # active target commands. The same restriction covers reset.
        token = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(key) + r"(?![A-Za-z0-9_])", re.I | re.ASCII)
        line_pattern = re.compile(
            r"(?P<prefix>[ \t]*" + re.escape(key) + r"[ \t]+)"
            r"(?P<value>\"(?:-?[0-9]+(?:\.[0-9]+)?|true|false)\"|-?[0-9]+(?:\.[0-9]+)?|true|false)"
            r"(?P<suffix>[ \t]*(?://[^\r\n]*)?)(?P<ending>\r?\n)?",
            re.I | re.ASCII,
        )
        lines = re.split(r"(?<=\n)", result)
        found = []
        for index, line in enumerate(lines):
            if line.lstrip(" \t").startswith("//") or not token.search(line):
                continue
            match = line_pattern.fullmatch(line)
            if match is None:
                raise ValueError("Ambiguous existing typed CFG command.")
            found.append((index, match))
        if len(found) > 1:
            raise ValueError("Duplicate active typed CFG command.")
        value = parsed[key]
        if found:
            index, match = found[0]
            if value is None:
                lines[index] = ""
            else:
                lines[index] = match["prefix"] + '"' + value + '"' + match["suffix"] + (match["ending"] or "")
            result = "".join(lines)
        elif value is not None:
            if result and not result.endswith("\n"):
                result += newline
            result += key + ' "' + value + '"' + newline
    return result


_EDITOR_CROSSHAIR_ALPHABET = "ABCDEFGHJKLMNOPQRSTUVWXYZabcdefhijkmnopqrstuvwxyz23456789"
_EDITOR_CODE_TRIM = "\t\n\v\f\r \u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def decode_editor_crosshair(code: object) -> dict:
    """Independent bounded decoder for the exact native-supported code formats.

    No caller-supplied convar names or values cross the save boundary.
    """
    if not isinstance(code, str) or len(code) > 128:
        raise ValueError("Invalid crosshair code format.")
    code = code.strip(_EDITOR_CODE_TRIM)
    legacy = bool(re.fullmatch(r"CSGO(?:-[A-Za-z0-9]{5}){5}", code, re.I | re.ASCII))
    if legacy:
        digits, count = code[5:].replace("-", ""), 18
    elif re.fullmatch(r"CS[A-Za-z0-9]{44}", code, re.I | re.ASCII):
        digits, count = code[2:], 32
    else:
        raise ValueError("Invalid crosshair code format.")
    number = 0
    for i, digit in enumerate(digits):
        index = _EDITOR_CROSSHAIR_ALPHABET.find(digit)
        if index < 0:
            raise ValueError("Invalid crosshair code character.")
        number += index * 57 ** i
    if number >= 1 << (count * 8):
        raise ValueError("Invalid crosshair code size.")
    b = number.to_bytes(count, "big")
    if sum(b[1:]) & 255 != b[0]:
        raise ValueError("Invalid crosshair checksum.")
    values = {}
    def put(name, value):
        values[name] = str(int(value)) if float(value).is_integer() else str(value)
    def flag(name, value):
        put(name, bool(value))
    def word(i):
        return int.from_bytes(b[i:i+2], "little")
    def dword(i):
        return int.from_bytes(b[i:i+4], "little")
    def color(prefix, channels, i):
        for j, channel in enumerate(channels):
            put(prefix + "_" + channel, b[i+j])
    if legacy and b[1] == 1:
        u,v,w,x = b[8],b[10],b[11],b[13]
        put("cl_crosshair_gap", (b[2]-256 if b[2]>=128 else b[2])/10)
        flag("cl_crosshair_drawoutline", v&8)
        put("cl_crosshair_dynamic_maxdist_splitratio", ((w>>4)&15)/10)
        put("cl_crosshair_dynamic_splitalpha_innermod", ((v>>4)&15)/10)
        put("cl_crosshair_dynamic_splitalpha_outermod", (w&15)/10)
        put("cl_crosshair_dynamic_splitdist",u&7)
        flag("cl_crosshair_recoil",u&128);flag("cl_crosshair_t",x&128)
        put("cl_crosshair_thickness",b[12]/10)
        put("cl_crosshaircolor_a",b[7] if x&64 else 255);color("cl_crosshaircolor","rgb",4)
        flag("cl_crosshairdot",x&16);put("cl_crosshair_length",b[14]/10);put("cl_crosshairstyle",(x&15)>>1)
    elif legacy and b[1] in (3,4):
        bits=dword(10);outline=(bits>>28)&3 if b[1]==4 else int(bool(b[2]&32))
        put("cl_crosshair_drawoutline",min(outline,2))
        put("cl_crosshair_dynamic_maxdist_splitratio",((bits>>16)&127)/100)
        put("cl_crosshair_dynamic_splitalpha_innermod",((bits>>7)&31)/20)
        put("cl_crosshair_dynamic_splitalpha_outermod",(((bits>>12)&15)+6)/20)
        put("cl_crosshair_dynamic_splitdist",bits&127);put("cl_crosshair_dynamic_spread_limit",b[9])
        put("cl_crosshair_gap",b[7]);put("cl_crosshair_length",b[8]);flag("cl_crosshair_recoil",b[2]&16)
        put("cl_crosshair_screen_height",word(14));flag("cl_crosshair_t",b[2]&128)
        put("cl_crosshair_thickness",(bits>>23)&31);put("cl_crosshaircolor_a",b[6]);color("cl_crosshaircolor","rgb",3)
        flag("cl_crosshairdot",b[2]&64);put("cl_crosshairstyle",b[2]&15)
    elif legacy or b[1] != 1:
        raise ValueError("Unsupported crosshair code version.")
    else:
        height=word(2)
        if not height:
            raise ValueError("Invalid crosshair screen height.")
        bits=dword(18);gap=word(14);gap=gap-65536 if gap>=32768 else gap
        put("cl_crosshair_drawoutline",min(b[13]>>6,2))
        put("cl_crosshair_dynamic_maxdist_splitratio",min((bits>>21)&127,100)/100)
        put("cl_crosshair_dynamic_splitalpha_innermod",min((bits>>7)&127,100)/100)
        put("cl_crosshair_dynamic_splitalpha_outermod",(min((bits>>14)&127,70)+30)/100)
        put("cl_crosshair_dynamic_splitdist",bits&127);put("cl_crosshair_dynamic_spread_limit",b[17])
        put("cl_crosshair_gap",max(-3840,min(gap,3840)));put("cl_crosshair_length",b[16]);flag("cl_crosshair_recoil",b[4]&32)
        put("cl_crosshair_screen_height",max(height,240));flag("cl_crosshair_t",b[4]&128)
        put("cl_crosshair_thickness",min(b[13]&63,32));color("cl_crosshaircolor","rgb",5);put("cl_crosshaircolor_a",b[8])
        color("cl_crosshairoutline","rgba",9);flag("cl_crosshairdot",b[4]&64);put("cl_crosshairstyle",min(b[4]&31,9))
        put("cl_ironsight_dot_scale",min(b[22]+10,200)/100);flag("cl_ironsight_usecrosshaircolor",(bits>>28)&1)
    return values


def apply_editor_cfg_edits(cfg: str, patch: object, *, voice_keys=None) -> str:
    if not isinstance(patch, dict) or not patch or not set(patch) <= {"viewmodel", "crosshair", "handSwitch"}:
        raise ValueError("Unsupported typed CFG edit.")
    if "viewmodel" in patch:
        cfg = apply_editor_viewmodel_edits(cfg, {"viewmodel": patch["viewmodel"]})
    if "crosshair" in patch:
        edit=patch["crosshair"]
        if not isinstance(edit, dict) or set(edit) != {"shareCode"}:
            raise ValueError("Invalid crosshair edit.")
        parsed=decode_editor_crosshair(edit["shareCode"])
        # Native retirement rules: remove only exact standalone legacy commands
        # when their modern replacement(s) are present. Ambiguity refuses save.
        retired={
            "cl_crosshairgap": {"cl_crosshair_gap"}, "cl_crosshairsize": {"cl_crosshair_length"},
            "cl_crosshairthickness": {"cl_crosshair_thickness"},
            "cl_crosshaircolor": {"cl_crosshaircolor_r","cl_crosshaircolor_g","cl_crosshaircolor_b"},
            "cl_crosshairalpha": {"cl_crosshaircolor_a"}, "cl_crosshairusealpha": {"cl_crosshaircolor_a"},
            "cl_crosshairgap_useweaponvalue": {"cl_crosshair_gap"}, "cl_crosshair_outlinethickness": {"cl_crosshair_drawoutline"},
        }
        for old, replacements in retired.items():
            if replacements <= parsed.keys():
                parsed[old]=None
        cfg = _apply_editor_standalone(cfg, parsed)
    if "handSwitch" in patch:
        if not isinstance(voice_keys, tuple) or len(voice_keys) != 2 or not all(isinstance(k,str) for k in voice_keys):
            raise ValueError("Missing voice key context.")
        cfg = _apply_editor_hand_switch(cfg, patch["handSwitch"], voice_keys)
    return cfg


def _apply_editor_hand_switch(cfg: str, edit: object, voice_keys: tuple) -> str:
    # Exactly one explicit existing native action, not arbitrary command text.
    if (not isinstance(edit, dict) or set(edit) != {"key", "action"} or
        edit["action"] != "switchhands" or not isinstance(edit["key"], str) or
        not re.fullmatch(r"[A-Z0-9_]{1,24}", edit["key"], re.ASCII)):
        raise ValueError("Unsupported hand-switch bind.")
    key=edit["key"]
    if key in voice_keys:
        raise ValueError("Hand-switch key conflicts with push-to-talk.")
    _validate_editor_cfg_boundaries(cfg)
    # A quoted key may be punctuation or another opaque existing key. Parse
    # to establish identity, never modify it. Any disguised/multi-command
    # bind, unbindall, alias, external exec or duplicate target refuses save.
    bind_token=re.compile(r"(?<![A-Za-z0-9_])(?:bind|unbind|unbindall|bindtoggle|binddefaults|alias|exec|execifexists)(?![A-Za-z0-9_])",re.I|re.ASCII)
    key_part=r'(?:"(?P<qkey>[^"\r\n]+)"|(?P<key>[^ \t/;"\r\n]+))'
    bind_line=re.compile(r'[ \t]*bind[ \t]+'+key_part+r'[ \t]+(?:"(?P<qcmd>(?:\\.|[^"\\])*)"|(?P<cmd>[^ \t/;"\r\n]+))[ \t]*(?://[^\r\n]*)?(?:\r?\n)?',re.I|re.ASCII)
    unbind_line=re.compile(r'[ \t]*unbind[ \t]+'+key_part+r'[ \t]*(?://[^\r\n]*)?(?:\r?\n)?',re.I|re.ASCII)
    found=0
    for line in re.split(r"(?<=\n)",cfg):
        if line.lstrip(" \t").startswith("//") or not bind_token.search(line):
            continue
        m=bind_line.fullmatch(line)
        if m:
            cmd=m["qcmd"] if m["qcmd"] is not None else m["cmd"]
            if bind_token.search(cmd):
                raise ValueError("Ambiguous existing bind command.")
        else:
            m=unbind_line.fullmatch(line)
            if not m:
                raise ValueError("Ambiguous existing bind command.")
            cmd=None
        existing_key=(m["qkey"] if m["qkey"] is not None else m["key"])
        if "\\" in existing_key or any(c.isspace() for c in existing_key):
            raise ValueError("Ambiguous existing key identity.")
        if existing_key.upper()==key:
            found+=1
            if found>1 or cmd is None or cmd.lower()!="switchhands":
                raise ValueError("Existing hand-switch key is assigned or ambiguous.")
    if found:
        return cfg  # exact existing assignment needs no rewrite
    newline="\r\n" if "\r\n" in cfg else "\n"
    if cfg and not cfg.endswith("\n"):
        cfg+=newline
    return cfg+'bind "'+key+'" "switchhands"'+newline
