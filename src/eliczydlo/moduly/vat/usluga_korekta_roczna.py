"""Usługa korekty rocznej VAT i sprzedaży środka trwałego: dane z ewidencji, liczenie, zapis wpisów i oświadczenia."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.usluga_dzialalnosc import dzien_zaprzestania
from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenia, zapisz_oswiadczenie
from eliczydlo.moduly.vat import baza_korekta_roczna as baza
from eliczydlo.moduly.vat import usluga_okres, usluga_proporcja, usluga_wpis
from eliczydlo.moduly.vat.dane_korekta_roczna import (
    DaneKorektyRocznej,
    DaneSprzedazySrodka,
    KorektaRoczna,
    SprzedajSrodek,
    SrodekKorekty,
)
from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, RodzajProporcji
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, RodzajWpisu, ZapisanyWpis
from eliczydlo.moduly.vat.reguly_korekta_roczna import WYBOR_KOREKTA_ROCZNA, WYBOR_SPRZEDAZ_SRODKA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

# Oświadczenie o sprzedaży środka: kod to id środka, wartość to dzień sprzedaży.
SRODEK_SPRZEDANY = "vat.srodek_sprzedany"

KODY_ODMOW: tuple[str, ...] = (
    "vat.brak_podatku_dokumentu",
    "vat.srodek_bez_danych",
    "vat.srodek_bez_wartosci",
    "vat.srodek_nie_istnieje",
)


def _brak_proporcji(rok: int) -> Odmowa:
    return Odmowa(
        "vat.brak_proporcji",
        f"Nie zapisano proporcji za {rok}.",
        "Policz i zapisz proporcję.",
        pole="rok",
    )


def _grupy(wiersze: list[baza.WierszSrodka]) -> dict[int, list[baza.WierszSrodka]]:
    grupy: dict[int, list[baza.WierszSrodka]] = {}
    for wiersz in wiersze:
        grupy.setdefault(wiersz.srodek_id, []).append(wiersz)
    return grupy


def _srodek_z_wierszy(wiersze: list[baza.WierszSrodka]) -> SrodekKorekty:
    # Wszystkie wiersze jednego środka dzielą jego rok i rodzaj; różnią się wpisami zakupu.
    pierwszy = wiersze[0]
    wpisy = [wiersz for wiersz in wiersze if wiersz.wpis_id is not None]
    if all(wiersz.netto_gr is None for wiersz in wpisy):
        raise Odmowa(
            "vat.srodek_bez_wartosci",
            "Środek nie ma wartości początkowej.",
            "Uzupełnij ją przy fakturze zakupu.",
            pole="srodek_id",
        )
    if pierwszy.rok_oddania is None or pierwszy.nieruchomosc is None:
        raise Odmowa(
            "vat.srodek_bez_danych",
            "Środek nie ma roku oddania albo informacji, czy to nieruchomość.",
            "Uzupełnij dane środka przy fakturze zakupu.",
            pole=f"srodek.{pierwszy.srodek_id}",
        )
    netto_gr = 0
    podatek_gr = 0
    nieodliczony_gr = 0
    for wpis in wpisy:
        if wpis.podatek_gr is None:
            raise Odmowa(
                "vat.brak_podatku_dokumentu",
                f"Zakup {wpis.dowod or ''} nie ma pełnej kwoty podatku.",
                "Uzupełnij ją na fakturze zakupu.",
                pole="rok",
            )
        podatek_gr += wpis.podatek_gr
        # Wartość początkowa to netto i podatek nieodliczony, bo odliczona część nie wchodzi w cenę nabycia.
        nieodliczony_gr += wpis.podatek_gr - (wpis.nieodliczony_gr or 0)
        if wpis.netto_gr is not None:
            netto_gr += wpis.netto_gr
    pierwszy_wpis = wpisy[0]
    proporcja = pierwszy_wpis.proporcja
    if proporcja is None:
        if pierwszy_wpis.prawo == "czesciowe":
            raise ValueError("Częściowe odliczenie zakupu bez proporcji, to błąd programu.")
        proporcja = Decimal(1)
    return SrodekKorekty(
        id=pierwszy.srodek_id,
        nazwa=pierwszy_wpis.dowod or f"Środek {pierwszy.srodek_id}",
        podatek=z_groszy(podatek_gr),
        wartosc_poczatkowa=z_groszy(netto_gr + nieodliczony_gr),
        nieruchomosc=pierwszy.nieruchomosc,
        rok_oddania=pierwszy.rok_oddania,
        proporcja_przy_nabyciu=proporcja,
    )


def _srodki_roku(k: Kontekst, rok: int) -> tuple[SrodekKorekty, ...]:
    # Środek sprzedany do końca roku korekty i środek z ratą zmiany prawa już się nie liczy w tej korekcie.
    sprzedane = {
        wpis.kod
        for wpis in oswiadczenia(k, SRODEK_SPRZEDANY, Okres(date(2000, 1, 1), date(rok, 12, 31)))
    }
    srodki: list[SrodekKorekty] = []
    for srodek_id, wiersze in _grupy(baza.wiersze_srodkow(k.conn, None)).items():
        if str(srodek_id) in sprzedane:
            continue
        faktura = wiersze[0].faktura_zakupu_id
        if faktura is not None and baza.rata_zmiany_prawa(k.conn, faktura, rok):
            continue
        srodki.append(_srodek_z_wierszy(wiersze))
    return tuple(srodki)


def _srodek(k: Kontekst, srodek_id: int) -> SrodekKorekty:
    wiersze = baza.wiersze_srodkow(k.conn, srodek_id)
    if not wiersze:
        raise Odmowa(
            "vat.srodek_nie_istnieje",
            f"Nie ma środka o numerze {srodek_id} w korekcie VAT.",
            "Odśwież listę środków.",
            pole="srodek_id",
        )
    return _srodek_z_wierszy(wiersze)


def _proporcje(k: Kontekst, rok: int) -> dict[RodzajProporcji, tuple[Decimal, Decimal]]:
    # Rodzaj bez żadnej proporcji firmie nie dotyczy. Rodzaj z połową proporcji to brak danych, bo liczy się oba cele.
    wynik: dict[RodzajProporcji, tuple[Decimal, Decimal]] = {}
    for rodzaj in (RodzajProporcji.DZIALALNOSC, RodzajProporcji.SPRZEDAZ):
        wstepna = usluga_proporcja.zapisana_proporcja(k, rok, rodzaj, CelProporcji.WSTEPNA)
        roku = usluga_proporcja.zapisana_proporcja(k, rok, rodzaj, CelProporcji.ZAKONCZONY_ROK)
        if wstepna is None and roku is None:
            continue
        if wstepna is None or roku is None:
            raise _brak_proporcji(rok)
        wynik[rodzaj] = (wstepna, roku)
    if not wynik:
        raise _brak_proporcji(rok)
    return wynik


def _czynnik(rodzaj: RodzajProporcji, proporcje: dict[RodzajProporcji, tuple[Decimal, Decimal]]) -> Decimal:
    # Różnica iloczynów rozbija się tak: działalność dostaje wstępną proporcję sprzedaży, sprzedaż roczną działalności.
    if rodzaj is RodzajProporcji.DZIALALNOSC:
        para = proporcje.get(RodzajProporcji.SPRZEDAZ)
        return Decimal(1) if para is None else para[0]
    para = proporcje.get(RodzajProporcji.DZIALALNOSC)
    return Decimal(1) if para is None else para[1]


def policz_korekte_roczna(k: Kontekst, p: KorektaRoczna) -> tuple[Obliczenie, ...]:
    dzien = date(p.rok, 12, 31)
    cechy = k.firma.na_dzien(dzien)
    proporcje = _proporcje(k, p.rok)
    brak = baza.brak_podatku_dowod(k.conn, p.rok)
    if brak is not None:
        raise Odmowa(
            "vat.brak_podatku_dokumentu",
            f"Zakup {brak} nie ma pełnej kwoty podatku.",
            "Uzupełnij ją na fakturze zakupu.",
            pole="rok",
        )
    podatek = z_groszy(baza.podatek_mieszany_gr(k.conn, p.rok))
    srodki = _srodki_roku(k, p.rok)
    koniec = dzien_zaprzestania(k)
    rodzaj_okresu = usluga_okres.rodzaj_okresu(k, Okres.miesiac(p.rok + 1, 1))
    wyniki: list[Obliczenie] = []
    for rodzaj, (wstepna, roku) in proporcje.items():
        czynnik = _czynnik(rodzaj, proporcje)
        dane = DaneKorektyRocznej(
            rodzaj=rodzaj,
            rok=p.rok,
            podatek_mieszany=podatek * czynnik,
            proporcja_wstepna=wstepna,
            proporcja_roku=roku,
            srodki=tuple(replace(srodek, podatek=srodek.podatek * czynnik) for srodek in srodki),
            rezygnacja=p.rezygnacja,
            koniec_dzialalnosci=koniec,
            rodzaj_okresu=rodzaj_okresu,
        )
        wyniki.append(policz(WYBOR_KOREKTA_ROCZNA, dane, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy))
    return tuple(wyniki)


def _okres_ujecia(o: Obliczenie) -> Okres:
    wartosc = o.ustalenie("okres_ujecia").wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Okres ujęcia ma być datą, to błąd programu.")
    return Okres.miesiac(wartosc.year, wartosc.month)


def _kwoty_korekty(o: Obliczenie) -> tuple[KwotaPola, ...]:
    pola = (("K_45", o.kwota("korekta_pozostale").wartosc), ("K_44", o.kwota("korekta_srodki").wartosc))
    return tuple(KwotaPola(pole, kwota) for pole, kwota in pola if kwota != 0)


def _wpis_korekty(okres: Okres, dowod: str, opis: str, kwoty: tuple[KwotaPola, ...]) -> NowyWpis:
    return NowyWpis(
        rodzaj=RodzajWpisu.KOREKTA_NALICZONEGO,
        okres=okres,
        dowod=dowod,
        data_wystawienia=okres.od,
        data_sprzedazy=None,
        data_obowiazku=None,
        data_wplywu=None,
        nr_ksef=None,
        off=False,
        bfk=False,
        typ_dokumentu=None,
        faktura_sprzedazy_id=None,
        faktura_zakupu_id=None,
        kraj=None,
        nr_kontrahenta=None,
        nazwa_kontrahenta=None,
        waluta="PLN",
        kwota_wal=None,
        kurs=None,
        tabela_nbp=None,
        stawka=None,
        wartosc=None,
        ilosc=None,
        opis=opis,
        prawo_do_odliczenia=None,
        proporcja=None,
        srodek_trwaly=None,
        podatek_dokumentu=None,
        udzial_pojazdu=None,
        kasowa=False,
        nabywca_czynny=None,
        tp=False,
        powod_braku_vat=None,
        data_powrotu=None,
        call_off_id=None,
        wylaczenie_id=None,
        kwoty=kwoty,
        oznaczenia=(),
    )


def korekta_roczna(k: Kontekst, p: KorektaRoczna) -> tuple[ZapisanyWpis, ...]:
    # Jeden wpis na obliczenie, a zero nie daje wpisu. Wszystko w jednej transakcji, żeby korekta była cała albo wcale.
    obliczenia = policz_korekte_roczna(k, p)
    wpisy: list[ZapisanyWpis] = []
    with transakcja(k.conn):
        for o in obliczenia:
            kwoty = _kwoty_korekty(o)
            if not kwoty:
                continue
            okres = _okres_ujecia(o)
            wpisy.append(
                usluga_wpis.dodaj_wpis(
                    k, _wpis_korekty(okres, f"korekta-roczna {p.rok}", f"Korekta roczna za {p.rok}.", kwoty)
                )
            )
    return tuple(wpisy)


def sprzedaz_srodka(k: Kontekst, p: SprzedajSrodek) -> ZapisanyWpis | None:
    srodek = _srodek(k, p.srodek_id)
    o = policz(
        WYBOR_SPRZEDAZ_SRODKA,
        DaneSprzedazySrodka(srodek=srodek, dzien_sprzedazy=p.dzien, opodatkowana=p.opodatkowana),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    kwota = o.kwota("korekta_sprzedaz").wartosc
    okres = Okres.miesiac(p.dzien.year, p.dzien.month)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "vat.usluga.sprzedaz_srodka")
        zapisz_oswiadczenie(k, SRODEK_SPRZEDANY, str(p.srodek_id), okres, p.dzien.isoformat(), k.zegar.dzis())
        if kwota == 0:
            return None
        return usluga_wpis.dodaj_wpis(
            k,
            _wpis_korekty(
                okres,
                f"sprzedaz-srodka-{p.srodek_id}",
                "Korekta przy sprzedaży środka trwałego.",
                (KwotaPola("K_44", kwota),),
            ),
        )
