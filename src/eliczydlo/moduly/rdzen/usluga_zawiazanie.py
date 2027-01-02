"""Usługa zawiązania spółki z o.o.: umowa, wpis do KRS, dane zawiązania i zobowiązania z terminami.

Zapisy idą w transakcji razem z dziennikiem. Odczyty nic nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

from eliczydlo.moduly.rdzen import baza_zawiazanie as baza
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zawiazanie import (
    CofnijZdarzenieSpolki,
    DaneTerminowWpisu,
    DaneTerminuZgloszenia,
    DaneZawiazania,
    PokazZawiazanie,
    StanSpolki,
    WierszZawiazania,
    WycofajZawiazanie,
    WynikZawiazania,
    WynikZdarzenia,
    ZapiszUmoweSpolki,
    ZapiszWpisKrs,
    ZapiszZawiazanie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, NoweZdarzenie, RodzajZdarzenia, Zdarzenie
from eliczydlo.moduly.rdzen.reguly_zawiazanie import OD, TERMIN_ZGLOSZENIA, TERMINY_WPISU, W_ZOO
from eliczydlo.moduly.rdzen.usluga_firma import dane_firmy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.umowa_spolki_juz_jest",
    "rdzen.wpis_krs_juz_jest",
    "rdzen.wpis_przed_umowa",
    "rdzen.zdarzenie_z_przyszlosci",
    "rdzen.umowa_ma_zawiazanie",
    "rdzen.brak_umowy_spolki",
    "rdzen.zawiazanie_nie_ma",
)

_KLUCZ_ZGLOSZENIA = "rdzen.zgloszenie_spolki"
_KLUCZ_WKLADOW = "rdzen.wklady_s24"
_KLUCZ_OSWIADCZENIA = "rdzen.oswiadczenie_wkladow"


def zapisz_umowe_spolki(k: Kontekst, p: ZapiszUmoweSpolki) -> WynikZdarzenia:
    _sprawdz_nie_z_przyszlosci(k, p.dzien)
    if _umowa_czynna(k) is not None:
        raise Odmowa(
            "rdzen.umowa_spolki_juz_jest",
            "Umowa spółki jest już zapisana.",
            "Cofnij ją, jeżeli jest błędna.",
            pole="dzien",
        )
    zdarzenie_id = usluga_zlozenia.zapisz_zdarzenie(
        k,
        NoweZdarzenie(
            rodzaj=RodzajZdarzenia.UMOWA_SPOLKI,
            data=p.dzien,
            forma=p.forma,
            kapital=p.kapital,
            udzial=p.udzial,
            oplaty=p.oplaty,
        ),
    )
    return WynikZdarzenia(zdarzenie_id, f"Zapisano umowę spółki z dnia {p.dzien:%d.%m.%Y}.")


def zapisz_wpis_krs(k: Kontekst, p: ZapiszWpisKrs) -> WynikZdarzenia:
    _sprawdz_nie_z_przyszlosci(k, p.dzien)
    if usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.WPIS_KRS):
        raise Odmowa(
            "rdzen.wpis_krs_juz_jest",
            "Dzień wpisu do KRS jest już zapisany.",
            "Cofnij go, jeżeli jest błędny.",
            pole="dzien",
        )
    umowa = _umowa_czynna(k)
    # Bez umowy wpis się zapisuje, bo starsza spółka mogła jej nie wprowadzić do programu.
    if umowa is not None and p.dzien < umowa.data:
        raise Odmowa(
            "rdzen.wpis_przed_umowa",
            "Wpis do KRS nie może być wcześniejszy niż umowa.",
            "Popraw datę.",
            pole="dzien",
        )
    zdarzenie_id = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.WPIS_KRS, data=p.dzien)
    )
    return WynikZdarzenia(zdarzenie_id, f"Zapisano wpis do KRS z dnia {p.dzien:%d.%m.%Y}.")


def cofnij_zdarzenie_spolki(k: Kontekst, p: CofnijZdarzenieSpolki) -> WynikZdarzenia:
    zdarzenie = usluga_zlozenia.zdarzenie(k, p.zdarzenie_id)
    if zdarzenie.rodzaj not in (RodzajZdarzenia.UMOWA_SPOLKI, RodzajZdarzenia.WPIS_KRS):
        raise _brak_zdarzenia()
    usluga_zlozenia.zdarzenie_do_wycofania(k, p.zdarzenie_id)
    usluga_zlozenia.cofnij_zdarzenie(k, p.zdarzenie_id, p.powod)
    return WynikZdarzenia(p.zdarzenie_id, f"Cofnięto {_nazwa(zdarzenie)} z dnia {zdarzenie.data:%d.%m.%Y}.")


def zapisz_zawiazanie(k: Kontekst, p: ZapiszZawiazanie) -> WynikZawiazania:
    umowa = _umowa_o_id(k, p.umowa_id)
    # Reguła liczy się przed zapisem, a jej odmowa wraca do użytkownika bez zmiany danych.
    obliczenie = _licz(k, umowa, p)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zawiazanie_zapisz")
        przed = baza.czynne_zawiazanie(k.conn, p.umowa_id)
        if przed is None:
            zawiazanie_id = baza.wstaw(k.conn, k.zegar.teraz(), p.umowa_id, p)
        else:
            zawiazanie_id = przed.id
            baza.zmien(k.conn, zawiazanie_id, p)
        _zapisz_siedzibe(k, umowa, p)
        dziennik.zapisz(k, "rdzen.zawiazanie_zapisz", "zawiazanie_spolki", zawiazanie_id, przed, p)
        uwagi = _uwagi_pozniejszych_danych(k, umowa)
    return _wynik(k, umowa, zawiazanie_id, obliczenie, p.zgloszono, _wpis_czynny(k), uwagi)


def zawiazanie(k: Kontekst, _p: PokazZawiazanie) -> WynikZawiazania:
    umowa = _umowa_czynna(k)
    if umowa is None:
        raise _brak_umowy()
    wiersz = baza.czynne_zawiazanie(k.conn, umowa.id)
    if wiersz is None:
        raise _brak_zawiazania()
    p = _zapisane(wiersz, _siedziba(k, umowa.data))
    return _wynik(k, umowa, wiersz.id, _licz(k, umowa, p), wiersz.zgloszono, _wpis_czynny(k))


def wycofaj_zawiazanie(k: Kontekst, p: WycofajZawiazanie) -> None:
    przed = baza.wczytaj_czynne(k.conn, p.id)
    if przed is None:
        raise _brak_zawiazania()
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zawiazanie_wycofaj")
        baza.wycofaj(k.conn, k.zegar.teraz(), p.id)
        dziennik.zapisz(k, "rdzen.zawiazanie_wycofaj", "zawiazanie_spolki", p.id, przed, None, powod=p.powod)


def zobowiazania_zawiazanie(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wpis = _wpis_czynny(k)
    wynik: list[Zobowiazanie] = []
    for umowa in usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI):
        if umowa.data < OD or k.firma.na_dzien(umowa.data).forma is not Forma.SPOLKA_ZOO:
            continue
        if umowa.forma is None:
            raise ValueError("Umowa spółki bez formy to błąd programu.")
        zawiazanie_wiersz = baza.czynne_zawiazanie(k.conn, umowa.id)
        termin = policz(
            TERMIN_ZGLOSZENIA,
            DaneTerminuZgloszenia(forma=umowa.forma, umowa=umowa.data),
            cechy=k.firma.na_dzien(umowa.data),
            na_dzien=umowa.data,
            przepisy=k.przepisy,
        ).termin("termin_zgloszenia")
        zgloszono = None if zawiazanie_wiersz is None else zawiazanie_wiersz.zgloszono
        if termin is not None and okres.od <= termin.dzien <= okres.do:
            # Bez zgłoszenia załatwia sprawę wpis, bo to on zamyka obowiązek zgłoszenia.
            wynik.append(
                _zobowiazanie(
                    _KLUCZ_ZGLOSZENIA,
                    "Zgłoszenie spółki do KRS",
                    termin,
                    umowa.id,
                    zgloszono if zgloszono is not None else wpis,
                )
            )
        if wpis is None or umowa.forma is not FormaUmowy.S24:
            continue
        terminy = policz(
            TERMINY_WPISU,
            DaneTerminowWpisu(forma=umowa.forma, wpis=wpis),
            cechy=k.firma.na_dzien(wpis),
            na_dzien=wpis,
            przepisy=k.przepisy,
        )
        wklady = terminy.termin("termin_wkladow")
        if wklady is not None and okres.od <= wklady.dzien <= okres.do:
            wynik.append(
                _zobowiazanie(
                    _KLUCZ_WKLADOW,
                    "Wkłady na pokrycie kapitału przy wzorcu umowy",
                    wklady,
                    umowa.id,
                    None if zawiazanie_wiersz is None else zawiazanie_wiersz.wklady_wniesione,
                )
            )
        oswiadczenie = terminy.termin("termin_oswiadczenia")
        if (
            oswiadczenie is not None
            and okres.od <= oswiadczenie.dzien <= okres.do
            and not _oswiadczenie_dolaczono(zawiazanie_wiersz)
        ):
            wynik.append(
                _zobowiazanie(
                    _KLUCZ_OSWIADCZENIA,
                    "Oświadczenie zarządu o wniesieniu wkładów",
                    oswiadczenie,
                    umowa.id,
                    None if zawiazanie_wiersz is None else zawiazanie_wiersz.oswiadczenie,
                )
            )
    return tuple(wynik)


def _zobowiazanie(klucz: str, nazwa: str, termin: Termin, umowa_id: int, zalatwiono: date | None) -> Zobowiazanie:
    return Zobowiazanie(
        klucz=klucz,
        nazwa=nazwa,
        kwota=None,
        termin=termin,
        encja="zdarzenie_podmiotu",
        encja_id=str(umowa_id),
        zalatwiono=zalatwiono,
    )


def _oswiadczenie_dolaczono(wiersz: WierszZawiazania | None) -> bool:
    # Bez zapisanych danych zawiązania oświadczenia nie ma w zgłoszeniu, więc jego termin zostaje na liście.
    return wiersz is not None and wiersz.oswiadczenie_dolaczono is True


def _licz(k: Kontekst, umowa: Zdarzenie, p: ZapiszZawiazanie) -> Obliczenie:
    if umowa.forma is None or umowa.kapital is None or umowa.udzial is None:
        raise ValueError("Umowa spółki bez formy, kapitału albo udziału to błąd programu.")
    dane = DaneZawiazania(
        umowa=umowa.data,
        forma=umowa.forma,
        firma=dane_firmy(k, umowa.data).nazwa,
        siedziba=p.siedziba,
        przedmiot=p.przedmiot,
        czas_oznaczony=p.czas_oznaczony,
        czas_trwania=p.czas_trwania,
        kapital=umowa.kapital,
        udzial=umowa.udzial,
        zgloszono=p.zgloszono,
        podpisali_wszyscy=p.podpisali_wszyscy,
        odmowa_prawomocna=p.odmowa_prawomocna,
        wpis=_wpis_czynny(k),
        wklady_wniesione=p.wklady_wniesione,
        oswiadczenie=p.oswiadczenie,
        oswiadczenie_dolaczono=p.oswiadczenie_dolaczono,
    )
    return policz(W_ZOO, dane, cechy=k.firma.na_dzien(umowa.data), na_dzien=umowa.data, przepisy=k.przepisy)


def _wynik(
    k: Kontekst,
    umowa: Zdarzenie,
    zawiazanie_id: int,
    obliczenie: Obliczenie,
    zgloszono: date | None,
    wpis: date | None,
    uwagi_zapisu: tuple[str, ...] = (),
) -> WynikZawiazania:
    wartosc = obliczenie.ustalenie("stan").wartosc
    if not isinstance(wartosc, str):
        raise ValueError("Ustalenie stanu spółki nie jest tekstem, to błąd programu.")
    stan = StanSpolki[wartosc]
    uwagi: list[str] = list(uwagi_zapisu)
    termin = obliczenie.termin("termin_zgloszenia")
    if (
        stan is StanSpolki.W_ORGANIZACJI
        and zgloszono is None
        and wpis is None
        and termin is not None
        and k.zegar.dzis() > termin.dzien
    ):
        stan = StanSpolki.ROZWIAZANA
        uwagi.append("Minął termin zgłoszenia, umowa spółki uległa rozwiązaniu.")
    if stan is StanSpolki.W_ORGANIZACJI:
        uwagi.append("Za zobowiązania odpowiadają solidarnie spółka i osoby, które działały w jej imieniu.")
    return WynikZawiazania(id=zawiazanie_id, stan=stan, obliczenie=obliczenie, uwagi=tuple(uwagi))


def _uwagi_pozniejszych_danych(k: Kontekst, umowa: Zdarzenie) -> tuple[str, ...]:
    # Okna danych spółki nie da się usunąć, więc późniejszy zapis zostaje w mocy. Użytkownik ma to zobaczyć.
    od = baza.pierwsze_okno_dane_spolki_po(k.conn, umowa.data)
    if od is None:
        return ()
    return (f"Od {od:%d.%m.%Y} nadal obowiązują późniejsze dane spółki, których ten zapis nie zmienił. Sprawdź je.",)


def _zapisz_siedzibe(k: Kontekst, umowa: Zdarzenie, p: ZapiszZawiazanie) -> None:
    obecne = na_dzien(k.conn, "dane_spolki", umowa.data)
    wartosci: dict[str, str | int | None]
    if obecne is None:
        # Pierwsze okno: bez sądu i grupy. Wkłady są niewniesione tylko przy wzorcu bez dnia wkładów.
        wartosci = {
            "siedziba": p.siedziba,
            "sad": None,
            "wklady_niewniesione": int(umowa.forma is FormaUmowy.S24 and p.wklady_wniesione is None),
            "grupa_spolek": None,
        }
    elif obecne["od"] == umowa.data.isoformat():
        wartosci = {"siedziba": p.siedziba}
    else:
        # Okno zaczyna się wcześniej, więc nowe okno od dnia umowy przejmuje jego sąd i grupę.
        wartosci = {
            "siedziba": p.siedziba,
            "sad": obecne["sad"],
            "wklady_niewniesione": obecne["wklady_niewniesione"],
            "grupa_spolek": obecne["grupa_spolek"],
        }
    zmien_od(k.conn, "dane_spolki", umowa.data, wartosci, teraz=k.zegar.teraz())


def _siedziba(k: Kontekst, dzien: date) -> str:
    okno = na_dzien(k.conn, "dane_spolki", dzien)
    return "" if okno is None else str(okno["siedziba"])


def _zapisane(wiersz: WierszZawiazania, siedziba: str) -> ZapiszZawiazanie:
    return ZapiszZawiazanie(
        umowa_id=wiersz.umowa_id,
        siedziba=siedziba,
        przedmiot=wiersz.przedmiot,
        czas_oznaczony=wiersz.czas_oznaczony,
        czas_trwania=wiersz.czas_trwania,
        zgloszono=wiersz.zgloszono,
        podpisali_wszyscy=wiersz.podpisali_wszyscy,
        odmowa_prawomocna=wiersz.odmowa_prawomocna,
        wklady_wniesione=wiersz.wklady_wniesione,
        oswiadczenie=wiersz.oswiadczenie,
        oswiadczenie_dolaczono=wiersz.oswiadczenie_dolaczono,
    )


def _umowa_czynna(k: Kontekst) -> Zdarzenie | None:
    umowy = usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI)
    return umowy[-1] if umowy else None


def _umowa_o_id(k: Kontekst, umowa_id: int) -> Zdarzenie:
    for umowa in usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI):
        if umowa.id == umowa_id:
            return umowa
    raise _brak_umowy()


def _wpis_czynny(k: Kontekst) -> date | None:
    wpisy = usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.WPIS_KRS)
    return wpisy[-1].data if wpisy else None


def _sprawdz_nie_z_przyszlosci(k: Kontekst, dzien: date) -> None:
    if dzien > k.zegar.dzis():
        raise Odmowa(
            "rdzen.zdarzenie_z_przyszlosci",
            "Ta data jeszcze nie nastąpiła.",
            "Wpisz dzień, w którym to się stało.",
            pole="dzien",
        )


def _nazwa(zdarzenie: Zdarzenie) -> str:
    match zdarzenie.rodzaj:
        case RodzajZdarzenia.UMOWA_SPOLKI:
            return "umowę spółki"
        case RodzajZdarzenia.WPIS_KRS:
            return "wpis do KRS"
        case _:
            raise ValueError("Nazwę zdarzenia spółki podaje się tylko dla umowy i wpisu.")


def _brak_zdarzenia() -> Odmowa:
    return Odmowa(
        "rdzen.zdarzenia_nie_ma",
        "Nie ma czynnego zdarzenia o tym numerze.",
        "Wybierz je z listy.",
        pole="zdarzenie_id",
    )


def _brak_umowy() -> Odmowa:
    return Odmowa(
        "rdzen.brak_umowy_spolki",
        "Nie ma zapisanej umowy spółki.",
        "Zapisz najpierw umowę spółki.",
        pole="umowa_id",
    )


def _brak_zawiazania() -> Odmowa:
    return Odmowa(
        "rdzen.zawiazanie_nie_ma",
        "Nie ma czynnych danych zawiązania.",
        "Zapisz dane zawiązania przy umowie spółki.",
        pole="umowa_id",
    )


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
