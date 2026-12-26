import contextlib
import io
import unittest
from unittest.mock import Mock, call, patch

from main import main


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.commands = Mock()
        for name in ("start", "validate", "check", "inquire"):
            self.commands.attach_mock(self.enterContext(patch(f"shiep.cli.{name}")), name)
        self.commands.attach_mock(self.enterContext(patch("shiep.webui.app.serve")), "serve")

    def test_conflicting_flags_never_submit(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for argv in (
                ["--start", "--port", "8765"],
                ["--start", "--web"],
                ["--check", "--start"],
                ["--validate", "--endless"],
                ["--endless"],
                ["--web", "--endless"],
                ["--web", "--port", "0"],
                ["--web", "--port", "65536"],
                ["--st"],
                ["--start", "--typo"],
            ):
                with self.subTest(argv=argv):
                    with self.assertRaises(SystemExit) as error:
                        main(argv)
                    self.assertEqual(error.exception.code, 2)
                    self.assertEqual(self.commands.mock_calls, [])

    def test_modes_are_explicit(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            main([])
        self.assertIn("--start", output.getvalue())
        self.assertEqual(self.commands.mock_calls, [])
        for argv, expected in (
            (["--web"], call.serve(port=8765)),
            (["--web", "--port", "8766"], call.serve(port=8766)),
            (["--start"], call.start(endless=False)),
            (["--start", "--endless"], call.start(endless=True)),
            (["--check"], call.check()),
            (["--validate"], call.validate()),
            (["--inquire"], call.inquire()),
        ):
            with self.subTest(argv=argv):
                self.commands.reset_mock()
                main(argv)
                self.assertEqual(self.commands.mock_calls, [expected])
                if "--web" not in argv:
                    getattr(self.commands, argv[0][2:]).assert_awaited_once()
