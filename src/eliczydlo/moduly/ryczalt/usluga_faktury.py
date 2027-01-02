"""Faktura w ewidencji ryczałtu: propozycja ujęcia, wpis z faktury, korekta i wycofanie.

Moduł `faktury` woła te funkcje i sam niczego nie liczy. Wpis idzie przez te same kontrole i zapis co ręczny wpis
z `usluga_zapis` i `usluga_poprawki`. Funkcje z końcówką `_w_transakcji` wołają się z cudzej transakcji.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt import baza
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu, WynikWpisu
from eliczydlo.moduly.ryczalt.dane_faktury import (
    FakturaDoEwidencji,
    KodUjecia,
    KorektaFaktury,
    PropozycjaPrzychodu,
    WpisFaktury,
)
from eliczydlo.moduly.ryczalt.dane_poprawki import PozycjaZmniejszenia, ZmniejszPrzychod
from eliczydlo.moduly.ryczalt.dane_reguly import RegulaPrzychodu
from eliczydlo.moduly.ryczalt.usluga_poprawki import _suma_zmniejszen, zmniejsz_przychod_w_transakcji
from eliczydlo.moduly.ryczalt.usluga_reguly import OPERACJA_ZAPISU, OPERACJA_ZMIANY, regula_nabywcy
from eliczydlo.moduly.ryczalt.usluga_zapis import _sprawdz_forme
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.baza.zapis import stornuj
from eliczydlo.silnik.firma import Cechy, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import OpisOdmowy, Odmowa
from eliczydlo.silnik.propozycja import GrupaPozycji, WariantPozycji
from eliczydlo.silnik.transakcja import wymagaj_aktywnej

OPERACJA_WYCOFANIA = "ryczalt.faktura_wycofaj"
OPERACJA_WYCOFANIA_ZAPLATY = "ryczalt.zaplata_wycofaj"

# Kody odmów tej usługi. Kody z wpisów i poprawek zgłaszają ich własne usługi, więc tu ich nie ma.
KODY_ODMOW_FAKTURY: tuple[str, ...] = (
    "ryczalt.najem_bez_zaplaty",
    "ryczalt.podzial_niezgodny",
    "ryczalt.korekta_kilka_stawek",
)

_UWAGA_NABYWCY = "Uzupe\u0142nij kontrahenta przed JPK_EWP"
_OPIS_NAJEM_BEZ_ZAPLATY = OpisOdmowy(
    kod="ryczalt.najem_bez_zaplaty",
    komunikat="Najem prywatny wpisuje się z otrzymanych pieniędzy, a ta faktura nie ma zapłaty.",
    co_dalej="Poczekaj na zapłatę albo zmień regułę nabywcy.",
    pole=None,
    przepisy=(),
)
_NAZWY_ZRODLA: dict[ZrodloPrzychodu, str] = {
    ZrodloPrzychodu.DZIALALNOSC: "dzia\u0142alno\u015b\u0107",
    ZrodloPrzychodu.NAJEM_PRYWATNY: "najem prywatny",
}
_PUNKTY_DZIALALNOSCI: tuple[Punkt, ...] = tuple(p for p in Punkt if p not in (Punkt.P8, Punkt.ZBYCIE_PRAW))
_PUNKTY_NAJMU: tuple[Punkt, ...] = (Punkt.P4, Punkt.P1B)


def propozycja_faktury(k: Kontekst, f: FakturaDoEwidencji) -> PropozycjaPrzychodu:
    """Propozycja ujęcia faktury: kod z reguły nabywcy, albo pytanie, gdy reguły nie ma lub jest niepełna."""
    warianty = _warianty(k, k.firma.na_dzien(f.dzien), f.dzien)
    zostalo = zostalo_do_wpisania(k, f)
    if f.nabywca_kraj is None or f.nabywca_numer is None:
        return PropozycjaPrzychodu(
            GrupaPozycji.ODPOWIEDZ, None, warianty, None, zostalo, "", (_UWAGA_NABYWCY,)
        )
    regula = regula_nabywcy(k, f.nabywca_kraj, f.nabywca_numer)
    if regula is None:
        return PropozycjaPrzychodu(GrupaPozycji.ODPOWIEDZ, None, warianty, None, zostalo, OPERACJA_ZAPISU, ())
    kod = KodUjecia(regula.punkt, regula.zrodlo, regula.powiazany)
    # Od 2027 r. punkt 4 zależy od odpowiedzi o podmiot powiązany, więc reguła bez niej nie daje kodu.
    if kod.punkt is Punkt.P4 and kod.powiazany is None and _powiazanie_od_2027(k, f.dzien):
        return PropozycjaPrzychodu(GrupaPozycji.ODPOWIEDZ, None, warianty, None, zostalo, OPERACJA_ZMIANY, ())
    tekst = _kod_tekst(kod)
    if kod.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY and f.zaplata_id is None:
        return PropozycjaPrzychodu(
            GrupaPozycji.ZABLOKOWANE, tekst, warianty, _OPIS_NAJEM_BEZ_ZAPLATY, zostalo, "", ()
        )
    return PropozycjaPrzychodu(GrupaPozycji.GOTOWE, tekst, warianty, None, zostalo, "", ())


def pozycje_z_kodu(kod: str, kwota: Decimal) -> tuple[PozycjaPrzychodu, ...]:
    """Jedna pozycja dowodu dla kodu ujęcia. Źródło przychodu bierze się z reguły nabywcy, nie z kodu."""
    ku = _kod_z_tekstu(kod)
    return (PozycjaPrzychodu(punkt=ku.punkt, kwota=kwota, vat_nalezny=None, powiazany=ku.powiazany),)


def przychod_z_faktury(k: Kontekst, f: FakturaDoEwidencji, pozycje: tuple[PozycjaPrzychodu, ...]) -> DodajPrzychod:
    """Wpis przychodu z faktury. Nie zapisuje: zapis robi wołający przez `dodaj_przychod_w_transakcji`."""
    regula = _regula(k, f)
    zrodlo = ZrodloPrzychodu.DZIALALNOSC if regula is None else regula.zrodlo
    if zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY and f.zaplata_id is None:
        raise _odmowa(_OPIS_NAJEM_BEZ_ZAPLATY)
    if sum((poz.kwota for poz in pozycje), Decimal(0)) != zostalo_do_wpisania(k, f):
        raise Odmowa(
            "ryczalt.podzial_niezgodny",
            "Suma pozycji nie równa się kwocie do wpisania z tej faktury.",
            "Popraw kwoty pozycji, żeby ich suma była równa kwocie do wpisania.",
            pole="pozycje",
        )
    # Faktura czynnego podatnika ma kwotę już bez VAT, więc VAT należny wynosi zero.
    if zrodlo is ZrodloPrzychodu.DZIALALNOSC and k.firma.na_dzien(f.dzien).vat is StatusVat.CZYNNY:
        pozycje = tuple(replace(poz, vat_nalezny=Decimal(0)) for poz in pozycje)
    return DodajPrzychod(
        data_uzyskania=f.dzien,
        numer_dowodu=f.numer,
        zrodlo=zrodlo,
        # Brak numeru nabywcy zostaje puste, a nie „bez kontrahenta”, żeby dało się go uzupełnić.
        bez_kontrahenta=None,
        nr_ksef=f.nr_ksef,
        kontrahent_kraj=f.nabywca_kraj,
        kontrahent_numer=f.nabywca_numer,
        data_otrzymania=None,
        uwagi=None,
        pozycje=pozycje,
        faktura_sprzedazy_id=f.faktura_id,
        zaplata_id=f.zaplata_id,
    )


def zostalo_do_wpisania(k: Kontekst, f: FakturaDoEwidencji) -> Decimal:
    """Kwota faktury minus wpisy tej faktury i zapłaty oraz wpisy ręczne z tym dowodem albo numerem KSeF."""
    suma_gr: int = k.conn.execute(
        f"SELECT COALESCE(SUM(r.kwota_gr), 0) FROM {sql_czynne(baza.TABELA)} AS r "
        "WHERE r.rodzaj_wpisu IN ('przychod', 'zbycie') AND ("
        "(r.faktura_sprzedazy_id = ? AND r.zaplata_id IS ?) "
        "OR (r.faktura_sprzedazy_id IS NULL AND (r.numer_dowodu = ? OR (? IS NOT NULL AND r.nr_ksef = ?))))",
        (f.faktura_id, f.zaplata_id, f.numer, f.nr_ksef, f.nr_ksef),
    ).fetchone()[0]
    return max(Decimal(0), f.kwota - _zl(suma_gr))


def zmniejsz_fakture_w_transakcji(k: Kontekst, p: KorektaFaktury) -> WynikWpisu:
    """Zmniejszenie przychodu o kwotę faktury korygującej. Jeden wpis faktury pierwotnej, bez podziału."""
    wymagaj_aktywnej(k.conn, "ryczalt.zmniejsz_fakture_w_transakcji")
    wiersze: list[tuple[int, str]] = k.conn.execute(
        f"SELECT r.id, r.data_uzyskania FROM {sql_czynne(baza.TABELA)} AS r "
        "WHERE r.faktura_sprzedazy_id = ? AND r.rodzaj_wpisu = 'przychod' ORDER BY r.id",
        (p.faktura_pierwotna_id,),
    ).fetchall()
    if not wiersze:
        raise Odmowa(
            "ryczalt.brak_wpisu",
            "Faktura nie ma czynnego wpisu w ewidencji.",
            "Najpierw wpisz fakturę do ewidencji.",
            pole="faktura_pierwotna_id",
        )
    if len(wiersze) > 1:
        raise Odmowa(
            "ryczalt.korekta_kilka_stawek",
            "Faktura ma wpisy w kilku stawkach, więc korektę rozdziela użytkownik.",
            "Zmniejsz każdy wpis osobno na ekranie zmniejszenia.",
            pole="kwota",
        )
    wpis_id, data_wpisu = wiersze[0]
    vat = Decimal(0) if k.firma.na_dzien(date.fromisoformat(data_wpisu)).vat is StatusVat.CZYNNY else None
    pozycja = PozycjaZmniejszenia(wpis_id=wpis_id, kwota=p.kwota, vat_nalezny=vat, punkt_reszty=None)
    return zmniejsz_przychod_w_transakcji(
        k,
        ZmniejszPrzychod(
            numer_dokumentu=p.numer,
            dzien_dokumentu=p.dzien,
            pozycje=(pozycja,),
            faktura_sprzedazy_id=p.faktura_korygujaca_id,
        ),
    )


def wycofaj_fakture_w_transakcji(k: Kontekst, faktura_id: int, powod: str) -> tuple[int, ...]:
    """Storno czynnych wpisów faktury, także zmniejszeń faktury korygującej. Zwraca id storn, pusta krotka gdy brak."""
    wymagaj_aktywnej(k.conn, "ryczalt.wycofaj_fakture_w_transakcji")
    # Zbycie nie jest stornowane tutaj: wycofuje się je z ewidencji osobną czynnością.
    wiersze: list[tuple[int, str, str, int, str]] = k.conn.execute(
        f"SELECT r.id, r.rodzaj_wpisu, r.numer_dowodu, r.kwota_gr, r.data_uzyskania "
        f"FROM {sql_czynne(baza.TABELA)} AS r "
        "WHERE r.faktura_sprzedazy_id = ? AND r.rodzaj_wpisu <> 'zbycie' ORDER BY r.id",
        (faktura_id,),
    ).fetchall()
    return _wycofaj_wiersze(k, OPERACJA_WYCOFANIA, wiersze, powod)


def wycofaj_zaplate_w_transakcji(k: Kontekst, zaplata_id: int, powod: str) -> tuple[int, ...]:
    """Storno czynnych wpisów przychodu z tą zapłatą. Zwraca id storn, pusta krotka gdy brak."""
    wymagaj_aktywnej(k.conn, "ryczalt.wycofaj_zaplate_w_transakcji")
    wiersze: list[tuple[int, str, str, int, str]] = k.conn.execute(
        f"SELECT r.id, r.rodzaj_wpisu, r.numer_dowodu, r.kwota_gr, r.data_uzyskania "
        f"FROM {sql_czynne(baza.TABELA)} AS r "
        "WHERE r.zaplata_id = ? AND r.rodzaj_wpisu = 'przychod' ORDER BY r.id",
        (zaplata_id,),
    ).fetchall()
    return _wycofaj_wiersze(k, OPERACJA_WYCOFANIA_ZAPLATY, wiersze, powod)


def wpisy_faktur(k: Kontekst, faktury: tuple[int, ...]) -> tuple[WpisFaktury, ...]:
    """Czynne wpisy przychodu, zbycia i zmniejszenia podanych faktur, po fakturze, dacie i numerze wpisu.

    Kwota ma znak: zmniejszenie jest ujemne i ma id faktury korygującej. Różnice kursowe nie wchodzą,
    bo nie są kwotą faktury.
    """
    if not faktury:
        return ()
    znaki = ", ".join("?" for _ in faktury)
    wiersze: list[tuple[int, int, int | None, str, int]] = k.conn.execute(
        f"SELECT r.faktura_sprzedazy_id, r.id, r.zaplata_id, r.data_uzyskania, r.kwota_gr "
        f"FROM {sql_czynne(baza.TABELA)} AS r "
        f"WHERE r.faktura_sprzedazy_id IN ({znaki}) "
        "AND r.rodzaj_wpisu IN ('przychod', 'zbycie', 'zmniejszenie') "
        "ORDER BY r.faktura_sprzedazy_id, r.data_uzyskania, r.id",
        faktury,
    ).fetchall()
    return tuple(
        WpisFaktury(
            faktura_id=faktura_id,
            wpis_id=wpis_id,
            zaplata_id=zaplata_id,
            data_uzyskania=date.fromisoformat(data),
            kwota=_zl(kwota_gr),
        )
        for faktura_id, wpis_id, zaplata_id, data, kwota_gr in wiersze
    )


def _wycofaj_wiersze(
    k: Kontekst, operacja: str, wiersze: list[tuple[int, str, str, int, str]], powod: str
) -> tuple[int, ...]:
    # Sprawdzenie przed pierwszym storno, żeby odmowa nie zostawiła połowy wycofania.
    for wpis_id, rodzaj, _, _, _ in wiersze:
        if rodzaj == "przychod" and _suma_zmniejszen(k.conn, wpis_id) != 0:
            raise Odmowa(
                "ryczalt.wpis_ma_zmniejszenia",
                "Ten wpis ma zapisane zmniejszenia.",
                "Najpierw wycofaj zmniejszenia.",
                pole="faktura_sprzedazy_id",
            )
    dzis = k.zegar.dzis()
    storna: list[int] = []
    for wpis_id, rodzaj, numer, kwota_gr, data in wiersze:
        storno_id = stornuj(
            k.conn,
            baza.TABELA,
            wpis_id,
            naglowek={"data_wpisu": dzis.isoformat()},
            powod=powod,
            teraz=k.zegar.teraz(),
        )
        przed = {"rodzaj_wpisu": rodzaj, "numer_dowodu": numer, "kwota_gr": kwota_gr, "data_uzyskania": data}
        dziennik.zapisz(k, operacja, baza.TABELA, storno_id, przed, None, powod=powod)
        storna.append(storno_id)
    return tuple(storna)


def _regula(k: Kontekst, f: FakturaDoEwidencji) -> RegulaPrzychodu | None:
    if f.nabywca_kraj is None or f.nabywca_numer is None:
        return None
    return regula_nabywcy(k, f.nabywca_kraj, f.nabywca_numer)


def _powiazanie_od_2027(k: Kontekst, dzien: date) -> bool:
    return k.przepisy.obowiazuje("ryczalt.punkt4_powiazany", dzien).obowiazuje


def _odpowiedzi(k: Kontekst, punkt: Punkt, dzien: date) -> tuple[bool | None, ...]:
    """Odpowiedzi o podmiot powiązany, z których układa się kod: 1b tylko z podmiotem, punkt 4 od 2027 r. z obu."""
    if punkt is Punkt.P1B:
        return (True,)
    if punkt is Punkt.P4 and _powiazanie_od_2027(k, dzien):
        return (True, False)
    return (None,)


def _dozwolone(cechy: Cechy, zrodlo: ZrodloPrzychodu) -> bool:
    try:
        _sprawdz_forme(cechy, zrodlo)
    except Odmowa:
        return False
    return True


def _warianty(k: Kontekst, cechy: Cechy, dzien: date) -> tuple[WariantPozycji, ...]:
    wynik: list[WariantPozycji] = []
    for zrodlo, punkty in (
        (ZrodloPrzychodu.DZIALALNOSC, _PUNKTY_DZIALALNOSCI),
        (ZrodloPrzychodu.NAJEM_PRYWATNY, _PUNKTY_NAJMU),
    ):
        if not _dozwolone(cechy, zrodlo):
            continue
        for punkt in punkty:
            for powiazany in _odpowiedzi(k, punkt, dzien):
                ku = KodUjecia(punkt, zrodlo, powiazany)
                wynik.append(WariantPozycji(kod=_kod_tekst(ku), nazwa=_nazwa_wariantu(ku)))
    return tuple(wynik)


def _nazwa_wariantu(ku: KodUjecia) -> str:
    nazwa = f"Punkt {ku.punkt.value}, {_NAZWY_ZRODLA[ku.zrodlo]}"
    if ku.powiazany is None:
        return nazwa
    return f"{nazwa}, podmiot powi\u0105zany" if ku.powiazany else f"{nazwa}, bez powi\u0105zania"


_ODPOWIEDZI_KODU: dict[str, bool | None] = {"tak": True, "nie": False, "-": None}
_TEKST_ODPOWIEDZI: dict[bool | None, str] = {True: "tak", False: "nie", None: "-"}


def _kod_tekst(ku: KodUjecia) -> str:
    return f"{ku.punkt.value}:{ku.zrodlo.value}:{_TEKST_ODPOWIEDZI[ku.powiazany]}"


def _kod_z_tekstu(kod: str) -> KodUjecia:
    czesci = kod.split(":")
    if len(czesci) != 3 or czesci[2] not in _ODPOWIEDZI_KODU:
        raise ValueError(f"Kod ujęcia {kod!r} nie ma postaci punkt:źródło:tak|nie|-.")
    return KodUjecia(
        punkt=Punkt(czesci[0]),
        zrodlo=ZrodloPrzychodu(czesci[1]),
        powiazany=_ODPOWIEDZI_KODU[czesci[2]],
    )


def _odmowa(opis: OpisOdmowy) -> Odmowa:
    return Odmowa(opis.kod, opis.komunikat, opis.co_dalej, opis.pole, opis.przepisy)


def _zl(grosze: int) -> Decimal:
    return Decimal(grosze).scaleb(-2)
