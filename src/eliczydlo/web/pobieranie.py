"""Pobieranie plików (PDF, CSV, XML, ZIP) przez stronę.

Zasada: ścieżka pliku pochodzi z WYNIKU ADAPTERA (`Path` zwrócony przez
`klienci.polecenia.*`) albo z kolumny bazy zapisanej przez program —
nigdy z formularza ani z adresu. Mimo to `odpowiedz_plikiem` sprawdza,
że plik leży w katalogach danych podmiotu (`dozwolone_korzenie`):
symlink albo ścieżka z `..` prowadząca poza nie kończy się 403, a
nie oddaniem pliku.

Odpowiedź ma `Content-Disposition: attachment` (nazwa także w postaci
`filename*=UTF-8''…`), a `nosniff` i `no-store` dokłada middleware strony.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response

from eliczydlo.klienci.korzenie_plikow import dozwolone_korzenie
from eliczydlo.web.formaty import tekst
from eliczydlo.web.strony import SZABLONY

__all__ = ["TYPY_PLIKOW", "dozwolone_korzenie", "odpowiedz_plikiem", "odpowiedz_wyniku_pliku"]

#: Rozszerzenia, które strona w ogóle oddaje, i ich typy. Nieznane
#: rozszerzenie to 415 (nie zgadujemy typu).
TYPY_PLIKOW: dict[str, str] = {
    ".pdf": "application/pdf",
    ".csv": "text/csv; charset=utf-8",
    ".xml": "application/xml",
    ".zip": "application/zip",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json",
    ".ics": "text/calendar; charset=utf-8",
    ".png": "image/png",
}

_NAZWA_NIEDOZWOLONA = re.compile(r"[\x00-\x1f\x7f/\\]")


def odpowiedz_wyniku_pliku(
    request: Request, wynik: dict[str, Any], stan: str, tytul: str, korzenie: Iterable[Path]
) -> Response:
    """Wynik operacji jednorazowej jako pobranie: `wynik["plik"]` idzie jako załącznik,
    a `wynik["blad"]` (np. brak danych do wydruku) wraca jako komunikat, nie plik."""
    if "blad" in wynik:
        return SZABLONY.TemplateResponse(
            request,
            "_wynik.html",
            {"tytul": tytul, "tekst": tekst(wynik["blad"]), "blad": True, "powtorka": stan == "powtorka"},
            status_code=409 if stan == "w_toku" else 400,
        )
    return odpowiedz_plikiem(Path(wynik["plik"]), korzenie=korzenie)


def odpowiedz_plikiem(
    sciezka: Path, *, korzenie: Iterable[Path], nazwa: str | None = None
) -> FileResponse:
    """Plik jako załącznik. `sciezka` z adaptera; `korzenie` zwykle
    `dozwolone_korzenie(cfg)`; `nazwa` opcjonalna nazwa pobieranego pliku
    (domyślnie nazwa pliku z dysku)."""
    try:
        plik = sciezka.resolve(strict=True)
    except (OSError, RuntimeError) as blad:
        raise HTTPException(status_code=404, detail="Pliku nie ma na dysku.") from blad
    if not plik.is_file():
        raise HTTPException(status_code=404, detail="Pliku nie ma na dysku.")
    if not any(plik.is_relative_to(k.resolve()) for k in korzenie):
        raise HTTPException(status_code=403, detail="Plik leży poza katalogami danych podmiotu.")
    typ = TYPY_PLIKOW.get(plik.suffix.lower())
    if typ is None:
        raise HTTPException(status_code=415, detail=f"Typ pliku {plik.suffix!r} nie jest oddawany przez stronę.")
    pobierana = nazwa if nazwa is not None else plik.name
    if not pobierana or _NAZWA_NIEDOZWOLONA.search(pobierana):
        raise HTTPException(status_code=400, detail="Zła nazwa pobieranego pliku.")
    return FileResponse(plik, media_type=typ, filename=pobierana, content_disposition_type="attachment")
