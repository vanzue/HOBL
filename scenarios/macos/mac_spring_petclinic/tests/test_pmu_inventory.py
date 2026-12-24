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
    def test_readable_and_unavailable_catalogs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(inv.catalogs(root / 'absent')['status'], 'FileNotFoundError')
            for idx, fmt in enumerate((plistlib.FMT_BINARY, plistlib.FMT_XML)):
                raw = plistlib.dumps({'cpu_family': 92, 'events': [{'name': 'L1D_CACHE_MISS_LD', 'number': 1},
                    {'name':'INST_RETIRED'}, {'name':'BRANCH_MISPRED'}, {'name':'CORE_CYCLES'},
                    {'name':'OTHER'}]}, fmt=fmt)
                (root / f'a{idx}.plist').write_bytes(raw)
            (root/'a3.plist').write_bytes(b'bad')
            (root/'other.plist').write_bytes(b'ignored')
            result=inv.catalogs(root)['catalogs']
            self.assertEqual([len(x['candidates']) for x in result[:2]], [4,4])
            self.assertEqual(result[2]['status'],'InvalidFileException')
            self.assertEqual(result[3]['status'],'name-only')
            self.assertEqual((root/'a1.plist').read_bytes(),raw)
            self.assertEqual(len(list(root.iterdir())),4)

    def test_nested_catalog_and_alias(self):
        raw = plistlib.dumps({'events': {'L2D_CACHE_REFILL': {'event':5}, 'alias': {'description':'retired instructions'}}})
        self.assertEqual(len(inv.summarize_catalog(raw,'test')['candidates']),2)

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
                                         ['list','templates'],['list','instruments']])
                output='CPU Counters\nOther\n/Users/user/CPU'
            return inv.subprocess.CompletedProcess(args,0,output,'')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);file=root/'out.json'
            with patch.object(inv.sys,'platform','darwin'), patch.object(inv.platform,'machine',return_value='arm64'), \
                 patch.object(inv.platform,'mac_ver',return_value=('27',None,None)), \
                 patch.object(inv,'KPEP',root/'absent'),patch.object(inv,'OUTPUT',file), \
                 patch.object(inv.subprocess,'run',side_effect=invoke),patch.object(inv.Path,'glob',return_value=[]), \
                 patch.object(inv.Path,'is_file',return_value=True):
                inv.main()
                obj=json.loads(file.read_text(encoding='utf-8'))
                self.assertEqual(obj['xcode'][0]['queries']['templates']['lines'],['CPU Counters'])
                self.assertEqual(obj['kpep']['status'],'FileNotFoundError')
                with self.assertRaises(FileExistsError):inv.main()
            self.assertEqual(list(root.iterdir()),[file])
        self.assertTrue(calls)

    def test_rejects_wrong_host(self):
        with patch.object(inv.sys, 'platform', 'win32'),patch.object(inv.subprocess,'run') as call:
            with self.assertRaises(RuntimeError):inv.main()
            call.assert_not_called()
