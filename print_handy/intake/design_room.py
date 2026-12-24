"""Slice a design's supported parts to plan its plates, without holding up a print (#2332).

The comparison of build options runs in a thread and asks for measurements from
there; the slicing runs on the chat loop's own slicer lane. It is speculative
work: it starts only when no other slice runs or waits, and it is given up when
the comparison's time is over, whether it was slicing or still waiting.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import tempfile
from concurrent import futures
from pathlib import Path

from ..core import design_plate_room
from .worker import SPECULATIVE_SLICE, _heavy

logger = logging.getLogger(__name__)


async def measure_outlines(parts, printer_id=None):
    """({part index: printed outline}, filament) for ``design_options``' measured parts.

    One part is sliced at a time, so a print that is asked for meanwhile goes
    next. Two parts with the same file and brim are sliced once. The scratch
    folder is removed only after a cancelled slicer has stopped.
    """
    SPECULATIVE_SLICE.set(True)  # this coroutine has its own task, so nothing else sees it
    done, outlines, filament = {}, {}, None
    work = Path(tempfile.mkdtemp(prefix="plate-room-", dir=Path(parts[0]["path"]).parent))
    try:
        for part in parts:
            brim = part["print"].get("brim_mm")
            key = part["sha256"], brim
            if key not in done:
                done[key] = await _heavy(
                    design_plate_room.measure_part, part["path"], work / str(part["index"]),
                    printer_id=printer_id, brim_mm=brim)
            outlines[part["index"]] = done[key]["hull"]
            if filament is not None and filament != done[key]["filament"]:
                raise RuntimeError("the loaded filament changed while the parts were measured")
            filament = done[key]["filament"]
        return outlines, filament
    finally:
        shutil.rmtree(work, ignore_errors=True)


@contextlib.contextmanager
def outline_measurer(printer_id=None):
    """The ``measure(parts, seconds)`` a comparison in another thread may call.

    Enter it on the running event loop. ``measure`` waits at most ``seconds``
    and then raises TimeoutError at once; the slicer is stopped behind it. On
    leaving, also by a cancelled handoff, a measurement still going is stopped.
    """
    loop, running, closed = asyncio.get_running_loop(), [], []

    def measure(parts, seconds):
        if closed:
            raise RuntimeError("the comparison was stopped")
        future = asyncio.run_coroutine_threadsafe(measure_outlines(parts, printer_id), loop)
        running.append(future)
        try:
            return future.result(max(0.0, seconds))
        except futures.CancelledError:
            raise RuntimeError("the measurement was stopped") from None
        finally:
            future.cancel()

    try:
        yield measure
    finally:
        closed.append(True)
        for future in running:
            future.cancel()


__all__ = ["measure_outlines", "outline_measurer"]
