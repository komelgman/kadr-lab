"""Bind a lab run to one immutable local source."""
import hashlib
import os
from pathlib import Path
from engine.shared.source_identity import signature


def source_snapshot(source):
    from engine.shared.errors import APIError
    path=Path(source['path'])
    if not path.is_absolute() or path.suffix.lower() not in {'.mp4','.mkv','.webm','.mov','.avi','.m4v','.ts','.m2ts','.mpeg','.mpg','.wmv','.vob'}:
        raise APIError('Выберите абсолютный путь к локальному видео.',code='invalid_source')
    try:
        path=path.resolve(strict=True)
        with path.open('rb') as stream:
            info=os.fstat(stream.fileno());accepted=(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)
            if source.get('expected_signature') is not None and list(accepted)!=source['expected_signature']:
                raise APIError('Исходный файл изменился после выбора.',409,'source_changed')
            digest=hashlib.sha256()
            for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
            after=os.fstat(stream.fileno())
            if accepted!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns) or signature(path)!=accepted:
                raise APIError('Исходный файл изменился при подготовке.',409,'source_changed')
    except OSError:
        raise APIError('Исходное видео недоступно.',404,'source_unavailable') from None
    return dict(kind='file',path=str(path),name=path.name,size_bytes=info.st_size,sha256=digest.hexdigest(),
                signature=list(accepted),audio_stream_index=source.get('audio_stream_index'))
