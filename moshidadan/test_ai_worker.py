"""后台 AI 识别工作线程测试。"""
import time
import unittest

from ai_worker import AiRecognitionWorker


def _wait_result(worker, timeout=2):
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = worker.poll_result()
        if result is not None:
            return result
        time.sleep(0.01)
    return None


class AiWorkerTest(unittest.TestCase):
    def test_prewarm_runs_once_before_recognition(self):
        events = []
        worker = AiRecognitionWorker(
            lambda operation, sender, receiver: events.append("recognize") or {},
            warmup_callback=lambda: events.append("prewarm"),
        )
        worker.start()
        try:
            worker.submit("req-1", "", "张三 13800138000")
            result = _wait_result(worker)
        finally:
            worker.stop()
        self.assertIsNotNone(result)
        self.assertEqual(events[:2], ["prewarm", "recognize"])

    def test_prewarm_failure_does_not_stop_worker(self):
        worker = AiRecognitionWorker(
            lambda operation, sender, receiver: {"receiver": receiver},
            warmup_callback=lambda: (_ for _ in ()).throw(OSError("offline")),
        )
        worker.start()
        try:
            worker.submit("req-1", "", "张三 13800138000")
            result = _wait_result(worker)
        finally:
            worker.stop()
        self.assertIsNotNone(result)
        self.assertEqual(result[1]["receiver"], "张三 13800138000")

    def test_submit_passes_operation_to_callback(self):
        operations = []

        def callback(operation, sender, receiver):
            operations.append(operation)
            return {"receiver": receiver}

        worker = AiRecognitionWorker(callback)
        worker.start()
        try:
            worker.submit("req-split", "", "张三\n李四", operation="split")
            result = _wait_result(worker)
        finally:
            worker.stop()

        self.assertIsNotNone(result)
        self.assertEqual(operations, ["split"])

    def test_submit_returns_result_without_blocking_caller(self):
        worker = AiRecognitionWorker(lambda operation, sender, receiver: {"receiver": receiver})
        worker.start()
        try:
            worker.submit("req-1", "", "张三 13800138000")
            result = _wait_result(worker)
        finally:
            worker.stop()
        self.assertEqual(result[0], "req-1")
        self.assertEqual(result[1]["receiver"], "张三 13800138000")

    def test_callback_exception_is_returned_to_main_thread(self):
        def fail(operation, sender, receiver):
            raise RuntimeError("network failed")

        worker = AiRecognitionWorker(fail)
        worker.start()
        try:
            worker.submit("req-err", "", "张三 13800138000")
            result = _wait_result(worker)
        finally:
            worker.stop()
        self.assertEqual(result[0], "req-err")
        self.assertIsInstance(result[2], RuntimeError)
