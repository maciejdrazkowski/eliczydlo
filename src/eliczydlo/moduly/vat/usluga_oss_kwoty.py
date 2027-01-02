"""Usługa kwot deklaracji OSS i IOSS: dane okresu, korekty za złożone okresy, kurs EBC i kwoty zapisane przy złożeniu.

Odczyty niczego nie zapisują. Zapis idzie przez `rdzen` (kurs) i `rdzen.usluga_zapisy` (kwoty złożenia).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from eliczydlo.moduly.faktury import usluga_odczyt as faktury_odczyt
from eliczydlo.moduly.faktury.dane_oss import SprzedazOss, WysylkaOss
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia
from eliczydlo.moduly.vat import baza_procedury
from eliczydlo.moduly.vat.dane import Zapisane
from eliczydlo.moduly.vat.dane_oss_kwoty import (
    CofnijKursOss,
    DaneOss,
    DeklaracjaOss,
    KorektaOss,
    PokazDaneOss,
    WierszOss,
    WpiszKursOss,
)
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.moduly.vat.reguly_oss_kwoty import (
    KLUCZ_TERMINU_IOSS,
    KLUCZ_TERMINU_OSS,
    KODY_WYSYLKI,
    WYBOR_OSS_KWOT,
    nieobjete_wysylki,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

RODZAJ_OSS = "VIU-DO"
RODZAJ_IOSS = "VIOSS-DO"
# Kod kwoty to procedura i państwo (`OSS:DE`), okres to okres deklaracji, wartość to podatek w euro.
RODZAJ_KWOT_ZLOZONE = "vat_oss_zlozone"
KLUCZ_KORKTY = "vat.oss_korekta"
KODY_ODMOW: tuple[str, ...] = (
    "vat.oss_kurs_zly_dzien",
    "vat.oss_korekta_za_pozno",
    "vat.oss_kwota_w_euro",
    *KODY_WYSYLKI,
)
# EBC publikuje kurs z ostatniego dnia okresu, a gdy go wtedy nie ma, z pierwszego dnia publikacji po nim.
# Siedem dni to zapas na weekend i dni wolne, żeby nie odrzucić kursu z pierwszego dnia publikacji.
_DNI_NA_KURS = 7


def _procedura(rodzaj: str) -> Procedura:
    if rodzaj == RODZAJ_OSS:
        return Procedura.OSS
    if rodzaj == RODZAJ_IOSS:
        return Procedura.IOSS
    raise ValueError("Złożenie o tym rodzaju nie ma kwot OSS ani IOSS, to błąd programu.")


def _rodzaj(procedura: Procedura) -> str:
    if procedura is Procedura.OSS:
        return RODZAJ_OSS
    if procedura is Procedura.IOSS:
        return RODZAJ_IOSS
    raise ValueError("Procedura SME nie ma kwot OSS ani IOSS, to błąd programu.")


def _klucz_terminu(procedura: Procedura) -> str:
    return KLUCZ_TERMINU_OSS if procedura is Procedura.OSS else KLUCZ_TERMINU_IOSS


def _okres_z_zlozenia(procedura: Procedura, tekst: str) -> Okres:
    """Okres z rejestru złożeń: `RRRR-Kn` dla OSS, `RRRR-MM` dla IOSS."""
    rok = int(tekst[:4])
    if procedura is Procedura.OSS:
        if tekst[4:6] != "-K":
            raise ValueError(f"Okres OSS {tekst} nie ma formy RRRR-Kn: błąd danych.")
        return Okres.kwartal(rok, int(tekst[6:]))
    if tekst[4] != "-":
        raise ValueError(f"Okres IOSS {tekst} nie ma formy RRRR-MM: błąd danych.")
    return Okres.miesiac(rok, int(tekst[5:]))


def _zrodlo(procedura: Procedura) -> str:
    return f"Złożenie deklaracji {procedura.name}"


def _wysylki(k: Kontekst, procedura: Procedura, okres: Okres) -> tuple[WysylkaOss, ...]:
    # Kraj wysyłki dotyczy tylko OSS. IOSS sprzedaje towary importowane, więc nie ma w nim państwa wysyłki.
    if procedura is Procedura.OSS:
        return faktury_odczyt.wysylki_wsto_oss(k, okres)
    return ()


def _sprzedaz(k: Kontekst, procedura: Procedura, okres: Okres) -> tuple[SprzedazOss, ...]:
    if procedura is Procedura.OSS:
        return faktury_odczyt.sprzedaz_oss(k, okres)
    # IOSS nie ma faktur: sprzedaż to pozycje zestawienia za miesiąc, zsumowane po trójce.
    miesiac = f"{okres.od.year:04d}-{okres.od.month:02d}"
    grupy: dict[tuple[str, Decimal, str], tuple[Decimal, Decimal]] = {}
    for pozycja in baza_procedury.czynne(k.conn):
        if pozycja.okres != miesiac:
            continue
        klucz = (pozycja.kraj, Decimal(pozycja.stawka), pozycja.waluta)
        podstawa, podatek = grupy.get(klucz, (Decimal(0), Decimal(0)))
        grupy[klucz] = (podstawa + Decimal(pozycja.podstawa), podatek + Decimal(pozycja.podatek))
    return tuple(
        SprzedazOss(panstwo=panstwo, stawka=stawka, waluta=waluta, podstawa=podstawa, podatek=podatek)
        for (panstwo, stawka, waluta), (podstawa, podatek) in sorted(grupy.items())
    )


def _dane(k: Kontekst, procedura: Procedura, okres: Okres, korekty: tuple[KorektaOss, ...]) -> DaneOss:
    kurs = rdzen_usluga.kurs_oss(k, okres)
    return DaneOss(
        procedura=procedura,
        okres=okres,
        sprzedaz=_sprzedaz(k, procedura, okres),
        kurs=None if kurs is None else kurs.kurs,
        korekty=korekty,
        wysylki=_wysylki(k, procedura, okres),
    )


def _policz(k: Kontekst, dane: DaneOss) -> Obliczenie:
    return policz(
        WYBOR_OSS_KWOT,
        dane,
        cechy=k.firma.na_dzien(dane.okres.do),
        na_dzien=dane.okres.do,
        przepisy=k.przepisy,
    )


def _wiersze(obliczenie: Obliczenie) -> tuple[WierszOss, ...]:
    # Klucz wiersza to `wiersz.<podstawa|podatek>.<państwo>.<stawka>`; stawka może mieć kropkę, więc dzielimy na cztery.
    pola: dict[tuple[str, Decimal], dict[str, Decimal]] = {}
    for kwota in obliczenie.kwoty:
        if kwota.klucz.startswith("wiersz."):
            _, rodzaj, panstwo, stawka = kwota.klucz.split(".", 3)
            pola.setdefault((panstwo, Decimal(stawka)), {})[rodzaj] = kwota.wartosc
    return tuple(
        WierszOss(panstwo=panstwo, stawka=stawka, podstawa_eur=wartosci["podstawa"], podatek_eur=wartosci["podatek"])
        for (panstwo, stawka), wartosci in sorted(pola.items())
    )


def _podatki_po_panstwie(wiersze: tuple[WierszOss, ...]) -> dict[str, Decimal]:
    wynik: dict[str, Decimal] = {}
    for wiersz in wiersze:
        wynik[wiersz.panstwo] = wynik.get(wiersz.panstwo, Decimal(0)) + wiersz.podatek_eur
    return wynik


def _zlozone_okresy(k: Kontekst, procedura: Procedura) -> tuple[Okres, ...]:
    # Odrzucone złożenie nie jest złożoną deklaracją, więc jego okres nie wymaga korekty.
    return tuple(
        _okres_z_zlozenia(procedura, z.okres)
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, _rodzaj(procedura), None)
        if z.okres is not None and z.status is not StatusZlozenia.ODRZUCONE
    )


def _zapisane_podatki(k: Kontekst, procedura: Procedura, okres: Okres) -> dict[str, Decimal]:
    prefiks = f"{procedura.name}:"
    return {
        wpis.kod.removeprefix(prefiks): wpis.kwota
        for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_KWOT_ZLOZONE, okres)
        if wpis.okres == okres and wpis.kod.startswith(prefiks)
    }


def _sprawdz_termin_korekty(k: Kontekst, procedura: Procedura, okres: Okres) -> None:
    # Termin korekty liczy się od terminu deklaracji, którą się koryguje; po tym czasie urząd państwa ją przyjmuje.
    termin = k.przepisy.termin(_klucz_terminu(procedura), okres.do).dzien
    ostatni = k.przepisy.termin(KLUCZ_KORKTY, termin).dzien
    if k.zegar.dzis() > ostatni:
        raise Odmowa(
            kod="vat.oss_korekta_za_pozno",
            komunikat="Od terminu tej deklaracji minęły ponad 3 lata.",
            co_dalej="Skontaktuj się z urzędem państwa, którego dotyczy podatek.",
            pole="okres",
        )


def _uwaga_bez_korekty(zlozony: Okres, nieobjete: tuple[WysylkaOss, ...]) -> str:
    numery = ", ".join(w.numer for w in nieobjete)
    return (
        f"Za okres od {zlozony.od:%d.%m.%Y} do {zlozony.do:%d.%m.%Y} nie wyliczono korekty, "
        f"bo sprzedaż z wysyłką z innego państwa albo bez kraju wysyłki nie wchodzi do programu. "
        f"Faktury: {numery}."
    )


def _korekty(k: Kontekst, procedura: Procedura, okres: Okres) -> tuple[tuple[KorektaOss, ...], tuple[str, ...]]:
    """Różnice za złożone okresy wcześniejsze niż bieżący. Korekta idzie do tej deklaracji (art. 130c ust. 5a).

    Okres ze sprzedażą spoza Polski albo bez kraju wysyłki pomija się: program go nie liczy, więc korekty nie ma, a mówi o tym uwaga.
    """
    wynik: list[KorektaOss] = []
    uwagi: list[str] = []
    for zlozony in _zlozone_okresy(k, procedura):
        if zlozony.do >= okres.do:
            continue
        nieobjete = nieobjete_wysylki(_wysylki(k, procedura, zlozony))
        if nieobjete:
            uwagi.append(_uwaga_bez_korekty(zlozony, nieobjete))
            continue
        teraz = _podatki_po_panstwie(_wiersze(_policz(k, _dane(k, procedura, zlozony, ()))))
        zapisane = _zapisane_podatki(k, procedura, zlozony)
        roznice = sorted(
            panstwo
            for panstwo in teraz.keys() | zapisane.keys()
            if teraz.get(panstwo, Decimal(0)) != zapisane.get(panstwo, Decimal(0))
        )
        if not roznice:
            continue
        _sprawdz_termin_korekty(k, procedura, zlozony)
        wynik.extend(
            KorektaOss(
                okres=zlozony,
                panstwo=panstwo,
                podatek_teraz=teraz.get(panstwo, Decimal(0)),
                podatek_zlozony=zapisane.get(panstwo, Decimal(0)),
            )
            for panstwo in roznice
        )
    return tuple(wynik), tuple(uwagi)


def dane_deklaracji_oss(k: Kontekst, procedura: Procedura, okres: Okres) -> DeklaracjaOss:
    korekty, uwagi = _korekty(k, procedura, okres)
    obliczenie = _policz(k, _dane(k, procedura, okres, korekty))
    termin = obliczenie.termin("termin")
    if termin is None:
        raise ValueError("Deklaracja OSS albo IOSS bez terminu to błąd programu.")
    return DeklaracjaOss(
        okres=okres,
        wiersze=_wiersze(obliczenie),
        korekty=korekty,
        uwagi=uwagi,
        do_zaplaty_eur=obliczenie.kwota("do_zaplaty").wartosc,
        termin=termin.dzien,
        obliczenie=obliczenie,
    )


def zapisz_kwoty_zlozenia(k: Kontekst, procedura: Procedura, okres: Okres) -> None:
    """Zapisuje podatek każdego państwa tej deklaracji w euro. Z nich liczą się korekty w następnych okresach."""
    obliczenie = _policz(k, _dane(k, procedura, okres, ()))
    for panstwo, podatek in _podatki_po_panstwie(_wiersze(obliczenie)).items():
        usluga_zapisy.wpisz_kwote(
            k, RODZAJ_KWOT_ZLOZONE, f"{procedura.name}:{panstwo}", okres, podatek, _zrodlo(procedura)
        )


def cofnij_kwoty_zlozenia(k: Kontekst, rodzaj: str, okres_tekst: str, powod: str) -> None:
    """Cofa kwoty zapisane przy złożeniu, żeby okres nie zostawił podatku bez złożenia."""
    procedura = _procedura(rodzaj)
    okres = _okres_z_zlozenia(procedura, okres_tekst)
    prefiks = f"{procedura.name}:"
    for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_KWOT_ZLOZONE, okres):
        if wpis.okres == okres and wpis.kod.startswith(prefiks):
            usluga_zapisy.cofnij_kwote(k, wpis.id, powod)


def pokaz_dane_oss(k: Kontekst, p: PokazDaneOss) -> DeklaracjaOss:
    if p.procedura is Procedura.SME:
        raise Odmowa(
            kod="vat.procedura_sme",
            komunikat="Zwolnienie w innym państwie UE zapisuje się w innym miejscu.",
            co_dalej="Otwórz rejestrację zwolnienia w UE.",
            pole="procedura",
        )
    return dane_deklaracji_oss(k, p.procedura, p.okres)


def wpisz_kurs_oss(k: Kontekst, p: WpiszKursOss) -> Zapisane:
    koniec = p.okres.do
    if p.dzien_kursu < koniec or p.dzien_kursu > koniec + timedelta(days=_DNI_NA_KURS):
        raise Odmowa(
            kod="vat.oss_kurs_zly_dzien",
            komunikat="Ten kurs nie jest z końca okresu.",
            co_dalej="Wpisz kurs z ostatniego dnia okresu albo z pierwszego następnego dnia, w którym go ogłoszono.",
            pole="dzien_kursu",
        )
    return Zapisane(id=rdzen_usluga.zapisz_kurs_oss(k, p.okres, data_kursu=p.dzien_kursu, kurs=p.kurs))


def cofnij_kurs_oss(k: Kontekst, p: CofnijKursOss) -> Zapisane:
    rdzen_usluga.cofnij_kurs_oss(k, p.kurs_id, p.powod)
    return Zapisane(id=p.kurs_id)
