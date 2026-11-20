"""Verify that single-key input preserves terminal newline processing."""

import os
import threading
import time
from pathlib import Path
import pty
import select
import sys
import termios
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from keyboard_arm_control import TerminalKeyReader, get_key  # noqa: E402


class TerminalChecks(unittest.TestCase):
    def test_key_reads_preserve_output_newlines_and_restore_terminal(self):
        master, slave = pty.openpty()
        try:
            attributes = termios.tcgetattr(slave)
            attributes[1] |= termios.OPOST | termios.ONLCR
            termios.tcsetattr(slave, termios.TCSANOW, attributes)
            original_select = select.select

            def write_during_key_read(readers, writers, errors, timeout):
                os.write(slave, b'first\nsecond\n')
                output = os.read(master, 100)
                self.assertEqual(output, b'first\r\nsecond\r\n')
                os.write(master, b'w')
                return original_select(readers, writers, errors, timeout)

            with os.fdopen(os.dup(slave), 'r') as stream:
                with patch('keyboard_arm_control.sys.stdin', stream):
                    with patch('keyboard_arm_control.select.select', write_during_key_read):
                        self.assertEqual(get_key(), 'w')
            self.assertEqual(termios.tcgetattr(slave), attributes)
        finally:
            os.close(master)
            os.close(slave)

    def test_escape_sequences_never_emit_jog_letters_even_across_polls(self):
        master, slave = pty.openpty()
        reader = TerminalKeyReader()
        try:
            def send():
                time.sleep(0.01)
                os.write(master, b'\x1b')
                time.sleep(0.12)  # Deliberately split the sequence across read calls.
                os.write(master, b'[C\x1b[D\x1bOA\x1b[1;5Bw')

            sender = threading.Thread(target=send)
            with os.fdopen(os.dup(slave), 'r') as stream:
                with patch('keyboard_arm_control.sys.stdin', stream):
                    sender.start()
                    received = [get_key(timeout=0.05, reader=reader) for _ in range(8)]
                    sender.join()
            self.assertEqual([key for key in received if key not in (None, '\x1b')], ['w'])
            self.assertIn('\x1b', received)  # A standalone Escape can still cancel entry.
        finally:
            os.close(master)
            os.close(slave)

    def test_pasted_point_is_read_completely_without_flushing_pending_characters(self):
        master, slave = pty.openpty()
        try:
            original_select = select.select
            target = b'0.1 0.2 0.3\n'
            sent = False

            def paste_once(readers, writers, errors, timeout):
                nonlocal sent
                if not sent:
                    os.write(master, target)
                    sent = True
                return original_select(readers, writers, errors, timeout)

            with os.fdopen(os.dup(slave), 'r') as stream:
                with patch('keyboard_arm_control.sys.stdin', stream):
                    with patch('keyboard_arm_control.select.select', paste_once):
                        received = ''.join(get_key(timeout=0.1) or '' for _ in target)
            self.assertEqual(received, target.decode())
        finally:
            os.close(master)
            os.close(slave)


if __name__ == '__main__':
    unittest.main()
