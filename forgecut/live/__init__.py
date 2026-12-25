"""The live view: every edit of Auto Edit and the AI is carried out as real steps, by agents that work side by side.

`steps.py` divides the way from one plan to another into steps. `queue.py` decides which steps may run at
the same time. `run.py` carries them out against a clock. Nothing here knows about windows.
"""
