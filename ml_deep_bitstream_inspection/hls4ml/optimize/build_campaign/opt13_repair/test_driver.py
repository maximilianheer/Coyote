"""Regression for the Vivado log parser; no tools or hardware are invoked."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from driver import has_vivado_error


class VivadoLogTests(unittest.TestCase):
    def test_echoed_tcl_handler_is_not_a_failure(self):
        self.assertFalse(has_vivado_error('# puts "** CERR: $errorstring"\nUser synthesis completed\n'))
        self.assertTrue(has_vivado_error('** CERR: missing checkpoint\n'))
        self.assertTrue(has_vivado_error('ERROR: [Vivado] failed\n'))


if __name__ == '__main__':
    unittest.main()
