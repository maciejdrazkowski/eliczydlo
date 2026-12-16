"""Wydruk dokumentacji przyjętych zasad (polityki) rachunkowości, UoR art. 10.

Tekst składa się wyłącznie z tego, co program ma zapisane: wiersza polityki,
planu kont czynnego na dzień, osoby odpowiedzialnej za księgi i nazw
jednostki oraz programu. Czego program nie ma, to wydruk mówi wprost. Metody
wyceny nie wolno wstawić domyślną, bo wtedy dokumentacja opisywałaby decyzję,
której nikt nie podjął.

Wydruk nie niesie daty wygenerowania. Ten sam stan bazy ma dać ten sam tekst,
tak jak plik eksportu, a data sporządzenia wydruku jest w dzienniku zdarzeń.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import TYPE_CHECKING

from eliczydlo.ksiegi import osoba as ksiegi_osoba
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.ksiegi import polityka as ksiegi_polityka

if TYPE_CHECKING:
    from eliczydlo.ksiegi.plan_kont import Konto

_BRAK_METODY = (
    "Brak wpisu: metoda wyceny nie została zapisana w polityce. Wpisz ją "
    "poleceniem `ksiegi polityka ustal` z opcją --metoda-wyceny; do tego czasu "
    "ta część dokumentacji nie jest kompletna."
)

_SPOSOB_PROWADZENIA = (
    "Księgi rachunkowe prowadzone są komputerowo w układzie dwóch stron (Wn i Ma): "
    "dziennik księgowań, księga główna każdego konta oraz zestawienie obrotów i "
    "sald. Każdy zapis ma numer w dzienniku, datę operacji, datę zaksięgowania, "
    "osobę odpowiedzialną za treść zapisu oraz typ dowodu, jeśli go wskazano. "
    "Zatwierdzony zapis nie podlega zmianie, a korektę wykonuje storno czerwone. "
    "Wydruk dziennika ma numerowane strony oraz sumy ciągłe przez cały rok."
)


def tekst(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    nazwa_jednostki: str,
    nazwa_programu: str,
) -> str:
    """Dokumentacja polityki obowiązującej na dzień. Bez polityki to odmowa
    (`ksiegi.polityka_nieustalona`): dokumentacja bez polityki opisywałaby
    zasady, których nikt nie przyjął."""
    polityka = ksiegi_polityka.obowiazujaca(conn, na_dzien)
    konta = ksiegi_plan_kont.konta(conn, na_dzien=na_dzien)
    osoba = ksiegi_osoba.obowiazujaca(conn, na_dzien)
    return "\n".join(
        _linie(
            polityka=polityka,
            konta=konta,
            osoba=osoba,
            na_dzien=na_dzien,
            nazwa_jednostki=nazwa_jednostki,
            nazwa_programu=nazwa_programu,
        )
    ) + "\n"


def _linie(
    *,
    polityka: ksiegi_polityka.PolitykaRachunkowosci,
    konta: list[Konto],
    osoba: ksiegi_osoba.OsobaKsiag | None,
    na_dzien: date,
    nazwa_jednostki: str,
    nazwa_programu: str,
) -> list[str]:
    do = "nadal" if polityka.obowiazuje_do is None else f"do {polityka.obowiazuje_do.isoformat()}"
    linie = [
        "Dokumentacja przyjętych zasad (polityki) rachunkowości",
        f"Jednostka: {nazwa_jednostki}",
        f"Stan na dzień: {na_dzien.isoformat()}",
        "",
        "1. Podstawa obowiązywania",
        f"Polityka obowiązuje od {polityka.obowiazuje_od.isoformat()} {do}.",
        f"Uchwała z dnia {polityka.uchwala_data.isoformat()}: {polityka.uchwala_oznaczenie}.",
        f"Załącznik nr {polityka.zalacznik_sprawozdania} do ustawy o rachunkowości, "
        f"rachunek zysków i strat: wariant {polityka.wariant_rzis}.",
        "",
        "2. Zasady: uproszczenia",
    ]
    linie += [f"- {zdanie}." for zdanie in polityka.uproszczenia]
    linie += [
        "",
        "3. Metody wyceny",
        polityka.metoda_wyceny.strip() if polityka.metoda_wyceny else _BRAK_METODY,
        "",
        f"4. Zakładowy plan kont (konta czynne na dzień {na_dzien.isoformat()})",
    ]
    linie += [
        f"{k.numer} | {k.nazwa} | zespół {k.zespol} | {k.rodzaj} | saldo {k.typ_salda}"
        for k in konta
    ]
    linie += [
        "",
        "5. Sposób prowadzenia ksiąg",
        _SPOSOB_PROWADZENIA,
    ]
    if osoba is None:
        linie.append(
            "Osoba odpowiedzialna za zapisy: nie wskazano. Wskaż ją poleceniem "
            "`ksiegi osoba ustal` (UoR art. 14 ust. 4)."
        )
    else:
        linie.append(
            f"Osoba odpowiedzialna za zapisy od {osoba.od.isoformat()}: {osoba.nazwa}."
        )
    linie += ["", "6. Program", nazwa_programu]
    return linie
