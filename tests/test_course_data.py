import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch
from urllib.parse import parse_qs

from aiohttp_socks import ProxyError, ProxyTimeoutError

from shiep.course_data import (
    course_info,
    filter_courses,
    parse_course_json,
    parse_profiles,
    parse_term,
    profile_ids,
    seat_counts,
)
from shiep.eams import EamsError, Registrar, check_response, retry_after, selection_receipt
from shiep.selection import Selection
from tests.receipts import (
    CLASS_ONLY, CONFLICT, DECLINED, DUPLICATE, ENROLLED, NO_GROUP, PERCENT_LIMIT, WITHDRAWN, batch_receipt,
)


class CourseDataTests(unittest.TestCase):
    def test_detect_term_without_following_the_script(self):
        def page(query):
            return f'<script src="/counts?{query}" id="qr_script"></script>'

        self.assertEqual(
            parse_term(page("semesterId=38%36&amp;other=x&amp;projectId=2")),
            {"projectId": "2", "semesterId": "386"},
        )
        for html in ("<p>Open</p>", page("semesterId=1"), page("projectId=1&semesterId=bad%20id"),
                     page("projectId=1&semesterId=2&semesterId=3")):
            self.assertIsNone(parse_term(html))

    def test_table_names_follow_their_links(self):
        index = """
            <h2>Unavailable</h2>
            <a href="/other?id=17">Other</a>
            <h2>Arts &amp; <em>Science</em></h2>
            <a href="table?x=1&amp;electionProfile.id=01">Enter</a>
            <a href="?electionProfile.id=01">Again</a>
            <a href="?electionProfile.id=bad%20id">Bad link</a>
            <h2>Arts &amp; Science</h2><a href="?electionProfile.id=2">Enter</a>
        """
        self.assertEqual(parse_profiles(index), [
            {"profileId": "01", "name": "Arts & Science"},
            {"profileId": "2", "name": "Arts & Science"},
        ])
        self.assertEqual(parse_profiles("<p>No open tables</p>"), [])

    def test_legacy_js_and_nested_punctuation(self):
        rows = parse_course_json(
            r"""var a = []; var lessonJSONs = [{id:123,name:'O\'Hare, "A:B"',teachers:'甲',credits:'2',
                schedules:[{day:2}]}]; doNotEvaluate([])""",
            list,
        )
        data = parse_course_json("var count = {123:{sc:'02',lc:5}};", dict)
        row = course_info(rows[0])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["schedules"], [{"day": 2}])
        self.assertEqual(row, {
            "id": "123", "name": 'O\'Hare, "A:B"', "teacher": "甲", "credits": "2", "no": "", "type": "",
        })
        self.assertEqual(seat_counts(data)[row["id"]], {"enrolled": 2, "limit": 5})
        other = {"id": "124", "name": "甲", "teacher": "Hare"}
        self.assertEqual(filter_courses([other, row], "teacher=甲"), [row])
        self.assertEqual(filter_courses([other, row], "HARE"), [row])

    def test_unknown_enrollment(self):
        for value in (None, -1, False, "N/A", "3.4"):
            data = {"1": {"sc": value, "lc": "0", "extra": "ignored"}}
            self.assertEqual(seat_counts(data), {"1": {"enrolled": None, "limit": 0}})
        self.assertEqual(seat_counts({"1": {}}), {"1": {"enrolled": None, "limit": None}})

    def test_profiles(self):
        self.assertEqual(profile_ids({}), [])
        tables = [{"profileId": pid} for pid in (8, 2, "8")]
        self.assertEqual(profile_ids({"tables": tables}), ["8", "2"])
        self.assertEqual(filter_courses(tables, "profileId=2"), [tables[1]])

    def test_login_and_throttle_are_distinct(self):
        for status, text, code, transient, delay in [
            (302, "", "expired", False, 0),
            (401, "", "expired", False, 0),
            (403, "", "expired", False, 0),
            (200, '<input type="password">', "expired", False, 0),
            (200, "<div>您的会话已经被过期，请再次登录</div>", "expired", False, 0),
            (200, "会话已过期", "expired", False, 0),
            (429, "", "limited", True, 2),
            (200, "过快点击", "limited", True, 2),
            (503, "", "unavailable", True, 2),
            (400, "Bad request", "error", False, 2),
            (408, "", "unavailable", True, 2),
            (500, "", "unavailable", True, 2),
            (502, "", "unavailable", True, 2),
            (504, "", "unavailable", True, 2),
            (204, "", "unknown", False, 2),
        ]:
            with self.subTest(status=status, text=text):
                with self.assertRaises(EamsError) as caught:
                    check_response(status, text, 2, submitting=True)
                error = caught.exception
                self.assertEqual((error.code, error.transient, error.retry_after), (code, transient, delay))
        with self.assertRaises(EamsError) as caught:
            check_response(500, "", 5, submitting=False)
        error = caught.exception
        self.assertEqual((error.code, error.transient, error.retry_after), ("error", True, 5))
        self.assertEqual(retry_after("12"), 12)
        self.assertEqual(retry_after("invalid"), 0)


