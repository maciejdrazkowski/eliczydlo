"""Czynności cywilnoprawne JDG i spółki cywilnej (PCC): zakup rzeczy ruchomych od osoby prywatnej
i pożyczka zaciągnięta. Człowiek wpisuje datę czynności, wartość i kto pożycza; program liczy podatek
w `podatki.pcc` z reguł na dzień czynności. Obie formy prowadzą KPiR i obie czynności podlegają
temu samemu podatkowi (art. 1 ust. 1 pkt 1 ustawy o PCC), więc bramą jest rodzaj księgi KPiR.
Umowa spółki cywilnej (art. 1 ust. 1 pkt 1 lit. k) nie jest tu wpisywana: jej podatek płacą
wspólnicy solidarnie (art. 4 pkt 9 i art. 5 ust. 2), a program nie dzieli kwot na wspólników.

Termin zapłaty i deklaracji to 14 dni od czynności (art. 10 ust. 1 ustawy o PCC), przesuwany
na dzień roboczy (art. 12 OP), więc wchodzi do terminów podmiotu jako termin przesuwany.
Czynność bez podatku (zwolniona albo pożyczka udzielona przez JDG) zapisuje się, ale nie daje
pozycji w skrzynce.

Pożyczka od osoby z I grupy podatkowej jest odmową: jej zwolnienie zależy od kwoty wolnej
i od rachunku bankowego (art. 9 pkt 10 lit. b i c), a program tego nie liczy. Zamiast zgadywać,
wydaje odmowę z tym powodem.

Pożyczka wspólnika spółki cywilnej nie jest umową pożyczki, tylko zmianą umowy spółki (art. 1 ust. 3 pkt 1
ustawy o PCC): 0,5 % od całej kwoty, bez progu 1000 zł i bez zwolnienia z I grupy (zwolnienie z art. 9 pkt 10
lit. i dotyczy tylko spółki kapitałowej). Program liczy ją tą drogą (`pcc.podatek_od_pozyczki_wspolnika`).
Wspólnik jest w wyborze tylko przy spółce cywilnej, bo JDG nie ma wspólników.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import pcc
from eliczydlo.podatki.pcc import POZYCZKODAWCY
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja

OPERACJA = "czynnosc_cywilnoprawna.zapisz"
OPERACJA_WYCOFANIA = "czynnosc_cywilnoprawna.wycofaj"
OPERACJA_ZAPLATY = "czynnosc_cywilnoprawna.zaplacono"
ENCJA = "czynnosc_cywilnoprawna"


def dzisiaj() -> date:
    """Dzisiejszy dzień dla adapterów (okno, strona, CLI): jedyne miejsce, z którego wpis czynności czyta zegar.
    Usługa go nie czyta; testy zamrażają tę funkcję, zamiast przesuwać daty czynności."""
    return date.today()

#: Rodzaje czynności, które wpisuje człowiek. Opis idzie do okna, strony i pomocy CLI.
RODZAJE: dict[str, str] = {
    pcc.ZAKUP_RUCHOMOSCI: "zakup rzeczy ruchomych od osoby prywatnej (płaci kupujący)",
    pcc.POZYCZKA_ZACIAGNIETA: "pożyczka zaciągnięta przez JDG (płaci biorący pożyczkę)",
    pcc.POZYCZKA_UDZIELONA: "pożyczka udzielona przez JDG (podatku nie płaci JDG, wpis bez pozycji)",
}

_NAZWA_W_TERMINIE: dict[str, str] = {
    pcc.ZAKUP_RUCHOMOSCI: "zakupu rzeczy ruchomych",
    pcc.POZYCZKA_ZACIAGNIETA: "pożyczki zaciągniętej",
}
#: Nazwa w mianowniku dla listy, komunikatu i CLI, jak pozostałe nazwy z `RODZAJE`.
_NAZWA_POZYCZKI_WSPOLNIKA = "pożyczka od wspólnika (zmiana umowy spółki)"
#: Ta sama nazwa w dopełniaczu, bo w terminie czyta się ją po „zapłata”: „PCC-3 i zapłata: …”.
_NAZWA_POZYCZKI_WSPOLNIKA_W_TERMINIE = "pożyczki od wspólnika (zmiana umowy spółki)"


@dataclass(frozen=True)
class Czynnosc:
    id: int
    rodzaj: str
    data: date
    wartosc: Decimal
    pozyczkodawca: str | None
    podatek_zl: int
    #: Dzień ustawowy zapłaty (przed przesunięciem). `None`, gdy podatku nie ma.
    termin: date | None
    #: Dzień zapłaty PCC wpisany przez człowieka. `None`, gdy jeszcze nie zapłacono.
    zaplacono: date | None = None


def _czynnosc(
    czynnosc_id: int,
    rodzaj: str,
    dzien: date,
    wartosc: Decimal,
    pozyczkodawca: str | None,
    podatek: int,
    zaplacono: date | None = None,
) -> Czynnosc:
    # Zero podatku to zwolnienie albo brak obowiązku: wtedy nie ma terminu ani pozycji.
    termin = pcc.termin_zaplaty(dzien) if podatek > 0 else None
    return Czynnosc(
        id=czynnosc_id,
        rodzaj=rodzaj,
        data=dzien,
        wartosc=wartosc,
        pozyczkodawca=pozyczkodawca,
        podatek_zl=podatek,
        termin=termin,
        zaplacono=zaplacono,
    )


def pozyczkodawcy_dla(cfg: Konfiguracja) -> dict[str, str]:
    """Wybór „kto pożycza” dla tego podmiotu. Wspólnik jest tylko w spółce cywilnej, bo JDG nie ma
    wspólników: okno i strona nie pokazują opcji, której w tym podmiocie nie ma."""
    if uslugi_spolka.jest_spolka_cywilna(cfg):
        return dict(POZYCZKODAWCY)
    return {kod: opis for kod, opis in POZYCZKODAWCY.items() if kod != pcc.POZYCZKODAWCA_WSPOLNIK}


def zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data: date | None,
    wartosc: str,
    pozyczkodawca: str | None = None,
    dzisiaj: date,
    kontekst: Kontekst,
) -> Czynnosc:
    """Wpisuje czynność i zwraca ją z podatkiem policzonym na dzień czynności. Odmowa przed
    zapisem, gdy brakuje danej, której przepis wymaga, gdy przepis tej czynności nie
    obejmuje tego programu, albo gdy data czynności jest po `dzisiaj` (wywołujący podaje dzień
    swojego zegara, usługa nie czyta zegara). Brak daty (`None`) to odmowa, bo PCC i termin zależy od dnia."""
    _wymagaj_kpir(cfg)
    if data is None:
        raise NieprawidloweDaneError(
            "Wybierz datę czynności. Program nie zakłada dnia, bo od daty zależy PCC i termin zapłaty.",
            kod="czynnosc.brak_daty",
        )
    if rodzaj not in RODZAJE:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj czynności {rodzaj!r}. Dozwolone: {', '.join(RODZAJE)}.",
            kod="czynnosc.nieznany_rodzaj",
        )
    kwota = parsuj_kwote(wartosc)
    if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            "Wartość czynności musi być dodatnia i podana w złotych z groszami.",
            kod="czynnosc.nieprawidlowa_wartosc",
        )
    _wymagaj_pozyczkodawcy(rodzaj, pozyczkodawca)
    _wymagaj_spolki_dla_wspolnika(cfg, pozyczkodawca)
    if data > dzisiaj:
        raise NieprawidloweDaneError(
            f"Data czynności {data:%d.%m.%Y} jest po dniu dzisiejszym ({dzisiaj:%d.%m.%Y}). "
            "Program nie wpisuje czynności z przyszłości, bo PCC i termin zapłaty liczy się od dnia "
            "czynności. Popraw datę na dzień, który już nastąpił.",
            kod="czynnosc.data_z_przyszlosci",
        )
    wartosc_grosze = int(kwota * 100)
    podatek = pcc.podatek_od_czynnosci(rodzaj, wartosc_grosze, data, pozyczkodawca)

    with operacja(conn, kontekst), transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca) "
            "VALUES (?, ?, ?, ?)",
            (rodzaj, data.isoformat(), wartosc_grosze, pozyczkodawca),
        )
        czynnosc_id = wymagany_lastrowid(kursor)
        dziennik.zapisz(
            conn,
            OPERACJA,
            ENCJA,
            dane_po={
                "rodzaj": rodzaj,
                "data": data.isoformat(),
                "wartosc_grosze": wartosc_grosze,
                "pozyczkodawca": pozyczkodawca,
                "podatek_zl": podatek,
            },
            encja_id=czynnosc_id,
        )
    return _czynnosc(czynnosc_id, rodzaj, data, kwota, pozyczkodawca, podatek)


def wycofaj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, czynnosc_id: int, kontekst: Kontekst
) -> Czynnosc:
    """Usuwa błędnie wpisaną czynność razem z jej pozycją w skrzynce (termin znika z terminów). Treść wiersza
    zostaje w dzienniku (`dane_przed`). Zwraca usuniętą czynność, żeby wołający mógł ją pokazać. Brak numeru
    to odmowa, bez zgadywania czynności."""
    _wymagaj_kpir(cfg)
    wiersz = conn.execute(
        "SELECT rodzaj, data, wartosc_grosze, pozyczkodawca, zaplacono FROM czynnosc_cywilnoprawna WHERE id = ?",
        (czynnosc_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nie ma czynności o numerze {czynnosc_id}. Numer podaje lista czynności.",
            kod="czynnosc.nieznana",
        )
    rodzaj, dzien, grosze, pozyczkodawca, zaplacono = wiersz
    data = date.fromisoformat(dzien)
    podatek = pcc.podatek_od_czynnosci(rodzaj, grosze, data, pozyczkodawca)
    usunieta = _czynnosc(
        czynnosc_id,
        rodzaj,
        data,
        Decimal(grosze) / 100,
        pozyczkodawca,
        podatek,
        None if zaplacono is None else date.fromisoformat(zaplacono),
    )
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute("DELETE FROM czynnosc_cywilnoprawna WHERE id = ?", (czynnosc_id,))
        dziennik.zapisz(
            conn,
            OPERACJA_WYCOFANIA,
            ENCJA,
            dane_przed={
                "rodzaj": rodzaj,
                "data": dzien,
                "wartosc_grosze": grosze,
                "pozyczkodawca": pozyczkodawca,
                "podatek_zl": podatek,
                "zaplacono": zaplacono,
            },
            encja_id=czynnosc_id,
        )
    return usunieta


def czynnosci(conn: sqlite3.Connection) -> tuple[Czynnosc, ...]:
    """Wszystkie wpisane czynności od najstarszej, z podatkiem na dzień czynności."""
    wiersze = conn.execute(
        "SELECT id, rodzaj, data, wartosc_grosze, pozyczkodawca, zaplacono "
        "FROM czynnosc_cywilnoprawna ORDER BY data, id"
    ).fetchall()
    wynik: list[Czynnosc] = []
    for czynnosc_id, rodzaj, dzien, grosze, pozyczkodawca, zaplacono in wiersze:
        data = date.fromisoformat(dzien)
        podatek = pcc.podatek_od_czynnosci(rodzaj, grosze, data, pozyczkodawca)
        wynik.append(
            _czynnosc(
                czynnosc_id,
                rodzaj,
                data,
                Decimal(grosze) / 100,
                pozyczkodawca,
                podatek,
                None if zaplacono is None else date.fromisoformat(zaplacono),
            )
        )
    return tuple(wynik)


def opis_terminu(czynnosc: Czynnosc) -> str:
    """Opis zapłaty PCC z czynności: w terminach i w pozycji „Po terminie” w skrzynce."""
    return (
        f"PCC-3 i zapłata: {_nazwa_w_terminie(czynnosc)} z "
        f"{czynnosc.data:%d.%m.%Y}, {formatuj_kwote(Decimal(czynnosc.podatek_zl))} zł"
    )


def ostrzezenie_po_terminie(czynnosc: Czynnosc, dzisiaj: date) -> str | None:
    """Zdanie dla zapisu czynności, gdy termin zapłaty (po przesunięciu na dzień roboczy) już minął. Czynność bez PCC
    i czynność już zapłaconą pomija. CLI, strona i okno biorą zdanie stąd, więc mówią to samo."""
    if czynnosc.termin is None or czynnosc.zaplacono is not None:
        return None
    dzien = terminarz_model.przesun_na_dzien_roboczy(czynnosc.termin)
    if dzien >= dzisiaj:
        return None
    return f"Termin zapłaty minął {dzien:%d.%m.%Y}. Jeśli PCC jest już zapłacony, zapisz dzień zapłaty."


def terminy(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Terminy zapłaty PCC z czynności z podatkiem, których jeszcze nie oznaczono jako zapłacone, w formie dla
    `terminy_jednorazowe` (przesuwane na dzień roboczy)."""
    wynik: list[tuple[date, str]] = []
    for czynnosc in czynnosci(conn):
        if czynnosc.termin is None or czynnosc.zaplacono is not None:
            continue
        wynik.append((czynnosc.termin, opis_terminu(czynnosc)))
    return wynik


