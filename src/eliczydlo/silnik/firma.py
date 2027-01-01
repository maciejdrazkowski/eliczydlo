"""Cechy firmy: forma, księgi, opodatkowanie i status VAT, z podziałem na okresy oraz wspólnicy spółki cywilnej."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres


class Forma(Enum):
    JDG = auto()
    SPOLKA_CYWILNA = auto()
    SPOLKA_ZOO = auto()


class Ksiega(Enum):
    KPIR = auto()
    EWIDENCJA_RYCZALTU = auto()
    KSIEGI_RACHUNKOWE = auto()


class Opodatkowanie(Enum):
    SKALA = auto()
    LINIOWY = auto()
    RYCZALT = auto()
    CIT = auto()
    CIT_ESTONSKI = auto()
    U_WSPOLNIKOW = auto()


class StatusVat(Enum):
    CZYNNY = auto()
    ZWOLNIONY = auto()


@dataclass(frozen=True, slots=True)
class Cechy:
    forma: Forma
    ksiega: Ksiega
    opodatkowanie: Opodatkowanie
    vat: StatusVat


@dataclass(frozen=True, slots=True)
class OkresCech:
    okno: Okno
    cechy: Cechy


@dataclass(frozen=True, slots=True)
class Wspolnik:
    id: str
    nazwa: str
    udzial_licznik: int
    udzial_mianownik: int
    opodatkowanie: Opodatkowanie
    okno: Okno


def _z_obu_statusow_vat(
    forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie
) -> tuple[Cechy, Cechy]:
    # Każdy układ form, ksiąg i opodatkowania występuje z obiema wartościami VAT.
    return (
        Cechy(forma, ksiega, opodatkowanie, StatusVat.CZYNNY),
        Cechy(forma, ksiega, opodatkowanie, StatusVat.ZWOLNIONY),
    )


# Zestawy cech, które program umie policzyć. Każdy układ występuje z obiema wartościami VAT.
DOPUSZCZALNE: tuple[Cechy, ...] = (
    *_z_obu_statusow_vat(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA),
    *_z_obu_statusow_vat(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY),
    *_z_obu_statusow_vat(Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.SKALA),
    *_z_obu_statusow_vat(Forma.JDG, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.LINIOWY),
    *_z_obu_statusow_vat(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT),
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW),
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW),
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.U_WSPOLNIKOW),
    *_z_obu_statusow_vat(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT),
    *_z_obu_statusow_vat(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI),
)

# Cechy wspólnika spółki cywilnej. Opodatkowanie bierze się od wspólnika, a forma, księga i VAT od spółki.
DOPUSZCZALNE_WSPOLNIKA: tuple[Cechy, ...] = (
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.SKALA),
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY),
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT),
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.SKALA),
    *_z_obu_statusow_vat(Forma.SPOLKA_CYWILNA, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.LINIOWY),
)


@dataclass(frozen=True, slots=True)
class Firma:
    id: str
    nazwa: str
    okresy: tuple[OkresCech, ...]
    wspolnicy: tuple[Wspolnik, ...] = ()

    def na_dzien(self, dzien: date) -> Cechy:
        for okres in self.okresy:
            if okres.okno.zawiera(dzien):
                return okres.cechy
        raise Odmowa(
            "firma.brak_cech",
            f"Firma nie ma cech na dzień {dzien:%d.%m.%Y}.",
            "Uzupełnij okresy działalności firmy o ten dzień.",
        )

    def podziel(self, okres: Okres) -> tuple[OkresCech, ...]:
        # Każdy okres firmy przycinamy do podanego okresu, żeby reguła liczyła tylko jego część.
        czesci: list[OkresCech] = []
        for okres_cech in self.okresy:
            przyciety = okres.przytnij(okres_cech.okno)
            if przyciety is not None:
                czesci.append(OkresCech(Okno(przyciety.od, przyciety.do), okres_cech.cechy))
        return tuple(czesci)

    def cechy_wspolnika(self, id: str, dzien: date) -> Cechy:
        wspolnik = next((w for w in self.wspolnicy if w.id == id and w.okno.zawiera(dzien)), None)
        if wspolnik is None:
            raise Odmowa(
                "firma.brak_wspolnika",
                f"Brak wspólnika {id} na dzień {dzien:%d.%m.%Y}.",
                "Dopisz wspólnika, którego okres obejmuje ten dzień.",
            )
        cechy_spolki = self.na_dzien(dzien)
        cechy = Cechy(
            cechy_spolki.forma,
            cechy_spolki.ksiega,
            wspolnik.opodatkowanie,
            cechy_spolki.vat,
        )
        if cechy not in DOPUSZCZALNE_WSPOLNIKA:
            raise Odmowa(
                "firma.wspolnik_nieobslugiwany",
                f"Program nie liczy wspólnika {id} przy tych cechach spółki i tym opodatkowaniu wspólnika.",
                "Sprawdź formę spółki, jej księgę i opodatkowanie wspólnika.",
            )
        return cechy
