"""Broker adapters. make() picks one by name."""
from countersign.broker.base import Adapter


def make(name: str, live: bool = False) -> Adapter:
    if name == "fake":
        from countersign.broker.fake import FakeAdapter
        return FakeAdapter()
    if name == "alpaca":
        from countersign.broker.alpaca import AlpacaAdapter
        return AlpacaAdapter(live=live)
    if name == "schwab":
        from countersign.broker.schwab import SchwabAdapter
        return SchwabAdapter()
    raise ValueError(f"unknown broker {name!r}: use fake, alpaca or schwab")
