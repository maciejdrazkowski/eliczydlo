"""`python -m eliczydlo.worker` — proces kolejki (unit `eliczydlo-worker.service`).

Config wskazuje `ELICZYDLO_CONFIG` albo `--config`. Kończy się czysto na
SIGTERM (systemctl stop): bieżące zadanie dochodzi do końca, następne
już nie startuje.
"""

from __future__ import annotations

import argparse
import signal
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eliczydlo-worker")
    parser.add_argument("--config", default=None, metavar="PATH")
    args = parser.parse_args(argv)

    from eliczydlo.core import config as core_config
    from eliczydlo.klienci import sesja
    from eliczydlo.worker import petla

    stop = False

    def zatrzymaj(_numer: int, _ramka: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, zatrzymaj)
    try:
        cfg = core_config.wczytaj(sciezka_config=args.config)
        proxy = petla.przygotuj_proces()
        print(f"eliczydlo-worker: proxy {proxy}", flush=True)
        obsluzone = petla.pracuj(cfg, dalej=lambda: not stop)
    except (
        petla.KonfiguracjaWorkeraError,
        sesja.KonfiguracjaSesjiError,
        sesja.BazaPrzeniesionaError,
        sesja.BazaNieprzygotowanaError,
    ) as blad:
        print(f"BŁĄD: {blad}", file=sys.stderr)
        return 1
    print(f"eliczydlo-worker: zatrzymany, obsłużone zadania: {obsluzone}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
