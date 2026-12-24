import base64
import gzip
import hashlib
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mac_spring_petclinic_resources'))
try:
    import petclinic_bridge4 as bridge
    import petclinic_counters as counters
finally:
    sys.path.pop(0)


class BridgeTests(unittest.TestCase):
    def test_config_uses_programmable_names_not_fixed_aliases(self):
        cfg = {'CPU Counters': {'countingLevel': 'EL0', 'sampleByTime': True, 'configurationType': {'guided': {}},
                                'selectedCountingMode': {}, 'selectedCountingModeDisplayName': 'CPU Bottlenecks',
                                'allEventsAndFormulas': []}}
        events = {k: dict(number=v, description=k) for k, v in bridge.EVENTS.items()}
        signature = hashlib.sha256(json.dumps(cfg, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        with patch.object(bridge, 'DEFAULTS_SHA', signature):
            result = bridge.configuration(json.dumps(cfg), {'events': events})['CPU Counters']
            self.assertEqual(result['configurationType'], {'manual': {}})
            self.assertNotIn('selectedCountingMode', result)
            names = []
            for event in result['allEventsAndFormulas']:
                tree = plistlib.loads(base64.b64decode(event, validate=True))
                obj = tree['$objects']
                item = obj[tree['$top']['root'].data]
                names.append(obj[item['_mnemonic'].data])
                self.assertEqual(names[-1], obj[item['_aliasOrMnemonic'].data])
            self.assertEqual(names, ['INST_ALL', 'CORE_ACTIVE_CYCLE', 'ARM_BR_MIS_PRED', 'ARM_L1D_CACHE_REFILL'])
            for bad in [{'fixed_counter': 1}, {'number': 99}]:
                with patch.dict(events['INST_ALL'], bad), self.assertRaises(RuntimeError):
                    bridge.configuration(json.dumps(cfg), {'events': events})
            cfg['CPU Counters']['countingLevel'] = 'other'
            with self.assertRaises(RuntimeError):
                bridge.configuration(json.dumps(cfg), {'events': events})

    def attach(self, directory, options, failed, switch_package=None):
        lib = Mock()
        lib.notify_register_check.return_value = 0

        def notify(token, result):
            result._obj.value = 1
            return 0

        lib.notify_check.side_effect = notify
        runner, recorder = Mock(), Mock()
        runner.returncode = None
        runner.poll.side_effect = lambda: runner.returncode

        def finish(timeout):
            runner.returncode = 1 if failed else 0
            return runner.returncode

        runner.wait.side_effect = finish
        recorder.poll.return_value = recorder.returncode = 1 if failed else None
        progress = {}

        def spawn(command, **kwargs):
            if command == ['application']:
                (directory / 'fork-45-3-812').touch()
                return runner
            if not failed:
                recorder.returncode = 0
                recorder.poll.side_effect = [None, 0]
            return recorder

        with patch.object(counters.ctypes, 'CDLL', return_value=lib), patch.object(subprocess, 'Popen', side_effect=spawn) as calls:
            def start():
                counters.capture('xctrace', {}, directory, directory / 'fork.trace', 'fork', ['application'],
                                 {}, None, options=options, progress=progress, switch_package=switch_package)
            if failed:
                with self.assertRaisesRegex(RuntimeError, 'did not attach'):
                    start()
            else:
                start()
            self.assertEqual(len(calls.call_args_list), 2)
            cmd = calls.call_args_list[1].args[0]
            self.assertEqual(cmd[:5], ['xctrace', 'record', '--no-prompt', '--template', 'CPU Counters'])
            self.assertEqual(cmd[cmd.index('--attach') + 1], '45')
            self.assertNotIn('--all-processes', cmd)
            self.assertNotIn('--launch', cmd)
            if switch_package:
                self.assertEqual(cmd[5:9], ['--package', str(switch_package), '--instrument', counters.SWITCH_TITLE])
                self.assertEqual(progress['package'], 'Bridge4Switch.instrdst')
            else:
                self.assertNotIn('--package', cmd)
            if options:
                self.assertEqual(cmd[cmd.index('--recording-options') + 1], str(options))
                self.assertEqual(progress['record_options'], options.name)
            else:
                self.assertNotIn('--recording-options', cmd)
            self.assertEqual(progress['kernel_tid'], 812)
            self.assertEqual((directory / 'ready').exists(), not failed)
            self.assertEqual((directory / 'abort').exists(), failed)
            lib.notify_cancel.assert_called_once()

    def test_attachments_and_rejection_have_no_retry(self):
        for manual, failed in [(False, False), (True, False), (True, True)]:
            with self.subTest(manual=manual, failed=failed), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                self.attach(path, path / bridge.OPTIONS if manual else None, failed)

    def test_switch_instrument_attached_without_global_fallback(self):
        for failed in (True, False):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                addon = path / 'Bridge4Switch.instrdst'
                addon.touch()
                self.attach(path, path / bridge.OPTIONS, failed, addon)

    def test_export_switch_and_time_tables_are_not_interchangeable(self):
        for tables in [[counters.COUNTERS, 'counters-profile', 'kdebug-counters-with-time-sample'],
                       ['counters-profile'], ['kdebug-counters-with-time-sample'], []]:
            with self.subTest(tables=tables), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)

                def run(args, **kwargs):
                    if '--toc' in args:
                        items = ''.join(f'<table schema="{s}"/>' for s in reversed(tables))
                        Path(args[-1]).write_text('<trace-toc><run><info><target><process name="java" pid="45" '
                                                  'type="attached"/></target></info><data>' + items + '</data></run></trace-toc>')
                    else:
                        kwargs['stdout'].write(args[-1].encode())
                    return subprocess.CompletedProcess(args, 0)

                with patch.object(subprocess, 'run', side_effect=run):
                    bridge.export('xctrace', {}, path / 'fork.trace', path, {'role':'fork', 'pid':45}, None)
                index = json.loads((path / 'fork-exports.json').read_bytes())
                self.assertEqual([r['schema'] for r in index['tables']], tables)
                self.assertEqual((path / 'fork.counters.xml.gz').is_file(), bool(tables))
                for t in index['tables']:
                    self.assertEqual(gzip.decompress((path / t['file']).read_bytes()).decode(),
                                     f'/trace-toc/run/data/table[@schema="{t["schema"]}"]')

    def test_failed_capture_preserves_trace_and_attempts_export_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            options = path / bridge.OPTIONS
            options.write_text('{}')
            work = {'JAVA_TOOL_OPTIONS':'jfr'}

            def failure(exe, env, directory, trace, role, cmd, work, log, **kwargs):
                self.assertEqual(kwargs['options'], options)
                self.assertIn('safepoint:file=', work['JAVA_TOOL_OPTIONS'])
                self.assertIn('build-%p.log', work['JAVA_TOOL_OPTIONS'])
                trace.mkdir()
                kwargs['progress']['pid'] = 45
                raise RuntimeError('attach failed')

            with patch.object(bridge, 'prepare', return_value=options), patch.object(bridge, 'export') as export, \
                 patch.object(counters, 'instruments', return_value=('xctrace', {})), \
                 patch.object(counters, 'recording_env', return_value=work), patch.object(counters, 'capture', side_effect=failure), \
                 patch.object(subprocess, 'run') as run, self.assertRaisesRegex(RuntimeError, 'attach failed'):
                bridge.run_phase(path, 'build', ['/usr/bin/time', '-p', './mvnw', '-o', 'package'])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][-1], path / 'package-45.trace.zip')
            self.assertFalse(json.loads((path / 'package-capture.json').read_bytes())['completed'])
            export.assert_called_once()

    def test_no_workload_under_wrong_host_or_replay(self):
        with patch.object(counters, 'instruments') as call, patch.object(bridge.sys, 'platform', 'other'):
            with self.assertRaises(RuntimeError):
                bridge.main(Path('out'), 'build', ['bad'])
            with patch.dict(bridge.os.environ, {'H1_WATCH_DIR':'observer'}), self.assertRaises(RuntimeError):
                bridge.run_phase(Path('out'), 'test', ['/usr/bin/time', '-p', './mvnw', '-o', 'test'])
            call.assert_not_called()
