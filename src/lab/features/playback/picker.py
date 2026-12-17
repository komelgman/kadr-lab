"""The playback scenario configures the common native file dialog."""
from lab.adapters.picker import select_file

def select_video():
    return select_file('Выберите видео — Кадр',"Видео\0*.mp4;*.webm;*.m4v;*.mkv;*.avi;*.mov;*.ts;*.m2ts;*.mpg;*.mpeg;*.wmv;*.vob\0Все файлы\0*.*\0\0")
