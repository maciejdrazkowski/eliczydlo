"""PESEL nie idzie argumentem wiersza poleceń: zostaje w historii powłoki, na liście procesów i w dzienniku
`systemd-run` na serwerze. Polecenia `place` i `podatki pit36-ulgi` czytają go z wejścia standardowego.

Każdy przypadek ma wszystkie wymagane argumenty, więc przed poprawką parser przepuszcza PESEL, a po poprawce
odrzuca go jako nieznany argument (kod wyjścia 2, zanim cokolwiek otworzy w bazie).
"""

from __future__ import annotations

import pytest

from eliczydlo.__main__ import main
from tests.dane_zgloszenia import argumenty_cli

PESEL = "90010100009"


@pytest.mark.parametrize(
    "argv",
    [
        [
            "place", "pit11-adres", "--osoba", PESEL, "--miejscowosc", "Wieś",
            "--kod-pocztowy", "00-001", "--kod-urzedu", "1001",
        ],
        ["place", "pit11-wniosek", "--rok", "2026", "--osoba", PESEL, "--data", "2027-03-03"],
        ["place", "pit11-pobierz", "--rok", "2026", "--osoba", PESEL, "--do", "PIT-11.xml"],
        ["place", "osoba", "status", "--pesel", PESEL, "--prawo", "renta", "--stopien", "1", "--od", "2026-01-01"],
        ["place", "osoba", "dane", *argumenty_cli(), "--pesel", PESEL],
        ["place", "znacznik", "ustaw", "--pesel", PESEL, "--stopien", "lekki", "--od", "2026-01-01", "--podstawa", "x"],
        [
            "podatki", "pit36-ulgi", "dodaj", "--rok", "2026", "--rodzaj", "dziecko",
            "--imie", "Jan", "--nazwisko", "Testowy", "--data-urodzenia", "2015-05-01",
            "--miesiace", "12", "--odlicza", "podatnik", "--pesel", PESEL,
        ],
    ],
)
def test_pesel_argumentem_odrzuca_parser(argv):
    with pytest.raises(SystemExit) as blad:
        main(["--config", "nieistnieje.toml", *argv])

    assert blad.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["place", "pit11-adres"],
        ["place", "pit11-wniosek"],
        ["place", "osoba", "status"],
        ["place", "osoba", "dane"],
        ["place", "pit11-pobierz"],
        ["place", "znacznik", "ustaw"],
        ["place", "umowa", "dodaj"],
        ["podatki", "profil-ubezpieczonego"],
    ],
)
def test_pomoc_mowi_skad_bierze_sie_pesel(argv, capsys):
    # Pomoc samego polecenia ma mówić, skąd bierze się PESEL, a nie tylko lista poleceń grupy. Bez tego użytkownik
    # wpisze PESEL w wierszu poleceń i dostanie odmowę parsera.
    with pytest.raises(SystemExit) as blad:
        main(["--config", "nieistnieje.toml", *argv, "--help"])

    assert blad.value.code == 0
    wyjscie = " ".join(capsys.readouterr().out.split())
    assert "PESEL czyta się z wejścia standardowego" in wyjscie
