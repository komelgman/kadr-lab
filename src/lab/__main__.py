"""Launch with python -m lab from the source or installation root."""
import argparse,json,logging,os,threading,webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.request import Request,urlopen
from lab.application import Application,ROOT
from lab.server import create_server


def default_data_directory(root):
    receipt = root / "installation.json"
    if receipt.is_file():
        installation = json.loads(receipt.read_text(encoding="utf-8-sig"))
        # Older PowerShell packages used a shared folder even with a custom install path.
        if installation.get("layout") == "lab-package-v1" and "data_directory" not in installation:
            return Path(os.environ.get("LOCALAPPDATA", str(root))) / "KadrLab" / "data"
    return root / "data"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if args.data_dir is None:
        args.data_dir = default_data_directory(ROOT)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    session_file = args.data_dir / "session.json"
    # Reopening the launcher reuses this installation's own running server.
    if session_file.exists():
        try:
            old = json.loads(session_file.read_text(encoding="utf-8"))
            request = Request(old["url"] + "/api/state", data=b"{}", headers={
                "Content-Type": "application/json", "X-Kadr-Token": old["token"]})
            with urlopen(request, timeout=2) as response:
                alive = json.load(response).get("app") == "kadr-lab"
            if alive:
                if not args.no_browser:
                    webbrowser.open(old["url"] + "/#token=" + old["token"])
                return
        except (OSError, ValueError, KeyError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=[
        RotatingFileHandler(args.data_dir / "lab.log", maxBytes=1024 * 1024, backupCount=1, encoding="utf-8")])
    app = Application(args.data_dir)
    server = create_server(app, args.port)
    address = "http://127.0.0.1:" + str(server.server_port)
    session_file.write_text(json.dumps(dict(url=address, token=app.token, pid=os.getpid())), encoding="utf-8")
    logging.info("Kadr Lab started.")
    if not args.no_browser:
        webbrowser.open(address + "/#token=" + app.token)
    try:
        server.serve_forever(poll_interval=.25)
    finally:
        app.torrserver.close()
        app.stop()
        app.engine.close()
        server.server_close()
        session_file.unlink(missing_ok=True)
        logging.info("Kadr Lab stopped.")


if __name__=="__main__":
    main()
