import contextlib
import io
import unittest
from unittest.mock import patch

from main import main


class CommandTests(unittest.TestCase):
    def test_conflicting_flags_never_submit(self):
        with patch("main.main_select_courses") as select, contextlib.redirect_stderr(io.StringIO()):
            for argv in (
                ["--start", "--demo"],
                ["--start", "--web"],
                ["--web", "--endless"],
                ["--web", "--port", "0"],
                ["--st"],
                ["--start", "--typo"],
            ):
                with self.subTest(argv=argv), self.assertRaises(SystemExit) as error:
                    main(argv)
                self.assertEqual(error.exception.code, 2)
            select.assert_not_called()

    def test_modes_are_explicit(self):
        with patch("webui.serve") as serve:
            main(["--web", "--demo", "--port", "8766"])
            serve.assert_called_once_with(demo=True, port=8766)
        with patch("main.main_select_courses") as select:
            main(["--start", "--endless"])
            select.assert_awaited_once_with(endless=True)
