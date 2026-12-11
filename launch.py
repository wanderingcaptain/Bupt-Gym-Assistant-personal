import asyncio
import ctypes
import sys
import threading
import webbrowser

import pystray
import uvicorn
from PIL import Image, ImageDraw

from gym.engine import Engine
from gym.security import Pairing, address, tls_files
from gym.storage import HOME, Store
from gym.web import certificate_app, create_app

URL = "http://127.0.0.1:8432/"


def main():
    import win32api
    import win32event

    mutex = win32event.CreateMutex(None, False, "Local\\BUPT-GYM-8432")
    if win32api.GetLastError() == 183:
        webbrowser.open(URL)
        return
    db = Store()
    ip = address()
    pair = Pairing(db, ip)
    image = Image.new("RGB", (64, 64), "#0c9487")
    draw = ImageDraw.Draw(image)
    for x, y, h in [(8, 23, 18), (16, 13, 38), (41, 13, 38), (50, 23, 18)]:
        draw.rounded_rectangle((x, y, x + 6, y + h), 3, fill="white")
    draw.rectangle((16, 29, 47, 35), fill="white")
    stop = threading.Event()
    icon = pystray.Icon(
        "BUPT GYM",
        image,
        "北邮体育 · BUPT GYM",
        pystray.Menu(
            pystray.MenuItem(
                "打开场馆首页", lambda: webbrowser.open(URL), default=True
            ),
            pystray.MenuItem(
                "手机配对 · " + pair.url, lambda: webbrowser.open(URL + "#settings")
            ),
            pystray.MenuItem("退出服务", lambda: stop.set()),
        ),
    )
    engine = Engine(db, lambda msg: icon.notify(msg, "BUPT GYM"))
    app = create_app(engine, pair)

    async def serve():
        def server(application, host, port, **kwargs):
            return uvicorn.Server(
                uvicorn.Config(
                    application,
                    host=host,
                    port=port,
                    proxy_headers=False,
                    access_log=False,
                    log_level="warning",
                    log_config=None,
                    ws="none",
                    timeout_graceful_shutdown=3,
                    **kwargs,
                )
            )

        local = server(app, "127.0.0.1", 8432)
        servers = [local]
        if ip != "127.0.0.1":
            servers.extend(
                [
                    server(app, ip, 8433, lifespan="off", **tls_files(HOME, ip)),
                    server(certificate_app(pair), ip, 8434, lifespan="off"),
                ]
            )
        jobs = [asyncio.create_task(s.serve()) for s in servers]
        opened = False
        while not stop.is_set() and not any(j.done() for j in jobs):
            if local.started and not opened:
                if "--no-browser" not in sys.argv:
                    webbrowser.open(URL)
                opened = True
            await asyncio.sleep(0.25)
        for s in servers:
            s.should_exit = True
        await asyncio.gather(*jobs)

    def worker():
        try:
            asyncio.run(serve())
        except (Exception, SystemExit) as err:
            ctypes.windll.user32.MessageBoxW(
                0,
                "服务启动失败，请检查 8432–8434 端口和网络。" + type(err).__name__,
                "BUPT GYM",
                16,
            )
        finally:
            icon.stop()

    thread = threading.Thread(target=worker)

    def setup(tray):
        tray.visible = True
        thread.start()

    icon.run(setup)
    stop.set()
    thread.join()
    mutex.Close()


if __name__ == "__main__":
    main()
