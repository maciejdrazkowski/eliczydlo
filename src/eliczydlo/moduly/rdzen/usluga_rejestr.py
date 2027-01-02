"""Dane uzupełniające do urzędu i REGON: odczyt terminów z wpisu do KRS, odnotowanie złożenia i zobowiązania."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_rejestr import (
    DaneUzupelniajace,
    DaneZmianyRegon,
    OdnotujRejestr,
    PierwszaSprzedaz,
    SprawdzDaneUzupelniajace,
    SprawdzZmianeRegon,
    WynikRejestru,
    WynikZlozenia,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    KanalZlozenia,
    NoweZlozenie,
    RodzajZdarzenia,
    StatusZlozenia,
    Zdarzenie,
    ZrodloZlozenia,
)
from eliczydlo.moduly.rdzen.podstawy import NIP_5_2C, NIP_6_1
from eliczydlo.moduly.rdzen.reguly_rejestr import OD_REGON, W_DANE, W_ZMIANY_REGON
from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenia
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_wpisu_krs",
    "rdzen.rejestr_zly_kanal",
    "rdzen.rejestr_przed_wpisem",
)

_RODZAJ_NIP = "NIP-8"
_RODZAJ_REGON = "REGON-UZUPELNIENIE"
_RODZAJ_OSWIADCZENIA_SPRZEDAZY = "vat_rozpoczecie"
# Pierwsza sprzedaż jest w oświadczeniu, a okres szukania to 21 dni od wpisu, jak w terminie z ustawy.
_DNI_OD_WPISU = 21
_SPRZEDAZ_DZIEN = "DZIEN"
_SPRZEDAZ_WCZESNIEJ = "WCZESNIEJ"

# Nazwy zobowiązań i klucze zgodne z resztą listy terminów.
_KLUCZ_NIP = "rdzen.nip8_uzupelnienie"
_KLUCZ_REGON = "rdzen.regon_uzupelnienie"
_NAZWA_NIP = "Dane uzupełniające do NIP-8"
_NAZWA_NIP_PRZED_SPRZEDAZA = "NIP-8 przed pierwszą sprzedażą"
_NAZWA_REGON = "Dane uzupełniające do REGON"

# Polecenie bez żadnej części: do dat wystarczy sam wpis, bo części nie wpływają na terminy.
_BRAK_CZESCI = SprawdzDaneUzupelniajace(
    skrocona_nazwa=False,
    rachunki=False,
    miejsca_dzialalnosci=False,
    prowadzacy_ksiegi=False,
    miejsce_dokumentacji=False,
    kontakt=False,
)


def dostepnosc_danych(k: Kontekst, dzien: date) -> Dostepnosc:
    return W_DANE.dostepnosc(k.firma.na_dzien(dzien), dzien)


def dostepnosc_zmiany_regon(k: Kontekst, dzien: date) -> Dostepnosc:
    return W_ZMIANY_REGON.dostepnosc(k.firma.na_dzien(dzien), dzien)


def dane_uzupelniajace(k: Kontekst, p: SprawdzDaneUzupelniajace) -> WynikRejestru:
    wpis = _wpis(k)
    _sprawdz_wybor(k, k.zegar.dzis() if wpis is None else wpis.data)
    if wpis is None:
        raise Odmowa(
            kod="rdzen.brak_wpisu_krs",
            komunikat="Nie ma zapisanego wpisu do KRS.",
            co_dalej="Zapisz dzień wpisu do KRS.",
        )
    dane = _dane(k, wpis, p)
    obliczenie = policz(W_DANE, dane, cechy=k.firma.na_dzien(wpis.data), na_dzien=wpis.data, przepisy=k.przepisy)
    return _wynik_danych(obliczenie, dane)


def aktualizacja_regon(k: Kontekst, p: SprawdzZmianeRegon) -> WynikRejestru:
    zmiana = DaneZmianyRegon(zmiana=p.zmiana, dzien=p.dzien)
    obliczenie = policz(
        W_ZMIANY_REGON, zmiana, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy
    )
    termin = obliczenie.termin("termin_aktualizacji")
    if termin is None:
        zdanie = "Zmiana przechodzi z KRS do REGON automatycznie, bez terminu."
    else:
        zdanie = f"Zgłoś zmianę w REGON do {termin.dzien:%d.%m.%Y}."
    return WynikRejestru(zdanie=zdanie, obliczenie=obliczenie, uwagi=())


def zlozono_rejestr(k: Kontekst, p: OdnotujRejestr) -> WynikZlozenia:
    _sprawdz_wybor(k, p.dzien)
    wpis = _wpis(k)
    if wpis is None:
        raise Odmowa(
            kod="rdzen.brak_wpisu_krs",
            komunikat="Nie ma zapisanego wpisu do KRS.",
            co_dalej="Zapisz dzień wpisu do KRS.",
        )
    if p.kanal is KanalZlozenia.URZAD:
        rodzaj = _RODZAJ_NIP
    elif p.kanal is KanalZlozenia.GUS:
        rodzaj = _RODZAJ_REGON
    else:
        raise Odmowa(
            kod="rdzen.rejestr_zly_kanal",
            komunikat="Te dane składa się tylko do urzędu skarbowego albo GUS.",
            co_dalej="Wybierz urząd skarbowy albo GUS.",
            pole="kanal",
        )
    if p.dzien < wpis.data:
        raise Odmowa(
            kod="rdzen.rejestr_przed_wpisem",
            komunikat="Tych danych nie składa się przed wpisem do KRS.",
            co_dalej="Popraw datę.",
            pole="dzien",
        )
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozenie = NoweZlozenie(
        kanal=p.kanal,
        rodzaj=rodzaj,
        okres=f"wpis_krs:{wpis.id}",
        zlozono=datetime.combine(p.dzien, time(0, 0), tzinfo=WARSZAWA),
        status=StatusZlozenia.WYSLANE,
        zrodlo=ZrodloZlozenia.RECZNIE,
        identyfikator=p.identyfikator,
    )
    with transakcja(k.conn):
        zlozenie_id = usluga_zlozenia.zapisz_zlozenie(k, zlozenie)
        wynik = WynikZlozenia(id=zlozenie_id, zdanie=f"Złożenie {rodzaj} zapisane na {p.dzien:%d.%m.%Y}.")
        dziennik.zapisz(k, "rdzen.rejestr_zlozono", "zlozenie", zlozenie_id, None, wynik)
    return wynik


def zobowiazania_rejestru(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    zlozono_nip = _najwczesniej(k, KanalZlozenia.URZAD, _RODZAJ_NIP)
    zlozono_regon = _najwczesniej(k, KanalZlozenia.GUS, _RODZAJ_REGON)
    for wpis in usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.WPIS_KRS):
        # Przed pierwszym dniem reguły nie ma danych, a pozostałe formy nie mają tych zgłoszeń.
        if wpis.data < OD_REGON:
            continue
        cechy = k.firma.na_dzien(wpis.data)
        if cechy.forma is not Forma.SPOLKA_ZOO:
            continue
        dane = _dane(k, wpis, _BRAK_CZESCI)
        obliczenie = policz(W_DANE, dane, cechy=cechy, na_dzien=wpis.data, przepisy=k.przepisy)
        nip_do = _data(obliczenie, "nip_do")
        termin_nip = _termin(obliczenie, "termin_nip")
        termin_regon = _termin(obliczenie, "termin_regon")
        nazwa_nip = _NAZWA_NIP_PRZED_SPRZEDAZA if nip_do < termin_nip.dzien else _NAZWA_NIP
        termin_nip_do = Termin(
            klucz=_KLUCZ_NIP,
            nazwa=nazwa_nip,
            najwczesniej=None,
            dzien_ustawowy=nip_do,
            dzien=nip_do,
            podstawy=(NIP_5_2C, NIP_6_1),
        )
        zobowiazania = (
            Zobowiazanie(
                klucz=_KLUCZ_NIP,
                nazwa=nazwa_nip,
                kwota=None,
                termin=termin_nip_do,
                encja="zdarzenie_podmiotu",
                encja_id=str(wpis.id),
                zalatwiono=zlozono_nip,
            ),
            Zobowiazanie(
                klucz=_KLUCZ_REGON,
                nazwa=_NAZWA_REGON,
                kwota=None,
                termin=termin_regon,
                encja="zdarzenie_podmiotu",
                encja_id=str(wpis.id),
                zalatwiono=zlozono_regon,
            ),
        )
        wynik.extend(z for z in zobowiazania if okres.od <= z.termin.dzien <= okres.do)
    return tuple(wynik)


def _wpis(k: Kontekst) -> Zdarzenie | None:
    wpisy = usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.WPIS_KRS)
    # Czynny wpis jest jeden, a gdyby było więcej, liczy się najnowszy.
    return wpisy[-1] if wpisy else None


def _sprawdz_wybor(k: Kontekst, dzien: date) -> None:
    dostepnosc = dostepnosc_danych(k, dzien)
    if dostepnosc.odmowa is not None:
        raise _z_opisu(dostepnosc.odmowa)


def _z_opisu(o: OpisOdmowy) -> Odmowa:
    return Odmowa(kod=o.kod, komunikat=o.komunikat, co_dalej=o.co_dalej, pole=o.pole, przepisy=o.przepisy)


def _dane(k: Kontekst, wpis: Zdarzenie, p: SprawdzDaneUzupelniajace) -> DaneUzupelniajace:
    sprzedaz, pierwsza = _pierwsza_sprzedaz(k, wpis.data)
    return DaneUzupelniajace(
        wpis_krs=wpis.data,
        sprzedaz=sprzedaz,
        pierwsza_czynnosc=pierwsza,
        zlozono_nip=_najwczesniej(k, KanalZlozenia.URZAD, _RODZAJ_NIP),
        zlozono_regon=_najwczesniej(k, KanalZlozenia.GUS, _RODZAJ_REGON),
        skrocona_nazwa=p.skrocona_nazwa,
        rachunki=p.rachunki,
        miejsca_dzialalnosci=p.miejsca_dzialalnosci,
        prowadzacy_ksiegi=p.prowadzacy_ksiegi,
        miejsce_dokumentacji=p.miejsce_dokumentacji,
        kontakt=p.kontakt,
    )


def _pierwsza_sprzedaz(k: Kontekst, wpis_krs: date) -> tuple[PierwszaSprzedaz, date | None]:
    # Okres jest szeroki: sprzedaż spółki w organizacji jest sprzed wpisu, a `WCZESNIEJ` leży pod 1 stycznia
    # roku, w którym je zapisano.
    okres = Okres(date(wpis_krs.year - 1, 1, 1), max(k.zegar.dzis(), wpis_krs + timedelta(days=_DNI_OD_WPISU)))
    wiersze = oswiadczenia(k, _RODZAJ_OSWIADCZENIA_SPRZEDAZY, okres)
    if not wiersze:
        return PierwszaSprzedaz.NIE_WPISANO, None
    pierwszy = wiersze[0]
    match pierwszy.kod:
        case "DZIEN":
            return PierwszaSprzedaz.DZIEN, pierwszy.od
        case "WCZESNIEJ":
            return PierwszaSprzedaz.WCZESNIEJ, None
        case _:
            raise ValueError(f"Oświadczenie {_RODZAJ_OSWIADCZENIA_SPRZEDAZY} ma nieznany kod {pierwszy.kod}.")


def _najwczesniej(k: Kontekst, kanal: KanalZlozenia, rodzaj: str) -> date | None:
    dni = [
        z.zlozono.astimezone(WARSZAWA).date()
        for z in usluga_zlozenia.zlozenia(k, kanal, rodzaj, None)
        if z.status is not StatusZlozenia.ODRZUCONE
    ]
    return min(dni, default=None)


def _wynik_danych(obliczenie: Obliczenie, dane: DaneUzupelniajace) -> WynikRejestru:
    nip_do = _data(obliczenie, "nip_do")
    termin_nip = _termin(obliczenie, "termin_nip")
    termin_regon = _termin(obliczenie, "termin_regon")
    uwagi: list[str] = []
    if dane.sprzedaz is PierwszaSprzedaz.NIE_WPISANO:
        uwagi.append("Wpisz dzień pierwszej sprzedaży, bo termin może być wcześniejszy.")
    if any(u.klucz == "zloz_od_razu" for u in obliczenie.ustalenia):
        uwagi.append("Złóż od razu.")
    zdanie = (
        f"Najbezpieczniej złóż NIP-8 do {nip_do:%d.%m.%Y}; termin z ustawy to {termin_nip.dzien:%d.%m.%Y}. "
        f"Dane do REGON do {termin_regon.dzien:%d.%m.%Y}."
    )
    return WynikRejestru(zdanie=zdanie, obliczenie=obliczenie, uwagi=tuple(uwagi))


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie ma daty.")
    return wartosc


def _termin(obliczenie: Obliczenie, klucz: str) -> Termin:
    termin = obliczenie.termin(klucz)
    if termin is None:
        raise ValueError(f"Obliczenie nie ma terminu {klucz}.")
    return termin
