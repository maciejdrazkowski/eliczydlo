"""Zapis przychodu ryczałtu do ewidencji: kontrole w kolejności z opisu, jeden wiersz na pozycję dowodu.

Zapis idzie w jednej transakcji. Reguły liczy `silnik.licz.policz`, a SQL jest w `baza`. Kody odmów z reguł są
w ich plikach, a tutaj są tylko odmowy samej usługi.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt import baza
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import (
    DodajPrzychod,
    PozycjaPrzychodu,
    RodzajWpisu,
    RodzajZapisu,
    WynikWpisu,
)
from eliczydlo.moduly.ryczalt.dane_przychod import DaneTerminuWpisu, DaneWpisu
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.podstawy import INNA_KSIEGA, SPOLKA_ZOO
from eliczydlo.moduly.ryczalt.reguly_przychod import TERMIN_WPISU
from eliczydlo.moduly.ryczalt.reguly_przychod_wpisu import PRZYCHOD_WPISU
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, OkresCech, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import OpisOdmowy, Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

OPERACJA = "ryczalt.przychod_dodaj"
TERMIN_EWIDENCJI = "ryczalt.wpis_ewidencji"
# Nazwa wyniku wpisanego przez regułę terminu, po którym widać, że wpis jest po terminie.
WPIS_W_TERMINIE = "w_terminie"

# Kody odmów tej usługi. Kody z reguł i z wierszy `Brak` spis dokłada sam.
KODY_ODMOW_ZAPISU: tuple[str, ...] = (
    "ryczalt.data_z_przyszlosci",
    "ryczalt.brak_pozycji",
    "ryczalt.nabywca_sprzeczny",
    "ryczalt.najem_w_spolce",
    "ryczalt.zbycie_osobno",
    "ryczalt.punkt8_poza_ewidencja",
    "ryczalt.powiazanie_sprzeczne",
    "ryczalt.vat_przy_najmie",
    "ryczalt.dowod_juz_jest",
    "ryczalt.brak_wspolnika_na_ryczalcie",
    "ryczalt.wspolnik_wymagany",
)


def dodaj_przychod(k: Kontekst, p: DodajPrzychod) -> WynikWpisu:
    with transakcja(k.conn):
        return dodaj_przychod_w_transakcji(k, p)


def dodaj_przychod_w_transakcji(k: Kontekst, p: DodajPrzychod) -> WynikWpisu:
    """Ten sam zapis co `dodaj_przychod`, dla wołającego, który ma już swoją transakcję."""
    wymagaj_aktywnej(k.conn, "ryczalt.dodaj_przychod_w_transakcji")
    dzis = k.zegar.dzis()
    if p.data_uzyskania > dzis:
        raise Odmowa(
            "ryczalt.data_z_przyszlosci",
            "Data jest późniejsza niż dzisiejsza.",
            "Popraw datę.",
            pole="data_uzyskania",
        )
    if not p.pozycje:
        raise Odmowa(
            "ryczalt.brak_pozycji",
            "Wpis nie ma żadnej pozycji.",
            "Dodaj co najmniej jedną kwotę.",
            pole="pozycje",
        )
    if p.bez_kontrahenta is True and p.kontrahent_numer is not None:
        raise Odmowa(
            "ryczalt.nabywca_sprzeczny",
            "Zaznaczono brak nabywcy, a podano jego numer.",
            "Usuń numer albo zaznaczenie.",
            pole="kontrahent_numer",
        )
    data = _data_po_korekcie(k, p)
    cechy = k.firma.na_dzien(data)
    _sprawdz_forme(cechy, p.zrodlo)
    for n, poz in enumerate(p.pozycje):
        _sprawdz_pozycje(k, n, poz, data)
    przychody = tuple(_przychod(k, n, poz, p.zrodlo, cechy, data) for n, poz in enumerate(p.pozycje))
    for n, (poz, przychod) in enumerate(zip(p.pozycje, przychody, strict=True)):
        _sprawdz_stawke(k, n, poz, p.zrodlo, przychod, _cechy_stawki(k, cechy, data), data)
    if baza.dowod_juz_jest(k.conn, p.numer_dowodu, p.zrodlo, data.year):
        raise Odmowa(
            "ryczalt.dowod_juz_jest",
            "Dowód o tym numerze jest już w ewidencji tego roku.",
            "Otwórz istniejący wpis i go popraw.",
            pole="numer_dowodu",
        )
    # Termin liczy się przed zapisem, żeby ewentualna odmowa reguły nie zostawiła połowy wpisów.
    uwaga_terminu = _uwaga_terminu(k, cechy, data, dzis) if p.zrodlo is ZrodloPrzychodu.DZIALALNOSC else None
    uwagi = _tekst_uwag(p.uwagi, uwaga_terminu)
    wpisy = tuple(
        _zapisz_pozycje(k, p, data, poz, przychod, dzis, uwagi)
        for poz, przychod in zip(p.pozycje, przychody, strict=True)
    )
    return WynikWpisu(
        wpisy=wpisy,
        numer_dowodu=p.numer_dowodu,
        data_uzyskania=data,
        miesiac=Okres.miesiac(data.year, data.month),
        kwota_razem=sum(przychody, Decimal(0)),
        uwagi=(uwaga_terminu,) if uwaga_terminu is not None else (),
    )


def _data_po_korekcie(k: Kontekst, p: DodajPrzychod) -> date:
    """Dokument zwiększający przychód z wcześniejszego okresu wraca do ostatniego dnia ewidencji sprzed swojej daty."""
    dzien = p.data_uzyskania
    if not p.korekta_zwiekszajaca or p.zrodlo is not ZrodloPrzychodu.DZIALALNOSC:
        return dzien
    if _ewidencja_w_dniu(k.firma.okresy, dzien):
        return dzien
    koniec = _koniec_ewidencji_przed(k.firma.okresy, dzien)
    return dzien if koniec is None else koniec


def _ewidencja_w_dniu(okresy: tuple[OkresCech, ...], dzien: date) -> bool:
    return any(o.okno.zawiera(dzien) and o.cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU for o in okresy)


def _koniec_ewidencji_przed(okresy: tuple[OkresCech, ...], dzien: date) -> date | None:
    konce = [
        o.okno.do
        for o in okresy
        if o.cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU and o.okno.do is not None and o.okno.do < dzien
    ]
    return max(konce, default=None)


def ewidencja_dzis(k: Kontekst) -> bool:
    # Pozycja menu nie ma dnia, więc patrzy na dzień zegara. Firma bez cech na ten dzień ewidencji nie prowadzi.
    try:
        cechy = k.firma.na_dzien(k.zegar.dzis())
    except Odmowa:
        return False
    return cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU


def _sprawdz_forme(cechy: Cechy, zrodlo: ZrodloPrzychodu) -> None:
    """Tabela form z opisu: które źródło przychodu firma może wpisać do ewidencji ryczałtu."""
    if cechy.forma is Forma.SPOLKA_ZOO:
        raise _odmowa(SPOLKA_ZOO)
    if cechy.forma is Forma.SPOLKA_CYWILNA:
        if zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
            raise Odmowa(
                "ryczalt.najem_w_spolce",
                "Ewidencja spółki nie obejmuje najmu prywatnego wspólników.",
                "Wspólnik rozlicza swój najem poza spółką.",
                pole="zrodlo",
            )
        if cechy.ksiega is not Ksiega.EWIDENCJA_RYCZALTU:
            raise _odmowa(INNA_KSIEGA)
        return
    if zrodlo is ZrodloPrzychodu.DZIALALNOSC and cechy.opodatkowanie in (Opodatkowanie.SKALA, Opodatkowanie.LINIOWY):
        raise Odmowa(
            "ryczalt.tylko_najem",
            "Przy skali i podatku liniowym ryczałtem rozlicza się tylko najem prywatny.",
            "Przychód z działalności zapisz w księdze firmy.",
            pole="zrodlo",
        )


def _sprawdz_pozycje(k: Kontekst, n: int, poz: PozycjaPrzychodu, dzien: date) -> None:
    pole = f"pozycje.{n}"
    if poz.punkt is Punkt.ZBYCIE_PRAW:
        raise Odmowa(
            "ryczalt.zbycie_osobno",
            "Sprzedaż składnika majątku zapisuje się osobno.",
            "Użyj operacji „Sprzedaż składnika majątku”.",
            pole=f"{pole}.punkt",
        )
    if poz.punkt is Punkt.P8:
        raise Odmowa(
            "ryczalt.punkt8_poza_ewidencja",
            "Sprzedaż przetworzonych produktów rolnych ma osobną ewidencję.",
            "Zapisz ją w ewidencji sprzedaży produktów, poza ewidencją firmy.",
            pole=f"{pole}.punkt",
        )
    if poz.punkt is Punkt.P1B and poz.powiazany is not True:
        raise Odmowa(
            "ryczalt.powiazanie_sprzeczne",
            "Punkt 1b dotyczy tylko umów z podmiotem powiązanym.",
            "Zmień punkt albo zaznacz podmiot powiązany.",
            pole=f"{pole}.powiazany",
        )
    powiazanie_od_2027 = k.przepisy.obowiazuje("ryczalt.punkt4_powiazany", dzien).obowiazuje
    if poz.punkt is Punkt.P4 and poz.powiazany is None and powiazanie_od_2027:
        raise Odmowa(
            "ryczalt.brak_powiazania",
            "Od 2027 r. stawka zależy od tego, czy płaci podmiot powiązany.",
            "Odpowiedz, czy to podmiot powiązany.",
            pole=f"{pole}.powiazany",
        )


def _przychod(
    k: Kontekst, n: int, poz: PozycjaPrzychodu, zrodlo: ZrodloPrzychodu, cechy: Cechy, dzien: date
) -> Decimal:
    if zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
        return _przychod_najmu(n, poz)
    try:
        wynik = policz(
            PRZYCHOD_WPISU,
            DaneWpisu(kwota_dowodu=poz.kwota, vat_nalezny=poz.vat_nalezny),
            cechy=cechy,
            na_dzien=dzien,
            przepisy=k.przepisy,
        )
    except Odmowa as odmowa:
        raise _w_pozycji(n, odmowa) from odmowa
    return wynik.kwota("przychod").wartosc


def _przychod_najmu(n: int, poz: PozycjaPrzychodu) -> Decimal:
    # Najem prywatny nie ma VAT do odjęcia: kwota to pieniądze otrzymane, więc reguła wpisu tu nie działa.
    if poz.kwota <= 0:
        raise Odmowa(
            "ryczalt.kwota_niedodatnia",
            "Kwota musi być większa od zera.",
            "Popraw kwotę. Zwrot lub rabat zapisz jako zmniejszenie przychodu.",
            pole=f"pozycje.{n}.kwota",
        )
    if poz.vat_nalezny is not None:
        raise Odmowa(
            "ryczalt.vat_przy_najmie",
            "Przy najmie prywatnym wpisuje się otrzymaną kwotę, bez pola VAT.",
            "Usuń VAT i podaj otrzymaną kwotę.",
            pole=f"pozycje.{n}.vat_nalezny",
        )
    return poz.kwota


def _cechy_stawki(k: Kontekst, cechy: Cechy, dzien: date) -> Cechy:
    """Stawkę liczy się z cech firmy, a w spółce cywilnej z cech każdego wspólnika na ryczałcie tego dnia.

    Gdy wspólnicy na ryczałcie dają różne cechy, zapis nie wybiera po cichu pierwszego, tylko odmawia.
    """
    if cechy.forma is not Forma.SPOLKA_CYWILNA:
        return cechy
    na_ryczalcie = tuple(
        w for w in k.firma.wspolnicy if w.opodatkowanie is Opodatkowanie.RYCZALT and w.okno.zawiera(dzien)
    )
    if not na_ryczalcie:
        raise Odmowa(
            "ryczalt.brak_wspolnika_na_ryczalcie",
            "Żaden wspólnik nie rozlicza ryczałtu na ten dzień.",
            "Dopisz wspólnika na ryczałcie, którego okres obejmuje ten dzień.",
        )
    cechy_wspolnikow = {k.firma.cechy_wspolnika(w.id, dzien) for w in na_ryczalcie}
    if len(cechy_wspolnikow) > 1:
        raise Odmowa(
            "ryczalt.wspolnik_wymagany",
            "Wspólnicy na ryczałcie dają dla tego przychodu różne stawki. Brakuje wskazania wspólnika, którego to przychód.",
            "Wskaż wspólnika, którego dotyczy przychód. Zapis tego pola jeszcze nie ma, więc wpis trzeba wykonać po stronie tego wspólnika.",
        )
    return cechy_wspolnikow.pop()


def _sprawdz_stawke(
    k: Kontekst,
    n: int,
    poz: PozycjaPrzychodu,
    zrodlo: ZrodloPrzychodu,
    przychod: Decimal,
    cechy: Cechy,
    dzien: date,
) -> None:
    # Wynik stawki służy tylko sprawdzeniu punktu i dnia, więc go nie zapisujemy.
    dane = DaneStawki(
        punkt=poz.punkt,
        zrodlo=zrodlo,
        przychod=przychod,
        wczesniej_punkt4=Decimal(0) if poz.punkt is Punkt.P4 else None,
        powiazany=poz.powiazany,
        limit_malzonkow=False,
    )
    try:
        policz(STAWKA_PRZYCHODU, dane, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
    except Odmowa as odmowa:
        raise _w_pozycji(n, odmowa) from odmowa


def _uwaga_terminu(k: Kontekst, cechy: Cechy, data: date, dzis: date) -> str | None:
    wynik = policz(
        TERMIN_WPISU,
        DaneTerminuWpisu(data_uzyskania=data, data_wpisu=dzis),
        cechy=cechy,
        na_dzien=data,
        przepisy=k.przepisy,
    )
    if wynik.ustalenie(WPIS_W_TERMINIE).wartosc is not False:
        return None
    termin = wynik.termin(TERMIN_EWIDENCJI)
    if termin is None:
        raise ValueError("Reguła terminu wpisu nie zapisała dnia terminu.")
    return f"Wpis jest po terminie, który minął {termin.dzien:%d.%m.%Y}."


def _tekst_uwag(uwagi: str | None, uwaga_terminu: str | None) -> str | None:
    czesci = [czesc for czesc in (uwagi, uwaga_terminu) if czesc]
    return " ".join(czesci) if czesci else None


def _zapisz_pozycje(
    k: Kontekst,
    p: DodajPrzychod,
    data: date,
    poz: PozycjaPrzychodu,
    przychod: Decimal,
    dzis: date,
    uwagi: str | None,
) -> int:
    naglowek: dict[str, SqlWartosc] = {
        "data_wpisu": dzis.isoformat(),
        "data_uzyskania": data.isoformat(),
        "numer_dowodu": p.numer_dowodu,
        "rodzaj_wpisu": RodzajWpisu.PRZYCHOD.value,
        "zrodlo": p.zrodlo.value,
        "punkt": poz.punkt.value,
        "kwota_gr": na_grosze(przychod),
        "podmiot_powiazany": _na_liczbe(poz.powiazany),
        "dotyczy_id": None,
        "punkt_reszty": None,
        "stawka_przeniesiona": None,
        "nr_ksef": p.nr_ksef,
        "kontrahent_kraj": p.kontrahent_kraj,
        "kontrahent_numer": p.kontrahent_numer,
        "bez_kontrahenta": _na_liczbe(p.bez_kontrahenta),
        "data_otrzymania": None if p.data_otrzymania is None else p.data_otrzymania.isoformat(),
        "uwagi": uwagi,
        "rodzaj_zapisu": RodzajZapisu.PIERWOTNY.value,
        "koryguje_id": None,
        "powod_korekty": None,
    }
    wpis_id = baza.dodaj(k.conn, naglowek, k.zegar.teraz())
    dziennik.zapisz(k, OPERACJA, baza.TABELA, wpis_id, None, naglowek)
    return wpis_id


def _na_liczbe(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _w_pozycji(n: int, odmowa: Odmowa) -> Odmowa:
    # Pole reguły dostaje numer pozycji, bo formularz pokazuje każdą pozycję osobno.
    pole = f"pozycje.{n}" if odmowa.pole is None else f"pozycje.{n}.{odmowa.pole}"
    return odmowa.z_polem(pole)


def _odmowa(opis: OpisOdmowy) -> Odmowa:
    return Odmowa(opis.kod, opis.komunikat, opis.co_dalej, opis.pole, opis.przepisy)
