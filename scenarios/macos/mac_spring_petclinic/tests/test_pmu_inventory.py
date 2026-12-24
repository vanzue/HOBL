import importlib.util
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SRC = Path(__file__).resolve().parents[1] / 'mac_spring_petclinic_resources/pmu_inventory.py'
spec = importlib.util.spec_from_file_location('inventory', SRC)
inv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)


class InventoryTests(unittest.TestCase):
    hw = {'hw.cputype': '16777228', 'hw.cpusubtype': '2', 'hw.cpufamily': '-143893734'}
    filename = 'cpu_100000c_2_f76c5b1a.plist'
    help_line = 'When --show-recording-options is provided, no recording is started: the configurable recording options for'

    def test_targets_only_signed_host_family_and_keeps_nested_masks(self):
        self.assertEqual(inv.catalog_name(self.hw), self.filename)
        cpu = {'config_counters': 252, 'fixed_counters': 3, 'aliases': {'Instructions': 'FIXED_INSTRUCTIONS'},
               'events': {'FIXED_INSTRUCTIONS': {'fixed_counter': 1, 'fallback': 'INST_ALL'},
                          'INST_ALL': {'number': 8, 'counters_mask': 224},
                          'OTHER': {'number': 100, 'description': 'x' * 9000}}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'cpu_100000c_2_1d5a87e8.plist').write_bytes(b'not the host')
            target = root / self.filename
            for fmt in (plistlib.FMT_BINARY, plistlib.FMT_XML):
                raw = plistlib.dumps({'name': 'as7', 'system': {'cpu': cpu}, 'version': [1, 0],
                                      'events': {'decoy': {}}}, fmt=fmt)
                target.write_bytes(raw)
                result = inv.host_catalog(root, self.hw)
                self.assertEqual(result['source'], 'system.cpu.events')
                self.assertEqual(result['event_count'], 3)
                self.assertEqual(result['events'], cpu['events'])
                self.assertEqual(result['metadata'], {k: v for k, v in cpu.items() if k != 'events'})
                self.assertEqual(result['sha256'], inv.hashlib.sha256(raw).hexdigest())
                self.assertEqual(target.read_bytes(), raw)

    def test_missing_or_malformed_is_not_zero_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'other.plist').write_bytes(plistlib.dumps({'events': ['OTHER']}))
            self.assertEqual(inv.host_catalog(root, {})['status'], 'unknown-cpu')
            self.assertEqual(inv.host_catalog(root, self.hw)['status'], 'not-regular-file')
            path = root / self.filename
            path.write_bytes(b'bad')
            self.assertEqual(inv.host_catalog(root, self.hw)['status'], 'InvalidFileException')
            path.write_bytes(plistlib.dumps({'system': {'cpu': {'events': {}}}}))
            self.assertEqual(inv.host_catalog(root, self.hw)['status'], 'no-event-list')
            with patch.object(inv.Path, 'is_symlink', return_value=True):
                self.assertEqual(inv.host_catalog(root, self.hw)['status'], 'not-regular-file')

    def test_top_level_event_list(self):
        events = [{'name': 'L2D_CACHE_REFILL'}, {'name': 'OTHER'}]
        raw = plistlib.dumps({'event_list': events})
        self.assertEqual(inv.summarize_catalog(raw, 'fixture')['events'], events)

    def test_options_skipped_without_exact_template_and_help(self):
        for rc, text, template in [(1, self.help_line, 'CPU Counters'), (0, self.help_line, 'Other CPU Counters'),
                                   (0, '--show-recording-options', 'CPU Counters')]:
            with self.subTest(rc=rc, text=text, template=template), patch.object(inv.subprocess, 'run') as call:
                queries = {'record': {'status': rc, 'lines': [text]}, 'templates': {'status': 0, 'lines': [template]}}
                self.assertEqual(inv.cpu_options('tool', 'dev', queries)['status'], 'not-queried')
                call.assert_not_called()

    def test_failed_options_no_retry_or_user_path(self):
        queries = {'record': {'status': 0, 'lines': [self.help_line]},
                   'templates': {'status': 0, 'lines': ['CPU Counters']}}
        with patch.object(inv, 'run_query', return_value=(1, '', '/Users/name/file')) as run:
            result = inv.cpu_options('tool', 'dev', queries)
            run.assert_called_once_with(['tool', 'record', '--template', 'CPU Counters', '--show-recording-options'],
                                        'dev', seconds=60)
            self.assertEqual(result['status'], 1)
            self.assertNotIn('/Users/', json.dumps(result))

    def test_inventory_uses_only_lists_help_and_read_only_queries(self):
        calls=[]
        def invoke(args, **kw):
            calls.append(args)
            if args[0]=='/usr/sbin/sysctl':
                self.assertEqual(args[1],'-n')
                self.assertNotIn('=',args[2]);output='1'
            elif args[0]=='/usr/bin/xcrun':
                self.assertEqual(args[1:],['--no-cache','--find','xctrace'])
                output='/Applications/Xcode.app/Contents/Developer/usr/bin/xctrace'
            elif args[0]=='/usr/bin/xcodebuild':
                self.assertEqual(args[1:],['-version']);output='test'
            else:
                self.assertTrue(args[0].endswith('/xctrace'))
                self.assertIn(args[1:], [['help'],['help','list'],['help','record'],['help','export'],
                                         ['list','templates'],['list','instruments'],
                                         ['record','--template','CPU Counters','--show-recording-options']])
                if args[1] == 'record':
                    return inv.subprocess.CompletedProcess(args, 0, '{}\n', 'warning on stderr')
                output = self.help_line if args[1:] == ['help','record'] else 'CPU Counters\nOther\n/Users/user/CPU'
            return inv.subprocess.CompletedProcess(args,0,output,'')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);file=root/'out.json'
            with patch.object(inv.sys,'platform','darwin'), patch.object(inv.platform,'machine',return_value='arm64'), \
                 patch.object(inv.platform,'mac_ver',return_value=('27',None,None)), \
                 patch.object(inv,'KPEP',root/'absent'),patch.object(inv,'OUTPUT',file), \
                 patch.object(inv.subprocess,'run',side_effect=invoke),patch.object(inv.Path,'glob',return_value=[]), \
                 patch.object(inv.Path, 'is_file', autospec=True, side_effect=lambda p: p.name == 'xctrace'):
                inv.main()
                obj=json.loads(file.read_text(encoding='utf-8'))
                self.assertEqual(obj['xcode'][0]['queries']['templates']['lines'],['CPU Counters'])
                self.assertEqual(obj['kpep']['status'], 'not-regular-file')
                opts = obj['xcode'][0]['cpu_options']
                self.assertEqual(json.loads(opts['stdout']), {})
                self.assertEqual(opts['stderr'], 'warning on stderr')
                with self.assertRaises(FileExistsError):inv.main()
            self.assertEqual(list(root.iterdir()),[file])
        self.assertEqual(sum(args[1] == 'record' for args in calls), 1)

    def test_rejects_wrong_host(self):
        with patch.object(inv.sys, 'platform', 'win32'),patch.object(inv.subprocess,'run') as call:
            with self.assertRaises(RuntimeError):inv.main()
            call.assert_not_called()