class PortalTests(unittest.IsolatedAsyncioTestCase):
    def test_browser_receipts_for_enrollment_and_withdrawal(self):
        # Read browser forms as data only. A successful withdrawal must never confirm enrollment.
        for groups, counters, course in (
            (17, 71, "测试课程甲A[0000001.01]"),
            (17, 71, "测试课程甲(3)[0000001.02]"),
            (19, 79, "测试课程乙[0000002.01]"),
            (19, 79, "测试课程乙(1)[0000002.02]"),
        ):
            for form, message, flags in (
                ("optype=true&operator0=910001%3Atrue%3A0", "选课成功", ENROLLED),
                ("optype=false&operator0=910001%3Afalse", "退课成功", WITHDRAWN),
            ):
                with self.subTest(groups=groups, course=course, message=message):
                    fields = parse_qs(form)
                    lesson = fields["operator0"][0].split(":")[0]
                    page = batch_receipt(message, flags, course=course, groups=groups)
                    self.assertEqual(page.count('-elected").html("0");'), counters)
                    self.assertIn(f'{course}{message}</br>', page)
                    self.assertIn(f'lessons({{id:{lesson}}})', page)
                    check_response(200, page, 0, submitting=True)
                    if fields["optype"] == ["true"]:
                        self.assertEqual(selection_receipt(page, course_id=lesson), ("selected", "Enrolled"))
                    else:
                        with self.assertRaises(EamsError) as caught:
                            selection_receipt(page, course_id=lesson)
                        self.assertEqual(caught.exception.code, "unknown")
                        self.assertFalse(caught.exception.transient)

    async def test_enrollment_receipt_identifies_the_submitted_lesson(self):
        receipt = batch_receipt("选课成功", ENROLLED)
        dropped = batch_receipt("退课成功", WITHDRAWN)

        registrar = Registrar({"EAMS_ORIGIN": "https://registrar.invalid"}, {})
        registrar.session = MagicMock()
        response = registrar.session.request.return_value.__aenter__.return_value
        response.status = 200
        response.headers = {"Content-Type": "text/html;charset=UTF-8"}
        response.text.return_value = receipt
        self.assertEqual(await registrar.select("8", "910001"), ("selected", "Enrolled"))
        registrar.session.request.assert_called_once()
        request = registrar.session.request.call_args
        self.assertEqual(request.args, ("POST", registrar.base + "!batchOperator.action"))
        self.assertIs(request.kwargs["allow_redirects"], False)
        self.assertEqual(request.kwargs["timeout"].total, 1.5)
        self.assertEqual(request.kwargs["params"], {"profileId": "8"})
        self.assertEqual(request.kwargs["data"], {"optype": "true", "operator0": "910001:true:0"})

        response.text.return_value = f"<!--{dropped}-->{receipt}"
        self.assertEqual((await registrar.select("8", "910001"))[0], "selected")
        response.text.return_value = batch_receipt("选课成功，请查看课表", ENROLLED)
        self.assertEqual((await registrar.select("8", "910001"))[0], "selected")
        for page in (
            dropped,
            batch_receipt("选课成功", ENROLLED, lesson_id=910002),
            batch_receipt("选课成功，请查看课表", WITHDRAWN),
            batch_receipt("选课失败:名额已满，请稍后再试", ENROLLED),
            batch_receipt("选课成功", "virtualCost: 0, preElect: false, defaultElected: true, elected: false"),
            batch_receipt("选课成功", "defaultElected: true"),
            batch_receipt("选课成功", "elected: true, elected: false"),
            batch_receipt("选课成功", ENROLLED, operation=PERCENT_LIMIT),
            batch_receipt("选课成功", ENROLLED) + f"<tr><td>{PERCENT_LIMIT}</td></tr>",
            batch_receipt("选课失败：名额已满", DECLINED, operation="操作成功"),
            receipt + batch_receipt("选课成功", ENROLLED, lesson_id=910002),
            batch_receipt("退课成功", ENROLLED),
            batch_receipt("未选课成功", ENROLLED),
            batch_receipt("选课成功，学分已达上限", ENROLLED),
        ):
            with self.subTest(page=page):
                response.text.return_value = page
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                self.assertEqual(caught.exception.code, "unknown")
                self.assertFalse(caught.exception.transient)

    async def test_quoted_javascript_keys_cannot_hide_a_contradictory_update(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock()

        def reply(lesson, elected):
            return f"""测试课程甲[0000001.01]选课成功
                <script>window.electCourseTable.lessons({{"id": {lesson}}})
                    .update({{"elected": {elected}}});</script>"""

        registrar.request.return_value = reply(910001, "true"), 0
        self.assertEqual((await registrar.select("8", "910001"))[0], "selected")
        for lesson, elected in ((910002, "true"), (910001, "false")):
            with self.subTest(lesson=lesson, elected=elected):
                registrar.request.return_value = reply(lesson, elected), 0
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                self.assertEqual(caught.exception.code, "unknown")
                self.assertFalse(caught.exception.transient)

    async def test_inconsistent_duplicate_receipts_are_unconfirmed(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock()
        for page in (
            batch_receipt("选课失败:你已经选过测试课程甲(1)续篇", DECLINED),
            batch_receipt(DUPLICATE, DECLINED, lesson_id=910002),
            batch_receipt(DUPLICATE, "defaultElected: true, elected: true"),
            batch_receipt("选课失败:你已经选过测试课程乙", DECLINED),
            batch_receipt("选课失败:你已经选过该课程", DECLINED),
            f"测试课程甲(1)[0000001.01]{DUPLICATE}",
        ):
            with self.subTest(page=page):
                registrar.request.return_value = page, 0
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                self.assertEqual(caught.exception.code, "unknown")
                self.assertFalse(caught.exception.transient)

    async def test_only_the_held_section_completes_the_group(self):
        user = {
            "cookies": {"JSESSIONID": "example", "SERVERNAME": "example"},
            "tables": [{"profileId": "8", "course_ids": [["910001", "910003"]]}],
        }

        def submit(lesson):
            return call(
                "!batchOperator.action", params={"profileId": "8"},
                data={"optype": "true", "operator0": f"{lesson}:true:0"}, timeout=1.5,
            )

        # The same failure update sets elected:false even when the requested section is held.
        same = (["910001"], ["already"], [])
        other = (["910001", "910003"], ["rejected", "selected"], [(1, "rejected")])
        for held, message, (lessons, receipts, previous) in (
            ("910001", DUPLICATE, same),
            ("910002", DUPLICATE, other),
            ("910002", DUPLICATE + "了，请勿重复选课", other),
            ("910002", "选课失败:您已选过了《测试课程甲(1)》", other),
        ):
            page = f'<script>var electedIds = {{}}; electedIds["l{held}"] = true;</script>'
            with self.subTest(held=held, message=message), patch.object(Registrar, "request") as request:
                request.side_effect = [
                    ("<p>Entry</p>", 0), (page, 0),
                    (batch_receipt(message, DECLINED), 0),
                    ("备选课[0000003.01]选课成功", 0),
                ]
                job = Selection({"MAX_ATTEMPTS": 2}, [user])
                await job.run(lambda item: None)
                course, = job.courses
                self.assertEqual(course.receipts, receipts)
                self.assertEqual(course.previous, previous)
                self.assertEqual((course.course_id, course.status, course.attempts),
                                 (lessons[-1], receipts[-1], len(lessons)))
                self.assertEqual(request.await_args_list, [
                    call(".action"), call("!defaultPage.action", params={"electionProfile.id": "8"}),
                    *[submit(lesson) for lesson in lessons],
                ])

    async def test_an_unreadable_table_cannot_rule_out_the_requested_section(self):
        for page in (
            "<p>Table</p>",
            '<script>var electedIds = {}; electedIds["l910002"] = true; electedIds["l910001"] = flag;</script>',
        ):
            with self.subTest(page=page):
                registrar = Registrar({}, {})
                registrar.request = AsyncMock(side_effect=[
                    (page, 0), ("选课成功", 0), (batch_receipt(DUPLICATE, DECLINED), 0),
                ])
                await registrar.activate("8")
                await registrar.select("8", "910003")
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                self.assertEqual(caught.exception.code, "unknown")
                self.assertEqual(registrar.request.await_count, 3)

    async def test_only_an_interrupted_submission_needs_a_fresh_table_for_a_duplicate(self):
        user = {
            "cookies": {"JSESSIONID": "example", "SERVERNAME": "example"},
            "tables": [{"profileId": "8", "course_ids": [["910001", "910003"]]}],
        }
        other = '<script>var electedIds = {}; electedIds["l910002"] = true;</script>'
        self.enterContext(patch("shiep.eams.ACCOUNT_GAP", 0))
        for verification, expected in (
            ((other, 0), ["network", "rejected", "selected"]),
            (("<p>Table</p>", 0), ["network", "unknown"]),
            (EamsError("network", "timeout"), ["network", "unknown"]),
            (EamsError("expired", "expired"), ["network", "expired"]),
        ):
            with self.subTest(verification=verification), patch.object(Registrar, "request") as request:
                request.side_effect = [
                    ("Entry", 0), (other, 0), EamsError("network", "timeout"),
                    (batch_receipt(DUPLICATE, DECLINED), 0), verification, ("选课成功", 0),
                ]
                job = Selection({}, [user], endless=True)
                job.wait = AsyncMock(return_value=True)
                await job.run(lambda item: None)
                group, = job.courses
                self.assertEqual(group.receipts, expected)
                self.assertEqual((group.status, group.attempts), (expected[-1], len(expected)))
                calls = request.await_args_list
                self.assertEqual(calls[1], call("!defaultPage.action", params={"electionProfile.id": "8"}))
                self.assertEqual(calls[4], calls[1])
                operators = [c.kwargs["data"]["operator0"] for c in calls if "data" in c.kwargs]
                fallback = ["910003:true:0"] if "rejected" in expected else []
                self.assertEqual(operators, ["910001:true:0"] * 2 + fallback)
                self.assertEqual(len(calls), 3 + len(operators))

    async def test_lesson_failures_take_priority_over_a_capacity_notice(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock()
        notice = "<tr><td>提示</td></tr>"
        capacity = f"<tr><td>{PERCENT_LIMIT}</td></tr>"
        for message, expected in (
            (CONFLICT, "conflict"),
            (NO_GROUP, "rejected"),
            (CLASS_ONLY, "rejected"),
            ("选课失败：学分达到上限", "rejected"),
            ("选课失败：503", "unavailable"),
            ("选课失败：请联系教务处", "error"),
        ):
            lesson = batch_receipt(message, DECLINED)
            both = batch_receipt(message, DECLINED, operation=PERCENT_LIMIT)
            for page in (lesson, both, notice + both, lesson + notice + capacity):
                with self.subTest(page=page):
                    registrar.request.return_value = page, 12
                    with self.assertRaises(EamsError) as caught:
                        await registrar.select("8", "910001")
                    self.assertEqual(caught.exception.code, expected)
                    self.assertEqual(caught.exception.transient, expected == "unavailable")
                    self.assertEqual(caught.exception.retry_after, 12 if expected in ("unavailable", "error") else 0)

    async def test_capacity_notice_alone_is_full(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock(return_value=(f"<table><tr><td>{PERCENT_LIMIT}</td></tr></table>", 0))
        with self.assertRaises(EamsError) as caught:
            await registrar.select("8", "910001")
        self.assertEqual(caught.exception.code, "full")

    async def test_conflicting_course_titles_are_not_outcomes(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock()
        for title in ("成功心理学", "错误分析", "冲突管理"):
            with self.subTest(title=title):
                message = f"选课失败:与以下课程冲突 :<dd>{title}[0000002.01]</dd>"
                registrar.request.return_value = batch_receipt(message, DECLINED), 0
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "910001")
                self.assertEqual(caught.exception.code, "conflict")
                self.assertFalse(caught.exception.transient)

    async def test_proxy_destination_failures_retry_but_access_denials_stop(self):
        registrar = Registrar({}, {})
        registrar.session = Mock()
        for reply, code in (
            (0x03, "network"), (0x04, "network"), (0x05, "network"), (0x06, "network"),
            (502, "network"), (503, "network"), (504, "network"),
            (0x02, "proxy"), (407, "proxy"), (None, "proxy"),
        ):
            with self.subTest(reply=reply):
                registrar.session.request.side_effect = ProxyError("proxy reply", error_code=reply)
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "10")
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.transient, code == "network")

    async def test_incomplete_proxy_handshake_is_retryable_at_entry(self):
        registrar = Registrar({}, {})
        registrar.session = Mock()
        registrar.session.request.side_effect = asyncio.IncompleteReadError(b"", 4)
        with self.assertRaises(EamsError) as caught:
            await registrar.enter()
        self.assertEqual(caught.exception.code, "proxy")
        self.assertTrue(caught.exception.transient)

    async def test_submission_network_errors_are_retryable_and_use_the_short_deadline(self):
        registrar = Registrar({}, {})
        for error in (TimeoutError, ProxyTimeoutError, ConnectionResetError, asyncio.IncompleteReadError(b"", 4)):
            registrar.session = Mock()
            registrar.session.request.side_effect = error
            with self.subTest(error=error):
                with self.assertRaises(EamsError) as caught:
                    await registrar.select("8", "10")
                self.assertEqual(caught.exception.code, "network")
                self.assertTrue(caught.exception.transient)
                self.assertEqual(registrar.session.request.call_args.kwargs["timeout"].total, 1.5)

    async def test_blank_pages_are_not_valid_sessions(self):
        registrar = Registrar({}, {})
        registrar.request = AsyncMock(return_value=("  ", 0))
        for method, args in ((registrar.enter, ()), (registrar.activate, ("123",))):
            with self.subTest(method=method.__name__):
                with self.assertRaises(EamsError) as caught:
                    await method(*args)
                self.assertEqual(caught.exception.code, "invalid")
                self.assertFalse(caught.exception.transient)
        self.assertEqual(registrar.request.await_args_list, [
            call(".action"), call("!defaultPage.action", params={"electionProfile.id": "123"}),
        ])
