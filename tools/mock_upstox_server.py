"""Local stand-in for the Upstox V3 market-data WebSocket (protobuf frames).

Lets you test the REAL live code path (protobuf decode, subscription, reconnect) without a token or open market:

    python tools/mock_upstox_server.py                # terminal 1
    UPSTOX_WS_URL=ws://127.0.0.1:9001 UPSTOX_ACCESS_TOKEN=dummy-token-for-local-test-0000 python run.py --live    # terminal 2
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import websockets  # noqa: E402
from google.protobuf import json_format  # noqa: E402
from upstox_client.feeder.proto import MarketDataFeedV3_pb2 as pb  # noqa: E402

from app.instruments import load_universe  # noqa: E402
from app.simulator import Simulator  # noqa: E402


async def handler(ws):
    universe = {s.key: s for s in load_universe()}
    subscribed: set[str] = set()
    print("client connected")
    out: asyncio.Queue = asyncio.Queue()

    def on_msg(msg: dict) -> None:
        if msg.get("type") == "live_feed":
            msg = dict(msg)
            msg["feeds"] = {k: v for k, v in msg["feeds"].items() if k in subscribed}
            if not msg["feeds"]:
                return
        out.put_nowait(msg)

    sim = Simulator(list(universe.values()), on_msg)
    sim.start()

    async def pump():
        while True:
            m = await out.get()
            fr = pb.FeedResponse()
            json_format.ParseDict(m, fr)
            await ws.send(fr.SerializeToString())

    task = asyncio.create_task(pump())
    try:
        async for raw in ws:
            req = json.loads(raw if isinstance(raw, str) else raw.decode())
            keys = req.get("data", {}).get("instrumentKeys", [])
            if req.get("method") == "sub":
                subscribed.update(keys)
            elif req.get("method") == "unsub":
                subscribed.difference_update(keys)
            print("request:", req.get("method"), req.get("data", {}).get("mode"), len(keys), "keys")
    finally:
        task.cancel()
        await sim.stop()
        print("client gone")


async def main():
    async with websockets.serve(handler, "127.0.0.1", 9001, max_size=None):
        print("mock Upstox feed on ws://127.0.0.1:9001")
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
