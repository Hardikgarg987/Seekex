import unittest
from unittest.mock import patch
from worker import orchestrator


class SubmissionTests(unittest.TestCase):
    def test_legacy_flag_fails_before_database_access(self):
        with patch("sys.argv", ["worker.orchestrator", "--submit"]), \
             patch.object(orchestrator, "init_db") as init, \
             patch.object(orchestrator, "get_connection") as connect, \
             self.assertRaises(SystemExit) as err:
            orchestrator.parse_args()
        self.assertEqual(err.exception.code, 2)
        init.assert_not_called()
        connect.assert_not_called()
