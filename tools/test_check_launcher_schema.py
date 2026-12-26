"""Read-only schema discovery fixtures: malformed packs must never mask drift."""
import base64
import gzip
import tempfile
import unittest
from pathlib import Path

from tools.check_launcher_schema import (
    GRAPHICS_RULES,
    _packed_graphics_fields,
    _powershell_graphics_rules,
    MAX_PACKED_GRAPHICS_BYTES,
)


def fixture_sources():
    ps, cs = [], []
    for name, rule in GRAPHICS_RULES.items():
        if rule[0] == 'range':
            ps.append(f'{name}=@{{Min={rule[1]};Max={rule[2]}}}')
            cs.append(f'new SettingRule("{name}", {rule[1]}, {rule[2]}, false)')
        else:
            nums = ','.join(str(value) for value in rule[1])
            ps.append(f'{name}=@{{Allowed=@({nums})}}')
            cs.append(f'new SettingRule("{name}", {nums})')
    return ('$rules=[ordered]@{\n' + ';'.join(ps) + '\n}',
            'private static readonly SettingRule[] Rules = {\n' + ',\n'.join(cs) + '\n};')


class PackedLauncherSchemaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / 'shared-features'
        self.directory.mkdir()
        self.ps, self.cs = fixture_sources()

    def stage(self, ps=None, cs=None, *, binary=None):
        ps = self.ps if ps is None else ps
        cs = self.cs if cs is None else cs
        (self.directory / 'Invoke-GraphicsPresetValidation.ps1').write_text(ps, encoding='utf-8')
        (self.directory / 'GraphicsPresetV1.cs').write_text(cs, encoding='utf-8')
        payload = binary if binary is not None else (ps.rstrip() + '\0' + cs.rstrip()).encode()
        return "Expand-CafeFeatureSource '" + base64.b64encode(gzip.compress(payload)).decode() + "'"

    def test_inline_and_exact_packed(self):
        self.assertEqual(set(_powershell_graphics_rules(self.ps)), set(GRAPHICS_RULES))
        self.assertEqual(_packed_graphics_fields(self.root, self.stage()), set(GRAPHICS_RULES))

    def test_refuse_detached_changed_source(self):
        packed = self.stage()
        (self.directory / 'GraphicsPresetV1.cs').write_text(self.cs + '\n// replaced', encoding='utf-8')
        with self.assertRaisesRegex(SystemExit, 'differ from canonical source'):
            _packed_graphics_fields(self.root, packed)

    def test_refuse_missing_or_ambiguous(self):
        packed = self.stage()
        for text in ('', packed + '\n' + packed):
            with self.assertRaisesRegex(SystemExit, 'missing, ambiguous'):
                _packed_graphics_fields(self.root, text)

    def test_refuse_decompression_over_limit(self):
        packed = self.stage(binary=b'A' * (MAX_PACKED_GRAPHICS_BYTES + 1))
        with self.assertRaisesRegex(SystemExit, 'exceeds limit'):
            _packed_graphics_fields(self.root, packed)

    def test_refuse_inconsistent_branch(self):
        changed = self.cs.replace('640, 7680', '641, 7680')
        with self.assertRaisesRegex(SystemExit, 'retained PowerShell graphics rules differ'):
            _packed_graphics_fields(self.root, self.stage(cs=changed))

    def test_refuse_both_branches_drift(self):
        ps = self.ps.replace('Min=640', 'Min=641')
        cs = self.cs.replace('640, 7680', '641, 7680')
        with self.assertRaisesRegex(SystemExit, 'differ from backend'):
            _packed_graphics_fields(self.root, self.stage(ps, cs))

    def test_refuse_deleted_rule_in_both_branches(self):
        ps = self.ps.replace(';CMAA=@{Allowed=@(0,1)}', '')
        cs = self.cs.replace(',\nnew SettingRule("CMAA", 0,1)', '')
        self.assertNotIn('CMAA', ps)
        self.assertNotIn('CMAA', cs)
        with self.assertRaisesRegex(SystemExit, 'differ from backend'):
            _packed_graphics_fields(self.root, self.stage(ps, cs))

    def test_refuse_unrecognized_or_duplicate_rule(self):
        for ps in (self.ps.replace('Min=640', 'Min=$unknown'), self.ps.replace('Width=', 'Height=', 1)):
            with self.assertRaises(SystemExit):
                _packed_graphics_fields(self.root, self.stage(ps=ps))
        for cs in (self.cs.replace('640, 7680', 'GetMin(), 7680'), self.cs.replace('"Width"', '"Height"', 1)):
            with self.assertRaises(SystemExit):
                _packed_graphics_fields(self.root, self.stage(cs=cs))


if __name__ == '__main__':
    unittest.main()
