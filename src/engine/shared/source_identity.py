"""File identity shared by the thin lab and inference runtime (standard library only)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class VideoBinding:
    video_signature: tuple


def signature(path):
    stat=path.stat()
    return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns
