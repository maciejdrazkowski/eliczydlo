"""Firma F02 z modułem rdzen: stary program zapisuje wpłatę, nowy silnik buduje ją z kopii i sumuje.

Baza starego programu powstaje w katalogu tymczasowym, bo pod pytest bezpiecznik odmawia bazy poza nim.
Config bierze nazwę, NIP i początek działalności z `firma.toml` w repo, a nie z gotowego pliku.
"""

import json
import tomllib
from pathlib import Path

from eliczydlo.core.db import migruj, polacz
from eliczydlo.core.podmiot import zapisz_podmiot
from porownanie import stare, strona_nowa, strony

FIRMA = Path(strony.__file__).resolve().parent / "firmy" / "F02" / "firma.toml"


def _przygotuj(katalog: Path) -> None:
    firma = tomllib.loads(FIRMA.read_text(encoding="utf-8"))
    # Forma `JDG` z cech firmy odpowiada wartości `jdg` w config.toml.
    (katalog / "config.toml").write_text(
        f'[firma]\nnazwa = "{firma["nazwa"]}"\nnip = "{firma["nip"]}"\nforma_prawna = "jdg"\n\n'
        '[sciezki]\nbaza_danych = "stara.sqlite"\n\n'
        f"[dzialalnosc]\ndata_rozpoczecia = {firma['okres'][0]['od']}\n",
        encoding="utf-8",
    )
    conn = polacz(katalog / "stara.sqlite")
    try:
        migruj(conn)
        zapisz_podmiot(conn, firma["nip"], firma["nazwa"])
    finally:
        conn.close()


def _odpowiedz(plik: Path) -> list[dict[str, object]]:
    return json.loads(plik.read_text(encoding="utf-8"))


def test_stary_program_sumuje_wplate_f02(tmp_path: Path) -> None:
    _przygotuj(tmp_path)

    stare.stary("F02", tmp_path)

    assert _odpowiedz(tmp_path / strony.PLIK_ODPOWIEDZI_STAREGO) == [
        {
            "przypadek": "firma:F02/rdzen/001",
            "pola": ["suma"],
            "obserwacje": [{"pole": "suma", "rodzaj": "KWOTA", "wartosc": "100.00"}],
        }
    ]


def test_nowy_silnik_sumuje_wplate_f02_z_kopii(tmp_path: Path) -> None:
    _przygotuj(tmp_path)
    stare.stary("F02", tmp_path)

    strona_nowa.nowy("F02", tmp_path)

    assert _odpowiedz(tmp_path / strony.PLIK_ODPOWIEDZI_NOWEGO) == [
        {
            "przypadek": "firma:F02/rdzen/001",
            "pola": ["suma"],
            "obserwacje": [{"pole": "suma", "rodzaj": "KWOTA", "wartosc": "100.00"}],
        }
    ]
