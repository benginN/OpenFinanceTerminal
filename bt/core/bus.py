"""Tarayıcıya anlık bildirim (Server-Sent Events) için basit yayın kanalı."""
import queue
import threading

_subs = set()
_lock = threading.Lock()


def subscribe() -> "queue.Queue":
    q = queue.Queue(maxsize=500)
    with _lock:
        _subs.add(q)
    return q


def unsubscribe(q) -> None:
    with _lock:
        _subs.discard(q)


def publish(event: str, data) -> None:
    with _lock:
        subs = list(_subs)
    for q in subs:
        try:
            q.put_nowait((event, data))
        except queue.Full:
            unsubscribe(q)      # okumayan sekme diğerlerini yavaşlatmasın; bağlantısı kapanır, tarayıcı yeniden bağlanınca tazelenir
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
            q.put_nowait((None, None))


def listeners() -> int:
    with _lock:
        return len(_subs)
