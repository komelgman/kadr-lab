"""Demucs shift augmentation uses stdlib random, not Torch's generator.

The resident worker serializes model inference. Pin and restore its random state
at the actual separation call, independent of model initialization and TTS.
"""
from contextlib import contextmanager
import random

SEPARATION_SEED=0
SEPARATION_SHIFTS=1

@contextmanager
def separation_random():
    previous=random.getstate();random.seed(SEPARATION_SEED)
    try:yield
    finally:random.setstate(previous)
