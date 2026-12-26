"""selfbreach engine.

Break into your own chatbot or agent, prove where it leaks, and fix it.

This package holds the test engine. The attack corpus lives as data in the
family directories and is loaded through the ``adapter`` package.
"""

from selfbreach.canary import Canary, Leak, make_canary, find_leaks, find_leaks_across

__all__ = ["Canary", "Leak", "make_canary", "find_leaks", "find_leaks_across"]
