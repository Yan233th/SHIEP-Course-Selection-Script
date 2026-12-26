import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from shiep.eams import EamsError, Registrar, check_response, selection_receipt
from shiep.selection import Course, Selection, interleave


def account(label="A"):
    return {
        "label": label,
        "cookies": {"JSESSIONID": "demo", "SERVERNAME": "demo"},
        "tables": [
            {"profileId": 8, "course_ids": [10, "10", "11"]},
            {"profileId": "9", "course_ids": ["12"]},
        ],
    }


class SelectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.activate = self.enterContext(patch.object(Registrar, "activate"))
        self.enter = self.enterContext(patch.object(Registrar, "enter"))
        self.select = self.enterContext(
            patch.object(Registrar, "select", return_value=("selected", "选课成功"))
        )
        self.enterContext(patch("shiep.selection.ACCOUNT_GAP", 0))

    def test_interleave_and_priority(self):
        self.assertEqual([(c.profile, c.choices) for c in interleave(account())], [
            ("8", ("10",)), ("9", ("12",)), ("8", ("11",)),
        ])
        item = Course("test", "a", ("5",))
        queue = [item] + [Course("test", "a", (str(i),)) for i in range(5)]
        for pos in (1, 1, 1, 2, 2, 2, 3):
            item.defer(queue)
            self.assertEqual(queue.index(item), pos)

    def test_explicit_confirmations(self):
        for text, status in (
            ("选课成功", "selected"),
            ("选课成功，请查看课表", "selected"),
            ("选课成功，请在选课结束前查看未选课程", "selected"),
            ("恭喜您，选课成功了！", "selected"),
            ("祝贺你！你已经选课成功，请核对课表", "selected"),
            ("冲突管理[1234567.01]选课成功，请刷新页面", "selected"),
            ("成功心理学[1234567.01]选课成功", "selected"),
            ("<p>操作成功！</p>", "selected"),
            ("选课成功：1门", "selected"),
            ("成功", "selected"),
            ("Success", "selected"),
            ("已经选过", "already"),
            ("操作失败:已经选过", "already"),
            ("操作失败:您已经选过该门课程", "already"),
            ("<td><div>该课程已经选过了</div></td>", "already"),
            ("<p>您已经选过该课程了。</p>", "already"),
            ("已选过该课程", "already"),
            ("已选过&nbsp;该教学班", "already"),
            ("您已经选过该课程了，请勿重复选课", "already"),
        ):
            with self.subTest(text=text):
                self.assertEqual(selection_receipt(text)[0], status)

    def test_script_messages_do_not_override_the_receipt(self):
        text = "<script>const errors = ['请登录', '过快点击']</script><!--当前选课不开放--><p>选课成功</p>"
        check_response(200, text, 0, submitting=True)
        self.assertEqual(selection_receipt(text)[0], "selected")

    def test_opening_notices_only_apply_to_submissions(self):
        for text in (
            "操作失败:当前选课<span>不开放</span>", "选课尚未开始，请稍后再试",
            "选课时间尚未开始", "选课时间未开始", "不在选课时间", "尚未到选课时间",
        ):
            with self.subTest(text=text):
                check_response(200, text, 0, submitting=False)
                with self.assertRaises(EamsError) as caught:
                    selection_receipt(text, delay=15)
                self.assertEqual(caught.exception.code, "closed")
                self.assertEqual(caught.exception.retry_after, 15)

    def test_other_enrollments_do_not_override_rejections(self):
        for text, code in (
            ("选课失败：已经选过该课程的其他教学班", "rejected"),
            ("选课失败：已经选过的其他课程与这门课有冲突", "conflict"),
            ("选课失败：与已经选过的《课程乙》有时间冲突，请换班", "conflict"),
            ("已经选过其他课程，该教学班名额已满", "full"),
        ):
            with self.subTest(text=text):
                with self.assertRaises(EamsError) as caught:
                    selection_receipt(text)
                self.assertEqual(caught.exception.code, code)

    def test_only_explicit_business_rules_count_as_rejections(self):
        for text, code in (
            ("成功心理学[1234567.01]选课失败：名额已满", "full"),
            ("课程设计[1234567.01]选课失败：该班名额已满，请稍后再试", "full"),
            ("该教学班已满员，未能选上", "full"),
            ("选课失败，当前教学班已达人数上限，请选择其他班级", "full"),
            ("本课程2学分，当前选课人数已达上限，请稍后重试", "full"),
            ("课程设计[1234567.01]选课失败:与《课程甲》的上课时间发生冲突，请调整课表", "conflict"),
            ("该课与《无机化学》上课时间冲突", "conflict"),
            ("选课失败：您本学期的已选学分已达到上限，不能再选", "rejected"),
            ("您不满足选课条件，请联系开课院系", "rejected"),
            ("不满足选课要求", "rejected"),
            ("不符合选课要求", "rejected"),
            ("没有选课资格", "rejected"),
            ("先修课未通过", "rejected"),
            ("只开放给：班级：测试班", "rejected"),
            ("课程设计[1234567.01]选课失败:与已选课程上课时间冲突", "conflict"),
            ("选课失败：不符合选课条件", "rejected"),
            ("选课失败：学分超过上限", "rejected"),
            ("操作失败:已达到选课学分上限", "rejected"),
            ("选课失败：学分限制", "rejected"),
            ("选课失败：名额已满，学分达到上限", "rejected"),
            ("选课失败：学分达到上限，名额已满", "rejected"),
            ("选课学分已满", "rejected"),
            ("选课失败：与其他教学班时间冲突", "conflict"),
            ("上课时间冲突", "conflict"),
            ("操作失败:选课时间冲突", "conflict"),
            ("与已选课程上课时间发生冲突", "conflict"),
            ("该教学班人数已满", "full"),
            ("本课程选课人数已经达到上限", "full"),
            ("选课失败", "error"),
            ("服务器内部错误", "error"),
            ("Error", "error"),
            ("名额已满", "full"),
            ("选课人数已达到上限", "full"),
            ("操作失败:选课人数达到上限", "full"),
            ("操作失败:选课人数已经达到限制", "full"),
            ("该课程已选人数已达上限", "full"),
            ("<td>该课程已达<span>选课人数上限</span></td>", "full"),
            ("选课失败：已达到人数上限", "full"),
            ("已达到人数上限", "full"),
            ("服务暂不可用（503）", "unavailable"),
            ("选课失败：教学班人数上限", "full"),
            ("2学分，选课人数已达到上限", "full"),
            ("超过容量上限", "full"),
            ("冲突检查通过，名额已满", "full"),
            ("时间冲突检查已通过，学分已达上限", "rejected"),
            ("冲突检查通过，但与课程乙考试时间冲突", "conflict"),
            ("检查课程冲突时发生错误", "error"),
            ("检查课程冲突：失败", "error"),
            ("选课失败：获取学分限制：失败", "error"),
            ("获取学分限制失败", "error"),
        ):
            with self.subTest(text=text):
                with self.assertRaises(EamsError) as caught:
                    selection_receipt(text)
                self.assertEqual(caught.exception.code, code)

    def test_gateway_errors_in_http_200_keep_the_server_delay(self):
        for text in (
            "503",
            "503 Service Unavailable",
            "<title>503 Service Temporarily Unavailable</title><h1>503 Service Temporarily Unavailable</h1>",
            "服务暂不可用（503）",
        ):
            with self.subTest(text=text):
                with self.assertRaises(EamsError) as caught:
                    selection_receipt(text, delay=12)
                self.assertEqual(caught.exception.code, "unavailable")
                self.assertEqual(caught.exception.retry_after, 12)

    async def test_inconclusive_replies_stop_only_the_affected_group(self):
        user = account()
        user["tables"] = [{"profileId": "8", "course_ids": [["10", "11"], "12"]}]
        for text in (
            "祝您选课成功！",
            "如选课成功，请核对课表",
            "请在选课成功后查看课表",
            "请以选课成功的提示为准",
            "达到上限",
            "选课成功，学分已达上限",
            "课程设计[1234567.01]选课成功，另一个教学班选课失败",
            "课程设计[1234567.01]选课失败:没有发现时间冲突",
            "未检测到与现有课程的时间冲突",
            "无上课时间冲突",
            "无法判断时间冲突",
            "无法确认选课成功",
            "选课成功率为0",
            "学分已达到要求",
            "选课人数已达到开班要求",
            "本次选课未成功，请重试",
            "该教学班当前尚未满员",
            "尚未达到该课程的选课人数上限",
            "与已选课程不存在时间冲突",
            "选课成功！本教学班人数已满",
            "选课成功！下一轮选课尚未开始",
            "请确认是否不在选课时间",
            "请确认是否与其他课程冲突",
            "未能查询人数上限",
            "无法判断名额是否已满",
            "没有冲突",
            "学分满足要求",
            "已满足选课条件",
            "您已满足该课程的先修要求",
            "未发现时间冲突",
            "未发现选课时间冲突",
            "是否已达到选课学分上限？",
            "选课人数未达到上限",
            "操作成功，但选课人数达到上限",
            "操作成功，正在排队，请稍后查看结果",
            "操作成功，排队中",
            "操作成功，但无法选课成功",
            "无法达到学分上限",
            "并非发现时间冲突",
            "冲突检查通过",
            "时间冲突检测通过",
            "时间冲突检测：通过",
            "课程号503",
            "503 Service Unavailable，选课成功",
            "与其他课程无时间冲突",
            "选课结果处理中，请留意时间冲突提示",
            "该课程您已经选过，当前名额已满",
            "已选过该课程，学分超过上限",
            "名额已满，请等待最终选课结果",
            "<p>已选过该教学班</p><p>人数已满</p>",
            "已满足选课学分上限要求",
            "",
            "<html><script>选课成功</script></html>",
            "未获取到结果",
            "未选课成功",
            "选课成功0门",
            "课程设计[1234567.01]退课成功",
            "课程设计[1234567.01]选课成功0门",
            "请确认是否课程设计[1234567.01]选课成功",
            "甲[1234567.01]退课成功，乙[1234567.02]选课成功",
            "甲[1234567.01]选课成功，乙[1234567.02]选课失败:名额已满",
            "请确认是否课程设计[1234567.01]选课失败:名额已满",
            "您已经选过该课程的其他教学班",
            "尚未确认是否已选过该课程",
            "请查询是否选课成功",
        ):
            with self.subTest(text=text):
                with self.assertRaises(EamsError) as caught:
                    selection_receipt(text, course_id="10")
                self.assertEqual(caught.exception.code, "unknown")
                self.assertFalse(caught.exception.transient)
                run = Selection({}, [user], endless=True)
                run.wait = AsyncMock(return_value=True)
                self.select.reset_mock()
                # Let an extra submission finish so the call list exposes its lesson ID.
                self.select.side_effect = [caught.exception] + [("selected", "ok")] * 2
                await run.run(lambda item: None)
                self.assertEqual(self.select.await_args_list, [call("8", "10"), call("8", "12")])
                group, other = run.courses
                self.assertEqual((group.course_id, group.status, group.attempts), ("10", "unknown", 1))
                self.assertEqual(group.receipts, ["unknown"])
                self.assertEqual(group.previous, [])
                self.assertEqual((other.status, other.receipts), ("selected", ["selected"]))

    def test_course_list_must_not_be_split_into_characters(self):
        user = account()
        user["tables"][0]["course_ids"] = "123"
        with self.assertRaisesRegex(ValueError, "course_ids"):
            interleave(user)

    async def test_fallback_is_one_position_in_the_interleaved_queue(self):
        user = account()
        user["tables"][0]["course_ids"] = [[10, "13", "14", "15"], "11"]
        run = Selection({"MAX_ATTEMPTS": 1}, [user])
        self.select.side_effect = [
            EamsError("full", "full"), EamsError("conflict", "conflict"),
            ("already", "already"), ("selected", "ok"), ("selected", "ok"),
        ]
        await run.run(lambda item: None)
        self.assertEqual(self.select.await_args_list, [
            call("8", "10"), call("8", "13"), call("8", "14"), call("9", "12"), call("8", "11"),
        ])
        group, second, third = run.courses
        self.assertEqual((group.course_id, group.status, group.attempts), ("14", "already", 3))
        self.assertEqual([second.receipts, third.receipts], [["selected"], ["selected"]])
        self.assertEqual(group.receipts, ["full", "conflict", "already"])
        self.assertEqual(group.previous, [(1, "full"), (2, "conflict")])

    async def test_endless_waits_for_a_seat_but_moves_on_after_a_restriction(self):
        user = account()
        user["tables"] = [{"profileId": "8", "course_ids": [["10", "11", "12"]]}]
        run = Selection({"MAX_ATTEMPTS": 5}, [user], endless=True)
        self.select.side_effect = (
            [EamsError("full", "full")] * 6
            + [EamsError("network", "timeout")] * 6
            + [EamsError("rejected", "credit limit"), ("selected", "ok")]
        )
        await run.run(lambda item: None)
        self.assertEqual(self.select.await_args_list, [call("8", "10")] * 13 + [call("8", "11")])
        group, = run.courses
        self.assertEqual((group.course_id, group.status, group.attempts), ("11", "selected", 14))
        self.assertEqual(group.previous, [(13, "rejected")])
        self.assertEqual(group.receipts, ["full"] * 6 + ["network"] * 6 + ["rejected", "selected"])

    async def test_terminal_refusals_keep_their_reason_without_a_fallback(self):
        run = Selection({}, [account()], endless=True)
        self.select.side_effect = [
            EamsError("conflict", "conflict"), EamsError("rejected", "restriction"), ("selected", "ok"),
        ]
        await run.run(lambda item: None)
        self.assertEqual(self.select.await_args_list, [call("8", "10"), call("9", "12"), call("8", "11")])
        self.assertEqual([(c.course_id, c.status, c.attempts, c.receipts) for c in run.courses], [
            ("10", "conflict", 1, ["conflict"]), ("12", "rejected", 1, ["rejected"]),
            ("11", "selected", 1, ["selected"]),
        ])

    async def test_technical_failures_never_advance_a_group(self):
        user = account()
        user["tables"] = [{"profileId": "8", "course_ids": [["10", "11"]]}]
        for code, attempts in (
            ("error", 10), ("network", 10), ("unavailable", 10), ("limited", 10),
            ("unknown", 1), ("expired", 1), ("proxy", 1), ("tls", 1), ("missing", 1),
        ):
            with self.subTest(code=code):
                run = Selection({}, [user])
                run.wait = AsyncMock(return_value=True)
                self.select.reset_mock()
                self.select.side_effect = [EamsError(code, code)] * attempts + [("selected", "unexpected")]
                await run.run(lambda item: None)
                self.assertEqual(self.select.await_args_list, [call("8", "10")] * attempts)
                group, = run.courses
                self.assertEqual((group.course_id, group.status, group.attempts), ("10", code, attempts))
                self.assertEqual(group.receipts, [code] * attempts)
                self.assertEqual(group.previous, [])

    async def test_auth_failure_skips_pending(self):
        run = Selection({}, [account()], endless=True)
        self.enter.side_effect = EamsError("expired", "expired")
        await run.run(lambda item: None)
        self.enter.assert_awaited_once_with()
        self.activate.assert_not_awaited()
        self.select.assert_not_awaited()
        self.assertEqual([(c.status, c.attempts, c.receipts) for c in run.courses], [("expired", 0, [])] * 3)

    async def test_account_failure_mid_run_preserves_results_and_stops_pending_submissions(self):
        for code in ("expired", "missing", "proxy", "tls"):
            with self.subTest(code=code):
                run = Selection({}, [account()], endless=True)
                self.select.reset_mock()
                self.select.side_effect = [("selected", "ok"), EamsError(code, code), ("selected", "unexpected")]
                await run.run(lambda item: None)
                self.assertEqual(self.select.await_args_list, [call("8", "10"), call("9", "12")])
                self.assertEqual([(c.course_id, c.status, c.attempts, c.receipts) for c in run.courses], [
                    ("10", "selected", 1, ["selected"]), ("12", code, 1, [code]), ("11", code, 0, []),
                ])

    async def test_accounts_without_courses_never_open_a_session(self):
        users = [dict(account("A"), tables=[]), dict(account("B"), tables=[{"profileId": 9}]), account("C")]
        run = Selection({}, users)
        await run.run(lambda item: None)
        self.enter.assert_awaited_once()
        self.assertEqual([c.label for c in run.courses], ["C"] * 3)
        self.assertEqual(self.activate.await_args_list, [call("8"), call("9")])
        self.assertEqual(self.select.await_args_list, [call("8", "10"), call("9", "12"), call("8", "11")])

    async def test_activate_all_nonempty_tables_before_submitting(self):
        user = account()
        user["tables"].insert(1, {"profileId": "empty", "course_ids": []})
        run = Selection({}, [user])
        run.wait = AsyncMock(return_value=True)
        calls = Mock()
        calls.attach_mock(self.enter, "enter")
        calls.attach_mock(self.activate, "activate")
        calls.attach_mock(self.select, "select")
        calls.attach_mock(run.wait, "wait")
        with patch("shiep.selection.ACCOUNT_GAP", 0.2):
            await run.run(lambda item: None)
        self.assertEqual(calls.mock_calls, [
            call.enter(),
            call.activate("8"), call.wait(0.2), call.activate("9"), call.wait(0.2),
            call.select("8", "10"), call.wait(0.2), call.select("9", "12"), call.wait(0.2),
            call.select("8", "11"),
        ])

    async def test_closed_retries_only_the_submission_without_penalty_or_limit(self):
        for endless in (False, True):
            with self.subTest(endless=endless):
                run = Selection({"MAX_ATTEMPTS": 1}, [account()], endless=endless)
                for request in (self.enter, self.activate, self.select):
                    request.reset_mock()
                closed = EamsError("closed", "Not open")
                self.select.side_effect = [closed, closed] + [("selected", "ok")] * 3
                await run.run(lambda item: None)
                self.enter.assert_awaited_once_with()
                self.assertEqual(self.activate.await_args_list, [call("8"), call("9")])
                self.assertEqual([c.args[1] for c in self.select.await_args_list], ["10"] * 3 + ["12", "11"])
                first, second, third = run.courses
                self.assertEqual(first.receipts, ["closed", "closed", "selected"])
                self.assertEqual([first.attempts, second.attempts, third.attempts], [3, 1, 1])
                self.assertEqual((first.full_attempts, first.errors, first.penalty), (0, 0, 1))

    async def test_stop_interrupts_wait_for_opening(self):
        run = Selection({}, [account()])
        self.select.side_effect = EamsError("closed", "closed", 120)
        waiting = asyncio.Event()
        async with asyncio.timeout(2):
            task = asyncio.create_task(run.run(lambda item: waiting.set() if item.status == "waiting" else None))
            await waiting.wait()
            run.stop.set()
            await task
        self.select.assert_awaited_once_with("8", "10")
        self.assertEqual([c.status for c in run.courses], ["stopped"] * 3)
        self.assertEqual([(c.attempts, c.receipts) for c in run.courses], [(1, ["closed"]), (0, []), (0, [])])

    async def test_table_failure_is_isolated_from_other_tables_and_lesson_attempts(self):
        run = Selection({"MAX_ATTEMPTS": 2}, [account()])
        self.enter.side_effect = [EamsError("network", "timeout"), None]
        self.activate.side_effect = [EamsError("unavailable", "503")] * 2 + [None]
        self.select.side_effect = [EamsError("network", "timeout"), ("selected", "ok")]
        await run.run(lambda item: None)
        self.assertEqual(self.enter.await_count, 2)
        self.assertEqual(self.activate.await_args_list, [call("8"), call("8"), call("9")])
        self.assertEqual(self.select.await_args_list, [call("9", "12")] * 2)
        self.assertEqual([c.status for c in run.courses], ["unavailable", "selected", "unavailable"])
        self.assertEqual([c.attempts for c in run.courses], [0, 2, 0])
        self.assertEqual([c.receipts for c in run.courses], [[], ["network", "selected"], []])

    async def test_retry_after_pauses_the_account_even_when_a_choice_is_exhausted(self):
        run = Selection({"MAX_ATTEMPTS": 1}, [account()])
        self.select.side_effect = [EamsError("limited", "slow", 45)] + [("selected", "ok")] * 2
        run.wait = AsyncMock(return_value=True)
        await run.run(lambda item: None)
        self.assertEqual(run.wait.await_args_list, [call(45), call(0)])
        self.assertEqual(self.select.await_args_list, [call("8", "10"), call("9", "12"), call("8", "11")])
        self.assertEqual([c.status for c in run.courses], ["limited", "selected", "selected"])

    async def test_only_consecutive_rate_limits_extend_the_account_gap(self):
        run = Selection({}, [account()])
        run.wait = AsyncMock(return_value=True)
        self.select.side_effect = [
            EamsError(code, code) for code in ("limited", "limited", "unavailable", "limited")
        ] + [("selected", "ok")] * 3
        await run.run(lambda item: None)
        self.assertEqual(run.wait.await_args_list, [call(1), call(2), call(0), call(1), call(0), call(0)])
        self.assertEqual([c.status for c in run.courses], ["selected"] * 3)

    async def test_rate_limit_only_pauses_its_own_account(self):
        users = [account("A"), account("B")]
        for user in users:
            user["cookies"]["JSESSIONID"] = user["label"]
            user["tables"] = [{"profileId": "8", "course_ids": ["10", "11"]}]
        run = Selection({}, users)
        paused, finished = asyncio.Event(), asyncio.Event()
        requests = []

        async def wait(seconds):
            if seconds == 45:
                paused.set()
                await finished.wait()
            return True

        async def submit(client, profile, lesson):
            label = client.user["label"]
            if label == "B":
                await paused.wait()
            requests.append((label, profile, lesson))
            if label == "A" and lesson == "10" and not paused.is_set():
                raise EamsError("limited", "slow", 45)
            return "selected", "ok"

        def changed(item):
            if (item.label, item.course_id, item.status) == ("B", "11", "selected"):
                finished.set()

        run.wait = AsyncMock(side_effect=wait)
        with patch.object(Registrar, "select", submit):
            async with asyncio.timeout(2):
                await run.run(changed)
        self.assertEqual(run.wait.await_args_list, [call(45), call(0), call(0)])
        self.assertEqual(requests, [
            ("A", "8", "10"), ("B", "8", "10"), ("B", "8", "11"),
            ("A", "8", "11"), ("A", "8", "10"),
        ])
        self.assertEqual([c.receipts for c in run.courses], [
            ["limited", "selected"], ["selected"], ["selected"], ["selected"],
        ])

    async def test_progressive_order_is_shared_by_errors_and_full_replies(self):
        user = account()
        user["tables"] = [{"profileId": "8", "course_ids": [["a", "b"], *"1234567"]}]
        run = Selection({"MAX_ATTEMPTS": 5}, [user])
        failures = iter(["network", "full", "unavailable", "full", "full", "full", "full"])

        async def submit(profile, course):
            if course == "a":
                code = next(failures)
                raise EamsError(code, code)
            return "selected", "ok"

        self.select.side_effect = submit
        await run.run(lambda item: None)
        self.assertEqual([c.args[1] for c in self.select.await_args_list], "a 1 a 2 a 3 a 4 5 a 6 7 a a b".split())
        group = run.courses[0]
        self.assertEqual((group.course_id, group.status, group.attempts, group.penalty), ("b", "selected", 8, 1))
        self.assertEqual(group.previous, [(7, "full")])
        self.assertEqual(group.receipts, ["network", "full", "unavailable"] + ["full"] * 4 + ["selected"])

    async def test_each_choice_has_fresh_attempts_and_penalty(self):
        user = account()
        user["tables"] = [{"profileId": "8", "course_ids": [["a", "b", "c"], *"123456"]}]
        run = Selection({"MAX_ATTEMPTS": 2}, [user])
        failures = iter(["full", "network", "closed", "full", "error", "full", "full"])

        async def submit(profile, course):
            if course in {"a", "b"}:
                code = next(failures)
                raise EamsError(code, code)
            return "selected", "ok"

        self.select.side_effect = submit
        await run.run(lambda item: None)
        self.assertEqual([c.args[1] for c in self.select.await_args_list], "a 1 a 2 a a b 3 b 4 b c 5 6".split())
        group = run.courses[0]
        self.assertEqual((group.course_id, group.status, group.attempts), ("c", "selected", 8))
        self.assertEqual(group.previous, [(4, "full"), (7, "full")])
        self.assertEqual(group.receipts, ["full", "network", "closed", "full", "error", "full", "full", "selected"])

    async def test_accounts_in_parallel_and_drain_inflight(self):
        run = Selection({}, [account(), account("B")])
        both_entered = asyncio.Barrier(2)

        async def finish_in_flight(*args):
            await both_entered.wait()
            run.stop.set()
            return "selected", "ok"

        self.select.side_effect = finish_in_flight
        async with asyncio.timeout(2):
            await run.run(lambda item: None)
        self.assertEqual(self.select.await_args_list, [call("8", "10")] * 2)
        self.assertEqual([c.status for c in run.courses], ["selected", "stopped", "stopped"] * 2)
        self.assertEqual([c.receipts for c in run.courses], [["selected"], [], []] * 2)