def oznacz_zaplacone(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    czynnosc_id: int,
    data: date,
    kontekst: Kontekst,
    dzisiaj: date,
) -> Czynnosc:
    """Zapisuje dzień zapłaty PCC od czynności. Pozycja „Po terminie” znika, a w dzienniku zostaje wpis.
    Data zapłaty nie może być z przyszłości ani przed czynnością, a czynność płaci się raz."""
    _wymagaj_kpir(cfg)
    wiersz = conn.execute(
        "SELECT rodzaj, data, wartosc_grosze, pozyczkodawca, zaplacono FROM czynnosc_cywilnoprawna WHERE id = ?",
        (czynnosc_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nie ma czynności o numerze {czynnosc_id}. Numer podaje lista czynności.",
            kod="czynnosc.nieznana",
        )
    rodzaj, dzien_czynnosci, grosze, pozyczkodawca, zaplacono_przed = wiersz
    if pcc.podatek_od_czynnosci(rodzaj, grosze, date.fromisoformat(dzien_czynnosci), pozyczkodawca) <= 0:
        raise NieprawidloweDaneError(
            "Ta czynność nie ma PCC do zapłaty (zwolnienie albo brak obowiązku), więc nie ma czego oznaczyć.",
            kod="czynnosc.bez_podatku",
        )
    if data > dzisiaj:
        raise NieprawidloweDaneError(
            f"Data zapłaty {data:%d.%m.%Y} jest po dniu dzisiejszym ({dzisiaj:%d.%m.%Y}). "
            "Program nie wpisuje zapłaty z przyszłości.",
            kod="czynnosc.data_z_przyszlosci",
        )
    if data < date.fromisoformat(dzien_czynnosci):
        raise NieprawidloweDaneError(
            f"Zapłata {data:%d.%m.%Y} jest przed czynnością z {date.fromisoformat(dzien_czynnosci):%d.%m.%Y}.",
            kod="czynnosc.zaplata_przed_czynnoscia",
        )
    if zaplacono_przed is not None:
        raise NieprawidloweDaneError(
            f"Czynność nr {czynnosc_id} ma już zapłatę z {date.fromisoformat(zaplacono_przed):%d.%m.%Y}.",
            kod="czynnosc.juz_zaplacona",
        )
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute(
            "UPDATE czynnosc_cywilnoprawna SET zaplacono = ? WHERE id = ?", (data.isoformat(), czynnosc_id)
        )
        dziennik.zapisz(
            conn,
            OPERACJA_ZAPLATY,
            ENCJA,
            dane_przed={"zaplacono": None},
            dane_po={"zaplacono": data.isoformat()},
            encja_id=czynnosc_id,
        )
    return next(c for c in czynnosci(conn) if c.id == czynnosc_id)


def _wymagaj_kpir(cfg: Konfiguracja) -> None:
    if prowadzi_ksiegi_handlowe(cfg):
        raise KsiegiError(
            "Czynności cywilnoprawne w tym programie są wpisywane dla JDG i spółki cywilnej (obie "
            "prowadzą KPiR). Spółka z o.o. ma swój tor (umowa spółki w zdarzeniach podmiotu).",
            kod="czynnosc.tylko_kpir",
        )


def _nazwa_w_terminie(czynnosc: Czynnosc) -> str:
    if czynnosc.pozyczkodawca == pcc.POZYCZKODAWCA_WSPOLNIK:
        return _NAZWA_POZYCZKI_WSPOLNIKA_W_TERMINIE
    return _NAZWA_W_TERMINIE[czynnosc.rodzaj]


def nazwa_czynnosci(czynnosc: Czynnosc) -> str:
    """Nazwa czynności w listach i komunikatach (okno, strona, CLI). Pożyczka od wspólnika ma własną
    nazwę, bo inaczej dwa wiersze o tej samej nazwie, od wspólnika i od osoby obcej, nie dają się odróżnić."""
    if czynnosc.pozyczkodawca == pcc.POZYCZKODAWCA_WSPOLNIK:
        return _NAZWA_POZYCZKI_WSPOLNIKA
    return RODZAJE[czynnosc.rodzaj]


def _wymagaj_spolki_dla_wspolnika(cfg: Konfiguracja, pozyczkodawca: str | None) -> None:
    if pozyczkodawca == pcc.POZYCZKODAWCA_WSPOLNIK and not uslugi_spolka.jest_spolka_cywilna(cfg):
        raise NieprawidloweDaneError(
            "Wspólnik pożycza tylko spółce cywilnej: JDG nie ma wspólników. Wybierz osobę niebędącą wspólnikiem.",
            kod="czynnosc.wspolnik_nie_dotyczy",
        )


def _wymagaj_pozyczkodawcy(rodzaj: str, pozyczkodawca: str | None) -> None:
    if rodzaj == pcc.POZYCZKA_ZACIAGNIETA:
        if pozyczkodawca is None:
            raise NieprawidloweDaneError(
                "Pożyczka zaciągnięta wymaga wskazania, kto pożycza: osoba niebędąca wspólnikiem (spoza albo z I grupy "
                "podatkowej) albo, w spółce cywilnej, wspólnik. Brak tej danej to odmowa, program nie zakłada wartości.",
                kod="czynnosc.brak_pozyczkodawcy",
            )
        if pozyczkodawca == "i_grupa":
            raise NieprawidloweDaneError(
                "Pożyczka od osoby z I grupy podatkowej ma zwolnienie zależne od kwoty wolnej "
                "i od rachunku bankowego (art. 9 pkt 10 lit. b i c ustawy o PCC). Program tego "
                "nie liczy, więc pożyczki nie wpisuje. Podatek ustala doradca albo urząd.",
                kod="czynnosc.pozyczka_i_grupa",
            )
        if pozyczkodawca not in POZYCZKODAWCY:
            raise NieprawidloweDaneError(
                f"Nieznany pożyczkodawca {pozyczkodawca!r}. Dozwolone: {', '.join(POZYCZKODAWCY)}.",
                kod="czynnosc.nieznany_pozyczkodawca",
            )
    elif pozyczkodawca is not None:
        raise NieprawidloweDaneError(
            "Pole pożyczkodawcy dotyczy tylko pożyczki zaciągniętej przez JDG albo spółkę cywilną.",
            kod="czynnosc.pozyczkodawca_nie_dotyczy",
        )
