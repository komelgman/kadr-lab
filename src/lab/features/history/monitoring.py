"""Explicit local start of the archive dashboards. No inference or session access."""
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import sys


START_LOCK = threading.Lock()
# The installed launcher isolates the model environment after importing this module.
_USER_LOCAL = os.environ.get("LOCALAPPDATA")
DASHBOARDS = {"overview":"kadr-replay", "playback":"kadr-playback",
              "traces":"kadr-traces", "detail":"kadr-detail"}
COMPOSE = ["compose","--file","compose.yaml","--project-name","kadr-local"]
HIDDEN = getattr(subprocess,"CREATE_NO_WINDOW",0)


def stand_folder(root):
    root = Path(root)
    # An installed application can itself be named src. Keep its payload local.
    if (root.name == "src" and not (root / "runtime").exists()
            and not (root / "installation.json").exists()
            and (root / "requirements-control.txt").is_file()
            and (root.parent / "assets/repository.txt").is_file()):
        root = root.parent
    folder = root/"infra"/"observability"
    files = ["compose.yaml","provider.yaml",*(f"dashboards/{key}.json" for key in DASHBOARDS)]
    if not all((folder/file).is_file() for file in files):
        raise ValueError("Неполный комплект мониторинга. Установите лабораторию с файлами стенда.")
    return folder


def probe(port,path):
    connection = http.client.HTTPConnection("127.0.0.1",port,timeout=5)
    try:
        connection.request("GET",path)
        response = connection.getresponse()
        return response.status,response.read(512*1024)
    finally:
        connection.close()


def ready():
    # Only a provisioned Kadr instance and a live OTLP HTTP receiver count as ready.
    try:
        if probe(14318,"/kadr/ready") != (200,b"kadr-local-v2"):
            return False
        status,body = probe(14318,"/kadr/otlp")
        if status!=405 or b"POST" not in body:
            return False
        for uid in DASHBOARDS.values():
            status,body = probe(13000,"/api/dashboards/uid/"+uid)
            if status!=200 or json.loads(body)["dashboard"]["uid"]!=uid:
                return False
        return True
    except (OSError,http.client.HTTPException,KeyError,ValueError,TypeError):
        return False


def run(cmd,folder,timeout):
    env = dict(os.environ,WSL_UTF8="1")
    if Path(cmd[0]).name.lower()=="docker.exe":
        env["PATH"] = str(Path(cmd[0]).parent)+os.pathsep+env.get("PATH","")
        env.pop("DOCKER_CONTEXT",None)
        env.pop("DOCKER_HOST",None)
    return subprocess.run(cmd,cwd=folder,stdin=subprocess.DEVNULL,capture_output=True,
                          timeout=timeout,creationflags=HIDDEN,env=env)


def distributions(wsl,running):
    try:
        result = run([wsl,"--list","--quiet"]+(["--running"] if running else []),None,8)
    except (OSError,subprocess.TimeoutExpired):
        return []
    if result.returncode:
        return []
    raw = result.stdout
    names = raw.decode("utf-16-le" if b"\0" in raw else "utf-8",errors="replace").splitlines()
    return [n.strip() for n in names if re.fullmatch(r"[\w][\w.-]*",n.strip())
            and not n.strip().lower().startswith("docker-desktop")]


def docker_cli():
    for base,rel in ((os.environ.get("ProgramFiles"),"Docker/Docker/resources/bin/docker.exe"),
                     (_USER_LOCAL,"Programs/DockerDesktop/resources/bin/docker.exe")):
        if base and (Path(base)/rel).is_file():
            return str(Path(base)/rel)
    return shutil.which("docker.exe")


def supported(version,minimum_minor):
    match = re.match(rb"v?(\d+)[.](\d+)",version.strip())
    return bool(match and tuple(map(int,match.groups())) >= (2,minimum_minor))


def candidates():
    # Pin local sockets. A remote Docker context cannot publish on this machine's loopback.
    docker = docker_cli()
    if docker:
        yield [docker,"--host","npipe:////./pipe/docker_engine"],False
    wsl = shutil.which("wsl.exe")
    if wsl:
        running = distributions(wsl,True)
        dedicated = [n for n in distributions(wsl,False) if n.lower().endswith("-docker") and n not in running]
        for name in running+dedicated:
            yield [wsl,"--distribution",name,"--exec","docker","--host","unix:///var/run/docker.sock"],True


