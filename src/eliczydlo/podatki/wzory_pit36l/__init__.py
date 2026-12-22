"""Wzory zeznania PIT-36L rozstrzygane per rok podatkowy.

Rok podatkowy wskazuje dokładnie jeden wariant wzoru i jedną wersję
schematu XML z Centralnego Repozytorium Wzorów (CRD). Dla roku bez wpisu
niżej program odmawia (`podatki.brak_wzoru_dla_roku`) i nie przypisuje
najbliższego znanego wzoru — ta sama zasada co `podatki.stawki` (README,
reguła twarda 5).

Stan: wzór za 2026
to nadal PIT-36L(21), schemat w wersji 2-0E (CRD ID 14379, „od dnia
1 stycznia 2026 r.”). Wersja 1-0E (CRD ID 13874) dotyczy dochodów od
2025 r. Struktura elementów obu wersji, z których korzysta generator
(`podatki.pit36l_xml`), jest identyczna (porównanie drzew obu XSD), a
tekst objaśnień w arkuszach stylu `styl.xsl` obu wzorów jest identyczny;
różnią się przestrzeń nazw, `wersjaSchemy`, dolna granica roku, limit
poz. 41 (12 900 zł / 14 100 zł) i wariant załącznika PIT/B ((22) / (23)).
Dlatego oba lata mają tu wpis, a generator jest jeden. Program nie ma
stawek na 2025 (`podatki.stawki`), więc wariant 1-0E jest osiągalny
wyłącznie z testu generatora, nie z bazy.
"""

from __future__ import annotations

from dataclasses import dataclass
from eliczydlo.bledy import PodatkiError


@dataclass(frozen=True)
class WzorPit36L:
    """Stałe jednego wariantu wzoru — tylko to, czym różnią się wersje
    schematu. Pozycje i ich kolejność są w `podatki.pit36l_xml`."""

    rok: int
    przestrzen_nazw: str
    plik_xsd: str
    wersja_schemy: str
    pitb_przestrzen_nazw: str
    pitb_kod_systemowy: str
    pitb_wariant: str
    pitb_wersja_schemy: str
    #: Załącznik „Uzasadnienie przyczyn korekty” (ORD-ZU) importowany przez schemat tego roku.
    #: Przestrzeń nazw i wersja zmieniają się między schematami, więc są tu, a nie w generatorze.
    ordzu_przestrzen_nazw: str
    ordzu_wersja_schemy: str
    #: Adres wzoru w CRD — skąd jest schemat i objaśnienia (`styl.xsl`).
    zrodlo: str
    #: Czy pozycje straty z lat ubiegłych (poz. 38 i 39) są sprawdzone na tym
    #: schemacie. Bez tego generator odmawia zeznania z odliczoną stratą.
    pozycje_straty_zweryfikowane: bool


def wzor_dla_roku(rok: int) -> WzorPit36L:
    from eliczydlo.podatki.wzory_pit36l import pit36l_21_v1_0e, pit36l_21_v2_0e

    wzory = {w.rok: w for w in (pit36l_21_v1_0e.WZOR, pit36l_21_v2_0e.WZOR)}
    try:
        return wzory[rok]
    except KeyError:
        raise PodatkiError(
            f"Program nie zna wzoru zeznania PIT-36L za rok {rok} (znane lata: "
            f"{', '.join(str(r) for r in sorted(wzory))}). Wzór i schemat XML "
            "publikuje Ministerstwo Finansów w Centralnym Repozytorium Wzorów "
            "(crd.gov.pl) — program nie użyje wzoru z innego roku. Zeznanie "
            "złóż ręcznie z wydruku `podatki pit36l --rok`, albo dodaj moduł "
            "wzoru w `podatki/wzory_pit36l/` po publikacji schematu.", kod="podatki.brak_wzoru_dla_roku"
        ) from None
