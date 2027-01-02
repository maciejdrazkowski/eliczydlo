"""Usługa procedury SME (art. 113b ustawy o VAT): limit obrotu w UE, informacje kwartalne, okna numeru EX i kursy EBC.

Zapisy idą przez okna bazy SME, kursy rdzenia i złożenia rdzenia. Odczyty niczego nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime

from eliczydlo.moduly.rdzen import usluga_firma, usluga_kurs, usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_kurs import CelKursu
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.vat import baza_sme
from eliczydlo.moduly.vat.baza_sme import OknoProcedury
from eliczydlo.moduly.vat.dane import RodzajCzynnosci, Zapisane
from eliczydlo.moduly.vat.dane_sme import (
    CofnijKursSme,
    DaneInformacji,
    DaneSme,
    InformacjaSme,
    KursEbc,
    Obrot,
    OdnotujInformacje,
    PokazSme,
    Procedura,
    RodzajObrotu,
    StanSme,
    ZakonczSme,
    ZapisanyKurs,
    ZapiszKursSme,
    ZapiszObrotSme,
    ZapiszSme,
)
from eliczydlo.moduly.vat.reguly_sme import KLUCZ_TERMINU_KWARTALNEJ, WYBOR_SME_INFORMACJA, WYBOR_SME_OBROT
from eliczydlo.moduly.vat.usluga_limit import czynnosci_roku
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Kod sprzedaży z przyszłości ma własną kopię sprawdzenia, bo funkcja z `usluga_limit` jest prywatna.
KODY_ODMOW: tuple[str, ...] = (
    "vat.sme_kurs_jest",
    "vat.sme_kurs_eur",
    "vat.sme_kwartal_trwa",
    "vat.sme_brak_rejestracji",
    "vat.sprzedaz_z_przyszlosci",
)

# Rodzaj wpisu obrotu SME i rodzaj złożenia informacji. Obie nazwy są kodami zapisanymi w bazie.
RODZAJ_OBROTU = "vat_sme_obrot"
RODZAJ_INFORMACJI = "SME"
RODZAJ_OSWIADCZENIA_ZLOZONO = "sme_informacja_zlozona"
GODZINA_ZLOZENIA = 12
_EUR = "EUR"


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    # Wyzwalacz okna zwraca kod i komunikat, a tu staje się odmową, zanim dojdzie do wołającego.
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _id_polecenia(k: Kontekst) -> str:
    if k.id_polecenia is None:
        raise ValueError("Zapis obrotu SME bez id polecenia to błąd programu: kod kwoty ma zawierać numer polecenia.")
    return k.id_polecenia


def _cel(waluta: str) -> tuple[CelKursu, str]:
    # Złoty ma własny cel, bo kurs euro w złotych nie jest kursem waluty obcej.
    if waluta == "PLN":
        return CelKursu.SME_EURO, "PLN"
    return CelKursu.SME_WALUTA, waluta


def _rodzaj_z_czynnosci(rodzaj: RodzajCzynnosci) -> RodzajObrotu:
    # Sprzedaż krajowa i eksport wchodzą do obrotu: art. 113a ust. 1 pkt 1 liczy wartość sprzedaży na terytorium kraju,
    # a eksport ma miejsce dostawy w kraju, bo towar wychodzi stąd (art. 22 ust. 1 pkt 1).
    match rodzaj:
        case RodzajCzynnosci.SRODEK_TRWALY:
            return RodzajObrotu.SRODEK_TRWALY
        case RodzajCzynnosci.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE:
            return RodzajObrotu.PRZEMIESZCZENIE_DO_UE
        case _:
            return RodzajObrotu.W_UE


def _obroty_z_czynnosci(k: Kontekst, rok: int) -> tuple[Obrot, ...]:
    return tuple(
        Obrot(
            id=czynnosc.id,
            dzien=czynnosc.dzien,
            rodzaj=_rodzaj_z_czynnosci(czynnosc.rodzaj),
            waluta="PLN",
            wartosc=czynnosc.wartosc_bez_podatku,
        )
        for czynnosc in czynnosci_roku(k, rok).czynnosci
    )


def _obroty_z_kwot(k: Kontekst, rok: int) -> tuple[Obrot, ...]:
    # Kod wpisu to `<RODZAJ>:<PAŃSTWO>:<WALUTA>:<id_polecenia>`, więc rodzaj i waluta są przed numerem polecenia.
    wpisy = usluga_zapisy.kwoty_wpisane(k, RODZAJ_OBROTU, Okres.rok(rok))
    obroty: list[Obrot] = []
    for wpis in wpisy:
        rodzaj, _panstwo, waluta, _polecenie = wpis.kod.split(":")
        obroty.append(
            Obrot(
                id=f"kwota:{wpis.id}",
                dzien=wpis.okres.od,
                rodzaj=RodzajObrotu[rodzaj],
                waluta=waluta,
                wartosc=wpis.kwota,
            )
        )
    return tuple(obroty)


def _obroty(k: Kontekst, rok: int) -> tuple[Obrot, ...]:
    return (*_obroty_z_czynnosci(k, rok), *_obroty_z_kwot(k, rok))


def _kursy(k: Kontekst, rok: int, obroty: tuple[Obrot, ...]) -> tuple[KursEbc, ...]:
    kursy: list[KursEbc] = []
    for waluta in sorted({obrot.waluta for obrot in obroty if obrot.waluta != _EUR}):
        cel, w_walucie = _cel(waluta)
        kurs = usluga_kurs.kurs_roku(k, cel, w_walucie, rok)
        if kurs is not None:
            kursy.append(KursEbc(rok=rok, waluta=waluta, kurs=kurs.kurs))
    return tuple(kursy)


def _dane(k: Kontekst, rok: int) -> DaneSme:
    dzien = date(rok, 12, 31)
    poprzedni = _obroty(k, rok - 1)
    biezacy = _obroty(k, rok)
    numer = baza_sme.okno_na_dzien(k.conn, Procedura.SME, dzien)
    return DaneSme(
        poprzedni_rok=poprzedni,
        obroty=biezacy,
        kursy=(*_kursy(k, rok - 1, poprzedni), *_kursy(k, rok, biezacy)),
        numer_ex=None if numer is None else numer.numer,
        zarejestrowany=usluga_firma.profil_vat_na_dzien(k, dzien) is not None,
    )


def obrot_sme(k: Kontekst, rok: int) -> Obliczenie:
    # Dzień badania to 31 grudnia, bo limit ocenia się po całym roku.
    dzien = date(rok, 12, 31)
    return policz(WYBOR_SME_OBROT, _dane(k, rok), cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _informacja(k: Kontekst, koniec_kwartalu: date) -> Obliczenie:
    return policz(
        WYBOR_SME_INFORMACJA,
        DaneInformacji(koniec_kwartalu=koniec_kwartalu),
        cechy=k.firma.na_dzien(koniec_kwartalu),
        na_dzien=koniec_kwartalu,
        przepisy=k.przepisy,
    )


def _okno_numeru(k: Kontekst, rok: int) -> OknoProcedury | None:
    # Okno z numerem, które dotyka roku; gdy są dwa, liczy się późniejsze.
    poczatek, koniec = date(rok, 1, 1), date(rok, 12, 31)
    kandydaci = [
        okno
        for okno in baza_sme.okna(k.conn, Procedura.SME)
        if okno.numer is not None and okno.od <= koniec and (okno.do is None or okno.do >= poczatek)
    ]
    return kandydaci[-1] if kandydaci else None


def _kwartaly(k: Kontekst, okno: OknoProcedury, rok: int) -> tuple[tuple[Okres, date], ...]:
    """Zakończone kwartały informacji z końcem, od którego liczy się termin.

    Kwartały sprzed nadania numeru składa się razem, więc ich koniec to koniec kwartału nadania (ust. 16, T:4244).
    """
    dzis = k.zegar.dzis()
    start = okno.uprzednie_powiadomienie or okno.od
    kraniec = date(rok, 12, 31)
    if okno.do is not None and okno.do < kraniec:
        kraniec = okno.do
    koniec_nadania = Okres.kwartal(okno.od.year, (okno.od.month - 1) // 3 + 1).do
    wynik: list[tuple[Okres, date]] = []
    rok_kwartalu, numer_kwartalu = start.year, (start.month - 1) // 3 + 1
    while True:
        kwartal = Okres.kwartal(rok_kwartalu, numer_kwartalu)
        if kwartal.od > kraniec:
            return tuple(wynik)
        if kwartal.do < dzis:
            koniec = koniec_nadania if kwartal.do < koniec_nadania else kwartal.do
            wynik.append((kwartal, koniec))
        numer_kwartalu += 1
        if numer_kwartalu == 5:
            numer_kwartalu = 1
            rok_kwartalu += 1


def _zlozono(k: Kontekst, kwartal: Okres) -> date | None:
    # Złożenie w urzędzie ma miesiąc ostatni kwartału. Stary program zapisywał je oświadczeniem.
    okres = f"{kwartal.do.year:04d}-{kwartal.do.month:02d}"
    zlozenia = [
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_INFORMACJI, okres)
        if z.status is not StatusZlozenia.ODRZUCONE
    ]
    if zlozenia:
        return min(z.zlozono for z in zlozenia).astimezone(WARSZAWA).date()
    for oswiadczenie in usluga_zapisy.oswiadczenia(k, RODZAJ_OSWIADCZENIA_ZLOZONO, kwartal):
        if oswiadczenie.data_oswiadczenia is not None:
            return oswiadczenie.data_oswiadczenia
    return None


def stan_sme(k: Kontekst, p: PokazSme) -> StanSme:
    obrot = obrot_sme(k, p.rok)
    okno = _okno_numeru(k, p.rok)
    if okno is None:
        # Bez numeru EX nie ma informacji do składania, więc pokazuje się tylko obrót.
        return StanSme(obrot=obrot, informacje=(), uwagi=("Brak numeru EX: zwolnienie SME nie jest wpisane.",))
    informacje = tuple(
        InformacjaSme(kwartal=kwartal, obliczenie=_informacja(k, koniec), zlozono=_zlozono(k, kwartal))
        for kwartal, koniec in _kwartaly(k, okno, p.rok)
    )
    return StanSme(obrot=obrot, informacje=informacje, uwagi=())


def zapisz_rejestracje(k: Kontekst, z: ZapiszSme) -> Zapisane:
    teraz = k.zegar.teraz()
    wartosci: dict[str, SqlWartosc] = {
        "numer": z.numer,
        "uprzednie_powiadomienie": z.powiadomienie.isoformat(),
        "posrednik": None,
        "panstwo": None,
        "data_zgloszenia": None,
    }
    with _zapis(k):
        okno_id = baza_sme.nowe_okno(k.conn, Procedura.SME, z.od, wartosci, teraz=teraz)
        for panstwo in z.panstwa:
            baza_sme.wstaw_panstwo(k.conn, okno_id, panstwo.kod, panstwo.od, teraz)
        dziennik.zapisz(k, "vat.sme_rejestracja_zapisz", "vat_procedura", okno_id, None, z)
    return Zapisane(id=okno_id)


def zakoncz_rejestracje(k: Kontekst, z: ZakonczSme) -> Zapisane:
    okno = baza_sme.okno_na_dzien(k.conn, Procedura.SME, z.ostatni_dzien)
    if okno is None:
        raise _odmowa(
            "vat.sme_brak_rejestracji",
            "Firma nie ma czynnego numeru EX.",
            "Najpierw zapisz numer EX.",
            "ostatni_dzien",
        )
    with _zapis(k):
        baza_sme.zakoncz(k.conn, Procedura.SME, z.ostatni_dzien)
        dziennik.zapisz(k, "vat.sme_zakoncz", "vat_procedura", okno.id, None, z)
    return Zapisane(id=okno.id)


def odnotuj_informacje(k: Kontekst, o: OdnotujInformacje) -> Zapisane:
    kwartal = Okres.kwartal(o.rok, o.kwartal)
    if k.zegar.dzis() <= kwartal.do:
        raise _odmowa(
            "vat.sme_kwartal_trwa",
            "Ten kwartał jeszcze się nie skończył.",
            "Złóż informację po końcu kwartału.",
            "kwartal",
        )
    if baza_sme.okno_na_dzien(k.conn, Procedura.SME, kwartal.do) is None:
        raise _odmowa(
            "vat.sme_brak_rejestracji",
            "Firma nie ma czynnego numeru EX.",
            "Najpierw zapisz numer EX.",
            "kwartal",
        )
    zlozenie = NoweZlozenie(
        kanal=KanalZlozenia.URZAD,
        rodzaj=RODZAJ_INFORMACJI,
        okres=f"{kwartal.do.year:04d}-{kwartal.do.month:02d}",
        zlozono=datetime(o.dzien.year, o.dzien.month, o.dzien.day, GODZINA_ZLOZENIA, tzinfo=UTC),
        status=StatusZlozenia.WYSLANE,
        zrodlo=ZrodloZlozenia.RECZNIE,
        uwagi=None,
    )
    return Zapisane(id=usluga_zlozenia.zapisz_zlozenie(k, zlozenie))


def zapisz_kurs(k: Kontekst, z: ZapiszKursSme) -> ZapisanyKurs:
    if z.waluta == _EUR:
        raise _odmowa("vat.sme_kurs_eur", "Euro nie wymaga kursu.", "Wybierz walutę, w której była sprzedaż.", "waluta")
    cel, w_walucie = _cel(z.waluta)
    if usluga_kurs.kurs_roku(k, cel, w_walucie, z.rok) is not None:
        raise _odmowa(
            "vat.sme_kurs_jest",
            "Kurs tej waluty na ten rok jest już zapisany.",
            "Najpierw cofnij poprzedni kurs, potem wpisz nowy.",
            "waluta",
        )
    kurs_id = usluga_kurs.zapisz_kurs_roku(k, cel, w_walucie, z.rok, z.data_kursu, z.kurs)
    return ZapisanyKurs(id=kurs_id, rok=z.rok, waluta=z.waluta)


def cofnij_kurs(k: Kontekst, c: CofnijKursSme) -> ZapisanyKurs:
    cofniety = usluga_kurs.cofnij_kurs(k, c.kurs_id, c.powod)
    return ZapisanyKurs(id=cofniety.id, rok=cofniety.rok, waluta=cofniety.w_walucie)


def zapisz_obrot(k: Kontekst, z: ZapiszObrotSme) -> Zapisane:
    if z.dzien > k.zegar.dzis():
        raise _odmowa(
            "vat.sprzedaz_z_przyszlosci",
            "Sprzedaż ma datę późniejszą niż dzisiaj.",
            "Popraw datę.",
            "dzien",
        )
    kod = f"{z.rodzaj.name}:{z.panstwo}:{z.waluta}:{_id_polecenia(k)}"
    kwota_id = usluga_zapisy.wpisz_kwote(
        k, RODZAJ_OBROTU, kod, Okres(z.dzien, z.dzien), z.kwota, f"SME, sprzedaż w innym państwie UE: {z.waluta}"
    )
    return Zapisane(id=kwota_id)


def zobowiazania_sme(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    for okno in baza_sme.okna(k.conn, Procedura.SME):
        if okno.numer is None:
            continue
        for rok in range(okres.od.year, okres.do.year + 1):
            for kwartal, koniec in _kwartaly(k, okno, rok):
                termin = _informacja(k, koniec).termin(KLUCZ_TERMINU_KWARTALNEJ)
                if termin is None or not okres.od <= termin.dzien <= okres.do:
                    continue
                wynik.append(
                    Zobowiazanie(
                        klucz=RODZAJ_INFORMACJI,
                        nazwa="Informacja kwartalna SME",
                        kwota=None,
                        termin=termin,
                        encja="vat_procedura",
                        encja_id=f"{okno.id}:{kwartal.do.year:04d}-{kwartal.do.month:02d}",
                        zalatwiono=_zlozono(k, kwartal),
                    )
                )
    return tuple(wynik)
