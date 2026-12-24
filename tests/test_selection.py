import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from shiep.config import ConfigError
from shiep.eams import EamsError, Registrar, selection_receipt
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
        self.assertEqual([c.course_id for c in interleave(account())], ["10", "12", "11"])
        item = Course("test", "a", ("5",))
        queue = [item] + [Course("test", "a", (str(i),)) for i in range(5)]
        for pos in (1, 1, 1, 2, 2, 2, 3):
            item.defer(queue, 0)
            self.assertEqual(queue.index(item), pos)

    def test_explicit_confirmations(self):
        for text, status in (
            ("选课成功", "selected"),
            ("<p>操作成功！</p>", "selected"),
            ("选课成功：1门", "selected"),
            ("成功", "selected"),
            ("Success", "selected"),
            ("已经选过", "already"),
            ("<p>您已经选过该课程了。</p>", "already"),
            ("已选过该课程", "already"),
            ("已选过&nbsp;该教学班", "already"),
        ):
            with self.subTest(text=text):
                self.assertEqual(selection_receipt(text)[0], status)

    def test_other_enrollments_do_not_override_rejections(self):
        for text, code in (
            ("选课失败：已经选过该课程的其他教学班", "rejected"),
            ("选课失败：已经选过的其他课程与这门课有冲突", "conflict"),
            ("已经选过其他课程，该教学班名额已满", "full"),
        ):
            with self.subTest(text=text):
                with self.assertRaises(EamsError) as caught:
                    selection_receipt(text)
                self.assertEqual(caught.exception.code, code)

    def test_only_explicit_business_rules_count_as_rejections(self):
        for text, code in (
            ("选课失败：不符合选课条件", "rejected"),
            ("选课失败：学分超过上限", "rejected"),
            ("选课失败：学分限制", "rejected"),
            ("选课学分已满", "rejected"),
            ("选课失败：与其他教学班时间冲突", "conflict"),
            ("上课时间冲突", "conflict"),
            ("该教学班人数已满", "full"),
            ("本课程选课人数已经达到上限", "full"),
            ("选课失败", "error"),
            ("服务器内部错误", "error"),
            ("Error", "error"),
            ("名额已满", "full"),
            ("选课人数已达到上限", "full"),
            ("选课失败：教学班人数上限", "full"),
            ("2学分，选课人数已达到上限", "full"),
            ("超过容量上限", "full"),
            ("达到上限", "unknown"),
        ):
            with self.subTest(text=text), self.assertRaises(EamsError) as caught:
                selection_receipt(text)
            self.assertEqual(caught.exception.code, code)

    def test_ambiguous_replies_cannot_trigger_a_second_enrollment(self):
        for text, code in (
            ("选课成功，学分已达上限", "unknown"),
            ("选课成功！本教学班人数已满", "unknown"),
            ("请确认是否与其他课程冲突", "unknown"),
            ("未能查询人数上限", "unknown"),
            ("无法判断名额是否已满", "unknown"),
            ("没有冲突", "unknown"),
            ("学分满足要求", "unknown"),
            ("已满足选课条件", "unknown"),
            ("您已满足该课程的先修要求", "unknown"),
            ("未发现时间冲突", "unknown"),
            ("与其他课程无时间冲突", "unknown"),
            ("选课结果处理中，请留意时间冲突提示", "unknown"),
            ("该课程您已经选过，当前名额已满", "unknown"),
            ("已选过该课程，学分超过上限", "unknown"),
            ("名额已满，请等待最终选课结果", "unknown"),
            ("<p>已选过该教学班</p><p>人数已满</p>", "unknown"),
            ("已满足选课学分上限要求", "unknown"),
            ("检查课程冲突时发生错误", "error"),
            ("获取学分限制失败", "error"),
        ):
            with self.subTest(text=text), self.assertRaises(EamsError) as caught:
                selection_receipt(text)
            self.assertEqual(caught.exception.code, code)

    def test_never_assume_success(self):
        for text in (
            "",
            "<html><script>选课成功</script></html>",
            "未获取到结果",
            "未选课成功",
            "选课成功0门",
            "您已经选过该课程的其他教学班",
            "尚未确认是否已选过该课程",
            "请查询是否选课成功",
        ):
            with self.subTest(text=text):
                with self.assertRaises(EamsError) as caught:
                    selection_receipt(text)
                self.assertEqual(caught.exception.code, "unknown")

    def test_course_list_must_not_be_split_into_characters(self):
        user = account()
        user["tables"][0]["course_ids"] = "123"
        with self.assertRaises(ValueError):
            interleave(user)

    async def test_fallback_is_one_position_in_the_interleaved_queue(self):
        user = account()
        user["tables"][0]["course_ids"] = [[10, "13", "14", "15"], "11"]
        run = Selection({}, [user])
        self.select.side_effect = [
            EamsError("full", "full"), EamsError("conflict", "conflict"),
            ("already", "already"), ("selected", "ok"), ("selected", "ok"),
        ]
        await run.run(lambda item: None)
        self.assertEqual([call.args[1] for call in self.select.await_args_list], ["10", "13", "14", "12", "11"])
        self.assertEqual(len(run.courses), 3)
        group = run.courses[0]
        self.assertEqual((group.course_id, group.status), ("14", "already"))
        self.assertEqual(group.receipts, ["full", "conflict", "already"])
        self.assertEqual(group.previous, [(1, "full"), (2, "conflict")])

    async def test_endless_waits_for_a_seat_but_moves_on_after_a_restriction(self):
        user = account()
        user["tables"] = [{"profileId": "8", "course_ids": [["10", "11", "12"]]}]
        run = Selection({}, [user], endless=True)
        run.wait = AsyncMock(return_value=True)
        self.select.side_effect = [
            EamsError("full", "full"), EamsError("rejected", "credit limit"), ("selected", "ok"),
        ]
        await run.run(lambda item: None)
        self.assertEqual([call.args[1] for call in self.select.await_args_list], ["10", "10", "11"])
        self.assertEqual(run.courses[0].receipts, ["full", "rejected", "selected"])

    async def test_technical_failures_never_advance_a_group(self):
        user = account()
        user["tables"] = [{"profileId": "8", "course_ids": [["10", "11"]]}]
        for code in ("unknown", "error", "expired", "unavailable", "limited", "closed"):
            with self.subTest(code=code):
                run = Selection({}, [user])
                run.wait = AsyncMock(return_value=True)
                self.select.reset_mock()
                self.select.side_effect = EamsError(code, code)
                await run.run(lambda item: None)
                self.assertEqual({call.args[1] for call in self.select.await_args_list}, {"10"})
                self.assertEqual(run.courses[0].status, code)

    async def test_interrupted_submission_remains_unconfirmed_after_restart(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "config.toml"
        user = account()
        user["tables"] = [{"profileId": 8, "course_ids": [["10", "11"]]}]
        submitted = asyncio.Event()

        async def interrupted(*args):
            submitted.set()
            await asyncio.Future()

        self.select.side_effect = interrupted
        first = Selection({}, [user], config_path=path)
        task = asyncio.create_task(first.run(lambda _: None))
        async with asyncio.timeout(2):
            await submitted.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(first.courses[0].status, "unknown")
        user["cookies"]["JSESSIONID"] = "new-cookie"
        user["tables"][0]["course_ids"] = [["11", "10"]]
        again = Selection({}, [user], config_path=path)
        await again.run(lambda _: None)
        self.assertEqual(self.select.await_count, 1)
        held, = again.courses
        self.assertEqual((held.course_id, held.status, held.attempts), ("10", "unknown", 0))

    async def test_local_records_follow_the_lesson_when_it_is_grouped_later(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "config.toml"
        config = {"EAMS_ORIGIN": "https://one.example"}
        user = account()
        user["tables"] = [{"profileId": 8, "course_ids": [10]}]
        await Selection(config, [user], config_path=path).run(lambda _: None)
        records = path.with_suffix(".enrollments.toml")
        self.assertEqual(records.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("demo", records.read_text())
        user["tables"] = [{"profileId": n, "course_ids": [["11", "10"]]} for n in ("8", "9")]
        self.select.reset_mock()
        again = Selection(config, [user], config_path=path)
        await again.run(lambda _: None)
        self.select.assert_awaited_once_with("9", "11")
        self.assertEqual(again.courses[0].course_id, "10")
        config["EAMS_ORIGIN"] = "https://two.example"
        self.select.reset_mock()
        await Selection(config, [user], config_path=path).run(lambda _: None)
        self.assertEqual(self.select.await_count, 2)

    async def test_unreadable_or_unwritable_records_block_submission(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "config.toml"
        user = account()
        user["tables"] = [{"profileId": 8, "course_ids": [["10", "11"]]}]
        with patch("shiep.enrollments.write_config", side_effect=OSError):
            run = Selection({}, [user], config_path=path)
            await run.run(lambda _: None)
        self.select.assert_not_awaited()
        self.assertEqual((run.courses[0].status, run.courses[0].attempts), ("error", 0))
        records = path.with_suffix(".enrollments.toml")
        for contents in ("", "broken", "enrollments = []", 'enrollments.server.A.8.10 = "other"'):
            records.write_text(contents)
            with self.subTest(contents=contents), self.assertRaises(ConfigError):
                Selection({}, [user], config_path=path)
            self.assertEqual(records.read_text(), contents)

    async def test_failed_save_after_a_post_leaves_the_request_unconfirmed(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "config.toml"
        user = account()
        user["tables"] = [{"profileId": 8, "course_ids": [["10", "11"]]}]

        async def enrolled(*args):
            self.enterContext(patch("shiep.enrollments.write_config", side_effect=OSError))
            return "selected", "Enrolled"

        self.select.side_effect = enrolled
        run = Selection({}, [user], config_path=path)
        await run.run(lambda _: None)
        self.assertEqual(run.courses[0].status, "unknown")
        self.assertEqual(run.enrollments.table("A", "8"), {"10": "unknown"})
        again = Selection({}, [user], config_path=path)
        await again.run(lambda _: None)
        self.select.assert_awaited_once_with("8", "10")
        self.assertEqual(again.courses[0].status, "unknown")

    async def test_auth_failure_skips_pending(self):
        run = Selection({}, [account()], endless=True)
        self.enter.side_effect = EamsError("expired", "expired")
        await run.run(lambda item: None)
        self.select.assert_not_awaited()
        self.assertEqual([c.status for c in run.courses], ["expired"] * 3)

    async def test_accounts_without_courses_never_open_a_session(self):
        users = [dict(account("A"), tables=[]), dict(account("B"), tables=[{"profileId": 9}]), account("C")]
        run = Selection({}, users)
        await run.run(lambda item: None)
        self.enter.assert_awaited_once()
        self.assertEqual([c.label for c in run.courses], ["C"] * 3)

    async def test_table_isolation(self):
        run = Selection({}, [account()])
        self.activate.side_effect = [EamsError("closed", "closed"), None]
        await run.run(lambda item: None)
        self.select.assert_awaited_once_with("9", "12")
        self.assertEqual([c.status for c in run.courses], ["closed", "selected", "closed"])

    async def test_throttle_respects_retry_after(self):
        run = Selection({}, [account()])
        self.select.side_effect = EamsError("limited", "slow", 45)
        run.wait = AsyncMock(return_value=True)
        await run.run(lambda item: None)
        self.assertGreater(run.wait.await_args_list[1].args[0], 44)
        self.assertEqual(self.select.await_count, 3)
        self.assertEqual([c.status for c in run.courses], ["limited"] * 3)

    async def test_timeout_does_not_repeat_post(self):
        run = Selection({}, [account()], endless=True)
        self.select.side_effect = EamsError("unknown", "timeout")
        await run.run(lambda item: None)
        self.assertEqual(self.select.await_count, 3)
        self.assertEqual([c.status for c in run.courses], ["unknown"] * 3)

    async def test_transient_failure_does_not_starve_others(self):
        run = Selection({}, [account()])
        run.wait = AsyncMock(return_value=True)
        self.select.side_effect = [EamsError("unavailable", "503"), *[("selected", "ok")] * 3]
        await run.run(lambda item: None)
        self.assertEqual([call.args[1] for call in self.select.await_args_list], ["10", "12", "11", "10"])
        self.assertEqual(run.courses[0].receipts, ["unavailable", "selected"])

    async def test_waiting_profile_does_not_block_others(self):
        run = Selection({}, [account()], endless=True)
        self.activate.side_effect = [EamsError("closed", "closed"), None]
        await run.run(lambda item: run.stop.set() if item.status == "selected" else None)
        self.select.assert_awaited_once_with("9", "12")
        self.assertEqual([c.status for c in run.courses], ["stopped", "selected", "stopped"])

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
        self.assertEqual([c.status for c in run.courses], ["selected", "stopped", "stopped"] * 2)
