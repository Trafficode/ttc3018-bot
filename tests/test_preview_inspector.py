"""Tractor reference profile. Offline geometry only."""
import unittest

from shapely.geometry import box

from monitor.copper_preview import cleanup_preview, reference_motion
from monitor.jobs import parse_program
from monitor.pcb_projects import PcbProjects


class InspectorTests(unittest.TestCase):
    def test_new_projects_match_tractor(self):
        state = PcbProjects.empty_workspace()
        self.assertEqual((state['overlap'], state['overcutMm']), (0, 0))
        self.assertEqual(state['cleanup']['maxWidthMm'], 0)
        self.assertEqual(state['cleanup']['maxAreaMm2'], .25)

    def test_feed_change_excludes_plunge_travel_and_corner(self):
        program = parse_program('test.nc', '\n'.join([
            'G21', 'G90', 'G94', 'G54', 'G0 Z3', 'M3 S1000', 'G4 P2',
            'G0 X0 Y0', 'G1 Z-0.1 F20', 'G1 X4 Y0 F40', 'G1 X5 Y0 F20',
            'G0 Z3', 'G0 X6 Y0', 'M5', 'M30', '']))
        timing = reference_motion(program)
        self.assertEqual(timing['straightMm'], 4)
        self.assertEqual(timing['cornerMm'], 1)
        self.assertAlmostEqual(timing['fixedSeconds'], 2 + 3.1*3 + 3.1*.2 + .6)

    def test_cleanup_keeps_connected_copper_and_projects_both_sides(self):
        board = box(0, 0, 10, 10)
        floating = box(1, 2, 1.4, 2.4)
        active = box(4, 4, 4.4, 4.4)
        grooves = floating.union(active).buffer(.4).difference(floating.union(active))
        model = dict(id='0'*16, fingerprint='0'*64, depth=.1,
                     conditions=dict(feed=40, plunge=20, power=1000))
        for back, x in [(False, '1.00000'), (True, '9.00000')]:
            result = cleanup_preview(board, active, grooves, .24, model, back)
            self.assertEqual(len(result['targets']), 1)
            piece = result['targets'][0]
            self.assertAlmostEqual(piece['area'], .16)
            self.assertIn(x + ',8.00000', piece['path'])
