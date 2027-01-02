"""Zbycie składnika po likwidacji działalności albo otrzymanego w związku z likwidacją spółki: czy sprzedaż wymaga KPiR."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.kpir.dane_srodki import DaneSprzedazy
from eliczydlo.moduly.kpir.podstawy import PIT_24A_3, PIT_24A_3_4A, PIT_24A_3_4B
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Pierwszy dzień, od którego program zna brzmienie art. 24a ust. 3 pkt 4, na którym opiera się ta reguła.
OD_SPRZEDAZY = date(2025, 1, 9)

KODY_ODMOW: tuple[str, ...] = ("kpir.nie_prowadzi_kpir",)

_GDY_KPIR = Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KPIR,))
_GDY_INNE_KSIEGI = Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU, Ksiega.KSIEGI_RACHUNKOWE))


def sprzedaz_po_likwidacji(r: Rachunek, d: DaneSprzedazy) -> Obliczenie:
    # Bez daty likwidacji działalność trwa i zbycie nie może być po likwidacji.
    po_likwidacji = d.data_likwidacji is not None and r.porownaj_dni(
        "po_likwidacji", "Zbycie po dniu likwidacji", d.data_zbycia, Relacja.WIEKSZE, d.data_likwidacji,
        (PIT_24A_3_4A,),
    )
    # Składnik otrzymany w związku z likwidacją spółki ma ten sam skutek co zbycie po likwidacji (lit. b).
    wymaga_ksiegi = not (po_likwidacji or d.otrzymany_z_likwidacji_spolki)
    r.ustal(
        "wymaga_ksiegi", "Sprzedaż wymaga prowadzenia KPiR", wymaga_ksiegi,
        "Zbycie po likwidacji albo składnika z likwidacji spółki nie wymaga księgi", (PIT_24A_3_4A, PIT_24A_3_4B),
    )
    return r.wynik()


WYBOR_SPRZEDAZY_PO_LIKWIDACJI = Wybor[DaneSprzedazy](
    klucz="kpir.sprzedaz_po_likwidacji",
    od=OD_SPRZEDAZY,
    wiersze=(
        Wiersz(gdy=_GDY_KPIR, regula=sprzedaz_po_likwidacji, okno=Okno(OD_SPRZEDAZY, None)),
        Brak(
            gdy=_GDY_INNE_KSIEGI,
            stan=Stan.NIE_DOTYCZY,
            kod="kpir.nie_prowadzi_kpir",
            komunikat="Firma nie prowadzi KPiR.",
            co_dalej="Nic nie trzeba robić.",
            okno=Okno(OD_SPRZEDAZY, None),
            przepisy=(PIT_24A_3,),
        ),
    ),
)
