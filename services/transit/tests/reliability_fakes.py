"""A stand-in for stride.stop_history, and the spec §9 sample as passages: ten
weekday buses on line 106 at A2 (09:00 start + 20 min), 6 of them within 5 minutes."""

import asyncio

from test_reliability_rules import DELAYS, WEEKDAYS, passage

from transit.stride import StrideUnavailable

SAMPLE = [passage(d, delay_min=m) for d, m in zip(WEEKDAYS, DELAYS, strict=True)]


class FakeStride:
    def __init__(self, passages=SAMPLE) -> None:
        self.passages = list(passages)
        self.calls: list[tuple[int, int]] = []  # (line_ref, stop code asked for)
        self.windows: list[tuple] = []
        self.fail = False
        self.gate: asyncio.Event | None = None

    async def stop_history(self, line_ref, stop_code, since, until):
        self.calls.append((line_ref, stop_code))
        self.windows.append((since, until))
        if self.gate:
            await self.gate.wait()
        if self.fail:
            raise StrideUnavailable("down")
        return self.passages
