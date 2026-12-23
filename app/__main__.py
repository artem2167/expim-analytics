import argparse
import socket
import sys

import uvicorn

from . import seed

# Консоль Windows без кириллицы не должна мешать запуску.
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(errors="replace")

parser = argparse.ArgumentParser(prog="python -m app")
parser.add_argument("--port", type=int, default=8000)
parser.add_argument("--reset", action="store_true",
                    help="удалить введённые данные и вернуть исходные из задания")
args = parser.parse_args()

with socket.socket() as probe:
    if probe.connect_ex(("127.0.0.1", args.port)) == 0:
        sys.exit(f"Порт {args.port} занят. Возможно, программа уже запущена: http://127.0.0.1:{args.port}\n"
                 f"Другой порт: добавьте --port {args.port + 1}")
try:
    seed.ensure(reset=args.reset)
except seed.OutdatedDatabase as e:
    sys.exit(f"{e}\nЧтобы создать её заново с данными из задания, добавьте --reset")

print(f"\n  Откройте http://127.0.0.1:{args.port}\n", flush=True)
uvicorn.run("app.main:app", host="127.0.0.1", port=args.port, log_level="warning")