def isolated_container(cmd,folder):
    # Pin both exec and wait to the inspected instance, even across Compose restarts.
    info = run([*cmd,"inspect","--format","{{.Id}} {{.HostConfig.NetworkMode}} {{.Config.Image}}","kadr-local-lgtm-1"],folder,10)
    match = re.fullmatch(rb"([0-9a-f]{64}) none (\S+)",info.stdout.strip())
    if info.returncode or not match:
        raise ValueError("Не подтверждена сетевая изоляция LGTM. Проверьте конфигурацию стенда.")
    image = re.search(rb"(?m)^ +image: +(grafana/otel-lgtm:[^\s]+@sha256:[0-9a-f]{64})\s*$",
                      (folder/"compose.yaml").read_bytes())
    if not image or image[1]!=match[2]:
        raise ValueError("Образ LGTM отличается от поставки. Проверьте версию стенда в infra/observability.")
    return match[1].decode()


def connect_local(cmd,folder):
    container = isolated_container(cmd,folder)
    child = subprocess.Popen([sys.executable,"-I","-B",str(Path(__file__).with_name("local_lgtm.py")),
                              container,*cmd],cwd=folder,creationflags=HIDDEN,
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        child.wait(timeout=.6)
    except subprocess.TimeoutExpired:
        return
    raise ValueError("Не удалось открыть локальный доступ к LGTM. Освободите порты 13000 и 14318.")

def start(root):
    if not START_LOCK.acquire(blocking=False):
        raise ValueError("Запуск уже идёт. Дождитесь готовности стенда.")
    try:
        if ready():
            return dict(status="ready",started=False)
        folder = stand_folder(root)
        for cmd,wsl in candidates():
            try:
                check = run([*cmd,"info","--format","{{.OSType}}"],folder,12)
                if check.returncode or check.stdout.strip()!=b"linux":
                    continue
                server = run([*cmd,"version","--format","{{.Server.Version}}"],folder,10)
                major = re.match(rb"(\d+)[.]", server.stdout.strip())
                if server.returncode or not major or int(major[1])<28:
                    continue
                version = run([*cmd,"compose","version","--short"],folder,10)
                if version.returncode==0 and supported(version.stdout,20):
                    break
            except (OSError,subprocess.TimeoutExpired):
                continue
        else:
            raise ValueError("Запустите Docker Desktop с Linux-контейнерами или Docker в WSL. Нужны Docker Engine 28+ и Compose 2.20+.")
        try:
            # Validate even an existing stopped service before giving it a chance to run.
            created = run([*cmd,*COMPOSE,"create","--no-recreate","--pull","missing","lgtm"],folder,900)
            if created.returncode:
                raise ValueError("Docker не создал стенд. Проверьте доступ к образу LGTM и конфигурацию Compose.")
            isolated_container(cmd,folder)
            result = run([*cmd,*COMPOSE,"up","-d","--no-recreate","--pull","missing",
                          "--wait","--wait-timeout","180","lgtm"],folder,900)
            if result.returncode:
                error = result.stderr.lower()
                if b"already allocated" in error or b"address already in use" in error or b"ports are not available" in error:
                    raise ValueError("Для стенда нужны свободные порты 13000 и 14318. Проверьте, не заняты ли они.")
                raise ValueError("Docker не запустил стенд. Проверьте доступ к образу LGTM и журнал docker compose logs.")
            connect_local(cmd,folder)
        except (OSError,subprocess.TimeoutExpired):
            raise ValueError("Запуск Docker не подтверждён. Проверьте состояние Docker и повторите попытку.") from None
        for _ in range(30):
            if ready():
                return dict(status="ready",started=True)
            time.sleep(1)
        raise ValueError("Стенд запущен, но панели Grafana или приёмник телеметрии пока недоступны. Повторите проверку.")
    finally:
        START_LOCK.release()


if __name__=="__main__":
    print(start(Path(__file__).resolve().parents[3]))
