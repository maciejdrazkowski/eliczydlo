"""Ramka okna z atrapą okna zapisu. Tylko do testu próby, nie do programu.

Ramka nie ma trybu testowego, więc ten skrypt podmienia dwie rzeczy przed `main`:
- `webview.Window.create_file_dialog`: zwraca ścieżkę podaną pierwszym argumentem zamiast pokazać okno
  systemowe. To jedyne miejsce, przez które most zapisu pyta o miejsce, więc jest to ta sama droga co w programie.
- `zapytaj_systemowo` ramki: „Czy widzisz stronę programu?” dostaje „tak”, a „Otworzyć plik?” dostaje „nie”,
  więc plik nie jest otwierany.

Wywołanie: `ramka_z_atrapa_zapisu.py CEL -- PROGRAM... -- ARGUMENTY...`, czyli argumenty ramki po CEL.

Każde wywołanie okna zapisu i pytania trafia do `dziennik-okna.json` obok CEL. Odpowiedź do strony może nie
wrócić (WebKitGTK), więc to dziennik po stronie Pythona mówi, co program faktycznie zrobił.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path
from types import ModuleType

RAMKA = Path(__file__).resolve().parents[2] / "eliczydlo" / "okno" / "ramka.py"
NAZWA_DZIENNIKA = "dziennik-okna.json"
_blokada = threading.Lock()


def _zapisz_w_dzienniku(katalog: Path, wpis: dict[str, object]) -> None:
    with _blokada:
        plik = katalog / NAZWA_DZIENNIKA
        wpisy: list[object] = json.loads(plik.read_text(encoding="utf-8")) if plik.exists() else []
        wpisy.append(wpis)
        plik.write_text(json.dumps(wpisy, ensure_ascii=False), encoding="utf-8")


def zainstaluj(cel: Path) -> ModuleType:
    """Ładuje ramkę z pliku i podmienia okno zapisu na `cel`. Zwraca załadowany moduł ramki."""
    import webview

    spec = importlib.util.spec_from_file_location("ramka", RAMKA)
    if spec is None or spec.loader is None:
        raise ImportError(f"Nie da się załadować {RAMKA}.")
    ramka = importlib.util.module_from_spec(spec)
    # Dataclass ze `slots=True` szuka modułu w `sys.modules` przy definicji, więc moduł rejestrujemy przed wykonaniem.
    sys.modules[spec.name] = ramka
    spec.loader.exec_module(ramka)

    def zapis(self: object, dialog_type: int, directory: str = "", allow_multiple: bool = False,
              save_filename: str = "", file_types: tuple[str, ...] = ()) -> tuple[str, ...] | None:
        # Inne okna (otwarcie pliku, wybór configu) tej próby nie używa.
        if dialog_type != webview.FileDialog.SAVE:
            return None
        _zapisz_w_dzienniku(cel.parent, {"okno": "zapis", "nazwa": save_filename})
        return (str(cel),)

    def pytanie(_tytul: str, tresc: str) -> bool:
        odpowiedz = "Otworzyć" not in tresc
        _zapisz_w_dzienniku(cel.parent, {"okno": "pytanie", "tresc": tresc, "odpowiedz": odpowiedz})
        return odpowiedz

    def komunikat(_tytul: str, tresc: str) -> None:
        # Prawdziwe okno systemowe czekałoby na kliknięcie i zatrzymało próbę.
        _zapisz_w_dzienniku(cel.parent, {"okno": "komunikat", "tresc": tresc})

    webview.Window.create_file_dialog = zapis
    ramka.zapytaj_systemowo = pytanie
    ramka.komunikat_systemowy = komunikat
    return ramka


def main(argv: list[str]) -> int:
    ramka = zainstaluj(Path(argv[0]))
    return ramka.main(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
