import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from click.testing import CliRunner

from scripts import coadd_qc as qc


class CoaddChecks(unittest.TestCase):
    def test_compare_pixel_identity(self):
        a = np.array([True, False])
        b = ~a
        self.assertEqual(qc.mask_state([a, b]), ('limit', None))
        self.assertEqual(qc.mask_state([a, b, a]), ('cycle', 2))
        self.assertEqual(qc.mask_state([a, b, b]), ('stable', 1))
        self.assertEqual(qc.mask_state([a, b, a & b, a | b, a]), ('cycle', 4))

    def test_report_only_and_no_overwrite(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            Path('in.fits').write_text('input')
            args = ['--input', 'in.fits', 'SPAT1', '--report']
            with patch.object(qc, 'load', return_value=(None, None)) as load:
                self.assertNotEqual(runner.invoke(qc.main, args+['in.fits']).exit_code, 0)
                self.assertEqual(Path('in.fits').read_text(), 'input')
                load.assert_not_called()
                result = runner.invoke(qc.main, args+['out.json'])
                self.assertEqual(result.exit_code, 0, result.output)
                report = json.loads(Path('out.json').read_text())
                self.assertEqual(report['stock'], {'state': 'single', 'passes': 0})
                self.assertEqual(report['inputs'], [['in.fits', 'SPAT1']])
                self.assertNotEqual(runner.invoke(qc.main, args+['out.json']).exit_code, 0)
                load.assert_called_once()

    def test_multi_input_reports_the_stock_cycle_without_writing_a_coadd(self):
        obj = Mock()
        result = dict(state='cycle', period=2, passes=3,
                      changing=[dict(exposure=2, index=5, wave_A=6510.)])
        with patch.object(qc, 'load', return_value=(obj, ('inputs',))), \
                patch.object(qc, 'prepare', return_value='prepared') as prep, \
                patch.object(qc, 'replay', return_value=result) as replay:
            self.assertEqual(qc.audit([('a.fits', 'A'), ('b.fits', 'B')]), result)
            prep.assert_called_once_with('inputs', obj.par)
            replay.assert_called_once_with('prepared', obj.par)
            obj.save.assert_not_called()

    def test_missing_trace_or_file(self):
        runner = CliRunner()
        with runner.isolated_filesystem():
            result = runner.invoke(qc.main, ['--input', 'absent.fits', 'SPAT1', '--report', 'out.json'])
            self.assertNotEqual(result.exit_code, 0)
            self.assertFalse(Path('out.json').exists())
