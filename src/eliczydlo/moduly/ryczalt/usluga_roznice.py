"""Różnica kursowa po zapłacie i sprzedaż składnika majątku w ewidencji ryczałtu.

Różnicę liczy reguła `pit.roznica_kursowa`, a sprzedaż reguła `ryczalt.zbycie`. Kontrole daty, dowodu i księgi są
te same co przy przychodzie z N02-1-13. Cały zapis, z kontrolami i dziennikiem, idzie w jednej transakcji.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit import usluga as pit_usluga
from eliczydlo.moduly.pit.dane_waluty import DaneRoznicyKursowej, KursRoznicy
from eliczydlo.moduly.ryczalt import baza
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import PozycjaPrzychodu, RodzajWpisu, RodzajZapisu, WynikWpisu
from eliczydlo.moduly.ryczalt.dane_przychod import DaneWpisu
from eliczydlo.moduly.ryczalt.dane_roznice import DodajRoznice, DodajZbycie
from eliczydlo.moduly.ryczalt.dane_skladniki import DaneZbycia
from eliczydlo.moduly.ryczalt.reguly_przychod_wpisu import PRZYCHOD_WPISU
from eliczydlo.moduly.ryczalt.reguly_skladniki import ZBYCIE
from eliczydlo.moduly.ryczalt.usluga_zapis import _sprawdz_forme, _sprawdz_pozycje
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

OPERACJA_ROZNICY = "ryczalt.roznica_dodaj"
OPERACJA_ZBYCIA = "ryczalt.zbycie_dodaj"

# Kody odmów tej usługi. Kody z reguł i z usług przychodu są już w ich plikach.
KODY_ODMOW_ROZNICY: tuple[str, ...] = (
    "ryczalt.roznica_zerowa",
    "ryczalt.zbycie_poza_ryczaltem",
)

# Odmowy reguł nazywają pola po swojemu, a formularz tych operacji ma pola płaskie, więc nazwy trzeba przełożyć.
_POLA_FORMULARZA: dict[str, str] = {
    "kwota_dowodu": "kwota",
    "przychod": "kwota",
    "kurs_poczatkowy.kurs": "kurs_poczatkowy",
    "kurs_poczatkowy.tabela": "tabela_poczatkowa",
    "kurs_poczatkowy.zrodlo": "zrodlo_kursu_poczatkowego",
    "kurs_zaplaty.kurs": "kurs_zaplaty",
    "kurs_zaplaty.tabela": "tabela_zaplaty",
    "kurs_zaplaty.zrodlo": "zrodlo_kursu_zaplaty",
}


def dodaj_roznice(k: Kontekst, p: DodajRoznice) -> WynikWpisu:
    with transakcja(k.conn):
        dzis = k.zegar.dzis()
        _sprawdz_dzien(dzis, p.dzien)
        _sprawdz_forme(k.firma.na_dzien(p.dzien), ZrodloPrzychodu.DZIALALNOSC)
        kwota = _kwota_roznicy(k, p)
        if kwota == 0:
            raise Odmowa(
                "ryczalt.roznica_zerowa",
                "Różnica kursowa wynosi zero, więc nie ma czego wpisać.",
                "Nie zapisuj różnicy dla tej zapłaty.",
                pole="kurs_zaplaty",
            )
        _sprawdz_punkt(k, p.dzien, p.punkt, p.powiazany, kwota)
        _sprawdz_dowod(k, p.numer_dowodu, p.dzien.year)
        naglowek = _naglowek(
            dzis,
            p.dzien,
            p.numer_dowodu,
            RodzajWpisu.ROZNICA_KURSOWA,
            p.punkt,
            kwota,
            powiazany=p.powiazany,
            punkt_reszty=p.punkt_reszty,
        )
        return _zapisz(k, OPERACJA_ROZNICY, naglowek, p.dzien, p.numer_dowodu, kwota)


def dodaj_zbycie(k: Kontekst, p: DodajZbycie) -> WynikWpisu:
    with transakcja(k.conn):
        dzis = k.zegar.dzis()
        _sprawdz_dzien(dzis, p.dzien)
        _sprawdz_nabywce(p.bez_kontrahenta, p.kontrahent_numer)
        cechy = k.firma.na_dzien(p.dzien)
        _sprawdz_forme(cechy, ZrodloPrzychodu.DZIALALNOSC)
        przychod = _przychod_sprzedazy(k, p, cechy)
        wynik = _zbycie(k, p, cechy, przychod)
        # Składnik poza ryczałtem nie daje wiersza, więc odmowa idzie przed zapisem.
        if wynik.ustalenie("sposob").wartosc != "ryczalt":
            raise Odmowa(
                "ryczalt.zbycie_poza_ryczaltem",
                "Ten składnik nie podlega ryczałtowi, więc nie wpisuje się go do ewidencji.",
                "Rozlicz sprzedaż poza ewidencją ryczałtu.",
                pole="rodzaj",
            )
        kwota = wynik.kwota("przychod_zbycia").wartosc
        punkt = Punkt(wynik.ustalenie("punkt").wartosc)
        if p.faktura_sprzedazy_id is not None and baza.faktura_juz_jest(k.conn, p.faktura_sprzedazy_id, None):
            raise Odmowa(
                "ryczalt.faktura_juz_jest",
                "Ta faktura ma już wpis w ewidencji.",
                "Otwórz istniejący wpis albo wycofaj go przed ponownym wpisem.",
                pole="faktura_sprzedazy_id",
            )
        _sprawdz_dowod(k, p.numer_dowodu, p.dzien.year)
        naglowek = _naglowek(
            dzis,
            p.dzien,
            p.numer_dowodu,
            RodzajWpisu.ZBYCIE,
            punkt,
            kwota,
            nr_ksef=p.nr_ksef,
            kontrahent_kraj=p.kontrahent_kraj,
            kontrahent_numer=p.kontrahent_numer,
            bez_kontrahenta=p.bez_kontrahenta,
            faktura_sprzedazy_id=p.faktura_sprzedazy_id,
        )
        return _zapisz(k, OPERACJA_ZBYCIA, naglowek, p.dzien, p.numer_dowodu, kwota)


def _kwota_roznicy(k: Kontekst, p: DodajRoznice) -> Decimal:
    dane = DaneRoznicyKursowej(
        rodzaj=p.rodzaj,
        waluta=p.waluta,
        kwota_wal=p.kwota_wal,
        kurs_poczatkowy=KursRoznicy(
            kurs=p.kurs_poczatkowy,
            data_kursu=p.data_kursu_poczatkowego,
            zrodlo=p.zrodlo_kursu_poczatkowego,
            tabela=p.tabela_poczatkowa,
        ),
        kurs_zaplaty=KursRoznicy(
            kurs=p.kurs_zaplaty,
            data_kursu=p.data_kursu_zaplaty,
            zrodlo=p.zrodlo_kursu_zaplaty,
            tabela=p.tabela_zaplaty,
        ),
        sredni_nbp_zaplaty=p.sredni_nbp_zaplaty,
    )
    try:
        wynik = pit_usluga.roznica_kursowa(k, dane, p.dzien)
    except Odmowa as odmowa:
        raise _w_formularzu(odmowa) from odmowa
    # Wpis ma znak: dodatnia różnica minus ujemna, więc ujemna różnica zmniejsza przychód.
    return wynik.kwota("roznica_dodatnia").wartosc - wynik.kwota("roznica_ujemna").wartosc


def _przychod_sprzedazy(k: Kontekst, p: DodajZbycie, cechy: Cechy) -> Decimal:
    # Cena sprzedaży przechodzi przez tę samą regułę co przychód z dowodu, więc VAT należny odejmuje się tu.
    try:
        wynik = policz(
            PRZYCHOD_WPISU,
            DaneWpisu(kwota_dowodu=p.kwota, vat_nalezny=p.vat_nalezny),
            cechy=cechy,
            na_dzien=p.dzien,
            przepisy=k.przepisy,
        )
    except Odmowa as odmowa:
        raise _w_formularzu(odmowa) from odmowa
    return wynik.kwota("przychod").wartosc


def _zbycie(k: Kontekst, p: DodajZbycie, cechy: Cechy, przychod: Decimal) -> Obliczenie:
    dane = DaneZbycia(
        rodzaj=p.rodzaj,
        grupa=p.grupa,
        przychod=przychod,
        wartosc_poczatkowa=p.wartosc_poczatkowa,
        wycofano=p.wycofano,
        nabyto=p.nabyto,
    )
    try:
        return policz(ZBYCIE, dane, cechy=cechy, na_dzien=p.dzien, przepisy=k.przepisy)
    except Odmowa as odmowa:
        raise _w_formularzu(odmowa) from odmowa


def _sprawdz_punkt(k: Kontekst, dzien: date, punkt: Punkt, powiazany: bool | None, kwota: Decimal) -> None:
    # Te same kontrole punktu co przy przychodzie z dowodu: zbycie praw, punkt 8, podmiot powiązany.
    poz = PozycjaPrzychodu(punkt=punkt, kwota=kwota, vat_nalezny=None, powiazany=powiazany)
    try:
        _sprawdz_pozycje(k, 0, poz, dzien)
    except Odmowa as odmowa:
        raise _w_formularzu(odmowa) from odmowa


def _sprawdz_dzien(dzis: date, dzien: date) -> None:
    if dzien > dzis:
        raise Odmowa(
            "ryczalt.data_z_przyszlosci",
            "Data jest późniejsza niż dzisiejsza.",
            "Popraw datę.",
            pole="dzien",
        )


def _sprawdz_nabywce(bez_kontrahenta: bool | None, kontrahent_numer: str | None) -> None:
    if bez_kontrahenta is True and kontrahent_numer is not None:
        raise Odmowa(
            "ryczalt.nabywca_sprzeczny",
            "Zaznaczono brak nabywcy, a podano jego numer.",
            "Usuń numer albo zaznaczenie.",
            pole="kontrahent_numer",
        )


def _sprawdz_dowod(k: Kontekst, numer_dowodu: str, rok: int) -> None:
    if baza.dowod_juz_jest(k.conn, numer_dowodu, ZrodloPrzychodu.DZIALALNOSC, rok):
        raise Odmowa(
            "ryczalt.dowod_juz_jest",
            "Dowód o tym numerze jest już w ewidencji tego roku.",
            "Otwórz istniejący wpis i go popraw.",
            pole="numer_dowodu",
        )


def _naglowek(
    dzis: date,
    dzien: date,
    numer_dowodu: str,
    rodzaj: RodzajWpisu,
    punkt: Punkt,
    kwota: Decimal,
    *,
    powiazany: bool | None = None,
    punkt_reszty: Punkt | None = None,
    nr_ksef: str | None = None,
    kontrahent_kraj: str | None = None,
    kontrahent_numer: str | None = None,
    bez_kontrahenta: bool | None = None,
    faktura_sprzedazy_id: int | None = None,
) -> dict[str, SqlWartosc]:
    return {
        "data_wpisu": dzis.isoformat(),
        "data_uzyskania": dzien.isoformat(),
        "numer_dowodu": numer_dowodu,
        "rodzaj_wpisu": rodzaj.value,
        "zrodlo": ZrodloPrzychodu.DZIALALNOSC.value,
        "punkt": punkt.value,
        "kwota_gr": na_grosze(kwota),
        "podmiot_powiazany": _na_liczbe(powiazany),
        "dotyczy_id": None,
        "punkt_reszty": None if punkt_reszty is None else punkt_reszty.value,
        "stawka_przeniesiona": None,
        "nr_ksef": nr_ksef,
        "kontrahent_kraj": kontrahent_kraj,
        "kontrahent_numer": kontrahent_numer,
        "bez_kontrahenta": _na_liczbe(bez_kontrahenta),
        "data_otrzymania": None,
        "uwagi": None,
        "rodzaj_zapisu": RodzajZapisu.PIERWOTNY.value,
        "koryguje_id": None,
        "powod_korekty": None,
        "faktura_sprzedazy_id": faktura_sprzedazy_id,
        "zaplata_id": None,
    }


def _zapisz(
    k: Kontekst,
    operacja: str,
    naglowek: dict[str, SqlWartosc],
    dzien: date,
    numer_dowodu: str,
    kwota: Decimal,
) -> WynikWpisu:
    wpis_id = baza.dodaj(k.conn, naglowek, k.zegar.teraz())
    dziennik.zapisz(k, operacja, baza.TABELA, wpis_id, None, naglowek)
    return WynikWpisu(
        wpisy=(wpis_id,),
        numer_dowodu=numer_dowodu,
        data_uzyskania=dzien,
        miesiac=Okres.miesiac(dzien.year, dzien.month),
        kwota_razem=kwota,
        uwagi=(),
    )


def _w_formularzu(odmowa: Odmowa) -> Odmowa:
    pole = odmowa.pole
    if pole is None:
        return odmowa
    # Funkcja pozycji numeruje pola `pozycje.N.*`, a tu formularz ma pola płaskie.
    pole = pole.removeprefix("pozycje.0.")
    return odmowa.z_polem(_POLA_FORMULARZA.get(pole, pole))


def _na_liczbe(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)
