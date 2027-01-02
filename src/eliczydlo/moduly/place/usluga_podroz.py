"""Diety podróży, termin rozliczenia i kilometrówka pracownika.

Liczenie nic nie zapisuje. Zapis kilometrówki idzie w jednej transakcji z wpisem do KPiR. Cofnięcie zapisuje storno
wpisu i wpis w dzienniku, bo obliczenie nie ma kolumny cofnięcia.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.moduly.kpir import usluga_pojazd as kpir_pojazd
from eliczydlo.moduly.kpir import usluga_wpis as kpir_wpis
from eliczydlo.moduly.kpir.dane_pojazd import DaneKilometrowki
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    RodzajDowodu,
    StornujWpis,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.moduly.place.dane_podroz import (
    CofnijKilometrowke,
    DaneKilometrowkiPracownika,
    DanePodrozyKrajowej,
    DanePodrozyZagranicznej,
    DaneTerminuRozliczenia,
    PoliczDieteZagraniczna,
    WynikDietyZagranicznej,
    WynikKilometrowki,
    ZapiszKilometrowke,
)
from eliczydlo.moduly.place.reguly_podroz import (
    KLUCZ_LICZBA_DIET,
    KLUCZ_TERMIN,
    KLUCZ_ZWROT,
    WYBOR_DIETA_KRAJOWA_PODROZ,
    WYBOR_DIETA_ZAGRANICZNA_PODROZ,
    WYBOR_KILOMETROWKA,
    WYBOR_TERMIN_ROZLICZENIA_PODROZY,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

RODZAJ_KILOMETROWKI = "place.kilometrowka"
TABELA_OBLICZEN = "obliczenie_zapisane"
NIE_KOSZT = "Bez pełnej ewidencji przebiegu ten zwrot nie jest kosztem podatkowym."
_GROSZ = Decimal("0.01")
_WALUTA = re.compile(r"[A-Z]{3}")


def policz_diete_krajowa(k: Kontekst, d: DanePodrozyKrajowej) -> Obliczenie:
    dzien = d.wyjazd.date()
    return policz(WYBOR_DIETA_KRAJOWA_PODROZ, d, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def policz_diete_zagraniczna(k: Kontekst, p: PoliczDieteZagraniczna) -> WynikDietyZagranicznej:
    if p.stawka <= 0:
        raise Odmowa(
            "place.stawka_diety_bledna",
            "Stawka diety musi być większa od zera.",
            "Przepisz stawkę państwa z załącznika.",
            pole="stawka",
        )
    if _WALUTA.fullmatch(p.waluta) is None:
        raise Odmowa(
            "place.waluta_bledna",
            "Waluta to trzy wielkie litery, na przykład EUR.",
            "Popraw walutę.",
            pole="waluta",
        )
    dzien = p.podroz.wyjazd.date()
    o = policz(WYBOR_DIETA_ZAGRANICZNA_PODROZ, p.podroz, cechy=k.firma.na_dzien(dzien), na_dzien=dzien,
               przepisy=k.przepisy)
    # Kwota to stawka razy liczba diet, zaokrąglona do grosza od połowy. Zaokrąglenie zakłada usługa, nie przepis.
    kwota = (p.stawka * o.kwota(KLUCZ_LICZBA_DIET).wartosc).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return WynikDietyZagranicznej(obliczenie=o, kwota=kwota, waluta=p.waluta)


def termin_rozliczenia(k: Kontekst, zakonczenie: date) -> date:
    o = policz(
        WYBOR_TERMIN_ROZLICZENIA_PODROZY,
        DaneTerminuRozliczenia(),
        cechy=k.firma.na_dzien(zakonczenie),
        na_dzien=zakonczenie,
        przepisy=k.przepisy,
    )
    termin = o.ustalenie(KLUCZ_TERMIN).wartosc
    if not isinstance(termin, date):
        raise ValueError("Reguła terminu rozliczenia nie zwróciła dnia.")
    return termin


def kilometrowka(k: Kontekst, dane: DaneKilometrowkiPracownika, na_dzien: date) -> Obliczenie:
    return policz(WYBOR_KILOMETROWKA, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def zapisz_kilometrowke(k: Kontekst, p: ZapiszKilometrowke) -> WynikKilometrowki:
    o = kilometrowka(k, p.dane, p.miesiac.do)
    zwrot = o.kwota(KLUCZ_ZWROT).wartosc
    with transakcja(k.conn):
        if _zapisana(k, p.osoba_id, p.miesiac):
            raise Odmowa(
                "place.kilometrowka_juz_zapisana",
                "Kilometrówka tej osoby za ten miesiąc jest już zapisana.",
                "Cofnij ją, jeśli chcesz ją poprawić.",
                pole="miesiac",
            )
        obliczenie_id = zapisz_obliczenie(
            k.conn, o, rodzaj=RODZAJ_KILOMETROWKI, okres=p.miesiac, teraz=k.zegar.teraz(), osoba_id=p.osoba_id,
        )
        wpis_id, uwaga = _ksieguj(k, p, obliczenie_id, zwrot)
        dziennik.zapisz(
            k, "place.kilometrowka_zapisz", TABELA_OBLICZEN, obliczenie_id, None,
            {"osoba_id": p.osoba_id, "miesiac": p.miesiac.od.isoformat(), "zwrot": str(zwrot), "wpis_id": wpis_id},
        )
    return WynikKilometrowki(obliczenie_id=obliczenie_id, zwrot=zwrot, wpis_id=wpis_id, uwaga=uwaga)


def cofnij_kilometrowke(k: Kontekst, p: CofnijKilometrowke) -> None:
    with transakcja(k.conn):
        wiersz = k.conn.execute(
            "SELECT o.od FROM obliczenie_zapisane AS o WHERE o.id = ? AND o.rodzaj = ? AND NOT "
            "EXISTS (SELECT 1 FROM dziennik_zdarzen AS z WHERE z.operacja = 'place.kilometrowka_cofnij' "
            "AND z.tabela = 'obliczenie_zapisane' AND z.wiersz_id = o.id)",
            (p.obliczenie_id, RODZAJ_KILOMETROWKI),
        ).fetchone()
        if wiersz is None:
            raise Odmowa(
                "place.kilometrowka_brak",
                "Nie ma zapisanej kilometrówki o tym numerze.",
                "Wybierz zapisaną kilometrówkę.",
                pole="obliczenie_id",
            )
        wpis = kpir_wpis.wpis_zrodla(k, ZrodloWpisu.KILOMETROWKA_PRACOWNIKA, p.obliczenie_id)
        if wpis is not None:
            kpir_wpis.dopisz_storno(k, StornujWpis(wpis_id=wpis.id, data_ujecia=wpis.data_ujecia, powod=p.powod))
        dziennik.zapisz(
            k, "place.kilometrowka_cofnij", TABELA_OBLICZEN, p.obliczenie_id, None, None, powod=p.powod,
        )


def _zapisana(k: Kontekst, osoba_id: int, miesiac: Okres) -> bool:
    # Cofnięta kilometrówka nie liczy się jako zapisana, więc drugi zapis po cofnięciu jest dozwolony.
    wiersz = k.conn.execute(
        "SELECT 1 FROM obliczenie_zapisane AS o WHERE o.rodzaj = ? AND o.osoba_id = ? AND o.od = ? AND o.\"do\" = ? "
        "AND NOT EXISTS (SELECT 1 FROM dziennik_zdarzen AS z WHERE z.operacja = 'place.kilometrowka_cofnij' "
        "AND z.tabela = 'obliczenie_zapisane' AND z.wiersz_id = o.id)",
        (RODZAJ_KILOMETROWKI, osoba_id, miesiac.od.isoformat(), miesiac.do.isoformat()),
    ).fetchone()
    return wiersz is not None


def _ksieguj(k: Kontekst, p: ZapiszKilometrowke, obliczenie_id: int, zwrot: Decimal) -> tuple[int | None, str | None]:
    ksiega = k.firma.na_dzien(p.miesiac.do).ksiega
    if ksiega is Ksiega.EWIDENCJA_RYCZALTU:
        # Ryczałt nie ma kosztów z przebiegu, więc zwrot nie trafia do wpisu i nie dostaje uwagi.
        return None, None
    if ksiega is Ksiega.KPIR:
        koszt = kpir_pojazd.koszt_kilometrowki_dozwolony(k, _dane_ewidencji(p))
        if not koszt:
            return None, NIE_KOSZT
        wpis_id = kpir_wpis.dopisz_wpis(k, _zapis_wpisu(p, obliczenie_id, zwrot))
        return wpis_id, None
    # Księgi rachunkowe: koszt liczy się tak samo jak w KPiR, ale dekret wybiera użytkownik, więc brak wpisu.
    if _koszt_ksiegi(p):
        return None, f"Zaksięguj zwrot {zwrot} zł dekretem ręcznym w księgach z dniem {p.dzien_wyplaty:%Y-%m-%d}."
    return None, NIE_KOSZT


def _koszt_ksiegi(p: ZapiszKilometrowke) -> bool:
    # Ten sam warunek co `koszt_dozwolony` z N03-3-8: ewidencja, dane z art. 23 ust. 7 i potwierdzenie do końca miesiąca.
    return p.ewidencja_jest and p.pola_ust_7 and p.potwierdzono is not None and p.potwierdzono >= p.miesiac.do


def _dane_ewidencji(p: ZapiszKilometrowke) -> DaneKilometrowki:
    return DaneKilometrowki(
        miesiac=p.miesiac, ewidencja_jest=p.ewidencja_jest, pola_ust_7=p.pola_ust_7, potwierdzono=p.potwierdzono,
    )


def _zapis_wpisu(p: ZapiszKilometrowke, obliczenie_id: int, zwrot: Decimal) -> ZapiszWpis:
    return ZapiszWpis(
        data_ujecia=p.dzien_wyplaty,
        opis="Zwrot za przejazd samochodem, motocyklem albo motorowerem pracownika",
        kwoty=(KwotaWpisu(kolumna=KolumnaKpir.POZOSTALE_WYDATKI, kwota=zwrot),),
        numer_ksef=None,
        numer_dowodu=None,
        kontrahent_identyfikator=None,
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        w_tym_natura=None,
        opis_br=None,
        uwagi=None,
        oznaczenie=OznaczenieWpisu.ZWYKLY,
        rodzaj_dowodu=RodzajDowodu.DOWOD_WEWNETRZNY,
        zrodlo=ZrodloWpisu.KILOMETROWKA_PRACOWNIKA,
        zrodlo_id=obliczenie_id,
    )

