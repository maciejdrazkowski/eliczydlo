"""Ramka okna z atrapą okna zapisu. Tylko do testu próby, nie do programu.

Ramka nie ma trybu testowego, więc ten skrypt podmienia dwie rzeczy przed `main`:
- `webview.Window.create_file_dialog`: zwraca ścieżkę podaną pierwszym argumentem zamiast pokazać okno
  systemowe. To jedyne miejsce, przez które most zapisu pyta o miejsce, więc jest to ta sama droga co w programie.
- `zapytaj_systemowo` ramki: „Czy widzisz stronę programu?” dostaje „tak”, a „Otworzyć plik?” dostaje „nie”,
  więc plik nie jest otwierany.

Wywołanie: `ramka_z_atrapa_zapisu.py CEL -- PROGRAM... -- ARGUMENTY...`, czyli argumenty ramki po CEL.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

RAMKA = Path(__file__).resolve().parents[2] / "eliczydlo" / "okno" / "ramka.py"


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
        return (str(cel),)

    def pytanie(_tytul: str, tresc: str) -> bool:
        return "Otworzyć" not in tresc

    webview.Window.create_file_dialog = zapis
    ramka.zapytaj_systemowo = pytanie
    return ramka


def main(argv: list[str]) -> int:
    ramka = zainstaluj(Path(argv[0]))
    return ramka.main(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
