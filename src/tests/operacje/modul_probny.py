"""Moduł próbny wspólnego testu wejść (FB-7).

Moduł nie należy do programu. Ma jedną tabelę testową `probna`, usługi na niej, dwanaście operacji z kontraktu FB,
ekran ręczny i przykłady z wynikiem albo odmową. Test wejść wykonuje każdy przykład przez CLI, stronę, zdalnie
i zadanie w tle.

Usługi z potwierdzeniem wołają `silnik.potwierdzenie.sprawdz`. Operacje SIEC dostają `PortyProbne`, bo `Porty`
w programie nie ma jeszcze pól sieciowych.
"""

from __future__ import annotations

import hashlib
import types
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Nazwy,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WieleDokumentow,
    WynikKarta,
    WynikLista,
)
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.dziennik import zapisz
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.strona.ekrany import Ekran, StanEkranu, WidokEkranu
from eliczydlo.strona.operacje import EkranOperacji, formularz_operacji
from tests.atrapy.porty import AtrapaKopiiZdalnej
from tests.operacje.przyklad import PrzykladOperacji

# Numery IBAN z poprawną sumą kontrolną, wszystkie fikcyjne
IBAN_A = "PL04123456789012345678901234"
IBAN_B = "PL44223456789012345678901234"
IBAN_C = "PL84323456789012345678901234"
IBAN_BLEDNY = "PL00123456789012345678901234"
TRESC_WYCIAGU = b"data;kwota\n2026-12-01;100,00\n"
ID_PRZYKLADU = "0123456789abcdef0123456789abcdef"

# Jedna tabela testowa dla wszystkich usług modułu. Rodzaj wiersza mówi, jakie pola są w użyciu.
SCHEMAT = """
CREATE TABLE probna (
    id INTEGER PRIMARY KEY,
    rodzaj TEXT NOT NULL,
    nazwa TEXT NOT NULL DEFAULT '',
    czyj TEXT NOT NULL DEFAULT '',
    iban TEXT NOT NULL DEFAULT '',
    bank TEXT,
    waluta TEXT NOT NULL DEFAULT '',
    domyslny INTEGER NOT NULL DEFAULT 0,
    okres TEXT NOT NULL DEFAULT '',
    kwota TEXT NOT NULL DEFAULT '',
    klucz TEXT NOT NULL DEFAULT '',
    stan TEXT NOT NULL DEFAULT ''
);
"""

