"""后台 AI 识别工作线程。"""
import queue
import threading


class AiRecognitionWorker:
    """串行执行识别回调，并通过线程安全队列返回结果。"""

    def __init__(self, recognize_callback, warmup_callback=None):
        self._recognize_callback = recognize_callback
        self._warmup_callback = warmup_callback
        self._warmup_done = False
        self._requests = queue.Queue()
        self._results = queue.Queue()
        self._running = False
        self._thread = None

    def start(self) -> None:
        """启动 daemon 工作线程。"""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="deepseek-recognition-worker",
        )
        self._thread.start()

    def submit(self, request_id, sender_text, receiver_text, operation="recognize") -> None:
        """提交一个通用 AI 请求。"""
        self._requests.put(
            (
                str(request_id),
                str(operation or "recognize"),
                str(sender_text or ""),
                str(receiver_text or ""),
            )
        )

    def poll_result(self):
        """非阻塞读取一条完成结果。"""
        try:
            return self._results.get_nowait()
        except queue.Empty:
            return None

    def stop(self) -> None:
        """停止工作线程。"""
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _loop(self) -> None:
        """启动后预热连接，再按提交顺序处理请求。"""
        if self._warmup_callback is not None and not self._warmup_done:
            self._warmup_done = True
            try:
                self._warmup_callback()
            except Exception:
                pass
        while self._running:
            try:
                request_id, operation, sender_text, receiver_text = (
                    self._requests.get(timeout=0.1)
                )
            except queue.Empty:
                continue
            try:
                outcome = self._recognize_callback(
                    operation,
                    sender_text,
                    receiver_text,
                )
                self._results.put((request_id, outcome, None))
            except Exception as exc:
                self._results.put((request_id, None, exc))
