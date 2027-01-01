"""Zapis i odczyt obiektów porównania: typy wracają takie, jakie były."""

from datetime import date
from pathlib import Path

from porownanie.model import Chwila, Obserwacja, Pytanie, Przypadek, Rodzaj, Roznica
from porownanie.zapis import wczytaj, zapisz


def test_przypadek_wraca_z_datami_i_krotkami(tmp_path: Path) -> None:
    przypadek = Przypadek(
        id="przyklad:pit/zaliczka_liniowa/004",
        modul="pit",
        na_dzien=date(2026, 10, 31),
        cechy=("JDG", "KPIR", "LINIOWY", "CZYNNY"),
        dane=(("pozycje.0.netto", "1500.00"), ("rodzaj", "PIT_ZALICZKA")),
        brak=("uregulowano",),
        pola=("zaliczka",),
    )
    plik = tmp_path / "przypadki.json"

    zapisz(plik, (przypadek,))

    assert wczytaj(plik, Przypadek) == (przypadek,)


def test_roznica_wraca_z_obserwacjami_i_rodzajem(tmp_path: Path) -> None:
    roznica = Roznica(
        przypadek="przyklad:pit/zaliczka_liniowa/004",
        pole="zaliczka",
        stary=Obserwacja("zaliczka", Rodzaj.KWOTA, "286.00"),
        nowy=Obserwacja("zaliczka", Rodzaj.KWOTA, "285.00"),
    )
    plik = tmp_path / "roznice.json"

    zapisz(plik, (roznica,))

    assert wczytaj(plik, Roznica) == (roznica,)


def test_pytanie_wraca_z_chwila(tmp_path: Path) -> None:
    pytanie = Pytanie(
        nr=3,
        modul="pit",
        na_dzien=date(2026, 10, 31),
        chwila=Chwila.NA_KONCU,
        co="zaliczka",
        dane=(("okres", "2026-09"),),
        pola=("zaliczka",),
        zalezy_od=(),
    )
    plik = tmp_path / "pytania.json"

    zapisz(plik, (pytanie,))

    assert wczytaj(plik, Pytanie) == (pytanie,)


def test_pusta_lista_wraca_jako_pusta_krotka(tmp_path: Path) -> None:
    plik = tmp_path / "puste.json"

    zapisz(plik, ())

    assert wczytaj(plik, Roznica) == ()
