"""Reguła sprzedaży składnika majątku po likwidacji: czy sprzedaż jest przychodem z działalności."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_koniec import DaneZbyciaPoLikwidacji
from eliczydlo.moduly.rdzen.podstawy_koniec import (
    ORD_12_4,
    PIT_14_2_17_A,
    PIT_14_2_17_B,
    PIT_14_3_12_A,
    PIT_14_3_12_B,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Sześć lat w przepisie liczy się od stanu prawnego DU/1991/350 z 6.02.2024.
OD = date(2024, 2, 6)

KODY_ODMOW: tuple[str, ...] = ("rdzen.zbycie_przed_likwidacja",)


def zbycie_po_jdg(r: Rachunek, d: DaneZbyciaPoLikwidacji) -> Obliczenie:
    return _zbycie(r, d, (PIT_14_2_17_A, PIT_14_3_12_A))


def zbycie_po_spolce(r: Rachunek, d: DaneZbyciaPoLikwidacji) -> Obliczenie:
    return _zbycie(r, d, (PIT_14_2_17_B, PIT_14_3_12_B))


def _zbycie(r: Rachunek, d: DaneZbyciaPoLikwidacji, podstawy: tuple[Podstawa, ...]) -> Obliczenie:
    # Sprzedaż w dniu likwidacji albo wcześniej nie ma odczytu sześciu lat, więc program odmawia.
    if r.porownaj_dni(
        "przed_likwidacja",
        "Sprzedaż w dniu likwidacji albo wcześniej",
        r.dzien,
        Relacja.NIE_WIEKSZE,
        d.dzien_likwidacji,
        podstawy,
    ):
        raise Odmowa(
            "rdzen.zbycie_przed_likwidacja",
            "Sprzedaż jest przed końcem działalności.",
            "Rozlicz ją jak zwykłą sprzedaż.",
            pole="dzien_zbycia",
            przepisy=podstawy,
        )
    poczatek = r.poczatek_nastepnego_miesiaca(
        "liczy_od", "Początek sześciu lat", d.dzien_likwidacji, podstawy
    )
    # Koniec okresu to ostatni dzień, w którym sprzedaż jeszcze wlicza się w sześć lat (Ordynacja art. 12 § 4).
    koniec = r.przesun(
        "szesc_lat",
        "Koniec sześciu lat",
        poczatek,
        r.przepis("rdzen.zbycie_po_likwidacji_lata"),
        (*podstawy, ORD_12_4),
    )
    uplynelo = r.porownaj_dni(
        "uplynelo", "Sześć lat upłynęło przed dniem sprzedaży", r.dzien, Relacja.WIEKSZE, koniec, podstawy
    )
    r.ustal(
        "przychod_z_dzialalnosci",
        "Sprzedaż jest przychodem z działalności",
        not uplynelo or d.w_dzialalnosci,
        "Sprzedaż po upływie sześciu lat nie jest przychodem, chyba że następuje w wykonaniu działalności.",
        podstawy,
    )
    return r.wynik()


ZBYCIE_PO_LIKWIDACJI = Wybor[DaneZbyciaPoLikwidacji](
    klucz="rdzen.zbycie_po_likwidacji",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=zbycie_po_jdg, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)), regula=zbycie_po_spolce, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.zbycie_nie_spolka",
            komunikat="Ta zasada nie dotyczy spółki z o.o.",
            co_dalej="Majątek spółki rozlicza likwidacja spółki.",
            okno=Okno(OD, None),
        ),
    ),
)

WYBORY: tuple[Wybor[DaneZbyciaPoLikwidacji], ...] = (ZBYCIE_PO_LIKWIDACJI,)
