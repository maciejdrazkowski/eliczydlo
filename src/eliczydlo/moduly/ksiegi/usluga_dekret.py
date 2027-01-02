"""Usługa dekretu: zapis, storno i poprawka przez storno, zatwierdzenie roboczego, usunięcie roboczego, dowód,
bilans otwarcia i wycofanie konta.

Zapis idzie przez `silnik.transakcja`, a każdy skutek ma wpis w dzienniku w tej samej transakcji. Odmowa reguły
przychodzi przed numerem i przed wierszem, więc nie zostawia po sobie numeru ani dekretu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi import baza_dekret, baza_konto
from eliczydlo.moduly.ksiegi.dane_dekret import (
    DaneDekretu,
    PodgladDekretu,
    PozycjaDekretu,
    RodzajDowodu,
    StornujDekret,
    Strona,
    UsunRoboczy,
    UzupelnijDowod,
    WprowadzBilansOtwarcia,
    WycofajKonto,
    WynikDekretu,
    ZapiszDekret,
    ZatwierdzRoboczy,
    ZrodloDekretu,
)
from eliczydlo.moduly.ksiegi.dane_konto import KontoPlanu, RodzajKonta
from eliczydlo.moduly.ksiegi.dane_korekta import DaneKorekty
from eliczydlo.moduly.ksiegi.dane_okres import OkresObrotowy
from eliczydlo.moduly.ksiegi.reguly_dekret import WYBOR_DEKRET
from eliczydlo.moduly.ksiegi.reguly_korekta import WYBOR_KOREKTA_ZAPISOW
from eliczydlo.moduly.ksiegi import usluga_rozrachunki
from eliczydlo.moduly.ksiegi.usluga_konto import konto as konto_planu
from eliczydlo.moduly.ksiegi.usluga_okres import (
    okres_obrotowy,
    okres_obrotowy_na_dzien,
    okresy_obrotowe,
    wymagaj_ksiag,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.zapis import dodaj_zapis, stornuj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

# Kody odmów zgłaszanych przez usługę. Kody reguły dekretu i korekty leżą w ich modułach reguł.
KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.rok_zamkniety",
    "ksiegi.konto_wycofane",
    "ksiegi.konto_z_saldem",
    "ksiegi.brak_dekretu",
    "ksiegi.dekret_z_dokumentu",
    "ksiegi.najpierw_storno",
    "ksiegi.juz_stornowany",
    "ksiegi.storno_za_wczesnie",
    "ksiegi.dekret_roboczy",
    "ksiegi.nie_roboczy",
    "ksiegi.dowod_uzupelniony",
    "ksiegi.bo_tylko_pierwszy_rok",
    "ksiegi.bo_juz_jest",
    "ksiegi.bo_konto_wynikowe",
)

# Ostrzeżenie o ujęciu na bieżąco. Usługa je dodaje, gdy reguła zgłasza brak ujęcia, a konto gotówkowe istnieje.
_UWAGA_BIEZACO = "Operację gotówkową ujmuje się tego samego dnia."


def zapisz_dekret(k: Kontekst, p: ZapiszDekret) -> WynikDekretu:
    with transakcja(k.conn):
        return zapisz_dekret_w_transakcji(k, p, ZrodloDekretu.RECZNY)


def zapisz_dekret_w_transakcji(
    k: Kontekst, p: ZapiszDekret, zrodlo: ZrodloDekretu = ZrodloDekretu.MODUL
) -> WynikDekretu:
    return _zapisz(k, p, zrodlo, "ksiegi.dekret_zapisz")


def stornuj_dekret(k: Kontekst, p: StornujDekret) -> WynikDekretu:
    with transakcja(k.conn):
        return stornuj_dekret_w_transakcji(k, p)


def stornuj_dekret_w_transakcji(k: Kontekst, p: StornujDekret, *, z_dokumentu: bool = False) -> WynikDekretu:
    oryginal = _dekret(k, p.dekret_id)
    if oryginal.rodzaj_zapisu == "storno" or baza_dekret.storno_dla(k.conn, oryginal.id) is not None:
        raise Odmowa(
            "ksiegi.juz_stornowany",
            "Ten dekret ma już storno albo sam jest stornem.",
            "Zapisz nowy dekret.",
            pole="dekret_id",
        )
    if oryginal.zatwierdzono is None:
        # Roboczy nie ma numeru, więc nie ma czego odwrócić. Zatwierdza się go albo usuwa.
        raise Odmowa(
            "ksiegi.dekret_roboczy",
            "Dekret nie jest jeszcze zaksięgowany.",
            "Najpierw go zatwierdź.",
            pole="dekret_id",
        )
    # Dekret z dokumentu cofa tylko usługa tego dokumentu, która ma jego rozliczenia pod ręką.
    powiazany = None if z_dokumentu else baza_dekret.powiazanie(k.conn, oryginal.id)
    if powiazany is not None:
        raise Odmowa(
            "ksiegi.dekret_z_dokumentu",
            f"Ten dekret powstał z dokumentu: {powiazany}.",
            "Cofnij księgowanie przy tym dokumencie.",
            pole="dekret_id",
        )
    if not p.powod.strip():
        raise Odmowa("ksiegi.dekret_niepelny", "Storno wymaga powodu.", "Wpisz powód storna.", pole="powod")
    if p.data_ujecia < oryginal.data_ujecia:
        raise Odmowa(
            "ksiegi.storno_za_wczesnie",
            "Storno nie może mieć dnia wcześniejszego niż dekret.",
            f"Podaj dzień od {oryginal.data_ujecia:%d.%m.%Y}.",
            pole="data_ujecia",
        )
    okres = _okres_storna(k, oryginal, p.data_ujecia)
    _regula_korekty(k, oryginal, p.data_ujecia)

    numer = baza_dekret.nastepny_numer(k.conn, okres.id)
    naglowek: dict[str, SqlWartosc] = {
        "okres_obrotowy_id": okres.id,
        "numer": numer,
        "data_ujecia": p.data_ujecia.isoformat(),
        "data_zaksiegowania": k.zegar.dzis().isoformat(),
        "rodzaj_dowodu": RodzajDowodu.KORYGUJACY.name,
        "numer_dowodu": f"STORNO {oryginal.numer}",
        "uzasadnienie_braku": None,
        "dowody_zrodlowe": None,
    }
    # Rozrachunki przed stornem: cofają rozliczenia tego dekretu i odmawiają, gdy rozrachunek ma zapłatę z innego dekretu.
    usluga_rozrachunki.przed_stornem_w_transakcji(k, oryginal.id, p.data_ujecia)
    storno_id = stornuj(
        k.conn, "dekret", oryginal.id, naglowek=naglowek, powod=p.powod.strip(), teraz=k.zegar.teraz()
    )
    baza_dekret.skopiuj_kurs(k.conn, oryginal.id, storno_id, k.zegar.teraz())
    wynik = WynikDekretu(id=storno_id, numer=numer)
    dziennik.zapisz(k, "ksiegi.dekret_storno", "dekret", storno_id, None, wynik)
    return wynik


def zatwierdz_roboczy(k: Kontekst, p: ZatwierdzRoboczy) -> WynikDekretu:
    with transakcja(k.conn):
        return _zatwierdz_w_transakcji(k, p)


def usun_roboczy(k: Kontekst, p: UsunRoboczy) -> None:
    with transakcja(k.conn):
        wiersz = _dekret(k, p.dekret_id)
        if wiersz.zatwierdzono is not None:
            raise Odmowa(
                "ksiegi.nie_roboczy",
                "Dekret jest już zatwierdzony.",
                "Zaksięgowanego dekretu nie usuwa się, wystornuj go.",
                pole="dekret_id",
            )
        baza_dekret.usun_roboczy(k.conn, wiersz.id)
        dziennik.zapisz(k, "ksiegi.dekret_usun", "dekret", wiersz.id, wiersz, None)


def uzupelnij_dowod(k: Kontekst, p: UzupelnijDowod) -> None:
    with transakcja(k.conn):
        _uzupelnij_w_transakcji(k, p)


def wprowadz_bilans_otwarcia(k: Kontekst, p: WprowadzBilansOtwarcia) -> WynikDekretu:
    with transakcja(k.conn):
        return _bilans_w_transakcji(k, p)


def wycofaj_konto(k: Kontekst, p: WycofajKonto) -> KontoPlanu:
    with transakcja(k.conn):
        konto = _konto(k, p.konto_id)
        if konto.wycofane:
            raise Odmowa(
                "ksiegi.konto_wycofane",
                f"Konto {konto.numer} jest wycofane.",
                "Wybierz inne konto.",
                pole="konto_id",
            )
        saldo = baza_dekret.saldo_konta(k.conn, konto.id)
        if saldo != 0:
            raise Odmowa(
                "ksiegi.konto_z_saldem",
                f"Konto {konto.numer} ma saldo {kwota_tekst(z_groszy(saldo))}.",
                "Przenieś saldo dekretem, potem wycofaj konto.",
                pole="konto_id",
            )
        baza_dekret.wycofaj_konto(k.conn, konto.id, k.zegar.teraz())
        po = _konto(k, konto.id)
        dziennik.zapisz(k, "ksiegi.konto_wycofaj", "konto", konto.id, konto, po)
        return po


def podglad_zapisz_dekret(k: Kontekst, p: ZapiszDekret) -> PodgladDekretu:
    del k  # Podgląd nie czyta bazy, ale sygnatura zostaje jak u pozostałych operacji zapisu.
    return podglad_pozycji(p.pozycje)


def podglad_pozycji(pozycje: tuple[PozycjaDekretu, ...]) -> PodgladDekretu:
    # Sumy liczy się bez reguł, żeby formularz pokazał różnicę także przy niezbilansowanym zapisie.
    suma_wn = sum((poz.kwota for poz in pozycje if poz.strona is Strona.WN), Decimal("0"))
    suma_ma = sum((poz.kwota for poz in pozycje if poz.strona is Strona.MA), Decimal("0"))
    return PodgladDekretu(suma_wn=suma_wn, suma_ma=suma_ma, roznica=suma_wn - suma_ma)


def _zapisz(k: Kontekst, p: ZapiszDekret, zrodlo: ZrodloDekretu, operacja: str) -> WynikDekretu:
    okres = _okres_do_zapisu(k, p.data_ujecia)
    konta = _konta_pozycji(k, p.pozycje)
    dane = _dane(k, p, okres, konta)
    obliczenie = _regula(k, dane)
    _sprawdz_poprawke(k, p)
    _regula_korekty_dowodu(k, p)
    numer, dekret_id = _wpisz(k, p, okres.id, zrodlo, dane.data_zaksiegowania, konta)
    wynik = WynikDekretu(id=dekret_id, numer=numer, uwagi=_uwagi(dane, obliczenie))
    dziennik.zapisz(k, operacja, "dekret", dekret_id, None, wynik)
    return wynik


def _wpisz(
    k: Kontekst,
    p: ZapiszDekret,
    okres_id: int,
    zrodlo: ZrodloDekretu,
    data_zaksiegowania: date,
    konta: tuple[KontoPlanu, ...],
) -> tuple[int, int]:
    numer = baza_dekret.nastepny_numer(k.conn, okres_id)
    naglowek = _naglowek(p, okres_id, numer, data_zaksiegowania, zrodlo)
    pozycje: list[dict[str, SqlWartosc]] = [
        _wiersz_zapisu(lp, poz, konto) for lp, (poz, konto) in enumerate(zip(p.pozycje, konta, strict=True), start=1)
    ]
    # Dodanie zatwierdza dekret na końcu, bo baza pilnuje bilansu dopiero przy gotowych pozycjach.
    dekret_id = dodaj_zapis(k.conn, "dekret", naglowek, {"zapis": pozycje}, teraz=k.zegar.teraz())
    if p.kurs is not None:
        dodaj_zapis(
            k.conn,
            "dekret_kurs_waluty",
            {
                "dekret_id": dekret_id,
                "waluta": p.kurs.waluta,
                "kurs": str(p.kurs.kurs),
                "dzien": p.kurs.dzien.isoformat(),
                "tabela": p.kurs.tabela,
                "zrodlo": p.kurs.zrodlo.name,
                "netto_wal": None,
                "vat_wal": None,
            },
            teraz=k.zegar.teraz(),
        )
    return numer, dekret_id


def _naglowek(
    p: ZapiszDekret, okres_id: int, numer: int, data_zaksiegowania: date, zrodlo: ZrodloDekretu
) -> dict[str, SqlWartosc]:
    return {
        "okres_obrotowy_id": okres_id,
        "numer": numer,
        "data_operacji": p.data_operacji.isoformat(),
        "data_ujecia": p.data_ujecia.isoformat(),
        "data_zaksiegowania": data_zaksiegowania.isoformat(),
        "rodzaj_dowodu": p.rodzaj_dowodu.name,
        "numer_dowodu": p.numer_dowodu,
        "data_dowodu": _iso(p.data_dowodu),
        "opis": p.opis,
        "osoba_odpowiedzialna": p.osoba_odpowiedzialna,
        "uzasadnienie_braku": p.uzasadnienie_braku,
        "dowody_zrodlowe": "\n".join(p.dowody_zrodlowe) if p.dowody_zrodlowe else None,
        "zrodlo": zrodlo.name,
        "dokument_id": p.dokument_id,
        "rodzaj_zapisu": "poprawka" if p.koryguje_id is not None else "pierwotny",
        "koryguje_id": p.koryguje_id,
        "powod_korekty": p.powod_korekty,
    }


def _wiersz_zapisu(lp: int, poz: PozycjaDekretu, konto: KontoPlanu) -> dict[str, SqlWartosc]:
    return {
        "lp": lp,
        "konto_id": konto.id,
        "strona": poz.strona.name,
        "kwota_gr": na_grosze(poz.kwota),
        "waluta": poz.waluta,
        "kwota_wal": None if poz.kwota_waluty is None else str(poz.kwota_waluty),
        "opis": poz.opis,
    }


def _okres_do_zapisu(k: Kontekst, dzien: date) -> OkresObrotowy:
    wymagaj_ksiag(k, dzien)
    okres = okres_obrotowy_na_dzien(k, dzien)
    if okres.zamkniety:
        raise Odmowa(
            "ksiegi.rok_zamkniety",
            f"Księgi roku {okres.nazwa} są zamknięte.",
            "Podaj dzień w otwartym roku obrotowym.",
            pole="data_ujecia",
        )
    return okres


def _konta_pozycji(k: Kontekst, pozycje: tuple[PozycjaDekretu, ...]) -> tuple[KontoPlanu, ...]:
    konta: list[KontoPlanu] = []
    for i, poz in enumerate(pozycje):
        konto = konto_planu(k, poz.konto)
        if konto.wycofane:
            raise Odmowa(
                "ksiegi.konto_wycofane",
                f"Konto {konto.numer} jest wycofane.",
                "Wybierz inne konto.",
                pole=f"pozycje.{i}.konto",
            )
        konta.append(konto)
    return tuple(konta)


def _dane(k: Kontekst, p: ZapiszDekret, okres: OkresObrotowy, konta: tuple[KontoPlanu, ...]) -> DaneDekretu:
    liczba_walut = sum(1 for poz in p.pozycje if poz.kwota_waluty is not None)
    return DaneDekretu(
        polecenie=p,
        okres=okres.okres,
        rok_operacji_otwarty=_rok_operacji_otwarty(k, p.data_operacji),
        data_zaksiegowania=k.zegar.dzis(),
        konta_w_dniu=tuple(konto.numer for konto in konta if konto.w_dniu),
        # Grosz na każdą pozycję z kwotą walutową, bo każda z nich może się zaokrąglić o grosz.
        tolerancja=Decimal("0.01") * liczba_walut,
    )


def _rok_operacji_otwarty(k: Kontekst, dzien: date) -> bool:
    # Rok sprzed programu albo bez okresu nie jest otwarty, więc zapis trafia do bieżącego roku.
    try:
        okres = okres_obrotowy_na_dzien(k, dzien)
    except Odmowa:
        return False
    return not okres.zamkniety


def _regula(k: Kontekst, dane: DaneDekretu) -> Obliczenie:
    dzien = dane.polecenie.data_ujecia
    return policz(WYBOR_DEKRET, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _regula_korekty_dowodu(k: Kontekst, p: ZapiszDekret) -> None:
    # Dowód korygujący ma kwoty jednego znaku, bo inaczej nie da się go zaksięgować jako poprawki.
    if p.rodzaj_dowodu is not RodzajDowodu.KORYGUJACY:
        return
    kwoty = tuple(poz.kwota for poz in p.pozycje)
    policz(
        WYBOR_KOREKTA_ZAPISOW,
        DaneKorekty(najmniejsza=min(kwoty), najwieksza=max(kwoty)),
        cechy=k.firma.na_dzien(p.data_ujecia),
        na_dzien=p.data_ujecia,
        przepisy=k.przepisy,
    )


def _sprawdz_poprawke(k: Kontekst, p: ZapiszDekret) -> None:
    if p.koryguje_id is None:
        return
    poprawiany = baza_dekret.wczytaj(k.conn, p.koryguje_id)
    if poprawiany is None:
        raise Odmowa("ksiegi.brak_dekretu", "Nie ma takiego dekretu.", "Wybierz dekret z dziennika.", pole="koryguje_id")
    if baza_dekret.storno_dla(k.conn, poprawiany.id) is None:
        raise Odmowa("ksiegi.najpierw_storno", "Poprawiany dekret nie ma storna.", "Najpierw go wystornuj.", pole="koryguje_id")


def _okres_storna(k: Kontekst, oryginal: baza_dekret.WierszDekretu, dzien: date) -> OkresObrotowy:
    # Storno leży w roku oryginału, gdy ten jest otwarty. Gdy jest zamknięty, leży w pierwszym otwartym roku.
    rok_oryginalu = okres_obrotowy(k, oryginal.okres_obrotowy_id)
    if not rok_oryginalu.zamkniety:
        if _okres_id_na_dzien(k, dzien) != rok_oryginalu.id:
            raise _zly_rok(oryginal.data_operacji, "Podaj dzień ujęcia w tamtym roku obrotowym.")
        return rok_oryginalu
    otwarty = next((rok for rok in okresy_obrotowe(k) if not rok.zamkniety), None)
    if otwarty is None:
        raise _zly_rok(oryginal.data_operacji, "Otwórz rok obrotowy w księgach.")
    if _okres_id_na_dzien(k, dzien) != otwarty.id:
        raise _zly_rok(oryginal.data_operacji, f"Podaj dzień w roku {otwarty.nazwa}.")
    return otwarty


def _okres_id_na_dzien(k: Kontekst, dzien: date) -> int | None:
    try:
        return okres_obrotowy_na_dzien(k, dzien).id
    except Odmowa:
        return None


def _zly_rok(data_operacji: date, co_dalej: str) -> Odmowa:
    return Odmowa(
        "ksiegi.zly_rok_ujecia",
        f"Operacja z {data_operacji:%d.%m.%Y} należy do roku, który jest jeszcze otwarty.",
        co_dalej,
        pole="data_ujecia",
    )


def _regula_korekty(k: Kontekst, oryginal: baza_dekret.WierszDekretu, dzien: date) -> None:
    # Storno odwraca kwoty, więc reguła korekty sprawdza je z przeciwnym znakiem.
    kwoty = tuple(-zapis.kwota_gr for zapis in baza_dekret.zapisy(k.conn, oryginal.id))
    policz(
        WYBOR_KOREKTA_ZAPISOW,
        DaneKorekty(najmniejsza=z_groszy(min(kwoty)), najwieksza=z_groszy(max(kwoty))),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _zatwierdz_w_transakcji(k: Kontekst, p: ZatwierdzRoboczy) -> WynikDekretu:
    wiersz = _dekret(k, p.dekret_id)
    if wiersz.zatwierdzono is not None:
        raise Odmowa("ksiegi.nie_roboczy", "Dekret jest już zatwierdzony.", "Błąd popraw stornem.", pole="dekret_id")
    polecenie = _polecenie_z_wiersza(k, wiersz)
    okres = _okres_do_zapisu(k, polecenie.data_ujecia)
    if okres.id != wiersz.okres_obrotowy_id:
        raise _zly_rok(polecenie.data_operacji, "Podaj dzień ujęcia w roku, w którym dekret leży.")
    konta = _konta_pozycji(k, polecenie.pozycje)
    dane = _dane(k, polecenie, okres, konta)
    obliczenie = _regula(k, dane)
    _sprawdz_poprawke(k, polecenie)
    _regula_korekty_dowodu(k, polecenie)
    numer = baza_dekret.nastepny_numer(k.conn, okres.id)
    baza_dekret.zatwierdz(k.conn, wiersz.id, numer, dane.data_zaksiegowania, k.zegar.teraz())
    wynik = WynikDekretu(id=wiersz.id, numer=numer, uwagi=_uwagi(dane, obliczenie))
    dziennik.zapisz(k, "ksiegi.dekret_zatwierdz", "dekret", wiersz.id, None, wynik)
    return wynik


def _polecenie_z_wiersza(k: Kontekst, w: baza_dekret.WierszDekretu) -> ZapiszDekret:
    # Roboczy z przeniesienia może nie mieć części danych. Wtedy reguła nie ma czego sprawdzić, więc odmawiamy.
    if w.rodzaj_dowodu is None:
        raise _niepelny("rodzaj_dowodu")
    if w.numer_dowodu is None:
        raise _niepelny("numer_dowodu")
    if w.osoba_odpowiedzialna is None:
        raise _niepelny("osoba_odpowiedzialna")
    pozycje = tuple(
        PozycjaDekretu(
            konto=zapis.konto_numer,
            strona=zapis.strona,
            kwota=z_groszy(zapis.kwota_gr),
            opis=zapis.opis,
            waluta=zapis.waluta,
            kwota_waluty=None if zapis.kwota_wal is None else Decimal(zapis.kwota_wal),
        )
        for zapis in baza_dekret.zapisy(k.conn, w.id)
    )
    return ZapiszDekret(
        data_operacji=w.data_operacji,
        data_ujecia=w.data_ujecia,
        rodzaj_dowodu=w.rodzaj_dowodu,
        numer_dowodu=w.numer_dowodu,
        data_dowodu=w.data_dowodu,
        opis=w.opis,
        osoba_odpowiedzialna=w.osoba_odpowiedzialna,
        pozycje=pozycje,
        kurs=baza_dekret.kurs(k.conn, w.id),
        dowody_zrodlowe=tuple(w.dowody_zrodlowe.split("\n")) if w.dowody_zrodlowe else (),
        uzasadnienie_braku=w.uzasadnienie_braku,
        dokument_id=w.dokument_id,
        koryguje_id=w.koryguje_id,
        powod_korekty=w.powod_korekty,
    )


def _uzupelnij_w_transakcji(k: Kontekst, p: UzupelnijDowod) -> None:
    wiersz = _dekret(k, p.dekret_id)
    if p.numer_dowodu is None and p.data_dowodu is None and p.rodzaj_dowodu is None:
        raise _niepelny("numer_dowodu")
    # Pole wypełnione w nagłówku albo już uzupełnione raz nie przyjmuje drugiej wartości.
    zajete = (
        (p.numer_dowodu is not None and wiersz.numer_dowodu is not None)
        or (p.data_dowodu is not None and wiersz.data_dowodu is not None)
        or (p.rodzaj_dowodu is not None and wiersz.rodzaj_dowodu is not None)
    )
    if zajete or baza_dekret.uzupelniono(k.conn, wiersz.id):
        raise Odmowa(
            "ksiegi.dowod_uzupelniony",
            "Tych danych dowodu nie można już dopisać.",
            "Wystornuj dekret i zapisz go ponownie.",
            pole="dekret_id",
        )
    dodaj_zapis(
        k.conn,
        "dekret_uzupelnienie_dowodu",
        {
            "dekret_id": wiersz.id,
            "numer_dowodu": p.numer_dowodu,
            "data_dowodu": _iso(p.data_dowodu),
            "rodzaj_dowodu": None if p.rodzaj_dowodu is None else p.rodzaj_dowodu.name,
            "osoba": k.wykonawca.osoba,
        },
        teraz=k.zegar.teraz(),
    )
    dziennik.zapisz(k, "ksiegi.dowod_uzupelnij", "dekret", wiersz.id, None, p)


def _bilans_w_transakcji(k: Kontekst, p: WprowadzBilansOtwarcia) -> WynikDekretu:
    okres = okres_obrotowy(k, p.okres_obrotowy_id)
    pierwszy = okresy_obrotowe(k)[0]
    if pierwszy.id != okres.id:
        raise Odmowa(
            "ksiegi.bo_tylko_pierwszy_rok",
            "Bilans otwarcia wpisuje się tylko w pierwszym roku. Dalsze salda przechodzą same.",
            "Popraw saldo dekretem w bieżącym roku.",
            pole="okres_obrotowy_id",
        )
    if baza_dekret.bilans_otwarcia_czynny(k.conn, okres.id):
        raise Odmowa(
            "ksiegi.bo_juz_jest",
            "Bilans otwarcia jest już wpisany.",
            "Wystornuj go i wpisz ponownie.",
            pole="okres_obrotowy_id",
        )
    for i, poz in enumerate(p.pozycje):
        konto = konto_planu(k, poz.konto)
        if konto.rodzaj is RodzajKonta.WYNIKOWE:
            raise Odmowa(
                "ksiegi.bo_konto_wynikowe",
                f"Konto {konto.numer} jest wynikowe i nie ma bilansu otwarcia.",
                "Użyj konta bilansowego.",
                pole=f"pozycje.{i}.konto",
            )
    polecenie = ZapiszDekret(
        data_operacji=okres.okres.od,
        data_ujecia=okres.okres.od,
        rodzaj_dowodu=RodzajDowodu.WEWNETRZNY,
        numer_dowodu=f"INWENTARZ {p.inwentarz_z_dnia:%d.%m.%Y}",
        data_dowodu=None,
        opis="Bilans otwarcia",
        osoba_odpowiedzialna=p.osoba_odpowiedzialna,
        pozycje=p.pozycje,
    )
    wynik = _zapisz(k, polecenie, ZrodloDekretu.BILANS_OTWARCIA, "ksiegi.bilans_otwarcia")
    usluga_rozrachunki.otworz_bilansowe_w_transakcji(k, wynik.id)
    return wynik


def _dekret(k: Kontekst, dekret_id: int) -> baza_dekret.WierszDekretu:
    wiersz = baza_dekret.wczytaj(k.conn, dekret_id)
    if wiersz is None:
        raise Odmowa("ksiegi.brak_dekretu", "Nie ma takiego dekretu.", "Wybierz dekret z dziennika.", pole="dekret_id")
    return wiersz


def _konto(k: Kontekst, konto_id: int) -> KontoPlanu:
    wiersz = baza_konto.wczytaj(k.conn, konto_id)
    if wiersz is None:
        raise Odmowa("ksiegi.brak_konta", "W planie kont nie ma takiego konta.", "Wybierz konto z planu.", pole="konto_id")
    return wiersz


def _uwagi(dane: DaneDekretu, obliczenie: Obliczenie) -> tuple[str, ...]:
    # Brak ujęcia na bieżąco nie odmawia, bo kwota mogła wpłynąć później. Ostrzega tylko przy kontach gotówkowych.
    biezaco = obliczenie.ustalenie("na_biezaco").wartosc
    if dane.konta_w_dniu and not biezaco:
        return (_UWAGA_BIEZACO,)
    return ()


def _niepelny(pole: str) -> Odmowa:
    return Odmowa(
        "ksiegi.dekret_niepelny",
        "Zapis nie ma wszystkich wymaganych danych.",
        "Uzupełnij opis, numer dowodu, osobę odpowiedzialną i co najmniej dwie pozycje.",
        pole=pole,
    )


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()