_WSTAWIANIE = (
    "INSERT INTO probna (rodzaj, nazwa, czyj, iban, bank, waluta, domyslny, okres, kwota, klucz, stan) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


class Wlasciciel(Enum):
    WLASNY = auto()
    KONTRAHENT = auto()


class StawkaZakupu(Enum):
    PODSTAWOWA = auto()
    ZERO = auto()


class Odliczenie(Enum):
    PELNE = auto()
    BRAK = auto()


CZYJE: Nazwy = ((Wlasciciel.WLASNY, "Własny"), (Wlasciciel.KONTRAHENT, "Kontrahenta"))
STAWKI: Nazwy = ((StawkaZakupu.PODSTAWOWA, "23 %"), (StawkaZakupu.ZERO, "0 %"))
ODLICZENIE: Nazwy = ((Odliczenie.PELNE, "Pełne"), (Odliczenie.BRAK, "Brak"))


@dataclass(frozen=True, slots=True)
class _Wiersz:
    rodzaj: str
    nazwa: str = ""
    czyj: str = ""
    iban: str = ""
    bank: str | None = None
    waluta: str = ""
    domyslny: bool = False
    okres: str = ""
    kwota: str = ""
    klucz: str = ""
    stan: str = ""


@dataclass(frozen=True, slots=True)
class PortyProbne(Porty):
    # Odpowiedź urzędu i KSeF na klucz wysyłki: "przyjeta", "odrzucona" albo "brak" (bez odpowiedzi)
    urzad: Callable[[str], str]
    ksef: Callable[[str], str]


def porty_domyslne() -> Porty:
    return PortyProbne(kopia_zdalna=AtrapaKopiiZdalnej(), urzad=_zawsze("przyjeta"), ksef=_zawsze("przyjeta"))


def _zawsze(odpowiedz: str) -> Callable[[str], str]:
    return lambda _klucz: odpowiedz


def _porty(k: Kontekst) -> PortyProbne:
    port = k.porty
    if not isinstance(port, PortyProbne):
        raise ValueError("Moduł próbny wymaga PortyProbne, a inny port to błąd programu")
    return port


def _id_polecenia(k: Kontekst) -> str:
    if k.id_polecenia is None:
        raise ValueError("Operacja bez id_polecenia to błąd programu")
    return k.id_polecenia


def _okres_tekst(okres: Okres) -> str:
    return f"{okres.od:%Y-%m}"


def _dopisz(k: Kontekst, operacja: str, w: _Wiersz) -> None:
    kursor = k.conn.execute(
        _WSTAWIANIE,
        (w.rodzaj, w.nazwa, w.czyj, w.iban, w.bank, w.waluta, int(w.domyslny), w.okres, w.kwota, w.klucz, w.stan),
    )
    wiersz_id = kursor.lastrowid
    if wiersz_id is None:
        raise ValueError("Wiersz bez numeru po wstawieniu to błąd programu")
    zapisz(k, operacja, "probna", wiersz_id, None, w)


def _ustaw_stan(k: Kontekst, operacja: str, wiersz_id: int, stan: str) -> None:
    k.conn.execute("UPDATE probna SET stan = ? WHERE id = ?", (stan, wiersz_id))
    zapisz(k, operacja, "probna", wiersz_id, None, stan)


def _id_wiersza_wysylki(k: Kontekst, rodzaj: str, klucz: str) -> int:
    wiersz = k.conn.execute("SELECT id FROM probna WHERE rodzaj = ? AND klucz = ?", (rodzaj, klucz)).fetchone()
    if wiersz is None:
        raise ValueError(f"Brak wiersza wysyłki {rodzaj} dla klucza {klucz} to błąd programu")
    return int(wiersz[0])


def _iban_poprawny(iban: str) -> bool:
    if not iban.isalnum() or len(iban) < 5:
        return False
    przesuniety = iban[4:] + iban[:4]
    return int("".join(str(int(znak, 36)) for znak in przesuniety)) % 97 == 1


def _wstaw_przykladowy(k: Kontekst, w: _Wiersz) -> None:
    # Przykłady wstawiają stan wprost, bez dziennika, bo dziennik dotyczy zapisów operacji
    k.conn.execute(
        _WSTAWIANIE,
        (w.rodzaj, w.nazwa, w.czyj, w.iban, w.bank, w.waluta, int(w.domyslny), w.okres, w.kwota, w.klucz, w.stan),
    )
    k.conn.commit()


# --- Rachunki bankowe: bank.rachunki, bank.rachunek_dodaj, bank.rachunek_domyslny ---


@dataclass(frozen=True, slots=True)
class PokazRachunki:
    czyje: Wlasciciel | None = None


@dataclass(frozen=True, slots=True)
class Rachunek:
    id: int
    nazwa: str
    czyj: Wlasciciel
    iban: str
    waluta: str
    domyslny: bool
    bank: str | None


@dataclass(frozen=True, slots=True)
class WynikRachunki:
    wiersze: tuple[Rachunek, ...]
    uwagi: tuple[str, ...]


def _czytaj_rachunek(wiersz: tuple[int, str, str, str, str, int, str | None]) -> Rachunek:
    id_, nazwa, czyj, iban, waluta, domyslny, bank = wiersz
    return Rachunek(
        id=id_,
        nazwa=nazwa,
        czyj=Wlasciciel[czyj],
        iban=iban,
        waluta=waluta,
        domyslny=bool(domyslny),
        bank=bank,
    )


def _rachunek(k: Kontekst, rachunek_id: int) -> Rachunek:
    wiersz = k.conn.execute(
        "SELECT id, nazwa, czyj, iban, waluta, domyslny, bank FROM probna WHERE rodzaj = 'rachunek' AND id = ?",
        (rachunek_id,),
    ).fetchone()
    if wiersz is None:
        raise KeyError(rachunek_id)
    return _czytaj_rachunek(wiersz)


def _rachunki(k: Kontekst, d: PokazRachunki) -> WynikRachunki:
    czyj = None if d.czyje is None else d.czyje.name
    wiersze = k.conn.execute(
        "SELECT id, nazwa, czyj, iban, waluta, domyslny, bank FROM probna "
        "WHERE rodzaj = 'rachunek' AND (? IS NULL OR czyj = ?) ORDER BY id",
        (czyj, czyj),
    ).fetchall()
    return WynikRachunki(wiersze=tuple(_czytaj_rachunek(w) for w in wiersze), uwagi=())


def _powod_nie_domyslny(rachunek: Rachunek) -> str:
    return "Ten rachunek już jest domyślny." if rachunek.domyslny else ""


RACHUNKI = Operacja(
    klucz="bank.rachunki",
    nazwa="Rachunki bankowe",
    skutek=Skutek.ODCZYT,
    opis="Rachunki własne i kontrahentów.",
    polecenie=PokazRachunki,
    wykonaj=_rachunki,
    menu=Menu("Bank", 20),
    pola=(PoleWejscia("czyje", "Czyje rachunki", nazwy=CZYJE),),
    wynik=WynikLista(
        kolumny=(
            KolumnaWyniku("nazwa", "Właściciel"),
            KolumnaWyniku("czyj", "Czyj", nazwy=CZYJE),
            KolumnaWyniku("iban", "IBAN"),
            KolumnaWyniku("waluta", "Waluta"),
            KolumnaWyniku("domyslny", "Domyślny"),
        ),
        pusto="Nie ma jeszcze rachunków. Dodaj własny, żeby wystawiać faktury.",
        dodaj="bank.rachunek_dodaj",
        panel=(KolumnaWyniku("bank", "Bank"),),
        czynnosci=(
            CzynnoscWiersza("bank.rachunek_domyslny", (("rachunek_id", "id"),), _powod_nie_domyslny),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class DodajRachunek:
    nazwa: str
    iban: str
    bank: str | None
    waluta: str
    domyslny: bool


@dataclass(frozen=True, slots=True)
class PodgladRachunku:
    skutki: tuple[str, ...]
    iban: str
    waluta: str
    domyslny: bool


@dataclass(frozen=True, slots=True)
class WynikRachunku:
    iban: str


def _podglad_dodaj(d: DodajRachunek) -> PodgladRachunku:
    if not _iban_poprawny(d.iban):
        raise Odmowa(
            kod="bank.iban_suma",
            komunikat="Suma kontrolna IBAN się nie zgadza.",
            co_dalej="Popraw numer rachunku.",
            pole="iban",
        )
    return PodgladRachunku(
        skutki=("Dopisanie rachunku do kartoteki",), iban=d.iban, waluta=d.waluta, domyslny=d.domyslny
    )


def _dodaj_rachunek(k: Kontekst, d: DodajRachunek) -> WynikRachunku:
    podglad = _podglad_dodaj(d)
    potwierdzenie.sprawdz(k, podglad)
    with transakcja(k.conn):
        if d.domyslny:
            k.conn.execute("UPDATE probna SET domyslny = 0 WHERE rodzaj = 'rachunek'")
        _dopisz(
            k,
            "bank.rachunek_dodaj",
            _Wiersz(
                rodzaj="rachunek",
                nazwa=d.nazwa,
                czyj=Wlasciciel.WLASNY.name,
                iban=d.iban,
                bank=d.bank,
                waluta=d.waluta,
                domyslny=d.domyslny,
            ),
        )
    return WynikRachunku(iban=d.iban)


RACHUNEK_DODAJ = Operacja(
    klucz="bank.rachunek_dodaj",
    nazwa="Dodaj rachunek",
    skutek=Skutek.ZAPIS,
    opis="Dopisuje własny rachunek do kartoteki.",
    polecenie=DodajRachunek,
    wykonaj=_dodaj_rachunek,
    pola=(
        PoleWejscia("nazwa", "Nazwa właściciela"),
        PoleWejscia("iban", "IBAN", "Program sprawdza sumę kontrolną."),
        PoleWejscia("bank", "Nazwa banku"),
        PoleWejscia("waluta", "Waluta", "Kod, na przykład PLN albo EUR."),
        PoleWejscia("domyslny", "Drukować na fakturach jako domyślny?"),
    ),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda _k, d: _podglad_dodaj(d),
        przycisk="Dodaj rachunek",
        pytanie=lambda _p: "Dodać ten rachunek?",
        dane=(
            KolumnaWyniku("iban", "IBAN"),
            KolumnaWyniku("waluta", "Waluta"),
            KolumnaWyniku("domyslny", "Domyślny na fakturach"),
        ),
    ),
    wynik=WynikKarta(lambda w: f"Dodano rachunek {w.iban}."),
    cofniecie="Na liście rachunków możesz ustawić inny rachunek jako domyślny.",
)


@dataclass(frozen=True, slots=True)
class RachunekDomyslny:
    rachunek_id: int


@dataclass(frozen=True, slots=True)
class PodgladDomyslnego:
    skutki: tuple[str, ...]
    iban: str


def _podglad_domyslny(k: Kontekst, d: RachunekDomyslny) -> PodgladDomyslnego:
    rachunek = _rachunek(k, d.rachunek_id)
    if rachunek.domyslny:
        raise Odmowa(
            kod="bank.juz_domyslny",
            komunikat="Ten rachunek już jest domyślny.",
            co_dalej="Wybierz inny rachunek.",
            pole="rachunek_id",
        )
    return PodgladDomyslnego(skutki=("Zmiana rachunku domyślnego na fakturach",), iban=rachunek.iban)


def _ustaw_domyslny(k: Kontekst, d: RachunekDomyslny) -> WynikRachunku:
    podglad = _podglad_domyslny(k, d)
    potwierdzenie.sprawdz(k, podglad)
    with transakcja(k.conn):
        k.conn.execute("UPDATE probna SET domyslny = 0 WHERE rodzaj = 'rachunek'")
        k.conn.execute("UPDATE probna SET domyslny = 1 WHERE rodzaj = 'rachunek' AND id = ?", (d.rachunek_id,))
        _ustaw_stan(k, "bank.rachunek_domyslny", d.rachunek_id, "domyslny")
    return WynikRachunku(iban=podglad.iban)


RACHUNEK_DOMYSLNY = Operacja(
    klucz="bank.rachunek_domyslny",
    nazwa="Ustaw rachunek domyślny",
    skutek=Skutek.ZAPIS,
    opis="Zmienia rachunek drukowany na fakturach.",
    polecenie=RachunekDomyslny,
    wykonaj=_ustaw_domyslny,
    pola=(PoleWejscia("rachunek_id", "Rachunek"),),
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_domyslny,
        przycisk="Ustaw domyślny",
        pytanie=lambda _p: "Ustawić ten rachunek jako domyślny?",
        dane=(KolumnaWyniku("iban", "IBAN"),),
    ),
    wynik=WynikKarta(lambda w: f"Domyślny rachunek: {w.iban}."),
    cofniecie="Poprzedni domyślny ustawisz tą samą czynnością.",
)


# --- VAT: vat.jpk_wyslij, vat.jpk_sprawdz_stan, vat.jpk_zamknij_probe ---


@dataclass(frozen=True, slots=True)
class WynikWysylkiJpk:
    przyjeta: bool
    numer: str
    odmowa: OpisOdmowy | None
    zdanie: str


def _odrzucenie_jpk() -> OpisOdmowy:
    return OpisOdmowy(
        kod="vat.jpk_odrzucony",
        komunikat="Urząd odrzucił plik JPK_V7M.",
        co_dalej="Popraw deklarację korektą.",
        pole=None,
        przepisy=(),
    )


def _wynik_jpk(odpowiedz: str, klucz: str) -> WynikWysylkiJpk:
    if odpowiedz == "przyjeta":
        return WynikWysylkiJpk(
            przyjeta=True, numer=f"REF-{klucz[:8]}", odmowa=None, zdanie="Plik przyjęty przez urząd."
        )
    if odpowiedz == "odrzucona":
        opis = _odrzucenie_jpk()
        return WynikWysylkiJpk(przyjeta=False, numer="", odmowa=opis, zdanie=opis.komunikat)
    return WynikWysylkiJpk(
        przyjeta=False, numer="", odmowa=None, zdanie="Brak odpowiedzi urzędu. Sprawdź stan wysyłki."
    )


def stan_jpk(w: WynikWysylkiJpk) -> StanWykonania | OpisOdmowy:
    return w.odmowa or (StanWykonania.WYKONANE if w.przyjeta else StanWykonania.NIEPEWNE)


@dataclass(frozen=True, slots=True)
class WyslijJpk:
    okres: Okres


@dataclass(frozen=True, slots=True)
class PodgladJpk:
    skutki: tuple[str, ...]
    okres: str
    sha256: str


def _podglad_jpk(d: WyslijJpk) -> PodgladJpk:
    okres = _okres_tekst(d.okres)
    skrot = hashlib.sha256(f"JPK_V7M {okres}".encode("utf-8")).hexdigest()
    return PodgladJpk(skutki=("Wysyłka pliku do urzędu, bez cofnięcia",), okres=okres, sha256=skrot)


def _wyslij_jpk(k: Kontekst, d: WyslijJpk) -> WynikWysylkiJpk:
    podglad = _podglad_jpk(d)
    potwierdzenie.sprawdz(k, podglad)
    id_ = _id_polecenia(k)
    with transakcja(k.conn):
        # Zamiar zapisany przed wysyłką, żeby brak odpowiedzi został widoczny jako niepewny
        _dopisz(
            k,
            "vat.jpk_wyslij",
            _Wiersz(rodzaj="wysylka", nazwa="JPK_V7M", okres=podglad.okres, klucz=id_, stan="zamiar"),
        )
    odpowiedz = _porty(k).urzad(id_)
    if odpowiedz in ("przyjeta", "odrzucona"):
        with transakcja(k.conn):
            _ustaw_stan(k, "vat.jpk_wyslij", _id_wiersza_wysylki(k, "wysylka", id_), odpowiedz)
    return _wynik_jpk(odpowiedz, id_)


@dataclass(frozen=True, slots=True)
class SprawdzStanJpk:
    okres: Okres


def _sprawdz_stan_jpk(k: Kontekst, d: SprawdzStanJpk) -> WynikWysylkiJpk:
    okres = _okres_tekst(d.okres)
    wiersz = k.conn.execute(
        "SELECT klucz FROM probna WHERE rodzaj = 'wysylka' AND okres = ? ORDER BY id DESC LIMIT 1", (okres,)
    ).fetchone()
    if wiersz is None:
        raise Odmowa(
            kod="vat.brak_wysylki",
            komunikat=f"Za {okres} nie wysłano pliku JPK_V7M.",
            co_dalej="Najpierw wyślij plik za ten miesiąc.",
            pole="okres",
        )
    klucz = str(wiersz[0])
    return _wynik_jpk(_porty(k).urzad(klucz), klucz)


@dataclass(frozen=True, slots=True)
class ZamknijProbe:
    okres: Okres
    przyjeta: bool
    # Puste pole numeru nie jest brakiem pola: odmawia podgląd, bo wymaga go dopiero przyjęta próba (FB, `X | None`)
    numer: str | None


@dataclass(frozen=True, slots=True)
class PodgladZamkniecia:
    skutki: tuple[str, ...]
    okres: str
    przyjeta: bool
    numer: str


@dataclass(frozen=True, slots=True)
class WynikZamkniecia:
    zdanie: str
    przyjeta: bool


def _podglad_zamkniecia(d: ZamknijProbe) -> PodgladZamkniecia:
    numer = d.numer or ""
    if d.przyjeta and not numer.strip():
        raise Odmowa(
            kod="vat.brak_numeru",
            komunikat="Przyjęty plik ma numer referencyjny z potwierdzenia urzędu.",
            co_dalej="Wpisz numer referencyjny.",
            pole="numer",
        )
    return PodgladZamkniecia(
        skutki=("Zapis wyniku próby wysyłki",),
        okres=_okres_tekst(d.okres),
        przyjeta=d.przyjeta,
        numer=numer,
    )


def _zamknij_probe(k: Kontekst, d: ZamknijProbe) -> WynikZamkniecia:
    podglad = _podglad_zamkniecia(d)
    potwierdzenie.sprawdz(k, podglad)
    with transakcja(k.conn):
        _dopisz(
            k,
            "vat.jpk_zamknij_probe",
            _Wiersz(
                rodzaj="zamkniecie",
                okres=podglad.okres,
                klucz=podglad.numer,
                stan="przyjeta" if podglad.przyjeta else "odrzucona",
            ),
        )
    return WynikZamkniecia(zdanie=f"Zapisano wynik próby za {podglad.okres}.", przyjeta=podglad.przyjeta)


def _stan_zamkniecia(w: WynikZamkniecia) -> StanWykonania | OpisOdmowy:
    if w.przyjeta:
        return StanWykonania.WYKONANE
    return OpisOdmowy(
        kod="vat.proba_odrzucona",
        komunikat="Próba została zamknięta jako odrzucona.",
        co_dalej="Wyślij plik ponownie.",
        pole=None,
        przepisy=(),
    )


WYSLIJ_JPK = Operacja(
    klucz="vat.jpk_wyslij",
    nazwa="Wyślij JPK_V7M",
    skutek=Skutek.SIEC,
    opis="Wysyła zapisany plik JPK_V7M, czyli plik VAT do urzędu.",
    polecenie=WyslijJpk,
    wykonaj=_wyslij_jpk,
    menu=Menu("VAT i JPK", 30),
    pola=(PoleWejscia("okres", "Miesiąc"),),
    dzien=lambda d: d.okres.do,
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda _k, d: _podglad_jpk(d),
        przycisk="Wyślij JPK_V7M do urzędu",
        pytanie=lambda p: f"Wysłać JPK_V7M za {p.okres}?",
        dane=(KolumnaWyniku("okres", "Miesiąc"), KolumnaWyniku("sha256", "Skrót pliku")),
    ),
    stan_wyniku=stan_jpk,
    odczytaj_wynik=lambda k, id_: _odczytaj_jpk(k, id_),
    po_niepewnym=("vat.jpk_sprawdz_stan", "vat.jpk_zamknij_probe"),
    wynik=WynikKarta(lambda w: w.zdanie, (KolumnaWyniku("numer", "Numer referencyjny"),)),
    cofniecie="Wysłanego pliku nie da się cofnąć. Błąd poprawia korekta.",
)


def _odczytaj_jpk(k: Kontekst, id_polecenia: str) -> WynikWysylkiJpk | None:
    wiersz = k.conn.execute(
        "SELECT stan FROM probna WHERE rodzaj = 'wysylka' AND klucz = ?", (id_polecenia,)
    ).fetchone()
    if wiersz is None:
        return None
    return _wynik_jpk(str(wiersz[0]) if str(wiersz[0]) in ("przyjeta", "odrzucona") else "brak", id_polecenia)


SPRAWDZ_STAN_JPK = Operacja(
    klucz="vat.jpk_sprawdz_stan",
    nazwa="Sprawdź stan wysyłki JPK",
    skutek=Skutek.SIEC,
    opis="Pyta urząd o stan ostatniej wysyłki JPK za miesiąc. Nic nie zapisuje.",
    polecenie=SprawdzStanJpk,
    wykonaj=_sprawdz_stan_jpk,
    pola=(PoleWejscia("okres", "Miesiąc"),),
    stan_wyniku=stan_jpk,
    wynik=WynikKarta(lambda w: w.zdanie, (KolumnaWyniku("numer", "Numer referencyjny"),)),
    cofniecie="Sprawdzenie nic nie zmienia.",
)

ZAMKNIJ_PROBE = Operacja(
    klucz="vat.jpk_zamknij_probe",
    nazwa="Zamknij próbę wysyłki JPK",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje ręcznie wynik próby wysyłki, gdy urząd nie odpowiedział.",
    polecenie=ZamknijProbe,
    wykonaj=_zamknij_probe,
    pola=(
        PoleWejscia("okres", "Miesiąc"),
        PoleWejscia("przyjeta", "Przyjęta przez urząd?"),
        PoleWejscia("numer", "Numer referencyjny", nieobowiazkowe=True),
    ),
    potwierdzenie=KrokPotwierdzenia(
        podglad=lambda _k, d: _podglad_zamkniecia(d),
        przycisk="Zapisz wynik próby",
        pytanie=lambda p: f"Zapisać wynik próby za {p.okres}?",
        dane=(KolumnaWyniku("okres", "Miesiąc"), KolumnaWyniku("przyjeta", "Przyjęta")),
    ),
    stan_wyniku=_stan_zamkniecia,
    wynik=WynikKarta(lambda w: w.zdanie),
    cofniecie="Zapisanego wyniku próby nie cofa się. Wyślij plik ponownie, jeśli trzeba.",
)


# --- Faktury: faktury.sprzedaz, faktury.ksef_wyslij, faktury.ksef_sprawdz_stan ---


@dataclass(frozen=True, slots=True)
class PokazSprzedaz:
    okres: Okres


@dataclass(frozen=True, slots=True)
class Faktura:
    id: int
    numer: str
    brutto: Decimal
    ksef: str


@dataclass(frozen=True, slots=True)
class ListaSprzedazy:
    wiersze: tuple[Faktura, ...]
    uwagi: tuple[str, ...]


def _powod_ksef(faktura: Faktura) -> str:
    return "" if faktura.ksef == "brak" else "Ta faktura jest już w KSeF."


def _sprzedaz(k: Kontekst, d: PokazSprzedaz) -> ListaSprzedazy:
    wiersze = k.conn.execute(
        "SELECT id, nazwa, kwota, stan FROM probna WHERE rodzaj = 'faktura' AND okres = ? ORDER BY id",
        (_okres_tekst(d.okres),),
    ).fetchall()
    faktury = tuple(Faktura(id=int(w[0]), numer=str(w[1]), brutto=Decimal(str(w[2])), ksef=str(w[3])) for w in wiersze)
    return ListaSprzedazy(wiersze=faktury, uwagi=())


SPRZEDAZ = Operacja(
    klucz="faktury.sprzedaz",
    nazwa="Faktury sprzedaży",
    skutek=Skutek.ODCZYT,
    opis="Faktury sprzedaży za miesiąc ze stanem wysyłki do KSeF.",
    polecenie=PokazSprzedaz,
    wykonaj=_sprzedaz,
    menu=Menu("Sprzedaż", 10),
    pola=(PoleWejscia("okres", "Miesiąc"),),
    wynik=WynikLista(
        kolumny=(
            KolumnaWyniku("numer", "Numer"),
            KolumnaWyniku("brutto", "Brutto"),
            KolumnaWyniku("ksef", "KSeF"),
        ),
        pusto="Brak faktur za ten miesiąc.",
        czynnosci=(CzynnoscWiersza("faktury.ksef_wyslij", (("faktura_id", "id"),), _powod_ksef),),
    ),
)


@dataclass(frozen=True, slots=True)
class WyslijKsef:
    faktura_id: int


@dataclass(frozen=True, slots=True)
class PodgladKsef:
    skutki: tuple[str, ...]
    numer: str
    brutto: Decimal


@dataclass(frozen=True, slots=True)
class WynikKsef:
    numer: str
    przyjeta: bool
    odmowa: OpisOdmowy | None
    zdanie: str


def _faktura(k: Kontekst, faktura_id: int) -> Faktura:
    wiersz = k.conn.execute(
        "SELECT id, nazwa, kwota, stan FROM probna WHERE rodzaj = 'faktura' AND id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise KeyError(faktura_id)
    return Faktura(id=int(wiersz[0]), numer=str(wiersz[1]), brutto=Decimal(str(wiersz[2])), ksef=str(wiersz[3]))


def _podglad_ksef(k: Kontekst, d: WyslijKsef) -> PodgladKsef:
    faktura = _faktura(k, d.faktura_id)
    if faktura.ksef == "przyjeta":
        raise Odmowa(
            kod="faktury.juz_w_ksef",
            komunikat="Ta faktura jest już w KSeF.",
            co_dalej="Wybierz fakturę, której nie wysłano.",
            pole="faktura_id",
        )
    return PodgladKsef(skutki=("Wysyłka faktury do KSeF",), numer=faktura.numer, brutto=faktura.brutto)


def _wynik_ksef(odpowiedz: str, klucz: str, numer: str) -> WynikKsef:
    if odpowiedz == "przyjeta":
        return WynikKsef(numer=numer, przyjeta=True, odmowa=None, zdanie=f"Faktura {numer} przyjęta przez KSeF.")
    if odpowiedz == "odrzucona":
        opis = OpisOdmowy(
            kod="faktury.ksef_odrzucona",
            komunikat="KSeF odrzucił fakturę.",
            co_dalej="Popraw fakturę i wyślij ją ponownie.",
            pole=None,
            przepisy=(),
        )
        return WynikKsef(numer=numer, przyjeta=False, odmowa=opis, zdanie=opis.komunikat)
    return WynikKsef(numer=numer, przyjeta=False, odmowa=None, zdanie="Brak odpowiedzi KSeF. Sprawdź stan.")


def stan_ksef(w: WynikKsef) -> StanWykonania | OpisOdmowy:
    return w.odmowa or (StanWykonania.WYKONANE if w.przyjeta else StanWykonania.NIEPEWNE)


def _wyslij_ksef(k: Kontekst, d: WyslijKsef) -> WynikKsef:
    podglad = _podglad_ksef(k, d)
    potwierdzenie.sprawdz(k, podglad)
    id_ = _id_polecenia(k)
    with transakcja(k.conn):
        _dopisz(
            k,
            "faktury.ksef_wyslij",
            _Wiersz(rodzaj="wysylka_ksef", nazwa=podglad.numer, klucz=id_, stan="zamiar"),
        )
    odpowiedz = _porty(k).ksef(id_)
    if odpowiedz in ("przyjeta", "odrzucona"):
        with transakcja(k.conn):
            _ustaw_stan(k, "faktury.ksef_wyslij", _id_wiersza_wysylki(k, "wysylka_ksef", id_), odpowiedz)
            if odpowiedz == "przyjeta":
                k.conn.execute("UPDATE probna SET stan = 'przyjeta' WHERE rodzaj = 'faktura' AND id = ?", (d.faktura_id,))
    return _wynik_ksef(odpowiedz, id_, podglad.numer)


def _odczytaj_ksef(k: Kontekst, id_polecenia: str) -> WynikKsef | None:
    wiersz = k.conn.execute(
        "SELECT nazwa, stan FROM probna WHERE rodzaj = 'wysylka_ksef' AND klucz = ?", (id_polecenia,)
    ).fetchone()
    if wiersz is None:
        return None
    odpowiedz = str(wiersz[1]) if str(wiersz[1]) in ("przyjeta", "odrzucona") else "brak"
    return _wynik_ksef(odpowiedz, id_polecenia, str(wiersz[0]))


WYSLIJ_KSEF = Operacja(
    klucz="faktury.ksef_wyslij",
    nazwa="Wyślij fakturę do KSeF",
    skutek=Skutek.SIEC,
    opis="Wysyła fakturę sprzedaży do KSeF. Przyjęcie jest nieodwołalne.",
    polecenie=WyslijKsef,
    wykonaj=_wyslij_ksef,
    pola=(PoleWejscia("faktura_id", "Numer faktury"),),
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_ksef,
        przycisk="Wyślij do KSeF",
        pytanie=lambda p: f"Wysłać fakturę {p.numer} do KSeF?",
        dane=(KolumnaWyniku("numer", "Numer"), KolumnaWyniku("brutto", "Brutto")),
        wiele=WieleDokumentow(
            pytanie=lambda n: f"Wysłać {n} faktur do KSeF?",
            przycisk=lambda n: f"Wyślij {n} faktur do KSeF",
            wiersz=lambda p: (p.numer, str(p.brutto)),
        ),
    ),
    stan_wyniku=stan_ksef,
    odczytaj_wynik=_odczytaj_ksef,
    po_niepewnym=("faktury.ksef_sprawdz_stan",),
    wynik=WynikKarta(lambda w: w.zdanie),
    cofniecie="Przyjętej faktury nie da się cofnąć. Błąd poprawia korekta.",
)


@dataclass(frozen=True, slots=True)
class SprawdzStanKsef:
    faktura_id: int


def _sprawdz_stan_ksef(k: Kontekst, d: SprawdzStanKsef) -> WynikKsef:
    faktura = _faktura(k, d.faktura_id)
    wiersz = k.conn.execute(
        "SELECT klucz FROM probna WHERE rodzaj = 'wysylka_ksef' AND nazwa = ? ORDER BY id DESC LIMIT 1",
        (faktura.numer,),
    ).fetchone()
    if wiersz is None:
        raise Odmowa(
            kod="faktury.brak_wysylki",
            komunikat="Ta faktura nie była wysyłana do KSeF.",
            co_dalej="Najpierw wyślij fakturę.",
            pole="faktura_id",
        )
    klucz = str(wiersz[0])
    return _wynik_ksef(_porty(k).ksef(klucz), klucz, faktura.numer)


SPRAWDZ_STAN_KSEF = Operacja(
    klucz="faktury.ksef_sprawdz_stan",
    nazwa="Sprawdź stan faktury w KSeF",
    skutek=Skutek.SIEC,
    opis="Pyta KSeF o wynik ostatniej wysyłki faktury. Nic nie zapisuje.",
    polecenie=SprawdzStanKsef,
    wykonaj=_sprawdz_stan_ksef,
    pola=(PoleWejscia("faktura_id", "Numer faktury"),),
    stan_wyniku=stan_ksef,
    wynik=WynikKarta(lambda w: w.zdanie),
    cofniecie="Sprawdzenie nic nie zmienia.",
)


# --- Bank: bank.wyciag_wgraj ---


@dataclass(frozen=True, slots=True)
class WgrajWyciag:
    plik: Plik


@dataclass(frozen=True, slots=True)
class WynikWyciagu:
    nazwa: str
    bajty: int

    @property
    def zdanie(self) -> str:
        return f"Wgrano wyciąg {self.nazwa}, {self.bajty} bajtów."


def _wgraj_wyciag(k: Kontekst, d: WgrajWyciag) -> WynikWyciagu:
    if not d.plik.tresc:
        raise Odmowa(
            kod="bank.wyciag_pusty",
            komunikat="Plik wyciągu jest pusty.",
            co_dalej="Wybierz plik z wyciągiem.",
            pole="plik",
        )
    skrot = hashlib.sha256(d.plik.tresc).hexdigest()
    with transakcja(k.conn):
        _dopisz(
            k,
            "bank.wyciag_wgraj",
            _Wiersz(rodzaj="wyciag", nazwa=d.plik.nazwa, klucz=skrot, kwota=str(len(d.plik.tresc))),
        )
    return WynikWyciagu(nazwa=d.plik.nazwa, bajty=len(d.plik.tresc))


WGRAJ_WYCIAG = Operacja(
    klucz="bank.wyciag_wgraj",
    nazwa="Wgraj wyciąg",
    skutek=Skutek.ZAPIS,
    opis="Dopisuje plik wyciągu do listy wyciągów.",
    polecenie=WgrajWyciag,
    wykonaj=_wgraj_wyciag,
    menu=Menu("Bank", 30),
    pola=(PoleWejscia("plik", "Plik wyciągu", rozszerzenia=("csv",), limit_bajtow=1024 * 1024),),
    wynik=WynikKarta(lambda w: w.zdanie),
    cofniecie="Wgrany wyciąg usuniesz z listy wyciągów.",
)


# --- Ustawienia: rdzen.haslo_zapisz (pole poufne) ---


@dataclass(frozen=True, slots=True)
class ZapiszHaslo:
    haslo: str


@dataclass(frozen=True, slots=True)
class ZapisanoHaslo:
    zdanie: str


def _zapisz_haslo(k: Kontekst, d: ZapiszHaslo) -> ZapisanoHaslo:
    if len(d.haslo) < 8:
        raise Odmowa(
            kod="rdzen.haslo_krotkie",
            komunikat="Hasło ma co najmniej 8 znaków.",
            co_dalej="Wpisz dłuższe hasło.",
            pole="haslo",
        )
    # Do tabeli i dziennika trafia tylko skrót, nigdy hasło
    skrot = hashlib.sha256(d.haslo.encode("utf-8")).hexdigest()
    with transakcja(k.conn):
        _dopisz(k, "rdzen.haslo_zapisz", _Wiersz(rodzaj="haslo", nazwa="haslo", klucz=skrot))
    return ZapisanoHaslo(zdanie="Hasło zapisano.")


HASLO_ZAPISZ = Operacja(
    klucz="rdzen.haslo_zapisz",
    nazwa="Zapisz hasło",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje hasło dostępu. Hasła nie widać w dzienniku.",
    polecenie=ZapiszHaslo,
    wykonaj=_zapisz_haslo,
    menu=Menu("Ustawienia", 10),
    pola=(PoleWejscia("haslo", "Hasło", poufne=True),),
    wynik=WynikKarta(lambda w: w.zdanie),
    cofniecie="Hasło zmienisz, zapisując nowe.",
)


# --- Zakupy: faktury.zakup_zapisz (ekran ręczny z pozycjami) ---


@dataclass(frozen=True, slots=True)
class PozycjaZakupu:
    nazwa: str
    netto: Decimal
    stawka: StawkaZakupu


@dataclass(frozen=True, slots=True)
class ZapiszZakup:
    nip: str
    numer: str
    okres: Okres
    pozycje: tuple[PozycjaZakupu, ...]
    odliczenie: Odliczenie | None = None


@dataclass(frozen=True, slots=True)
class WynikZakupu:
    numer: str


def _zapisz_zakup(k: Kontekst, d: ZapiszZakup) -> WynikZakupu:
    if len(d.nip) != 10 or not d.nip.isdigit():
        raise Odmowa(
            kod="faktury.nip",
            komunikat="NIP ma 10 cyfr.",
            co_dalej="Wpisz NIP sprzedawcy.",
            pole="nip",
        )
    if not d.pozycje:
        raise Odmowa(
            kod="faktury.brak_pozycji",
            komunikat="Zakup ma co najmniej jedną pozycję.",
            co_dalej="Dodaj pozycję.",
            pole="pozycje",
        )
    suma = sum((p.netto for p in d.pozycje), Decimal("0"))
    with transakcja(k.conn):
        _dopisz(
            k,
            "faktury.zakup_zapisz",
            _Wiersz(
                rodzaj="zakup",
                nazwa=d.numer,
                czyj=d.nip,
                okres=_okres_tekst(d.okres),
                kwota=str(suma),
                stan="" if d.odliczenie is None else d.odliczenie.name,
            ),
        )
    return WynikZakupu(numer=d.numer)


ZAPISZ_ZAKUP = Operacja(
    klucz="faktury.zakup_zapisz",
    nazwa="Dodaj zakup",
    skutek=Skutek.ZAPIS,
    opis="Zapisuje fakturę zakupu.",
    polecenie=ZapiszZakup,
    wykonaj=_zapisz_zakup,
    ekran="/zakupy/nowy",
    dzien=lambda d: d.okres.do,
    pola=(
        PoleWejscia("nip", "NIP sprzedawcy"),
        PoleWejscia("numer", "Numer faktury"),
        PoleWejscia("okres", "Miesiąc ujęcia"),
        PoleWejscia(
            "pozycje",
            "Pozycje",
            pozycje=(
                PoleWejscia("nazwa", "Nazwa"),
                PoleWejscia("netto", "Netto"),
                PoleWejscia("stawka", "Stawka", nazwy=STAWKI),
            ),
        ),
        PoleWejscia("odliczenie", "Odliczenie VAT", nazwy=ODLICZENIE, gdy=Gdy(vat=(StatusVat.CZYNNY,))),
    ),
    wynik=WynikKarta(lambda w: f"Zapisano zakup {w.numer}."),
    cofniecie="Zapisany zakup poprawisz stornem.",
)


def _widok_zakupu(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(
            tytul=ZAPISZ_ZAKUP.nazwa,
            zdanie=ZAPISZ_ZAKUP.opis,
            formularz=formularz_operacji(k, ZAPISZ_ZAKUP, stan),
        ),
    )


# Operacje modułu i jego ekrany, z których składa się rejestr testu
OPERACJE: tuple[Operacja[object, object, object, object], ...] = (
    RACHUNKI,
    RACHUNEK_DODAJ,
    RACHUNEK_DOMYSLNY,
    WYSLIJ_JPK,
    SPRAWDZ_STAN_JPK,
    ZAMKNIJ_PROBE,
    SPRZEDAZ,
    WYSLIJ_KSEF,
    SPRAWDZ_STAN_KSEF,
    WGRAJ_WYCIAG,
    HASLO_ZAPISZ,
    ZAPISZ_ZAKUP,
)

EKRANY: tuple[Ekran, ...] = (
    Ekran(
        adres="/zakupy/nowy",
        nazwa="Nowy zakup",
        operacje=("faktury.zakup_zapisz",),
        widok=_widok_zakupu,
        menu=Menu("Zakupy", 20),
    ),
)


def _modul_probny() -> types.ModuleType:
    modul = types.ModuleType("modul_probny")
    # Słownik modułu, bo `ModuleType` nie deklaruje pola OPERACJE
    modul.__dict__["OPERACJE"] = OPERACJE
    return modul


REJESTR = Rejestr(moduly=(_modul_probny(),))


def _przyklad(
    klucz: str,
    opis: str,
    teksty: tuple[tuple[str, str], ...],
    wynik: object | None,
    przygotuj: Callable[[Kontekst], None] = lambda _k: None,
    kod_odmowy: str | None = None,
    pliki: tuple[tuple[str, Plik], ...] = (),
    porty: Callable[[], Porty] | None = None,
) -> PrzykladOperacji:
    return PrzykladOperacji(
        klucz=klucz,
        opis=opis,
        przygotuj=przygotuj,
        teksty=teksty,
        wynik=wynik,
        kod_odmowy=kod_odmowy,
        pliki=pliki,
        porty=porty,
    )


def _dwa_rachunki(k: Kontekst) -> None:
    _wstaw_przykladowy(k, _Wiersz(rodzaj="rachunek", nazwa="Firma przykładowa", czyj="WLASNY", iban=IBAN_A,
                                  bank="Bank Testowy", waluta="PLN", domyslny=True))
    _wstaw_przykladowy(k, _Wiersz(rodzaj="rachunek", nazwa="Firma przykładowa", czyj="WLASNY", iban=IBAN_B,
                                  bank="Bank Drugi", waluta="PLN", domyslny=False))


def _dwie_faktury(k: Kontekst) -> None:
    _wstaw_przykladowy(k, _Wiersz(rodzaj="faktura", nazwa="FV/1/12/2026", okres="2026-12", kwota="1230.00",
                                  stan="brak"))
    _wstaw_przykladowy(k, _Wiersz(rodzaj="faktura", nazwa="FV/2/12/2026", okres="2026-12", kwota="615.50",
                                  stan="przyjeta"))


def _wysylka_jpk(stan: str) -> Callable[[Kontekst], None]:
    def przygotuj(k: Kontekst) -> None:
        _wstaw_przykladowy(k, _Wiersz(rodzaj="wysylka", nazwa="JPK_V7M", okres="2026-12", klucz=ID_PRZYKLADU,
                                      stan=stan))

    return przygotuj


def _wysylka_ksef(k: Kontekst) -> None:
    _dwie_faktury(k)
    _wstaw_przykladowy(k, _Wiersz(rodzaj="wysylka_ksef", nazwa="FV/1/12/2026", klucz=ID_PRZYKLADU, stan="zamiar"))


def _odrzucony_urzad() -> Porty:
    return PortyProbne(kopia_zdalna=AtrapaKopiiZdalnej(), urzad=_zawsze("odrzucona"), ksef=_zawsze("przyjeta"))


def _odrzucony_ksef() -> Porty:
    return PortyProbne(kopia_zdalna=AtrapaKopiiZdalnej(), urzad=_zawsze("przyjeta"), ksef=_zawsze("odrzucona"))


_WYNIK_JPK = WynikWysylkiJpk(
    przyjeta=True, numer="REF-01234567", odmowa=None, zdanie="Plik przyjęty przez urząd."
)
_WYNIK_KSEF = WynikKsef(
    numer="FV/1/12/2026", przyjeta=True, odmowa=None, zdanie="Faktura FV/1/12/2026 przyjęta przez KSeF."
)

# Przykłady wszystkich dwunastu operacji. Operacja bez odmowy ma tylko wynik.
PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    _przyklad(
        "bank.rachunki",
        "Dwa rachunki własne, pierwszy domyślny.",
        (),
        WynikRachunki(
            wiersze=(
                Rachunek(id=1, nazwa="Firma przykładowa", czyj=Wlasciciel.WLASNY, iban=IBAN_A, waluta="PLN",
                         domyslny=True, bank="Bank Testowy"),
                Rachunek(id=2, nazwa="Firma przykładowa", czyj=Wlasciciel.WLASNY, iban=IBAN_B, waluta="PLN",
                         domyslny=False, bank="Bank Drugi"),
            ),
            uwagi=(),
        ),
        przygotuj=_dwa_rachunki,
    ),
    _przyklad(
        "bank.rachunek_dodaj",
        "Nowy rachunek własny, bez zmiany domyślnego.",
        (("nazwa", "Firma przykładowa"), ("iban", IBAN_C), ("bank", "Bank Testowy"), ("waluta", "PLN"),
         ("domyslny", "nie")),
        WynikRachunku(iban=IBAN_C),
    ),
    _przyklad(
        "bank.rachunek_dodaj",
        "IBAN z błędną sumą kontrolną jest odrzucany przed zapisem.",
        (("nazwa", "Firma przykładowa"), ("iban", IBAN_BLEDNY), ("bank", "Bank Testowy"), ("waluta", "PLN"),
         ("domyslny", "nie")),
        None,
        kod_odmowy="bank.iban_suma",
    ),
    _przyklad(
        "bank.rachunek_domyslny",
        "Drugi rachunek staje się domyślny.",
        (("rachunek_id", "2"),),
        WynikRachunku(iban=IBAN_B),
        przygotuj=_dwa_rachunki,
    ),
    _przyklad(
        "bank.rachunek_domyslny",
        "Rachunek, który już jest domyślny, nie przechodzi.",
        (("rachunek_id", "1"),),
        None,
        przygotuj=_dwa_rachunki,
        kod_odmowy="bank.juz_domyslny",
    ),
    _przyklad(
        "vat.jpk_wyslij",
        "Plik za grudzień przyjęty przez urząd.",
        (("okres", "2026-12"),),
        _WYNIK_JPK,
    ),
    _przyklad(
        "vat.jpk_wyslij",
        "Plik odrzucony przez urząd daje odmowę z kodem urzędu.",
        (("okres", "2026-12"),),
        None,
        porty=_odrzucony_urzad,
        kod_odmowy="vat.jpk_odrzucony",
    ),
    _przyklad(
        "vat.jpk_sprawdz_stan",
        "Stan wysyłki za grudzień po wcześniejszym przyjęciu.",
        (("okres", "2026-12"),),
        _WYNIK_JPK,
        przygotuj=_wysylka_jpk("przyjeta"),
    ),
    _przyklad(
        "vat.jpk_sprawdz_stan",
        "Bez wcześniejszej wysyłki za miesiąc nie ma stanu do sprawdzenia.",
        (("okres", "2026-12"),),
        None,
        kod_odmowy="vat.brak_wysylki",
    ),
    _przyklad(
        "vat.jpk_zamknij_probe",
        "Próba bez odpowiedzi zamknięta jako przyjęta z numerem z urzędu.",
        (("okres", "2026-12"), ("przyjeta", "tak"), ("numer", "REF-01234567")),
        WynikZamkniecia(zdanie="Zapisano wynik próby za 2026-12.", przyjeta=True),
        przygotuj=_wysylka_jpk("zamiar"),
    ),
    _przyklad(
        "vat.jpk_zamknij_probe",
        "Przyjęta próba bez numeru referencyjnego nie przechodzi.",
        (("okres", "2026-12"), ("przyjeta", "tak"), ("numer", "")),
        None,
        przygotuj=_wysylka_jpk("zamiar"),
        kod_odmowy="vat.brak_numeru",
    ),
    _przyklad(
        "faktury.sprzedaz",
        "Dwie faktury za grudzień, jedna jeszcze nie w KSeF.",
        (("okres", "2026-12"),),
        ListaSprzedazy(
            wiersze=(
                Faktura(id=1, numer="FV/1/12/2026", brutto=Decimal("1230.00"), ksef="brak"),
                Faktura(id=2, numer="FV/2/12/2026", brutto=Decimal("615.50"), ksef="przyjeta"),
            ),
            uwagi=(),
        ),
        przygotuj=_dwie_faktury,
    ),
    _przyklad(
        "faktury.ksef_wyslij",
        "Faktura bez wysyłki przyjęta przez KSeF.",
        (("faktura_id", "1"),),
        _WYNIK_KSEF,
        przygotuj=_dwie_faktury,
    ),
    _przyklad(
        "faktury.ksef_wyslij",
        "Faktura już przyjęta przez KSeF nie idzie drugi raz.",
        (("faktura_id", "2"),),
        None,
        przygotuj=_dwie_faktury,
        kod_odmowy="faktury.juz_w_ksef",
    ),
    _przyklad(
        "faktury.ksef_sprawdz_stan",
        "Wysyłka z niepewnym wynikiem, KSeF ją przyjął.",
        (("faktura_id", "1"),),
        _WYNIK_KSEF,
        przygotuj=_wysylka_ksef,
    ),
    _przyklad(
        "faktury.ksef_sprawdz_stan",
        "Faktura bez wysyłki nie ma stanu do sprawdzenia.",
        (("faktura_id", "1"),),
        None,
        przygotuj=_dwie_faktury,
        kod_odmowy="faktury.brak_wysylki",
    ),
    _przyklad(
        "bank.wyciag_wgraj",
        "Wyciąg w formacie CSV zapisany na liście wyciągów.",
        (),
        WynikWyciagu(nazwa="wyciag.csv", bajty=len(TRESC_WYCIAGU)),
        pliki=(("plik", Plik(nazwa="wyciag.csv", typ_mime="text/csv", tresc=TRESC_WYCIAGU)),),
    ),
    _przyklad(
        "bank.wyciag_wgraj",
        "Pusty plik wyciągu nie przechodzi.",
        (),
        None,
        pliki=(("plik", Plik(nazwa="pusty.csv", typ_mime="text/csv", tresc=b"")),),
        kod_odmowy="bank.wyciag_pusty",
    ),
    _przyklad(
        "rdzen.haslo_zapisz",
        "Hasło o dozwolonej długości zapisane bez echa w dzienniku.",
        (("haslo", "tajne-haslo-2026"),),
        ZapisanoHaslo(zdanie="Hasło zapisano."),
    ),
    _przyklad(
        "rdzen.haslo_zapisz",
        "Hasło krótsze niż osiem znaków nie przechodzi.",
        (("haslo", "krotkie"),),
        None,
        kod_odmowy="rdzen.haslo_krotkie",
    ),
    _przyklad(
        "faktury.zakup_zapisz",
        "Zakup z jedną pozycją w stawce podstawowej.",
        (
            ("nip", "1234563218"),
            ("numer", "FZ/12/2026"),
            ("okres", "2026-12"),
            ("pozycje.0.nazwa", "Papier"),
            ("pozycje.0.netto", "100.00"),
            ("pozycje.0.stawka", "PODSTAWOWA"),
        ),
        WynikZakupu(numer="FZ/12/2026"),
    ),
    _przyklad(
        "faktury.zakup_zapisz",
        "NIP z innym niż dziesięć cyfr nie przechodzi.",
        (
            ("nip", "123"),
            ("numer", "FZ/12/2026"),
            ("okres", "2026-12"),
            ("pozycje.0.nazwa", "Papier"),
            ("pozycje.0.netto", "100.00"),
            ("pozycje.0.stawka", "PODSTAWOWA"),
        ),
        None,
        kod_odmowy="faktury.nip",
    ),
)
