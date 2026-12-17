"""Configure the lab and verify the selected media-server connection."""
from lab.features.playback.sources import TorrServer

def dispatch(settings,action,args):
    if action == "settings":
        return settings.read(public=True)

    if action == "settings/check":
        config = settings.preview(args) if args else settings.read()
        if config["torrserver_mode"] != "external":
            raise ValueError("Встроенный сервер запускается при открытии magnet-ссылки.")
        version = TorrServer(config).request()
        return dict(message="TorrServe доступен.", version=version.strip()[:120])

    raise ValueError("Неизвестная команда.")
