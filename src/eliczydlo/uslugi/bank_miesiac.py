"""Przelewy wyciągu za miesiąc i ich rozstrzygnięcia: jedna usługa dla okna, strony i CLI.

Stan każdej pozycji (przypisana, wpis, do wyjaśnienia, bez faktury), klucze czynności, propozycja wpisu i lista
kandydatów liczą się tutaj. Ekrany rysują tylko to, co dostały: nie sumują, nie porównują dat ani kwot, nie
sprawdzają formy prawnej. Odczyty nic nie zapisują (`dopasuj_wszystkie` zapisuje, więc go nie wołamy). Zapisy
idą przez `uslugi.bank`, które mają własne odmowy i ostrzeżenia eksportu plików.

Klucze czynności są identyfikatorami, a nie przyciskami: ekran decyduje, jak je pokazać.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, NamedTuple

from eliczydlo.bank import dopasowanie as bank_dopasowanie
from eliczydlo.bank import reguly as bank_reguly
from eliczydlo.bank import rozrachunki as bank_rozrachunki
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.bank.reguly import PropozycjaWpisu
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote_z_odstepem
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import ksiegi_dokumenty

Stan = Literal["przypisany", "wpis", "do_wyjasnienia", "bez_faktury"]

#: Najwięcej kandydatów na liście jednej pozycji; szukanie zawęża listę przed tym ucięciem.
_LIMIT_KANDYDATOW = 50

_STANY_FAKTURY_SPRZEDAZY = ("przyjeta", "wyslana", "offline")

_RE_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

_GROSZ = Decimal("0.01")

#: Polskie nazwy rodzajów wpłat z `bank.reguly` (klucz formy prawnej nie trafia na ekran).
_NAZWY_WPLAT: dict[str, str] = {
    "zaliczka_pit": "Zaliczka na PIT",
    "zaliczka_ryczaltu": "Ryczałt",
    "vat": "VAT",
    "zaliczka_cit": "Zaliczka na CIT",
    "zaliczka_pit4": "PIT-4 od wypłat",
    "zaliczka_pit8ar": "PIT-8AR",
    "doplata_z_zeznania": "Dopłata z zeznania",
    "odsetki_zaliczek_pit": "Odsetki od zaliczek na PIT",
    "skladka_zdrowotna": "Składka zdrowotna",
    "skladki_spoleczne_wlasciciela": "Składki społeczne właściciela",
    "skladki_zus_platnika": "Składki płatnika",
}

#: Kolejność kluczy czynności na liście; ekran pokazuje je w tej kolejności.
_KLUCZE_CZYNNOSCI: tuple[str, ...] = (
    "przypisz",
    "kilka_faktur",
    "bez_faktury",
    "zapamietaj_tytul",
    "przyjmij_wpis",
    "to_nie_to",
    "zwrot_zaliczki",
    "data_zlecenia",
    "znacznik_mpp",
    "uzupelnij_walute",
    "popraw_roznice",
    "cofnij",
    "rozlicz_rozrachunek",
    "cofnij_rozliczenie",
)


@dataclass(frozen=True)
class WierszPrzelewu:
    pozycja_id: int
    data: str  # dd.mm.rrrr, data waluty pozycji
    okres: str  # RRRR-MM
    kontrahent: str
    opis: str
    kwota_tekst: str  # z walutą rachunku; bez jednostki, gdy rachunek nie ma waluty
    waluta: str | None
    stan: Stan
    stan_tekst: str
    czynnosci: tuple[str, ...]
    propozycja: PropozycjaWpisu | None
    rodzaje_wplaty: tuple[tuple[str, str], ...]  # (klucz, polska nazwa) dozwolone dla formy


@dataclass(frozen=True)
class MiesiacBanku:
    okres: str
    wiersze: tuple[WierszPrzelewu, ...]
    liczniki: tuple[tuple[str, int], ...]  # wszystkie, do_wyjasnienia, przypisane
    wczytano_do: str | None  # dd.mm.rrrr, najpóźniejsza data waluty w bazie


@dataclass(frozen=True)
class KandydatPrzelewu:
    typ: Literal["sprzedaz", "zakup"]
    faktura_id: int
    numer: str
    kontrahent: str
    data: str  # dd.mm.rrrr, data wystawienia
    reszta_tekst: str  # z walutą faktury; „nie wiadomo, ile zostało”, gdy program nie umie policzyć
    waluta: str
    wymaga_kwoty_waluty: bool
    zgodna_kwota: bool
    numer_w_tytule: bool


class _Rekord(NamedTuple):
    kandydat: KandydatPrzelewu
    data_iso: str
    nieznana: bool
    w_walucie: bool


@dataclass(frozen=True)
class _Zbiory:
    """Odczyty jednego miesiąca, czytane raz na wywołanie: przydziały, decyzje, ruchy zaliczek, listy pomocnicze."""

    przydzialy: dict[int, list[str]]  # pozycja -> numery faktur z rozdziału (sprzedaż i zakup)
    decyzje: dict[int, str]  # pozycja -> 'zatwierdzona' | 'odrzucona'
    zaliczki: frozenset[int]  # czynny ruch zaliczki w księgach
    bez_dopasowania: frozenset[int]
    nierozliczone: frozenset[int]
    propozycje: dict[int, PropozycjaWpisu]
    bez_daty_zlecenia: frozenset[int]
    bez_znacznika_mpp: frozenset[int]
    pary_bez_roznicy: frozenset[int]  # tylko poza księgami handlowymi
    do_poprawy: frozenset[int]  # tylko poza księgami handlowymi
    rozliczone: frozenset[int]  # tylko w księgach handlowych: rozliczenia rozrachunków tej pozycji


def _dec(wartosc: object) -> Decimal:
    return wartosc if isinstance(wartosc, Decimal) else Decimal(str(wartosc))


def _zaokr(wartosc: Decimal) -> Decimal:
    return wartosc.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _sprawdz_okres(okres: str) -> None:
    if _RE_OKRES.fullmatch(okres) is None:
        raise NieprawidloweDaneError(f"Miesiąc {okres!r} trzeba podać jako RRRR-MM.", kod="bank.zly_okres")


def _data_pl(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _kwota_z_waluta(kwota: Decimal, waluta: str | None) -> str:
    tekst = formatuj_kwote_z_odstepem(kwota)
    if waluta is None:
        return tekst
    return f"{tekst} zł" if waluta == "PLN" else f"{tekst} {waluta}"


def _numer_w_opisie(numer: str, opis: str) -> bool:
    """Czy numer faktury stoi w tytule jako całość, po zdjęciu znaczników MT940. Ta sama reguła co przy
    przypisaniu (`dopasowanie.caly_numer`), więc „FV/2026/1” nie łapie się w „FV/2026/12” ani w „FV/2026/1/A”."""
    numer = numer.strip()
    if not numer:
        return False
    return bank_dopasowanie.caly_numer(numer.casefold(), bank_dopasowanie.opis_do_szukania(opis).casefold())


def _pasuje_do_frazy(fraza: str, numer: str, kontrahent: str) -> bool:
    """Szukanie po numerze albo nazwie bez względu na wielkość liter, także spoza ASCII. `LIKE` w SQLite tego nie robi,
    a `%` i `_` w frazie byłyby symbolami wieloznacznymi, więc filtr idzie w Pythonie, przed ucięciem listy."""
    if not fraza:
        return True
    f = fraza.casefold()
    return f in numer.casefold() or f in kontrahent.casefold()


def _kontrahent_rozdzialu(conn: sqlite3.Connection, pozycja_id: int) -> str:
    """Nazwa kontrahenta z pierwszej faktury, na którą rozdzielono przelew: sprzedaż albo zakup, po kolejności przydziału."""
    wiersz = conn.execute(
        "SELECT f.nabywca_nazwa FROM wyciag_pozycja_przypisanie AS a "
        "JOIN faktura_sprzedazy AS f ON f.id = a.faktura_sprzedazy_id WHERE a.pozycja_id = ? ORDER BY a.id LIMIT 1",
        (pozycja_id,),
    ).fetchone()
    if wiersz is None:
        wiersz = conn.execute(
            "SELECT f.sprzedawca_nazwa FROM wyciag_pozycja_przypisanie_zakup AS a "
            "JOIN faktura_zakupu AS f ON f.id = a.faktura_zakupu_id WHERE a.pozycja_id = ? ORDER BY a.id LIMIT 1",
            (pozycja_id,),
        ).fetchone()
    return str(wiersz[0] or "") if wiersz is not None else ""


def _ma_wiersz(conn: sqlite3.Connection, sql: str, pozycja_id: int) -> bool:
    return conn.execute(sql, (pozycja_id,)).fetchone() is not None


def _faktura_sprzedazy(conn: sqlite3.Connection, faktura_id: int) -> tuple[str, str]:
    wiersz = conn.execute("SELECT numer, nabywca_nazwa FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None:
        raise BankError(f"Brak faktury o id={faktura_id}.", kod="bank.nieznana_faktura")
    return str(wiersz[0]), str(wiersz[1] or "")


def _faktura_zakupu(conn: sqlite3.Connection, faktura_id: int) -> tuple[str, str]:
    wiersz = conn.execute(
        "SELECT COALESCE(numer_faktury, 'id ' || id), sprzedawca_nazwa FROM faktura_zakupu WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Brak faktury o id={faktura_id}.", kod="bank.nieznana_faktura")
    return str(wiersz[0]), str(wiersz[1] or "")


def _rodzaje_wplaty(cfg: Konfiguracja, propozycja: PropozycjaWpisu | None) -> tuple[tuple[str, str], ...]:
    if propozycja is None or propozycja.rodzaj == "prowizja":
        return ()
    if propozycja.rodzaj == "podatek":
        klucze = bank_reguly.rodzaje_podatku_dla_formy(cfg.forma_prawna)
    elif propozycja.rodzaj == "zus":
        klucze = bank_reguly.rodzaje_zus_dla_formy(cfg.forma_prawna)
    else:
        raise BankError(f"Nieznany rodzaj propozycji {propozycja.rodzaj!r}.", kod="bank.rodzaj_propozycji")
    wynik: list[tuple[str, str]] = []
    for klucz in klucze:
        if klucz not in _NAZWY_WPLAT:
            raise BankError(f"Brak polskiej nazwy dla rodzaju wpłaty {klucz!r}.", kod="bank.nazwa_wplaty")
        wynik.append((klucz, _NAZWY_WPLAT[klucz]))
    return tuple(wynik)


def _zbiory_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, handlowe: bool) -> _Zbiory:
    przydzialy: dict[int, list[str]] = {}
    for pozycja_id, numer in conn.execute(
        "SELECT a.pozycja_id, f.numer FROM wyciag_pozycja_przypisanie AS a "
        "JOIN wyciag_pozycja AS p ON p.id = a.pozycja_id "
        "JOIN faktura_sprzedazy AS f ON f.id = a.faktura_sprzedazy_id "
        "WHERE substr(p.data_waluty, 1, 7) = ?",
        (okres,),
    ).fetchall():
        przydzialy.setdefault(int(pozycja_id), []).append(str(numer))
    for pozycja_id, numer in conn.execute(
        "SELECT a.pozycja_id, COALESCE(f.numer_faktury, 'id ' || f.id) FROM wyciag_pozycja_przypisanie_zakup AS a "
        "JOIN wyciag_pozycja AS p ON p.id = a.pozycja_id "
        "JOIN faktura_zakupu AS f ON f.id = a.faktura_zakupu_id "
        "WHERE substr(p.data_waluty, 1, 7) = ?",
        (okres,),
    ).fetchall():
        przydzialy.setdefault(int(pozycja_id), []).append(str(numer))

    decyzje = {
        int(pozycja_id): str(decyzja)
        for pozycja_id, decyzja in conn.execute(
            "SELECT d.pozycja_id, d.decyzja FROM bank_propozycja_decyzja AS d "
            "JOIN wyciag_pozycja AS p ON p.id = d.pozycja_id WHERE substr(p.data_waluty, 1, 7) = ?",
            (okres,),
        ).fetchall()
    }
    zaliczki = frozenset(
        int(r[0])
        for r in conn.execute(
            "SELECT z.pozycja_id FROM zaliczka_ruch_wyciagu AS z "
            "JOIN dekret AS d ON d.id = z.dekret_id JOIN wyciag_pozycja AS p ON p.id = z.pozycja_id "
            "WHERE d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL AND substr(p.data_waluty, 1, 7) = ?",
            (okres,),
        ).fetchall()
    )
    bez_dopasowania = frozenset(
        int(r[0])
        for r in conn.execute(
            "SELECT b.pozycja_id FROM wyciag_pozycja_bez_dopasowania AS b "
            "JOIN wyciag_pozycja AS p ON p.id = b.pozycja_id WHERE substr(p.data_waluty, 1, 7) = ?",
            (okres,),
        ).fetchall()
    )
    rozliczone = (
        frozenset(
            int(r[0])
            for r in conn.execute(
                "SELECT DISTINCT rr.wyciag_pozycja_id FROM rozliczenie_rozrachunku AS rr "
                "JOIN wyciag_pozycja AS p ON p.id = rr.wyciag_pozycja_id "
                "WHERE rr.wyciag_pozycja_id IS NOT NULL AND substr(p.data_waluty, 1, 7) = ?",
                (okres,),
            ).fetchall()
        )
        if handlowe
        else frozenset()
    )
    return _Zbiory(
        przydzialy=przydzialy,
        decyzje=decyzje,
        zaliczki=zaliczki,
        bez_dopasowania=bez_dopasowania,
        nierozliczone=frozenset(p.pozycja_id for p in uslugi_bank.nierozliczone_pozycje(conn, okres)),
        propozycje={p.pozycja_id: p for p in uslugi_bank.propozycje_wpisow(cfg, conn, okres=okres)},
        bez_daty_zlecenia=frozenset(z.pozycja_id for z in uslugi_bank.zaplaty_bez_daty_zlecenia(conn)),
        bez_znacznika_mpp=frozenset(z.pozycja_id for z in uslugi_bank.zaplaty_bez_znacznika_mpp(conn)),
        pary_bez_roznicy=frozenset()
        if handlowe
        else frozenset(p.pozycja_id for p in uslugi_bank.pary_bez_roznicy_kursowej(cfg, conn)),
        do_poprawy=frozenset() if handlowe else frozenset(w.pozycja_id for w in uslugi_bank.wiersze_roznic_do_poprawy(conn)),
        rozliczone=rozliczone,
    )


def _wiersz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    w: sqlite3.Row,
    waluta: str | None,
    z: _Zbiory,
    handlowe: bool,
) -> WierszPrzelewu:
    pozycja_id = int(w["id"])
    kwota = _dec(w["kwota"])
    opis = str(w["opis"] or "")
    kontrahent_faktury = ""

    if w["faktura_sprzedazy_id"] is not None or w["faktura_zakupu_id"] is not None or pozycja_id in z.przydzialy:
        stan: Stan = "przypisany"
        if pozycja_id in z.przydzialy:
            stan_tekst = "Rozdzielono na faktury: " + ", ".join(z.przydzialy[pozycja_id]) + "."
            kontrahent_faktury = _kontrahent_rozdzialu(conn, pozycja_id)
        elif w["faktura_sprzedazy_id"] is not None:
            numer, kontrahent_faktury = _faktura_sprzedazy(conn, int(w["faktura_sprzedazy_id"]))
            stan_tekst = f"Przypisano do faktury {numer}."
        else:
            numer, kontrahent_faktury = _faktura_zakupu(conn, int(w["faktura_zakupu_id"]))
            stan_tekst = f"Przypisano do faktury {numer}."
    elif pozycja_id in z.zaliczki:
        # Czynny ruch zaliczki idzie przed decyzją: księgowanie ruchu nie sprawdza decyzji, a cofnięcie odmawia.
        stan = "wpis"
        stan_tekst = "Zwrot albo dopłata zaliczki. Cofniesz to stornem dekretu."
    elif pozycja_id in z.decyzje:
        if z.decyzje[pozycja_id] == "zatwierdzona":
            stan = "wpis"
            stan_tekst = "Zatwierdzona propozycja wpisu."
        else:
            stan = "do_wyjasnienia"
            stan_tekst = "Odrzucono propozycję. Cofnij, żeby wskazać fakturę."
    elif pozycja_id in z.nierozliczone:
        stan = "do_wyjasnienia"
        stan_tekst = "Nie ma faktury ani decyzji. Wskaż fakturę albo oznacz przelew jako bez faktury."
    elif pozycja_id in z.bez_dopasowania:
        stan = "bez_faktury"
        stan_tekst = "Oznaczono jako bez faktury."
    else:
        raise BankError(f"Nie da się ustalić stanu przelewu nr {pozycja_id}.", kod="bank.stan_nieznany")

    propozycja = z.propozycje.get(pozycja_id) if pozycja_id in z.nierozliczone else None

    klucze: set[str] = set()
    if stan == "przypisany":
        klucze.add("cofnij")
        if handlowe:
            klucze.add("rozlicz_rozrachunek")
            if pozycja_id in z.rozliczone:
                klucze.add("cofnij_rozliczenie")
    elif stan == "wpis" and pozycja_id in z.decyzje:
        klucze.add("cofnij")
    elif stan == "do_wyjasnienia" and pozycja_id in z.decyzje:
        klucze.add("cofnij")
    elif stan == "do_wyjasnienia":
        klucze |= {"przypisz", "kilka_faktur", "bez_faktury"}
        if opis.strip():
            klucze.add("zapamietaj_tytul")
        if propozycja is not None:
            klucze |= {"przyjmij_wpis", "to_nie_to"}
        if handlowe:
            klucze.add("zwrot_zaliczki")
    elif stan == "bez_faktury":
        klucze.add("cofnij")
    if pozycja_id in z.bez_daty_zlecenia:
        klucze.add("data_zlecenia")
    if pozycja_id in z.bez_znacznika_mpp:
        klucze.add("znacznik_mpp")
    if pozycja_id in z.pary_bez_roznicy:
        klucze.add("uzupelnij_walute")
    if pozycja_id in z.do_poprawy:
        klucze.add("popraw_roznice")

    return WierszPrzelewu(
        pozycja_id=pozycja_id,
        data=_data_pl(str(w["data_waluty"])),
        okres=str(w["data_waluty"])[:7],
        kontrahent=str(w["kontrahent_nazwa"] or "") or kontrahent_faktury,
        opis=opis,
        kwota_tekst=_kwota_z_waluta(kwota, waluta),
        waluta=waluta,
        stan=stan,
        stan_tekst=stan_tekst,
        czynnosci=tuple(k for k in _KLUCZE_CZYNNOSCI if k in klucze),
        propozycja=propozycja,
        rodzaje_wplaty=_rodzaje_wplaty(cfg, propozycja),
    )


def pozycje_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> MiesiacBanku:
    """Wszystkie przelewy wyciągu w miesiącu `okres` (RRRR-MM) z ich stanem i czynnościami. Czysty odczyt."""
    _sprawdz_okres(okres)
    conn.row_factory = sqlite3.Row
    handlowe = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    wiersze_bazy = conn.execute(
        "SELECT id, data_waluty, kwota, opis, rachunek_wlasny, kontrahent_nazwa, faktura_sprzedazy_id, faktura_zakupu_id "
        "FROM wyciag_pozycja WHERE substr(data_waluty, 1, 7) = ? ORDER BY data_waluty, id",
        (okres,),
    ).fetchall()
    z = _zbiory_miesiaca(cfg, conn, okres, handlowe)
    waluty: dict[str, str | None] = {}
    wiersze: list[WierszPrzelewu] = []
    for w in wiersze_bazy:
        rachunek = str(w["rachunek_wlasny"])
        if rachunek not in waluty:
            waluty[rachunek] = bank_dopasowanie.waluta_wyciagu(conn, rachunek)
        wiersze.append(_wiersz(cfg, conn, w, waluty[rachunek], z, handlowe))
    liczniki = (
        ("wszystkie", len(wiersze)),
        ("do_wyjasnienia", sum(1 for w in wiersze if w.stan == "do_wyjasnienia")),
        ("przypisane", sum(1 for w in wiersze if w.stan == "przypisany")),
    )
    ostatnia = conn.execute("SELECT MAX(data_waluty) FROM wyciag_pozycja").fetchone()[0]
    return MiesiacBanku(
        okres=okres,
        wiersze=tuple(wiersze),
        liczniki=liczniki,
        wczytano_do=None if ostatnia is None else _data_pl(str(ostatnia)),
    )


def _rekord(
    *,
    typ: Literal["sprzedaz", "zakup"],
    faktura_id: int,
    numer: str,
    kontrahent: str,
    data_iso: str,
    reszta: Decimal | None,
    korekta: bool,
    waluta: str,
    waluta_rachunku: str,
    handlowe: bool,
    kwota: Decimal,
    opis: str,
) -> _Rekord:
    """`reszta` None = program nie umie policzyć, ile zostało (nie: zero). Zero i nadpłatę wywołujący odrzuca wcześniej."""
    wymaga_kwoty = waluta_rachunku == "PLN" and waluta != "PLN" and not handlowe
    if reszta is None:
        nieznana = True
        zgodna = False
        reszta_tekst = "nie wiadomo, ile zostało"
    else:
        nieznana = False
        zgodna = waluta == waluta_rachunku and _zaokr(reszta) == _zaokr(abs(kwota))
        tekst = _kwota_z_waluta(abs(reszta), waluta)
        reszta_tekst = f"{tekst} do zwrotu" if korekta else tekst
    kandydat = KandydatPrzelewu(
        typ=typ,
        faktura_id=faktura_id,
        numer=numer,
        kontrahent=kontrahent,
        data=_data_pl(data_iso) if data_iso else "",
        reszta_tekst=reszta_tekst,
        waluta=waluta,
        wymaga_kwoty_waluty=wymaga_kwoty,
        zgodna_kwota=zgodna,
        numer_w_tytule=_numer_w_opisie(numer, opis),
    )
    return _Rekord(kandydat=kandydat, data_iso=data_iso, nieznana=nieznana, w_walucie=waluta == waluta_rachunku)


def _kandydaci_sprzedazy(
    conn: sqlite3.Connection,
    znak: int,
    waluta_rachunku: str,
    fraza: str,
    handlowe: bool,
    kwota: Decimal,
    opis: str,
) -> list[_Rekord]:
    """Faktury sprzedaży, których brutto ma znak `znak` (wpływ: +1, korekta: -1). Rachunek w PLN bierze wszystkie
    waluty, inny rachunek tylko swoją walutę. Korekty w walucie obcej są tylko w księgach handlowych."""
    warunki = [f"status IN ({','.join('?' for _ in _STANY_FAKTURY_SPRZEDAZY)})", "CAST(brutto AS REAL) * ? > 0"]
    parametry: list[object] = [*_STANY_FAKTURY_SPRZEDAZY, znak]
    if waluta_rachunku != "PLN":
        warunki.append("waluta = ?")
        parametry.append(waluta_rachunku)
    wyniki: list[_Rekord] = []
    for f in conn.execute(
        f"SELECT * FROM faktura_sprzedazy WHERE {' AND '.join(warunki)} ORDER BY id", parametry
    ).fetchall():
        if not _pasuje_do_frazy(fraza, str(f["numer"]), str(f["nabywca_nazwa"] or "")):
            continue
        korekta = _dec(f["brutto"]) < 0
        waluta = str(f["waluta"] or "PLN")
        if korekta and waluta != "PLN" and not handlowe:
            continue
        reszta, uwaga = bank_rozrachunki.reszta_do_zaplaty(conn, f)
        if uwaga is not None:
            # Program nie wie, ile pokryła zapłata z innej waluty albo bez kwoty w walucie faktury. Brutto nie jest resztą.
            reszta = None
        elif reszta is None:
            continue  # zapłacona, skorygowana do zera albo nadpłacona: nic nie zostało
        elif reszta == 0:
            continue
        wyniki.append(
            _rekord(
                typ="sprzedaz",
                faktura_id=int(f["id"]),
                numer=str(f["numer"]),
                kontrahent=str(f["nabywca_nazwa"] or ""),
                data_iso=str(f["data_wystawienia"] or ""),
                reszta=None if reszta is None else abs(reszta),
                korekta=korekta,
                waluta=waluta,
                waluta_rachunku=waluta_rachunku,
                handlowe=handlowe,
                kwota=kwota,
                opis=opis,
            )
        )
    return wyniki


def _kandydaci_zakupu(
    conn: sqlite3.Connection,
    znak: int,
    waluta_rachunku: str,
    fraza: str,
    handlowe: bool,
    kwota: Decimal,
    opis: str,
) -> list[_Rekord]:
    """Faktury zakupu, których brutto ma znak `znak` (zapłata: +1, korekta: -1). Wycofane nie wchodzą."""
    warunki = ["anulowany_powod IS NULL", "CAST(brutto AS REAL) * ? > 0"]
    parametry: list[object] = [znak]
    if waluta_rachunku != "PLN":
        warunki.append("waluta = ?")
        parametry.append(waluta_rachunku)
    wyniki: list[_Rekord] = []
    for f in conn.execute(
        f"SELECT * FROM faktura_zakupu WHERE {' AND '.join(warunki)} ORDER BY id", parametry
    ).fetchall():
        korekta = _dec(f["brutto"]) < 0
        waluta = str(f["waluta"] or "PLN")
        if korekta and waluta != "PLN" and not handlowe:
            continue
        if not _pasuje_do_frazy(fraza, str(f["numer_faktury"] or ""), str(f["sprzedawca_nazwa"] or "")):
            continue
        faktura_id = int(f["id"])
        # Ta sama kwota co w przypisaniu (`rejestr_vat.kwota_wiersza_zakupu`): dla RR po korekcie przed zapłatą to
        # kwota po korekcie, a nie z wystawienia.
        brutto = abs(rv_model.kwota_wiersza_zakupu(conn, faktura_id))
        saldo = bank_rozrachunki.saldo_zakupu_do_zaplaty(conn, faktura_id, brutto, waluta).saldo
        if saldo is not None and saldo <= 0:
            continue  # zapłacona w całości albo nadpłacona
        wyniki.append(
            _rekord(
                typ="zakup",
                faktura_id=faktura_id,
                numer=str(f["numer_faktury"] or f"id {faktura_id}"),
                kontrahent=str(f["sprzedawca_nazwa"] or ""),
                data_iso=str(f["data_wystawienia"] or ""),
                reszta=saldo,
                korekta=korekta,
                waluta=waluta,
                waluta_rachunku=waluta_rachunku,
                handlowe=handlowe,
                kwota=kwota,
                opis=opis,
            )
        )
    return wyniki


def kandydaci_pozycji(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, szukaj: str = ""
) -> tuple[KandydatPrzelewu, ...]:
    """Faktury, do których można przypisać przelew: wpływ do faktur sprzedaży (i korekt zakupu), wypływ do faktur
    zakupu (i korekt sprzedaży). Kolejność: znana reszta przed nieznaną, numer w tytule, zgodna kwota, waluta rachunku,
    data malejąco, id. Czysty odczyt; kwoty decyduje człowiek."""
    conn.row_factory = sqlite3.Row
    pozycja = conn.execute(
        "SELECT id, data_waluty, kwota, opis, rachunek_wlasny FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    if pozycja is None:
        raise BankError(f"Brak pozycji wyciągu o numerze {pozycja_id}.", kod="bank.nieznana_pozycja_wyciagu")
    kwota = _dec(pozycja["kwota"])
    waluta_rachunku = bank_dopasowanie.waluta_wyciagu(conn, str(pozycja["rachunek_wlasny"]))
    if kwota == 0 or waluta_rachunku is None:
        return ()
    handlowe = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    opis = str(pozycja["opis"] or "")
    fraza = szukaj.strip()
    znak_wplywu = 1 if kwota > 0 else -1
    rekordy = [
        *_kandydaci_sprzedazy(conn, znak_wplywu, waluta_rachunku, fraza, handlowe, kwota, opis),
        *_kandydaci_zakupu(conn, -znak_wplywu, waluta_rachunku, fraza, handlowe, kwota, opis),
    ]
    # Sortowanie stabilne od ostatniego klucza do pierwszego: id, potem data malejąco, potem reguły kolejności.
    rekordy.sort(key=lambda r: r.kandydat.faktura_id)
    rekordy.sort(key=lambda r: r.data_iso, reverse=True)
    rekordy.sort(key=lambda r: (r.nieznana, not r.kandydat.numer_w_tytule, not r.kandydat.zgodna_kwota, not r.w_walucie))
    return tuple(r.kandydat for r in rekordy[:_LIMIT_KANDYDATOW])


def cofnij_pozycje(cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst) -> str:
    """Cofa to, co zrobiono z przelewem: rozdział zakupu, przypisanie, decyzję o propozycji albo brak dopasowania.
    Zwraca tekst dla człowieka; ostrzeżenia eksportu (plik nie powstał) dokleja po spacji."""
    conn.row_factory = sqlite3.Row
    pozycja = conn.execute(
        "SELECT faktura_sprzedazy_id, faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    if pozycja is None:
        raise BankError(f"Brak pozycji wyciągu o numerze {pozycja_id}.", kod="bank.nieznana_pozycja_wyciagu")
    ostrzezenia: list[str] = []
    zdanie: str | None = None
    if _ma_wiersz(conn, "SELECT 1 FROM wyciag_pozycja_przypisanie_zakup WHERE pozycja_id = ? LIMIT 1", pozycja_id):
        ostrzezenia = uslugi_bank.cofnij_rozdzial_zakupu(cfg, conn, pozycja_id, kontekst=kontekst).ostrzezenia
    elif (
        pozycja["faktura_sprzedazy_id"] is not None
        or pozycja["faktura_zakupu_id"] is not None
        or _ma_wiersz(conn, "SELECT 1 FROM wyciag_pozycja_przypisanie WHERE pozycja_id = ? LIMIT 1", pozycja_id)
    ):
        ostrzezenia = uslugi_bank.cofnij_przypisanie(cfg, conn, pozycja_id, kontekst=kontekst).ostrzezenia
    elif _ma_wiersz(conn, "SELECT 1 FROM bank_propozycja_decyzja WHERE pozycja_id = ? LIMIT 1", pozycja_id):
        zdanie = uslugi_bank.cofnij_decyzje_propozycji(cfg, conn, pozycja_id, kontekst=kontekst)
    elif _ma_wiersz(
        conn,
        "SELECT 1 FROM zaliczka_ruch_wyciagu AS z JOIN dekret AS d ON d.id = z.dekret_id "
        "WHERE z.pozycja_id = ? AND d.status = 'zatwierdzony' AND d.storno_do_dekretu_id IS NULL LIMIT 1",
        pozycja_id,
    ):
        raise BankError(
            "Ten przelew jest zaksięgowany jako ruch zaliczki. Najpierw wystornuj ten zapis w księgach.",
            kod="bank.cofniecie_zaliczki",
        )
    elif _ma_wiersz(conn, "SELECT 1 FROM wyciag_pozycja_bez_dopasowania WHERE pozycja_id = ? LIMIT 1", pozycja_id):
        uslugi_bank.cofnij_brak_dopasowania(conn, pozycja_id, kontekst=kontekst)
    else:
        raise BankError("Ten przelew nie ma czego cofnąć.", kod="bank.nie_ma_czego_cofnac")
    dopiski = [*ostrzezenia, *([zdanie] if zdanie else [])]
    return " ".join(["Cofnięto. Przelew wrócił do wyjaśnienia.", *dopiski])
