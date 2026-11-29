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
    def test_submit_returns_result_without_blocking_caller(self):
        worker = AiRecognitionWorker(lambda sender, receiver: {"receiver": receiver})
        worker.start()
        try:
            worker.submit("req-1", "", "张三 13800138000")
            result = _wait_result(worker)
        finally:
            worker.stop()
        self.assertEqual(result[0], "req-1")
        self.assertEqual(result[1]["receiver"], "张三 13800138000")

    def test_callback_exception_is_returned_to_main_thread(self):
        def fail(sender, receiver):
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
