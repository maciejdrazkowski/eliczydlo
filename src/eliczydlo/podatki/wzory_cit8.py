"""Wzory zeznania CIT-8 rozstrzygane per rok podatkowy.

Rok podatkowy wskazuje dokładnie jeden wzór i jedną wersję schematu XML
z Centralnego Repozytorium Wzorów (crd.gov.pl). Dla roku bez wpisu niżej
program odmawia (`podatki.brak_wzoru_dla_roku`) i nie przypisuje
najbliższego znanego wzoru (reguła twarda 5 eLiczydła). Wzory wcześniejsze
niż CIT-8(35) nie zastępują wzoru za 2026 r.: CIT-8(31) z archiwum MF jest
z 2022 r., a MF podaje CIT-8(34) jako wersję za 2025 r.

Stan: wzór za 2026 to CIT-8(35), wersja schematu 1-0E, wyróżnik
`http://crd.gov.pl/wzor/2026/10/16/14409/`. Pliki schematu i załączników
leżą w `core/schematy_xsd/` bajt w bajt z crd.gov.pl (opis w README tego
katalogu).
"""

from __future__ import annotations

from dataclasses import dataclass

from eliczydlo.bledy import PodatkiError


@dataclass(frozen=True)
class WzorCit8:
    rok: int
    #: `targetNamespace` schematu głównego; korzeń `Deklaracja` leży w nim.
    przestrzen_nazw: str
    #: Nazwa pliku schematu głównego w `core/schematy_xsd/`.
    plik_xsd: str
    #: Wartość `KodFormularza` i stała `kodSystemowy` (`CIT-8 (35)`).
    kod_systemowy: str
    #: Wartość `WariantFormularza` w nagłówku deklaracji (wariant wzoru).
    wariant: str
    #: Adres wzoru w CRD — skąd jest schemat.
    zrodlo: str


WZORY: dict[int, WzorCit8] = {
    2026: WzorCit8(
        rok=2026,
        przestrzen_nazw="http://crd.gov.pl/wzor/2026/10/16/14409/",
        plik_xsd="CIT-8(35)_v1-0E_schemat.xsd",
        kod_systemowy="CIT-8 (35)",
        wariant="35",
        zrodlo="http://crd.gov.pl/wzor/2026/10/16/14409/",
    ),
}


def wzor_dla_roku(rok: int) -> WzorCit8:
    try:
        return WZORY[rok]
    except KeyError:
        raise PodatkiError(
            f"Program nie zna wzoru zeznania CIT-8 za rok {rok} (znane lata: "
            f"{', '.join(str(r) for r in sorted(WZORY))}). Wzór i schemat XML "
            "publikuje Ministerstwo Finansów w Centralnym Repozytorium Wzorów "
            "(crd.gov.pl). Program nie użyje wzoru z innego roku; dodaj wpis w "
            "`podatki/wzory_cit8.py` po publikacji schematu.",
            kod="podatki.brak_wzoru_dla_roku",
        ) from None
