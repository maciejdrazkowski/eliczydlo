"""Usługa kursów walut: kurs średni NBP za dzień, wpis ręczny, kursy roczne do zwolnienia SME i cofanie.

Kurs NBP czyta się tylko z bazy. Pobieranie idzie przez `k.porty.nbp` poza transakcją i zapisuje wynik,
żeby podgląd i transakcje nie zależały od sieci.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.rdzen import baza_kurs
from eliczydlo.moduly.rdzen.baza_kurs import WierszKursu
from eliczydlo.moduly.rdzen.dane_kurs import (
    CelKursu,
    CofnijKurs,
    KursNbp,
    KursOss,
    KursRoku,
    ListaKursow,
    PobierzKurs,
    PokazKursy,
    WpiszKurs,
    ZapisanyKurs,
    ZrodloKursu,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_kursu",
    "rdzen.kurs_waluta",
    "rdzen.kurs_z_przyszlosci",
    "rdzen.kurs_jeszcze_nie",
    "rdzen.kurs_waluty_brak_w_tabeli",
    "rdzen.nbp_nie_odpowiada",
    "rdzen.nbp_nieczytelna_odpowiedz",
    "rdzen.kurs_inny_dzien",
    "rdzen.kurs_niepoprawny",
    "rdzen.kurs_jednostki",
    "rdzen.kurs_zla_data",
    "rdzen.kurs_bez_tabeli",
    "rdzen.kurs_juz_jest",
    "rdzen.kurs_nieznany",
    "rdzen.kurs_data_z_przyszlosci",
    "rdzen.kurs_zly_rok",
    "rdzen.brak_powodu",
)

_KOD_WALUTY = re.compile(r"[A-Z]{3}")
# Pobieranie sprawdza najwyżej tyle dni, bo tabela starsza niż to wyjaśnia brak kursu lepiej niż zgadywanie.
MAX_ZAPYTAN = 20
# Ręczny wpis bierze tabelę z najwyżej 19 dni przed dniem, tak jak pobieranie nie schodzi dalej niż 20 zapytań.
MAX_DNI_WPISU = 19
# Liczba jednostek w tabeli A i potęga dziesięciu, o którą przesuwa się przecinek kursu.
_JEDNOSTKI: dict[int, int] = {1: 0, 100: 2, 1000: 3, 10000: 4}
_ZRODLO_ROCZNE = "EBC"
_CELE_ROCZNE = (CelKursu.SME_EURO.value, CelKursu.SME_WALUTA.value)
_CEL_OSS = "oss"
_ZRODLO_OSS = "EBC"


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str | None = None) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


def _data(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def _kod_waluty(waluta: str) -> str:
    # PLN nie ma kursu wobec samego siebie, więc nie jest walutą obcą.
    if waluta == "PLN" or _KOD_WALUTY.fullmatch(waluta) is None:
        raise _odmowa(
            "rdzen.kurs_waluta", "To nie jest kod waluty obcej.", "Wpisz trzy litery, na przykład EUR.", "waluta"
        )
    return waluta


def _nie_z_przyszlosci(dzien: date, dzis: date) -> None:
    if dzien > dzis:
        raise _odmowa(
            "rdzen.kurs_z_przyszlosci",
            "NBP nie ogłosił jeszcze kursu na ten dzień.",
            "Wybierz dzień dzisiejszy albo wcześniejszy.",
            "dzien",
        )


def _powod(tekst: str) -> str:
    czysty = tekst.strip()
    if not czysty:
        raise _odmowa("rdzen.brak_powodu", "Brakuje powodu.", "Wpisz krótki powód.", "powod")
    return czysty


def _kurs_nbp(wiersz: WierszKursu) -> KursNbp:
    tabela = wiersz[7]
    if tabela is None:
        raise ValueError("Kurs NBP bez numeru tabeli to błąd danych, nie odpowiedź użytkownika.")
    return KursNbp(kurs=Decimal(wiersz[6]), tabela=tabela, data=date.fromisoformat(wiersz[5]))


def _zapisany(wiersz: WierszKursu) -> ZapisanyKurs:
    zrodlo = wiersz[8]
    if zrodlo is None:
        raise ValueError("Kurs bez źródła to błąd danych, nie odpowiedź użytkownika.")
    return ZapisanyKurs(
        id=wiersz[0],
        waluta=wiersz[2],
        dzien=date.fromisoformat(wiersz[4]),
        kurs=_kurs_nbp(wiersz),
        zrodlo=ZrodloKursu(zrodlo),
    )


def _rok(wiersz: WierszKursu) -> KursRoku:
    return KursRoku(
        id=wiersz[0],
        rok=int(wiersz[4]),
        cel=CelKursu(wiersz[1]),
        w_walucie=wiersz[3],
        data_kursu=date.fromisoformat(wiersz[5]),
        kurs=Decimal(wiersz[6]),
    )


def _naglowek_nbp(waluta: str, dzien: date, kurs: KursNbp, zrodlo: ZrodloKursu) -> dict[str, SqlWartosc]:
    return {
        "cel": "nbp",
        "waluta": waluta,
        "w_walucie": "PLN",
        "na": dzien.isoformat(),
        "data_kursu": kurs.data.isoformat(),
        "kurs": str(kurs.kurs),
        "tabela": kurs.tabela,
        "data_publikacji": kurs.data.isoformat(),
        "zrodlo": zrodlo.value,
    }


def kurs_nbp(k: Kontekst, waluta: str, najpozniej: date) -> KursNbp:
    """Czynny kurs średni NBP z dokładnie dnia `najpozniej`. Sama baza, bez sieci."""
    kod = _kod_waluty(waluta)
    wiersz = baza_kurs.czynny_nbp(k.conn, kod, najpozniej)
    if wiersz is None:
        raise _odmowa(
            "rdzen.brak_kursu",
            f"Brakuje kursu {kod} na {_data(najpozniej)}.",
            "Pobierz kurs z NBP albo wpisz go z tabeli A.",
            "waluta",
        )
    return _kurs_nbp(wiersz)


def kurs_nbp_dnia(k: Kontekst, waluta: str, dzien: date) -> KursNbp:
    """Kurs średni NBP, którego tabela została ogłoszona dokładnie tego dnia."""
    kurs = kurs_nbp(k, waluta, dzien)
    if kurs.data != dzien:
        raise _odmowa(
            "rdzen.kurs_inny_dzien",
            "NBP nie ogłosił tabeli w tym dniu.",
            "Sprawdź, czy to dzień roboczy.",
            "dzien",
        )
    return kurs


def _nieczytelna() -> Odmowa:
    return _odmowa(
        "rdzen.nbp_nieczytelna_odpowiedz",
        "Program nie rozumie odpowiedzi NBP.",
        "Wpisz kurs i numer tabeli ręcznie.",
    )


def _czytaj_tabele(surowa: bytes, dzien: date, kod: str) -> KursNbp:
    # Brak pól i zła data to odpowiedź, której nie wolno użyć: program nie zgaduje kursu z niepewnego źródła.
    try:
        tabele: object = json.loads(surowa, parse_float=Decimal)
    except ValueError as blad:
        raise _nieczytelna() from blad
    if not isinstance(tabele, list) or not tabele or not isinstance(tabele[0], dict):
        raise _nieczytelna()
    tabela: dict[str, object] = tabele[0]
    numer = tabela.get("no")
    data_tabeli = tabela.get("effectiveDate")
    if not isinstance(numer, str) or not isinstance(data_tabeli, str):
        raise _nieczytelna()
    try:
        publikacja = date.fromisoformat(data_tabeli)
    except ValueError as blad:
        raise _nieczytelna() from blad
    if publikacja != dzien:
        raise _nieczytelna()
    pozycje = tabela.get("rates")
    if not isinstance(pozycje, list):
        raise _nieczytelna()
    for pozycja in pozycje:
        if isinstance(pozycja, dict) and pozycja.get("code") == kod:
            mid = pozycja.get("mid")
            if not isinstance(mid, Decimal):
                raise _nieczytelna()
            return KursNbp(kurs=mid, tabela=numer, data=publikacja)
    raise _odmowa(
        "rdzen.kurs_waluty_brak_w_tabeli",
        f"Tabela {numer} nie zawiera tej waluty.",
        "Sprawdź kod waluty.",
        "waluta",
    )


def _szukaj_tabeli(k: Kontekst, kod: str, dzien: date, dzis: date) -> KursNbp:
    # Cofa się dzień po dniu, bo NBP nie ogłasza tabeli w weekendy i święta. Dzisiejszej tabeli nie zastępuje wczorajsza.
    zapytanie = dzien
    for _ in range(MAX_ZAPYTAN):
        surowa = k.porty.nbp.tabela_a(zapytanie)
        if surowa is not None:
            return _czytaj_tabele(surowa, zapytanie, kod)
        if zapytanie == dzis:
            raise _odmowa(
                "rdzen.kurs_jeszcze_nie",
                "Dzisiejszej tabeli NBP jeszcze nie ma.",
                "Spróbuj później albo wybierz wczorajszy dzień.",
                "dzien",
            )
        zapytanie -= timedelta(days=1)
    raise _odmowa(
        "rdzen.brak_kursu",
        f"Brakuje kursu {kod} na {_data(dzien)}.",
        "Pobierz kurs z NBP albo wpisz go z tabeli A.",
        "waluta",
    )


def pobierz_kurs(k: Kontekst, p: PobierzKurs) -> ZapisanyKurs:
    kod = _kod_waluty(p.waluta)
    dzis = k.zegar.dzis()
    _nie_z_przyszlosci(p.dzien, dzis)
    wiersz = baza_kurs.czynny_nbp(k.conn, kod, p.dzien)
    if wiersz is not None:
        return _zapisany(wiersz)
    # Sieć idzie poza transakcją, żeby wolne połączenie nie trzymało bazy otwartej.
    kurs = _szukaj_tabeli(k, kod, p.dzien, dzis)
    with transakcja(k.conn):
        # Ktoś mógł zapisać ten dzień w czasie zapytań, więc wiersz czyta się ponownie.
        ponownie = baza_kurs.czynny_nbp(k.conn, kod, p.dzien)
        if ponownie is not None:
            return _zapisany(ponownie)
        kurs_id = dodaj_zapis(
            k.conn,
            "kurs_waluty",
            _naglowek_nbp(kod, p.dzien, kurs, ZrodloKursu.NBP),
            teraz=k.zegar.teraz(),
        )
        zapisany = ZapisanyKurs(id=kurs_id, waluta=kod, dzien=p.dzien, kurs=kurs, zrodlo=ZrodloKursu.NBP)
        dziennik.zapisz(k, "rdzen.kurs_pobierz", "kurs_waluty", kurs_id, None, zapisany)
        return zapisany


def wpisz_kurs(k: Kontekst, p: WpiszKurs) -> ZapisanyKurs:
    if p.jednostek not in _JEDNOSTKI:
        raise _odmowa(
            "rdzen.kurs_jednostki",
            "Tabela A nie podaje kursu za tyle jednostek.",
            "Przepisz liczbę sprzed kodu waluty, na przykład 100 przy JPY.",
            "jednostek",
        )
    if p.kurs <= 0:
        raise _odmowa("rdzen.kurs_niepoprawny", "Kurs musi być większy od zera.", "Przepisz kurs z tabeli A.", "kurs")
    kod = _kod_waluty(p.waluta)
    _nie_z_przyszlosci(p.dzien, k.zegar.dzis())
    dni_przed = (p.dzien - p.data).days
    if not 0 <= dni_przed <= MAX_DNI_WPISU:
        raise _odmowa(
            "rdzen.kurs_zla_data",
            "Data tabeli nie pasuje do wybranego dnia.",
            "Przepisz datę z tabeli NBP.",
            "data",
        )
    tabela = p.tabela.strip()
    if not tabela:
        raise _odmowa("rdzen.kurs_bez_tabeli", "Brakuje numeru tabeli.", "Przepisz numer z tabeli NBP.", "tabela")
    # Przesunięcie przecinka o potęgę dziesięciu idzie przez scaleb, żeby nie zaokrąglać kursu.
    kurs = KursNbp(kurs=p.kurs.scaleb(-_JEDNOSTKI[p.jednostek]), tabela=tabela, data=p.data)
    with transakcja(k.conn):
        if baza_kurs.czynny_nbp(k.conn, kod, p.dzien) is not None:
            raise _odmowa(
                "rdzen.kurs_juz_jest",
                "Kurs na ten dzień jest już zapisany.",
                "Cofnij go na liście i wpisz ponownie.",
                "dzien",
            )
        kurs_id = dodaj_zapis(
            k.conn,
            "kurs_waluty",
            _naglowek_nbp(kod, p.dzien, kurs, ZrodloKursu.RECZNY),
            teraz=k.zegar.teraz(),
        )
        zapisany = ZapisanyKurs(id=kurs_id, waluta=kod, dzien=p.dzien, kurs=kurs, zrodlo=ZrodloKursu.RECZNY)
        dziennik.zapisz(k, "rdzen.kurs_wpisz", "kurs_waluty", kurs_id, None, zapisany)
        return zapisany


def _nieznany(kurs_id: int) -> Odmowa:
    return _odmowa("rdzen.kurs_nieznany", "Nie ma czynnego kursu o tym numerze.", "Odśwież listę kursów.", "kurs_id")


def cofnij_kurs_nbp(k: Kontekst, p: CofnijKurs) -> None:
    wiersz = baza_kurs.czynny_po_id(k.conn, p.kurs_id)
    if wiersz is None or wiersz[1] != "nbp":
        raise _nieznany(p.kurs_id)
    powod = _powod(p.powod)
    zapisany = _zapisany(wiersz)
    with transakcja(k.conn):
        cofa_id = cofnij(k.conn, "kurs_waluty", p.kurs_id, powod=powod, teraz=k.zegar.teraz())
        dziennik.zapisz(k, "rdzen.kurs_cofnij", "kurs_waluty", cofa_id, zapisany, None, powod=powod)


def kursy(k: Kontekst, p: PokazKursy) -> ListaKursow:
    """Czynne kursy średnie NBP w okresie. Kursy roczne do zwolnienia SME mają własną drogę."""
    wiersze = baza_kurs.kursy_nbp(k.conn, p.okres.od, p.okres.do)
    return ListaKursow(wiersze=tuple(_zapisany(wiersz) for wiersz in wiersze), uwagi=())


def _sprawdz_pare(cel: CelKursu, w_walucie: str) -> None:
    # Pary są z przepisu o zwolnieniu SME, więc niezgodność to błąd wołającego, a nie odmowa dla użytkownika.
    if w_walucie == "EUR":
        raise ValueError("Kurs roczny nie podaje euro za euro; to błąd wołającego.")
    match cel:
        case CelKursu.SME_EURO:
            zgodna = w_walucie == "PLN"
        case CelKursu.SME_WALUTA:
            zgodna = w_walucie != "PLN"
        case _:
            assert_never(cel)
    if not zgodna:
        raise ValueError(f"Kurs {cel.value} nie pasuje do waluty {w_walucie}; to błąd wołającego.")


def zapisz_kurs_roku(
    k: Kontekst,
    cel: CelKursu,
    w_walucie: str,
    rok: int,
    data_kursu: date,
    kurs: Decimal,
) -> int:
    _sprawdz_pare(cel, w_walucie)
    if _KOD_WALUTY.fullmatch(w_walucie) is None:
        raise _odmowa(
            "rdzen.kurs_waluta", "To nie jest kod waluty obcej.", "Wpisz trzy litery, na przykład EUR.", "waluta"
        )
    if kurs <= 0:
        raise _odmowa("rdzen.kurs_niepoprawny", "Kurs musi być większy od zera.", "Przepisz kurs z tabeli A.", "kurs")
    if data_kursu > k.zegar.dzis():
        raise _odmowa(
            "rdzen.kurs_data_z_przyszlosci",
            "Ta data kursu jest z przyszłości.",
            "Wpisz dzień, w którym kurs ogłoszono.",
            "data_kursu",
        )
    if data_kursu.year != rok:
        raise _odmowa(
            "rdzen.kurs_zly_rok",
            "Data kursu nie należy do tego roku.",
            "Wpisz datę ogłoszenia kursu z tego roku.",
            "data_kursu",
        )
    with transakcja(k.conn):
        if baza_kurs.czynny_roku(k.conn, cel, w_walucie, rok) is not None:
            raise _odmowa(
                "rdzen.kurs_juz_jest",
                "Kurs na ten rok jest już zapisany.",
                "Cofnij go na liście i wpisz ponownie.",
                "waluta",
            )
        naglowek: dict[str, SqlWartosc] = {
            "cel": cel.value,
            "waluta": "EUR",
            "w_walucie": w_walucie,
            "na": f"{rok:04d}",
            "data_kursu": data_kursu.isoformat(),
            "kurs": str(kurs),
            "tabela": None,
            "data_publikacji": data_kursu.isoformat(),
            "zrodlo": _ZRODLO_ROCZNE,
        }
        kurs_id = dodaj_zapis(k.conn, "kurs_waluty", naglowek, teraz=k.zegar.teraz())
        wpis = KursRoku(id=kurs_id, rok=rok, cel=cel, w_walucie=w_walucie, data_kursu=data_kursu, kurs=kurs)
        dziennik.zapisz(k, "rdzen.kurs_roku_zapisz", "kurs_waluty", kurs_id, None, wpis)
    return kurs_id


def kurs_roku(k: Kontekst, cel: CelKursu, w_walucie: str, rok: int) -> KursRoku | None:
    wiersz = baza_kurs.czynny_roku(k.conn, cel, w_walucie, rok)
    return None if wiersz is None else _rok(wiersz)


def cofnij_kurs(k: Kontekst, kurs_id: int, powod: str) -> KursRoku:
    wiersz = baza_kurs.czynny_po_id(k.conn, kurs_id)
    if wiersz is None or wiersz[1] not in _CELE_ROCZNE:
        raise _nieznany(kurs_id)
    czysty_powod = _powod(powod)
    cofany = _rok(wiersz)
    with transakcja(k.conn):
        cofa_id = cofnij(k.conn, "kurs_waluty", kurs_id, powod=czysty_powod, teraz=k.zegar.teraz())
        dziennik.zapisz(k, "rdzen.kurs_roku_cofnij", "kurs_waluty", cofa_id, cofany, None, powod=czysty_powod)
    return cofany


def _oss(wiersz: WierszKursu, okres: Okres) -> KursOss:
    return KursOss(id=wiersz[0], okres=okres, data_kursu=date.fromisoformat(wiersz[5]), kurs=Decimal(wiersz[6]))


def zapisz_kurs_oss(k: Kontekst, okres: Okres, data_kursu: date, kurs: Decimal) -> int:
    """Zapisuje kurs EBC dla deklaracji OSS albo IOSS. Sam zapisuje i pisze dziennik, bez sieci."""
    if kurs <= 0:
        raise _odmowa(
            "rdzen.kurs_niepoprawny", "Kurs musi być większy od zera.", "Przepisz kurs z tabeli EBC.", "kurs"
        )
    if data_kursu > k.zegar.dzis():
        raise _odmowa(
            "rdzen.kurs_data_z_przyszlosci",
            "Ta data kursu jest z przyszłości.",
            "Wpisz dzień, w którym kurs ogłoszono.",
            "data_kursu",
        )
    with transakcja(k.conn):
        if baza_kurs.czynny_oss(k.conn, okres.do) is not None:
            raise _odmowa(
                "rdzen.kurs_juz_jest",
                "Kurs za ten okres jest już zapisany.",
                "Cofnij go na liście i wpisz ponownie.",
                "okres",
            )
        naglowek: dict[str, SqlWartosc] = {
            "cel": _CEL_OSS,
            "waluta": "EUR",
            "w_walucie": "PLN",
            "na": okres.do.isoformat(),
            "data_kursu": data_kursu.isoformat(),
            "kurs": str(kurs),
            "tabela": None,
            "data_publikacji": data_kursu.isoformat(),
            "zrodlo": _ZRODLO_OSS,
        }
        kurs_id = dodaj_zapis(k.conn, "kurs_waluty", naglowek, teraz=k.zegar.teraz())
        wpis = KursOss(id=kurs_id, okres=okres, data_kursu=data_kursu, kurs=kurs)
        dziennik.zapisz(k, "rdzen.kurs_oss_zapisz", "kurs_waluty", kurs_id, None, wpis)
    return kurs_id


def kurs_oss(k: Kontekst, okres: Okres) -> KursOss | None:
    """Czynny kurs OSS za okres, także IOSS za ostatni miesiąc kwartału. Brak wiersza to `None`."""
    wiersz = baza_kurs.czynny_oss(k.conn, okres.do)
    return None if wiersz is None else _oss(wiersz, okres)


def cofnij_kurs_oss(k: Kontekst, kurs_id: int, powod: str) -> None:
    wiersz = baza_kurs.czynny_po_id(k.conn, kurs_id)
    if wiersz is None or wiersz[1] != _CEL_OSS:
        raise _nieznany(kurs_id)
    czysty_powod = _powod(powod)
    with transakcja(k.conn):
        cofa_id = cofnij(k.conn, "kurs_waluty", kurs_id, powod=czysty_powod, teraz=k.zegar.teraz())
        # Wiersz cofnięcia kopiuje dane cofanego kursu, więc stan sprzed cofnięcia zostaje w tabeli.
        dziennik.zapisz(k, "rdzen.kurs_oss_cofnij", "kurs_waluty", cofa_id, None, None, powod=czysty_powod)
