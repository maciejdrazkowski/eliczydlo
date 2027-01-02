"""Usługa ZFŚS: zapis sposobu funduszu i liczb roku, odpis za rok z etatów na 1 stycznia.

Sposób funduszu siedzi w ustawieniu `place.zfss_dobrowolny`, a liczby roku w oświadczeniach `place.zfss`.
Reguły z `reguly_zfss` nic nie czytają, dane zbiera tu usługa.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place import usluga_umowy
from eliczydlo.moduly.place.dane_zfss import DaneZfss, PoliczZfss, TworzenieZfss, WynikZfss, ZapiszZfss, ZapisanyZfss
from eliczydlo.moduly.place.reguly_zfss import WYBOR_ZFSS
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

RODZAJ = "place.zfss"
KLUCZ_DOBROWOLNY = "place.zfss_dobrowolny"
KOD_PRZECIETNA_ZWYKLA = "przecietna_zwykla"
KOD_PRZECIETNA_SZCZEGOLNA = "przecietna_szczegolna"
KOD_NIEPELNOSPRAWNI = "niepelnosprawni"
_KODY_LICZB = (KOD_PRZECIETNA_ZWYKLA, KOD_PRZECIETNA_SZCZEGOLNA, KOD_NIEPELNOSPRAWNI)
# Nowe liczby roku zastępują poprzednie, więc stare oświadczenia cofa się z tym powodem.
_POWOD_NOWYCH_DANYCH = "Nowe dane roku."


def etaty_na_1_stycznia(k: Kontekst, rok: int) -> Decimal:
    # Średnia z jednego dnia to suma wymiarów umów obejmujących 1 stycznia.
    jan = date(rok, 1, 1)
    return usluga_umowy.etaty(k, Okres(jan, jan))[0]


def ustaw_zfss(k: Kontekst, p: ZapiszZfss) -> ZapisanyZfss:
    wartosc = "tak" if p.dobrowolny else "nie"
    okres = Okres.rok(p.rok)
    liczby = (
        (KOD_PRZECIETNA_ZWYKLA, p.przecietna_zwykla),
        (KOD_PRZECIETNA_SZCZEGOLNA, p.przecietna_szczegolna),
        (KOD_NIEPELNOSPRAWNI, p.niepelnosprawni_do_zwiekszenia),
    )
    with transakcja(k.conn):
        rdzen_zapisy.zmien_ustawienie(k, KLUCZ_DOBROWOLNY, wartosc, p.od)
        for poprzednie in rdzen_zapisy.oswiadczenia(k, RODZAJ, okres):
            rdzen_zapisy.cofnij_oswiadczenie(k, poprzednie.id, _POWOD_NOWYCH_DANYCH)
        dzis = k.zegar.dzis()
        for kod, liczba in liczby:
            rdzen_zapisy.zapisz_oswiadczenie(k, RODZAJ, kod, okres, format(liczba, "f"), dzis)
    return ZapisanyZfss(p.rok, p.dobrowolny)


def odpis_zfss_za(k: Kontekst, p: PoliczZfss) -> Obliczenie:
    jan = date(p.rok, 1, 1)
    dane = DaneZfss(
        etaty_1_stycznia=etaty_na_1_stycznia(k, p.rok),
        sposob=p.sposob,
        przecietna_zwykla=p.przecietna_zwykla,
        przecietna_szczegolna=p.przecietna_szczegolna,
        niepelnosprawni_do_zwiekszenia=p.niepelnosprawni_do_zwiekszenia,
    )
    return policz(WYBOR_ZFSS, dane, cechy=k.firma.na_dzien(jan), na_dzien=jan, przepisy=k.przepisy)


def odpis_zfss_roku(k: Kontekst, rok: int) -> WynikZfss:
    """Odpis za rok z zapisanych liczb. Bez zapisu od 50 etatów odmawia, a poniżej progu nie ma wiersza."""
    jan = date(rok, 1, 1)
    etaty = etaty_na_1_stycznia(k, rok)
    zapisane = _zapisane_liczby(k, rok)
    if zapisane is None:
        prog = k.przepisy.wartosc("place.zfss_prog_etatow", jan).wartosc
        if etaty < prog:
            return WynikZfss(rok, None)
        raise Odmowa(
            kod="place.zfss_bez_danych",
            komunikat=f"Odpisu na fundusz socjalny za {rok} nie da się policzyć bez przeciętnej liczby zatrudnionych.",
            co_dalej="Otwórz fundusz socjalny i wpisz dane roku.",
            pole="rok",
        )
    przecietna_zwykla, przecietna_szczegolna, niepelnosprawni = zapisane
    p = PoliczZfss(
        rok=rok,
        sposob=_sposob_ustawienia(k, jan),
        przecietna_zwykla=przecietna_zwykla,
        przecietna_szczegolna=przecietna_szczegolna,
        niepelnosprawni_do_zwiekszenia=niepelnosprawni,
    )
    return WynikZfss(rok, odpis_zfss_za(k, p))


def _sposob_ustawienia(k: Kontekst, dzien: date) -> TworzenieZfss:
    if rdzen_zapisy.ustawienie_na(k, KLUCZ_DOBROWOLNY, dzien) == "tak":
        return TworzenieZfss.DOBROWOLNE
    return TworzenieZfss.Z_MOCY_USTAWY_ALBO_BRAK


def _zapisane_liczby(k: Kontekst, rok: int) -> tuple[Decimal, Decimal, Decimal] | None:
    wpisy = {wpis.kod: wpis.wartosc for wpis in rdzen_zapisy.oswiadczenia(k, RODZAJ, Okres.rok(rok))}
    if not all(kod in wpisy for kod in _KODY_LICZB):
        return None
    return (
        Decimal(wpisy[KOD_PRZECIETNA_ZWYKLA]),
        Decimal(wpisy[KOD_PRZECIETNA_SZCZEGOLNA]),
        Decimal(wpisy[KOD_NIEPELNOSPRAWNI]),
    )
