"""Enforce a wall-clock budget even when a native optimization library stalls."""

import multiprocessing
from contextlib import closing

from .chain.evidence import Pending


def _invoke(channel, fn, args, kwargs):
    with channel:
        try:
            value = fn(*args, **kwargs)
        except Exception as error:
            channel.send((False, error))
        else:
            channel.send((True, value))


def bounded(seconds, fn, *args, **kwargs):
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    with closing(reader), closing(writer):
        job = context.Process(target=_invoke, args=(writer, fn, args, kwargs))
        job.start()
        writer.close()
        try:
            if not reader.poll(seconds):
                raise Pending(f"{fn.__name__} exceeded {seconds:g} seconds")
            try:
                success, value = reader.recv()
            except EOFError as exc:
                raise Pending(f"{fn.__name__} worker exited before finishing") from exc
            if not success:
                raise value
            return value
        finally:
            job.join(timeout=0.25)
            if job.is_alive():
                job.kill()
                job.join()
            job.close()
