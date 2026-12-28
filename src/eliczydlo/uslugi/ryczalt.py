"""Ewidencja przychodów ryczałtowca: wpis, korekta wpisu, lista roku i plik JPK_EWP(4).

Droga wspólna dla CLI, okna i strony (`klienci/polecenia.py` i wiersz poleceń).
Wpis zapisuje punkt art. 12 ust. 1 i stawkę z rejestru reguł na dzień uzyskania
przychodu. Korekta to osobny wpis z kwotą ujemną, który wskazuje wpis korygowany
(rozporządzenie MFiG z 6.09.2025, Dz.U. 2025 poz. 1294, § 3 ust. 4 pkt 3 i § 4 ust. 4
i 5 przez analogię; sam znak minus to decyzja programu). Niczego nie
wysyła: plik JPK zostaje w katalogu bieżących plików.

Daty (wpisu, dzisiejsza, wytworzenia pliku) podaje wołający. Usługa nie czyta
zegara, więc testy i ponowne wygenerowanie dają ten sam wynik.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.pliki import oznacz_plik_nieaktualny
from eliczydlo.core.plik_wyniku import PlikWynikuError, porzuc_oczekujace, zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk import ewp as jpk_ewp
from eliczydlo.kursy.nbp import przelicz_na_zlote
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import pit28_xml
from eliczydlo.podatki import pit36_dane
from eliczydlo.podatki import pit36_ulgi
from eliczydlo.podatki import pit36_xml
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model

if TYPE_CHECKING:
    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.core.kontekst import Kontekst

_GROSZ = Decimal("0.01")
#: TZnakowyJPK w schemacie: najwyżej 256 znaków.
_MAKS_DLUGOSC_DOWODU = 256
#: TKwotowy w schemacie: 18 cyfr łącznie, 2 po przecinku. Większa kwota albo suma
#: okresu nie przejdzie walidacji XSD, więc odmawiamy przed zapisem.
_MAKS_KWOTA = Decimal("9999999999999999.99")
#: Numer KSeF z XSD JPK_EWP(4) (TNumerKSeF) i kod kraju w postaci dwóch wielkich liter.
_RE_NR_KSEF = re.compile(r"([1-9]((\d[1-9])|([1-9]\d))\d{7}|M\d{9}|[A-Z]{3}\d{7})-(20[2-9][0-9]|2[1-9][0-9]{2}|[3-9][0-9]{3})(0[1-9]|1[0-2])(0[1-9]|[1-2][0-9]|3[0-1])-([0-9A-F]{6})-?([0-9A-F]{6})-([0-9A-F]{2})")
_RE_KRAJ = re.compile(r"[A-Z]{2}")
#: Znaki spoza zakresu XML 1.0. `lxml` przy każdym generowaniu pliku rzuca na nich
#: wyjątkiem, więc wpis z takim znakiem nie może trafić do ewidencji.
_ZNAKI_SPOZA_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
#: JPK_EWP(4) obowiązuje od 1.01.2026 r. (art. 15 ust. 12 i 13 ustawy o zryczałtowanym
#: podatku dochodowym). Za 2026 r. tylko płatnicy JPK_V7M, od 2027 r. każdy podatnik.
_ROK_PIERWSZEGO_OBOWIAZKU = 2026
_ROK_OBOWIAZKU_DLA_WSZYSTKICH = 2027
_FORMA_RYCZALT = "ryczalt"
#: Limit przychodu roku poprzedniego, do którego wolno wpłacać ryczałt co kwartał (art. 21 ust. 1b).
#: Przeliczany do grosza: ustawa nie przewiduje zaokrąglenia do 1000 zł (zaokrąglało `przelicz_euro`).
_LIMIT_WPLAT_KWARTALNYCH_EURO = Decimal("200000")
_KOLUMNY_WIERSZA = (
    "id, data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, korygowany_id, podmiot_powiazany, "
    "najem_prywatny, nr_ksef, kontrahent_kraj, kontrahent_id, bez_kontrahenta"
)


@dataclass(frozen=True)
class PrzychodRyczaltu:
    id: int
    data_wpisu: date
    data_uzyskania: date
    numer_dowodu: str
    #: Ujemna, gdy wiersz jest korektą (`korygowany_id` ustawione).
    kwota: Decimal
    punkt: str
    #: Stawka w procentach jako napis (`17`, `8.5`), zapisana w chwili wpisu.
    stawka_procent: str
    #: Id wpisu, który korekta koryguje (przy podziale punktu 4 wszystkie wiersze korekty wskazują ten sam wpis).
    korygowany_id: int | None
    #: Przychód od podmiotu powiązanego (art. 12 ust. 1 pkt 1 lit. b i pkt 4 od 2027 r.).
    podmiot_powiazany: bool
    #: Najem prywatny (art. 6 ust. 1a) z punktu 4. `None` dla innych punktów i dla wpisów
    #: punktu 4 sprzed migracji 0252, których cechy program nie zna.
    najem_prywatny: bool | None
    #: Kolumny 5-7 wzoru ewidencji (JPK_EWP od 1.01.2026). `None` dla wpisów bez deklaracji.
    nr_ksef: str | None = None
    kontrahent_kraj: str | None = None
    kontrahent_id: str | None = None
    #: `True`: dowód wewnętrzny albo raport fiskalny. `None`: jeszcze nie wskazano.
    bez_kontrahenta: bool | None = None


@dataclass(frozen=True)
class DaneKontrahenta:
    """Kolumny 5-7 wzoru ewidencji jednego wpisu. Wszystkie pola `None` to wpis bez deklaracji."""

    nr_ksef: str | None
    kraj: str | None
    identyfikator: str | None
    bez_kontrahenta: bool | None


@dataclass(frozen=True)
class EwidencjaRyczaltu:
    rok: int
    wiersze: tuple[PrzychodRyczaltu, ...]

    @property
    def suma(self) -> Decimal:
        return sum((w.kwota for w in self.wiersze), Decimal("0"))


@dataclass(frozen=True)
class WynikJpkEwp:
    sciezka: Path
    liczba_wierszy: int
    suma: Decimal
    sha256: str
    cel_zlozenia: int


def _sprawdz_numer_dowodu(numer_dowodu: str) -> str:
    numer = numer_dowodu.strip()
    if not numer:
        raise NieprawidloweDaneError("Podaj numer dowodu (np. numer faktury).", kod="ryczalt.numer_dowodu_pusty")
    if len(numer) > _MAKS_DLUGOSC_DOWODU:
        raise NieprawidloweDaneError(
            f"Numer dowodu ma {len(numer)} znaków, a schemat JPK_EWP(4) przyjmuje najwyżej "
            f"{_MAKS_DLUGOSC_DOWODU}.",
            kod="ryczalt.numer_dowodu_za_dlugi",
        )
    if _ZNAKI_SPOZA_XML.search(numer):
        raise NieprawidloweDaneError(
            "Numer dowodu zawiera znak sterujący, którego nie przyjmuje XML. Wpisz numer bez tego znaku.",
            kod="ryczalt.numer_dowodu_znak_niedozwolony",
        )
    return numer


def _sprawdz_kwote(kwota: Decimal, czego: str) -> Decimal:
    if not kwota.is_finite():
        raise NieprawidloweDaneError(f"Kwota {czego} musi być liczbą.", kod="ryczalt.kwota_nieskonczona")
    if kwota > _MAKS_KWOTA:
        raise NieprawidloweDaneError(
            f"Kwota {czego} jest większa niż {_MAKS_KWOTA}. Schemat JPK_EWP(4) przyjmuje "
            "najwyżej 18 cyfr, w tym 2 po przecinku.",
            kod="ryczalt.kwota_za_duza",
        )
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Kwota {czego} musi być większa od zera.", kod="ryczalt.kwota_niedodatnia"
        )
    if kwota != kwota.quantize(_GROSZ):
        raise NieprawidloweDaneError(
            f"Kwota {czego} ma więcej niż dwa miejsca po przecinku.", kod="ryczalt.kwota_za_dokladna"
        )
    return kwota.quantize(_GROSZ)


def _sprawdz_cechy_najmu(punkt: str, najem_prywatny: bool | None) -> None:
    """Punkt 4 wymaga cechy najmu prywatnego, bo od niej zależy odliczenie składki (art. 11 ust. 1a)
    i próg składki zdrowotnej. Program nie zgaduje, czy wpis to najem, czy działalność."""
    if punkt == podatki_ryczalt.PUNKT_PROGOWY and najem_prywatny is None:
        raise NieprawidloweDaneError(
            "Punkt 4 obejmuje najem prywatny (art. 6 ust. 1a) i działalność (lit. b-g). "
            "Podaj, czy to najem prywatny: tak albo nie.",
            kod="ryczalt.najem_brak_cechy",
        )
    if punkt != podatki_ryczalt.PUNKT_PROGOWY and najem_prywatny is not None:
        raise NieprawidloweDaneError(
            f"Cecha najmu prywatnego dotyczy punktu 4, a wpis ma punkt {punkt}.",
            kod="ryczalt.najem_nie_dotyczy",
        )


def _sprawdz_wpis(kwota: Decimal, numer_dowodu: str, czego: str) -> tuple[Decimal, str]:
    return _sprawdz_kwote(kwota, czego), _sprawdz_numer_dowodu(numer_dowodu)


def _sprawdz_daty(*, data_uzyskania: date, data_wpisu: date, dzisiaj: date) -> None:
    if data_wpisu > dzisiaj:
        raise NieprawidloweDaneError(
            f"Data wpisu {data_wpisu.isoformat()} jest późniejsza niż dziś ({dzisiaj.isoformat()}). "
            "Wpis nie może być datowany w przyszłości.",
            kod="ryczalt.data_wpisu_z_przyszlosci",
        )
    if data_uzyskania > data_wpisu:
        raise NieprawidloweDaneError(
            f"Data uzyskania {data_uzyskania.isoformat()} jest późniejsza niż data wpisu "
            f"{data_wpisu.isoformat()}. Przychodu nie wpisuje się przed jego uzyskaniem.",
            kod="ryczalt.data_uzyskania_po_wpisie",
        )


def _wymaga_przed_koncem_ksiegi(cfg: Konfiguracja, conn: sqlite3.Connection, data_uzyskania: date) -> None:
    """Przychód nie wchodzi po końcu księgi JDG: po zakończeniu działalności albo po dniu przed wpisem do KRS,
    czyli wcześniejszej z tych dat (`podatki_cit.koniec_kpir`). Ta sama granica co dla wpisu KPiR, więc przychód
    z późniejszej daty nie trafia do zaliczek i PIT-28 po tym, jak działalność przestała istnieć."""
    koniec = podatki_cit.koniec_kpir(cfg, conn, ksiega_kpir=cfg.rodzaj_ksiegi == "kpir")
    if koniec is not None and data_uzyskania > koniec:
        raise NieprawidloweDaneError(
            f"Data uzyskania {data_uzyskania.isoformat()} jest po końcu ewidencji JDG ({koniec.isoformat()}): "
            "zakończenie działalności albo dzień przed wpisem przekształcenia w spółkę, wcześniejszy z nich. "
            "Po tym dniu nie dopisuje się przychodów; zostaje zeznanie za rok zakończenia.",
            kod="ryczalt.po_koncu_ksiegi",
        )


def _wymaga_formy_ryczalt(conn: sqlite3.Connection, na_dzien: date) -> None:
    """Ewidencja i JPK_EWP są dla podatnika na ryczałcie. Brak profilu na dzień
    odmawia `podatki.brak_profilu` z `profil.obowiazujacy`, inna forma odmawia tutaj.
    Program nie zgaduje formy opodatkowania."""
    profil = podatki_profil.obowiazujacy(conn, na_dzien)
    if profil.forma_opodatkowania != _FORMA_RYCZALT:
        raise PodatkiError(
            f"Profil podatkowy na {na_dzien.isoformat()} ma formę „{profil.forma_opodatkowania}”, "
            "a ewidencja przychodów ryczałtu dotyczy wyłącznie formy „ryczalt”. "
            "Program nie prowadzi tej ewidencji ani JPK_EWP(4) dla innej formy.",
            kod="ryczalt.forma_nie_ryczalt",
        )


def _obowiazek_jpk_ewp(profil: podatki_profil.ProfilPodatkowy, rok: int) -> bool:
    """Czy podatnik podlega obowiązkowi JPK_EWP(4) w roku `rok` wg profilu obowiązującego
    na koniec tego roku (`obowiazujacy_na_koniec_roku`). Od 2027 r. każdy podatnik ryczałtu.
    W 2026 r. tylko płatnik JPK_V7M, czyli VAT czynny z rozliczeniem miesięcznym. Przed
    2026 r. obowiązku nie ma. Przyjęte założenie: stan na koniec roku, bo przepis nie
    rozstrzyga, kiedy oceniać „obowiązany przesyłać” w trakcie roku (patrz README)."""
    if rok >= _ROK_OBOWIAZKU_DLA_WSZYSTKICH:
        return True
    if rok == _ROK_PIERWSZEGO_OBOWIAZKU:
        return profil.status_vat == "czynny" and profil.czestotliwosc_jpk == "miesieczna"
    return False


def _z_wiersza(r: tuple[Any, ...]) -> PrzychodRyczaltu:
    korygowany = r[7]
    return PrzychodRyczaltu(
        id=int(r[0]),
        data_wpisu=date.fromisoformat(str(r[1])),
        data_uzyskania=date.fromisoformat(str(r[2])),
        numer_dowodu=str(r[3]),
        kwota=Decimal(str(r[4])),
        punkt=str(r[5]),
        stawka_procent=str(r[6]),
        korygowany_id=None if korygowany is None else int(korygowany),
        podmiot_powiazany=bool(int(r[8])),
        najem_prywatny=None if r[9] is None else bool(int(r[9])),
        nr_ksef=None if r[10] is None else str(r[10]),
        kontrahent_kraj=None if r[11] is None else str(r[11]),
        kontrahent_id=None if r[12] is None else str(r[12]),
        bez_kontrahenta=None if r[13] is None else bool(int(r[13])),
    )


def _wstaw_wiersz(
    conn: sqlite3.Connection,
    *,
    data_wpisu: date,
    data_uzyskania: date,
    numer_dowodu: str,
    kwota: Decimal,
    punkt: str,
    stawka_procent: str,
    korygowany_id: int | None,
    zdjeto_z_id: int | None,
    podmiot_powiazany: bool,
    najem_prywatny: bool | None,
    dane_kontrahenta: DaneKontrahenta,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO ryczalt_przychod
            (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, korygowany_id, zdjeto_z_id,
             podmiot_powiazany, najem_prywatny, nr_ksef, kontrahent_kraj, kontrahent_id, bez_kontrahenta)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data_wpisu.isoformat(),
            data_uzyskania.isoformat(),
            numer_dowodu,
            format(kwota, "f"),
            punkt,
            stawka_procent,
            korygowany_id,
            zdjeto_z_id,
            int(podmiot_powiazany),
            None if najem_prywatny is None else int(najem_prywatny),
            dane_kontrahenta.nr_ksef,
            dane_kontrahenta.kraj,
            dane_kontrahenta.identyfikator,
            None if dane_kontrahenta.bez_kontrahenta is None else int(dane_kontrahenta.bez_kontrahenta),
        ),
    )
    return wymagany_lastrowid(cur)


def _suma_pkt_4_roku(conn: sqlite3.Connection, rok: int, do: date) -> Decimal:
    """Suma przychodów punktu 4 w roku od 1 stycznia do `do` (z wpisami korygującymi)."""
    rows = conn.execute(
        "SELECT kwota FROM ryczalt_przychod WHERE punkt = ? AND data_uzyskania BETWEEN ? AND ?",
        (podatki_ryczalt.PUNKT_PROGOWY, date(rok, 1, 1).isoformat(), do.isoformat()),
    ).fetchall()
    return sum((Decimal(str(r[0])) for r in rows), Decimal("0"))


def _maks_sumy_pkt_4_od(conn: sqlite3.Connection, rok: int, od: date) -> Decimal:
    """Najwyższa suma narastająca punktu 4 w roku od dnia `od` do końca roku (z wpisami korygującymi). Korekta
    ujemna obniża sumę dopiero od swojej daty, więc maksimum bierze każdy dzień, od którego suma jest wyżej."""
    rows = conn.execute(
        "SELECT data_uzyskania, kwota FROM ryczalt_przychod WHERE punkt = ? AND data_uzyskania BETWEEN ? AND ?",
        (podatki_ryczalt.PUNKT_PROGOWY, date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
    ).fetchall()
    przed = Decimal("0")
    dni: dict[date, Decimal] = {}
    for data_wiersza, kwota in rows:
        dzien = date.fromisoformat(str(data_wiersza))
        if dzien < od:
            przed += Decimal(str(kwota))
        else:
            dni[dzien] = dni.get(dzien, Decimal("0")) + Decimal(str(kwota))
    suma = przed + dni.get(od, Decimal("0"))
    maks = suma
    for dzien in sorted(d for d in dni if d > od):
        suma += dni[dzien]
        maks = max(maks, suma)
    return maks


def _sprawdz_kolejnosc_pkt_4(conn: sqlite3.Connection, data_uzyskania: date, dodawana: Decimal) -> None:
    """Stawka punktu 4 zależy od progu narastającego w roku, a stawka wiersza jest zapisana przy wpisie.
    Wpis wsteczny przed istniejącym wierszem punktu 4 zmieniłby stawki tych wierszy, gdy najwyższa suma narastająca
    od jego daty z nim przekracza próg, więc wtedy odmawiamy. Pod progiem wszystkie wiersze mają tę samą stawkę."""
    row = conn.execute(
        "SELECT MAX(data_uzyskania) FROM ryczalt_przychod WHERE punkt = ? AND data_uzyskania BETWEEN ? AND ?",
        (
            podatki_ryczalt.PUNKT_PROGOWY,
            date(data_uzyskania.year, 1, 1).isoformat(),
            date(data_uzyskania.year, 12, 31).isoformat(),
        ),
    ).fetchone()
    if row[0] is None or date.fromisoformat(str(row[0])) <= data_uzyskania:
        return
    maks = _maks_sumy_pkt_4_od(conn, data_uzyskania.year, data_uzyskania)
    if maks + dodawana <= podatki_ryczalt.prog_pkt_4(data_uzyskania):
        return
    raise NieprawidloweDaneError(
        f"Ewidencja ma już przychód punktu 4 z późniejszej daty niż {data_uzyskania.isoformat()}, a ten wpis "
        "podnosi sumę narastającą ponad próg 100 000 zł i zmieniłby stawki wierszy z późniejszą datą. "
        "Punkt 4 wpisuje się chronologicznie. Druga część tej samej faktury (ten sam numer, punkt i data) wpisuje "
        "się z flagą „wpisz mimo to”, która zwalnia tylko powtórkę numeru, nie próg.",
        kod="ryczalt.pkt_4_kolejnosc",
    )


def _stawka_wpisu_z_bazy(
    conn: sqlite3.Connection,
    *,
    punkt: str,
    kwota: Decimal,
    data_uzyskania: date,
    podmiot_powiazany: bool,
) -> Decimal:
    """Stawka nowego wpisu: dla punktu 4 z przychodami punktu 4 wcześniej w roku."""
    przed = Decimal("0")
    if punkt == podatki_ryczalt.PUNKT_PROGOWY:
        _sprawdz_kolejnosc_pkt_4(conn, data_uzyskania, kwota)
        przed = _suma_pkt_4_roku(conn, data_uzyskania.year, data_uzyskania)
    return podatki_ryczalt.stawka_wpisu(
        punkt,
        kwota=kwota,
        na_dzien=data_uzyskania,
        podmiot_powiazany=podmiot_powiazany,
        przychod_pkt_4_przed=przed,
    )


def dodaj_przychod(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_uzyskania: date,
    kwota: Decimal,
    punkt: str,
    numer_dowodu: str,
    data_wpisu: date,
    dzisiaj: date,
    podmiot_powiazany: bool = False,
    najem_prywatny: bool | None = None,
    mimo_powtorzenia: bool = False,
) -> PrzychodRyczaltu:
    """Dopisuje przychód do ewidencji. Odmawia przed zapisem, gdy punkt jest poza tą
    wersją (8), kwota lub numer dowodu są złe, data wpisu jest z przyszłości,
    data uzyskania jest po dacie wpisu, flaga podmiotu powiązanego nie pasuje do punktu,
    wpis punktu 4 przekracza próg, data uzyskania jest po końcu księgi JDG albo profil nie ma formy ryczałtu.
    Ta sama faktura (numer, punkt, data uzyskania) drugi raz odmawia, chyba że `mimo_powtorzenia` potwierdza wpis."""
    punkt_znormalny = punkt.strip().lower()
    _sprawdz_cechy_najmu(punkt_znormalny, najem_prywatny)
    kwota, numer = _sprawdz_wpis(kwota, numer_dowodu, "przychodu")
    _sprawdz_daty(data_uzyskania=data_uzyskania, data_wpisu=data_wpisu, dzisiaj=dzisiaj)
    _wymaga_przed_koncem_ksiegi(cfg, conn, data_uzyskania)
    with operacja(conn, kontekst):
        with transakcja(conn):
            if not mimo_powtorzenia:
                _sprawdz_powtorzenie(conn, numer=numer, punkt=punkt_znormalny, data_uzyskania=data_uzyskania)
            # Stawka czytana w tej samej transakcji co zapis: suma punktu 4 odczytana przed
            # BEGIN IMMEDIATE pozwalała dwóm równoległym wpisom dostać tę samą stawkę.
            stawka = _stawka_wpisu_z_bazy(
                conn,
                punkt=punkt_znormalny,
                kwota=kwota,
                data_uzyskania=data_uzyskania,
                podmiot_powiazany=podmiot_powiazany,
            )
            stawka_tekst = podatki_ryczalt.stawka_procent_tekst(stawka)
            _wymaga_formy_ryczalt(conn, data_uzyskania)
            id_wiersza = _wstaw_wiersz(
                conn,
                data_wpisu=data_wpisu,
                data_uzyskania=data_uzyskania,
                numer_dowodu=numer,
                kwota=kwota,
                punkt=punkt_znormalny,
                stawka_procent=stawka_tekst,
                korygowany_id=None,
                zdjeto_z_id=None,
                podmiot_powiazany=podmiot_powiazany,
                najem_prywatny=najem_prywatny,
                dane_kontrahenta=DaneKontrahenta(None, None, None, None),
            )
            dziennik.zapisz(
                conn,
                operacja="ryczalt_przychod_dodaj",
                encja="ryczalt_przychod",
                encja_id=id_wiersza,
                dane_po={
                    "data_uzyskania": data_uzyskania.isoformat(),
                    "punkt": punkt_znormalny,
                    "kwota": format(kwota, "f"),
                    "stawka_procent": stawka_tekst,
                    "podmiot_powiazany": "tak" if podmiot_powiazany else "nie",
                },
            )
    return PrzychodRyczaltu(
        id=id_wiersza,
        data_wpisu=data_wpisu,
        data_uzyskania=data_uzyskania,
        numer_dowodu=numer,
        kwota=kwota,
        punkt=punkt_znormalny,
        stawka_procent=stawka_tekst,
        korygowany_id=None,
        podmiot_powiazany=podmiot_powiazany,
        najem_prywatny=najem_prywatny,
    )


def _sprawdz_powtorzenie(conn: sqlite3.Connection, *, numer: str, punkt: str, data_uzyskania: date) -> None:
    """Ta sama faktura (numer, punkt i data uzyskania) jest już w ewidencji, więc kolejny wpis zdublowałby przychód.
    Punkt jest w kluczu, bo faktura z dwiema stawkami to dwa wpisy. Kwota jest poza kluczem, bo przepisana z błędem też dublowałaby."""
    row = conn.execute(
        "SELECT kwota FROM ryczalt_przychod WHERE numer_dowodu = ? AND punkt = ? AND data_uzyskania = ? "
        "AND korygowany_id IS NULL LIMIT 1",
        (numer, punkt, data_uzyskania.isoformat()),
    ).fetchone()
    if row is None:
        return
    raise NieprawidloweDaneError(
        f"Dowód {numer} (punkt {punkt}, uzyskanie {data_uzyskania.isoformat()}) jest już w ewidencji na kwotę "
        f"{Decimal(str(row[0]))} zł. Drugi wpis zdublowałby przychód.\n"
        "CO ZROBIĆ: jeśli to naprawdę inna sprzedaż o tym samym numerze, potwierdź wpis flagą „wpisz mimo to”.",
        kod="ryczalt.przychod_powtorzony",
    )


def _wpis_o_id(conn: sqlite3.Connection, id_wpisu: int) -> PrzychodRyczaltu | None:
    r = conn.execute(f"SELECT {_KOLUMNY_WIERSZA} FROM ryczalt_przychod WHERE id = ?", (id_wpisu,)).fetchone()
    return None if r is None else _z_wiersza(r)


def _suma_korekt_wpisu(conn: sqlite3.Connection, id_wpisu: int) -> Decimal:
    """Suma (ujemna albo zero) korekt zapisanych pod wpisem `id_wpisu`: od niej liczy się limit kwoty wpisu."""
    rows = conn.execute("SELECT kwota FROM ryczalt_przychod WHERE korygowany_id = ?", (id_wpisu,)).fetchall()
    return sum((Decimal(str(r[0])) for r in rows), Decimal("0"))


def _suma_zdjec_z_wiersza(conn: sqlite3.Connection, id_wiersza: int) -> Decimal:
    """Suma (ujemna albo zero) kwot zdjętych z wiersza `id_wiersza`: ile jego stawki już zeszło. Wiersze podziału
    wskazują wpis korygowany, a nie wiersz źródłowy, więc limit wiersza liczy się z `zdjeto_z_id`."""
    rows = conn.execute("SELECT kwota FROM ryczalt_przychod WHERE zdjeto_z_id = ?", (id_wiersza,)).fetchall()
    return sum((Decimal(str(r[0])) for r in rows), Decimal("0"))


def _podzial_korekty_pkt_4(
    conn: sqlite3.Connection, *, wpis: PrzychodRyczaltu, kwota: Decimal, data_uzyskania: date
) -> list[tuple[PrzychodRyczaltu, Decimal]]:
    """Kwota korekty punktu 4 schodzi z wierszy stawki, którą faktycznie płacono. Wyższą stawkę płaci tylko
    przychód ponad próg w roku (art. 12 ust. 1 pkt 4), więc korekta schodząca pod próg zdejmuje część z wierszy
    wyższej stawki, a nie z wpisu niższej. Zdjęcie idzie najpierw z wpisu korygowanego (gdy ma wyższej stawki),
    potem od najpóźniejszych wpisów wyższej stawki; resztę zdejmuje wpis korygowany. Zwraca pary
    (wpis pierwotny, kwota dodatnia do zdjęcia)."""
    rok = data_uzyskania.year
    prog = podatki_ryczalt.prog_pkt_4(data_uzyskania)
    niska = podatki_ryczalt.stawka_niska_pkt_4(data_uzyskania)
    suma = _suma_pkt_4_roku(conn, rok, date(rok, 12, 31))
    ponad_przed = max(suma - prog, Decimal("0"))
    ponad_po = max(suma - kwota - prog, Decimal("0"))
    z_wyzszej = ponad_przed - ponad_po
    pierwotne = [
        w
        for w in _wiersze(conn, date(rok, 1, 1), date(rok, 12, 31))
        if w.punkt == podatki_ryczalt.PUNKT_PROGOWY
        and w.korygowany_id is None
        and Decimal(w.stawka_procent) != niska
    ]
    pierwotne.sort(key=lambda w: (w.data_uzyskania, w.id), reverse=True)
    # Sortowanie stabilne: wpis korygowany (klucz False) idzie przed najpóźniejszymi.
    pierwotne.sort(key=lambda w: w.id != wpis.id)
    podzial: list[tuple[PrzychodRyczaltu, Decimal]] = []
    do_zdjecia = z_wyzszej
    for w in pierwotne:
        if do_zdjecia <= 0:
            break
        czesc = min(w.kwota + _suma_zdjec_z_wiersza(conn, w.id), do_zdjecia)
        if czesc > 0:
            podzial.append((w, czesc))
            do_zdjecia -= czesc
    if do_zdjecia > 0:
        raise NieprawidloweDaneError(
            "Wiersze wyższej stawki punktu 4 nie pokrywają nadwyżki ponad próg: ewidencja jest niespójna. "
            "Program nie zgaduje podziału korekty; sprawdź wiersze punktu 4 roku.",
            kod="ryczalt.pkt_4_podzial_niespojny",
        )
    reszta = kwota - z_wyzszej
    if reszta > 0:
        if Decimal(wpis.stawka_procent) != niska:
            raise NieprawidloweDaneError(
                "Korekta wpisu wyższej stawki przekracza nadwyżkę ponad próg punktu 4. "
                "Program nie zgaduje podziału; sprawdź wiersze punktu 4 roku.",
                kod="ryczalt.pkt_4_podzial_niespojny",
            )
        podzial.append((wpis, reszta))
    return podzial


def skoryguj_przychod(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    id_wpisu: int,
    kwota: Decimal,
    numer_dowodu: str,
    data_uzyskania: date,
    data_wpisu: date,
    dzisiaj: date,
) -> tuple[PrzychodRyczaltu, ...]:
    """Wpis korygujący `id_wpisu`. Kwotę podaje się dodatnią, a program zapisuje ją ze
    znakiem minus, z punktem i stawką wpisu korygowanego. Przy podziale punktu 4 zwraca wiersz na każdą stawkę,
    z której zeszła kwota. Korekta może mieć datę uzyskania
    w dowolnym roku (wiersz trafia do pliku roku swojej daty uzyskania), ale nie wcześniejszą niż
    wpis korygowany. Odmawia przed zapisem, gdy: wpisu nie ma albo jest korektą, data uzyskania
    jest przed datą wpisu albo po końcu księgi JDG, korekta przekroczyłaby to, co zostało z wpisu po wcześniejszych
    korektach, albo profil nie ma formy ryczałtu."""
    kwota, numer = _sprawdz_wpis(kwota, numer_dowodu, "korekty")
    _sprawdz_daty(data_uzyskania=data_uzyskania, data_wpisu=data_wpisu, dzisiaj=dzisiaj)
    _wymaga_przed_koncem_ksiegi(cfg, conn, data_uzyskania)

    with operacja(conn, kontekst):
        with transakcja(conn):
            wpis = _wpis_o_id(conn, id_wpisu)
            if wpis is None:
                raise NieprawidloweDaneError(
                    f"Nie ma wpisu nr {id_wpisu} w ewidencji ryczałtu.", kod="ryczalt.korekta_brak_wpisu"
                )
            if wpis.korygowany_id is not None:
                raise NieprawidloweDaneError(
                    f"Wpis nr {id_wpisu} jest korektą wpisu nr {wpis.korygowany_id}. "
                    "Korektę koryguje się wpisem pierwotnym.",
                    kod="ryczalt.korekta_korekty",
                )
            if data_uzyskania < wpis.data_uzyskania:
                raise NieprawidloweDaneError(
                    f"Korekta wpisu nr {id_wpisu} nie może mieć daty uzyskania "
                    f"{data_uzyskania.isoformat()} wcześniejszej niż wpis korygowany "
                    f"({wpis.data_uzyskania.isoformat()}).",
                    kod="ryczalt.korekta_przed_wpisem",
                )
            dostepne = wpis.kwota + _suma_korekt_wpisu(conn, id_wpisu)
            if kwota > dostepne:
                raise NieprawidloweDaneError(
                    f"Korekta {kwota} zł przekracza to, co zostało z wpisu nr {id_wpisu}: {dostepne} zł. "
                    "Suma korekt nie może zejść poniżej zera.",
                    kod="ryczalt.korekta_ponad_wpis",
                )
            _wymaga_formy_ryczalt(conn, data_uzyskania)
            # Poza blokiem `with` mypy nie zawęża `wpis` do wartości (menedżer kontekstu może
            # połknąć wyjątek), więc wpis czytamy tu, gdzie jest pewny.
            if wpis.punkt == podatki_ryczalt.PUNKT_PROGOWY:
                # Korekta tylko obniża przychód, więc liczy się obecna suma roku bez dodawania.
                _sprawdz_kolejnosc_pkt_4(conn, data_uzyskania, Decimal("0"))
            # Próg liczy się w roku, na który przypada korekta. Podział między stawki ma sens tylko w roku wpisu,
            # bo tam leży nadwyżka, z której schodzi kwota. Korekta w późniejszym roku zmniejsza przychód roku,
            # w którym wystawiono fakturę korygującą (art. 14 ust. 1m ustawy o PIT), a stawka wiersza wynika z rodzaju
            # przychodu, czyli ze stawki wpisu korygowanego.
            if wpis.punkt == podatki_ryczalt.PUNKT_PROGOWY and data_uzyskania.year == wpis.data_uzyskania.year:
                czesci = _podzial_korekty_pkt_4(conn, wpis=wpis, kwota=kwota, data_uzyskania=data_uzyskania)
            else:
                czesci = [(wpis, kwota)]
            # Kolumny 5-7 opisują dowód korygujący, ten sam dla każdego wiersza podziału, a wystawiony
            # do faktury wpisu korygowanego. Dlatego niosą jego deklarację, nie wiersza, z którego schodzi stawka.
            # Cecha najmu idzie z wpisu korygowanego: korekta zmniejsza ten przychód, a stawka z podziału tylko
            # wskazuje pasmo progu, z którego schodzi kwota.
            dane_wpisu = DaneKontrahenta(
                nr_ksef=wpis.nr_ksef,
                kraj=wpis.kontrahent_kraj,
                identyfikator=wpis.kontrahent_id,
                bez_kontrahenta=wpis.bez_kontrahenta,
            )
            zapisane: list[PrzychodRyczaltu] = []
            for pierwotny, czesc in czesci:
                id_korekty = _wstaw_wiersz(
                    conn,
                    data_wpisu=data_wpisu,
                    data_uzyskania=data_uzyskania,
                    numer_dowodu=numer,
                    kwota=-czesc,
                    punkt=pierwotny.punkt,
                    stawka_procent=pierwotny.stawka_procent,
                    korygowany_id=wpis.id,
                    zdjeto_z_id=pierwotny.id,
                    podmiot_powiazany=pierwotny.podmiot_powiazany,
                    najem_prywatny=wpis.najem_prywatny,
                    dane_kontrahenta=dane_wpisu,
                )
                dziennik.zapisz(
                    conn,
                    operacja="ryczalt_przychod_skoryguj",
                    encja="ryczalt_przychod",
                    encja_id=id_korekty,
                    dane_po={
                        "korygowany_id": wpis.id,
                        "zdjeto_z_id": pierwotny.id,
                        "data_uzyskania": data_uzyskania.isoformat(),
                        "kwota": format(-czesc, "f"),
                        "stawka_procent": pierwotny.stawka_procent,
                    },
                )
                zapisane.append(
                    PrzychodRyczaltu(
                        id=id_korekty,
                        data_wpisu=data_wpisu,
                        data_uzyskania=data_uzyskania,
                        numer_dowodu=numer,
                        kwota=-czesc,
                        punkt=pierwotny.punkt,
                        stawka_procent=pierwotny.stawka_procent,
                        korygowany_id=wpis.id,
                        podmiot_powiazany=pierwotny.podmiot_powiazany,
                        najem_prywatny=wpis.najem_prywatny,
                        nr_ksef=dane_wpisu.nr_ksef,
                        kontrahent_kraj=dane_wpisu.kraj,
                        kontrahent_id=dane_wpisu.identyfikator,
                        bez_kontrahenta=dane_wpisu.bez_kontrahenta,
                    )
                )
    return tuple(zapisane)


def tekst_korekty(zapisane: tuple[PrzychodRyczaltu, ...]) -> str:
    """Komunikat po korekcie, ten sam w CLI, oknie i na stronie. Korekta punktu 4 rozkłada się na wiersze stawek
    (art. 12 ust. 1 pkt 4), więc komunikat podaje łączną kwotę i rozbicie na stawki, a nie pojedynczy wiersz."""
    wpis = zapisane[0].korygowany_id
    razem = -_suma_kwot(zapisane)
    if len(zapisane) == 1:
        return f"Zapisano korektę nr {zapisane[0].id} wpisu nr {wpis} na kwotę {formatuj_kwote(razem)}."
    po_stawkach: dict[str, Decimal] = {}
    for w in zapisane:
        po_stawkach[w.stawka_procent] = po_stawkach.get(w.stawka_procent, Decimal("0")) - w.kwota
    rozbicie = "; ".join(f"{stawka.replace('.', ',')} % z {formatuj_kwote(kwota)}" for stawka, kwota in po_stawkach.items())
    numery = ", ".join(str(w.id) for w in zapisane)
    return (
        f"Zapisano korektę wpisu nr {wpis} na kwotę {formatuj_kwote(razem)}, podzieloną między stawki punktu 4: "
        f"{rozbicie} (wiersze korekty nr {numery})."
    )


def _dane_kontrahenta(
    *, nr_ksef: str | None, kraj: str | None, identyfikator: str | None, bez_kontrahenta: bool,
) -> DaneKontrahenta:
    """Sprawdza kolumny 5-7 przed zapisem. Kraj i identyfikator idą razem, numer KSeF jest opcjonalny (tylko
    faktura w KSeF), a dowód wewnętrzny albo raport fiskalny nie niesie danych kontrahenta. Program nie zgaduje:
    brak tych danych to odmowa, nie wartość domyślna."""
    nr = nr_ksef.strip() if nr_ksef and nr_ksef.strip() else None
    kraj_z = kraj.strip().upper() if kraj and kraj.strip() else None
    ident = identyfikator.strip() if identyfikator and identyfikator.strip() else None
    if bez_kontrahenta:
        if nr or kraj_z or ident:
            raise NieprawidloweDaneError(
                "Dowód bez kontrahenta nie niesie numeru KSeF ani danych kontrahenta. Podaj albo "
                "`--bez-kontrahenta`, albo dane kontrahenta.",
                kod="ryczalt.kontrahent_sprzeczny",
            )
        return DaneKontrahenta(None, None, None, True)
    if kraj_z is None or ident is None:
        raise NieprawidloweDaneError(
            "Wpis wymaga kraju i identyfikatora kontrahenta albo oznaczenia `--bez-kontrahenta` dla dowodu "
            "wewnętrznego lub raportu fiskalnego. Program nie zgaduje tych danych.",
            kod="ryczalt.kontrahent_brak",
        )
    if not _RE_KRAJ.fullmatch(kraj_z):
        raise NieprawidloweDaneError("Kod kraju to dwie wielkie litery, np. PL.", kod="ryczalt.kontrahent_kraj")
    if not 1 <= len(ident) <= 50:
        raise NieprawidloweDaneError(
            "Identyfikator kontrahenta ma od 1 do 50 znaków.", kod="ryczalt.kontrahent_identyfikator"
        )
    if nr is not None and not _RE_NR_KSEF.fullmatch(nr):
        raise NieprawidloweDaneError(
            "Numer KSeF nie ma postaci z XSD JPK_EWP(4). Podaj numer nadany przez KSeF.", kod="ryczalt.nr_ksef"
        )
    return DaneKontrahenta(nr, kraj_z, ident, False)


def ustaw_dane_kontrahenta(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    id_wpisu: int,
    nr_ksef: str | None = None,
    kraj: str | None = None,
    identyfikator: str | None = None,
    bez_kontrahenta: bool = False,
) -> PrzychodRyczaltu:
    """Wpisuje albo poprawia kolumny 5-7 wpisu ewidencji: numer KSeF, kraj i identyfikator kontrahenta albo
    oznaczenie dowodu bez kontrahenta. Wpis z 2026 r. bez tej deklaracji nie wchodzi do JPK_EWP, więc to jedyna
    droga dla wpisów wpisanych przed wzorem. Stan sprzed i po zmianie idzie do dziennika."""
    dane = _dane_kontrahenta(
        nr_ksef=nr_ksef, kraj=kraj, identyfikator=identyfikator, bez_kontrahenta=bez_kontrahenta,
    )
    with operacja(conn, kontekst):
        with transakcja(conn):
            wpis = _wpis_o_id(conn, id_wpisu)
            if wpis is None:
                raise NieprawidloweDaneError(
                    f"Nie ma wpisu nr {id_wpisu} w ewidencji ryczałtu.", kod="ryczalt.kontrahent_brak_wpisu"
                )
            conn.execute(
                "UPDATE ryczalt_przychod SET nr_ksef = ?, kontrahent_kraj = ?, kontrahent_id = ?, "
                "bez_kontrahenta = ? WHERE id = ?",
                (dane.nr_ksef, dane.kraj, dane.identyfikator, int(bool(dane.bez_kontrahenta)), id_wpisu),
            )
            dziennik.zapisz(
                conn,
                operacja="ryczalt_przychod_kontrahent",
                encja="ryczalt_przychod",
                encja_id=id_wpisu,
                dane_przed={
                    "nr_ksef": wpis.nr_ksef,
                    "kontrahent_kraj": wpis.kontrahent_kraj,
                    "kontrahent_id": wpis.kontrahent_id,
                    "bez_kontrahenta": wpis.bez_kontrahenta,
                },
                dane_po={
                    "nr_ksef": dane.nr_ksef,
                    "kontrahent_kraj": dane.kraj,
                    "kontrahent_id": dane.identyfikator,
                    "bez_kontrahenta": dane.bez_kontrahenta,
                },
            )
    wynik = _wpis_o_id(conn, id_wpisu)
    if wynik is None:
        raise NieprawidloweDaneError(
            f"Wpis nr {id_wpisu} zniknął po zapisie danych kontrahenta.", kod="ryczalt.kontrahent_brak_wpisu"
        )
    return wynik


def etykieta_najmu(wpis: PrzychodRyczaltu) -> str:
    """Kolumna cechy najmu w liście wpisów okna i strony. Cechę ma tylko punkt 4 (art. 6 ust. 1a);
    wpis punktu 4 sprzed migracji 0252 pokazuje "nieustalona", bo program jej nie zna i nie zgaduje."""
    if wpis.punkt != podatki_ryczalt.PUNKT_PROGOWY:
        return ""
    if wpis.najem_prywatny is None:
        return "nieustalona"
    return "najem prywatny" if wpis.najem_prywatny else "działalność"


def ustaw_najem_prywatny(
    conn: sqlite3.Connection, *, kontekst: Kontekst, id_wpisu: int, najem_prywatny: bool
) -> PrzychodRyczaltu:
    """Ustala cechę najmu prywatnego wpisu punktu 4 sprzed migracji 0252, której program nie zna.
    Cecha dotyczy grupy: wpisu pierwotnego i jego korekt (`korygowany_id`). Wywołanie z numerem korekty
    ustala cechę całej grupy, o ile wpis pierwotny ją ma albo ustala się ją na nim (odmowa, gdy pierwotny
    nie ma cechy, a podano numer korekty). Zmieniają się tylko wiersze z NULL, zapisanej wartości nie
    nadpisuje się. Odmawia, gdy w grupie nie ma NULL-a, gdy wpis pierwotny ma cechę inną niż podana, a przy
    braku cechy na wpisie pierwotnym, gdy któryś wiersz grupy ma inną wartość niż podana.
    Zmiana cechy zapisanego wpisu to sprawa księgi, nie edycji. Zwraca wpis po zapisie."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            wpis = _wpis_o_id(conn, id_wpisu)
            if wpis is None:
                raise NieprawidloweDaneError(
                    f"Nie ma wpisu nr {id_wpisu} w ewidencji ryczałtu.", kod="ryczalt.korekta_brak_wpisu"
                )
            if wpis.punkt != podatki_ryczalt.PUNKT_PROGOWY:
                raise NieprawidloweDaneError(
                    f"Cecha najmu prywatnego dotyczy punktu 4, a wpis nr {id_wpisu} ma punkt {wpis.punkt}.",
                    kod="ryczalt.najem_nie_dotyczy",
                )
            pierwotny = wpis if wpis.korygowany_id is None else _wpis_o_id(conn, wpis.korygowany_id)
            if pierwotny is None:
                raise NieprawidloweDaneError(
                    f"Nie ma wpisu pierwotnego nr {wpis.korygowany_id}, którego korektą jest wpis nr {id_wpisu}.",
                    kod="ryczalt.korekta_brak_wpisu",
                )
            if wpis.korygowany_id is not None and pierwotny.najem_prywatny is None:
                raise NieprawidloweDaneError(
                    f"Wpis nr {id_wpisu} jest korektą wpisu nr {pierwotny.id}, który nie ma cechy najmu prywatnego. "
                    f"CO ZROBIĆ: ustal ją na wpisie nr {pierwotny.id} poleceniem "
                    f"`ryczalt przychod najem-ustaw --id {pierwotny.id} --najem tak|nie`.",
                    kod="ryczalt.korekta_korekty",
                )
            grupa = conn.execute(
                "SELECT id, najem_prywatny FROM ryczalt_przychod WHERE id = ? OR korygowany_id = ? ORDER BY id",
                (pierwotny.id, pierwotny.id),
            ).fetchall()
            if all(cecha is not None for _, cecha in grupa):
                raise NieprawidloweDaneError(
                    f"Wpis nr {pierwotny.id} ma już ustaloną cechę najmu prywatnego.", kod="ryczalt.najem_ustalony"
                )
            # Cecha wpisu pierwotnego rozstrzyga o zgodności. Korekta z inną wartością obok NULL-a nie blokuje jego uzupełnienia.
            if pierwotny.najem_prywatny is not None:
                if pierwotny.najem_prywatny != najem_prywatny:
                    raise NieprawidloweDaneError(
                        f"Wpis nr {pierwotny.id} ma już cechę najmu prywatnego, a podano inną.",
                        kod="ryczalt.najem_ustalony",
                    )
            elif any(cecha is not None and cecha != int(najem_prywatny) for _, cecha in grupa):
                raise NieprawidloweDaneError(
                    f"Wpis nr {pierwotny.id} i jego korekty mają już cechę najmu prywatnego, a podano inną.",
                    kod="ryczalt.najem_ustalony",
                )
            zmienione = [id_ for id_, cecha in grupa if cecha is None]
            conn.execute(
                "UPDATE ryczalt_przychod SET najem_prywatny = ? "
                "WHERE (id = ? OR korygowany_id = ?) AND najem_prywatny IS NULL",
                (int(najem_prywatny), pierwotny.id, pierwotny.id),
            )
            dziennik.zapisz(
                conn,
                operacja="ryczalt_najem_ustal",
                encja="ryczalt_przychod",
                encja_id=pierwotny.id,
                dane_po={"najem_prywatny": "tak" if najem_prywatny else "nie", "zmienione_id": zmienione},
            )
            return replace(wpis, najem_prywatny=najem_prywatny)


def _wiersze(conn: sqlite3.Connection, od: date, do: date) -> tuple[PrzychodRyczaltu, ...]:
    """Wiersze z datą uzyskania w [od, do], od najstarszego uzyskania (do wyświetlania)."""
    rows = conn.execute(
        f"""
        SELECT {_KOLUMNY_WIERSZA}
          FROM ryczalt_przychod
         WHERE data_uzyskania BETWEEN ? AND ?
         ORDER BY data_uzyskania, id
        """,
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(_z_wiersza(r) for r in rows)


def _wiersze_roku_wg_wpisu(conn: sqlite3.Connection, rok: int) -> tuple[PrzychodRyczaltu, ...]:
    """Wszystkie wiersze roku w kolejności wpisu (`id`). Numer wiersza w pliku JPK to
    jego pozycja w tej kolejności, więc wpis wsteczny nie psuje rosnącego K_1."""
    rows = conn.execute(
        f"""
        SELECT {_KOLUMNY_WIERSZA}
          FROM ryczalt_przychod
         WHERE data_uzyskania BETWEEN ? AND ?
         ORDER BY id
        """,
        (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
    ).fetchall()
    return tuple(_z_wiersza(r) for r in rows)


def ewidencja(conn: sqlite3.Connection, rok: int) -> EwidencjaRyczaltu:
    """Wszystkie przychody roku, od najstarszego. Czysty odczyt."""
    return EwidencjaRyczaltu(rok=rok, wiersze=_wiersze(conn, date(rok, 1, 1), date(rok, 12, 31)))


def _sprawdz_zamkniety_rok_z_obowiazkiem(
    conn: sqlite3.Connection,
    *,
    od: date,
    do: date,
    dzisiaj: date,
    nazwa: str,
    cel: str,
    kod: str,
) -> None:
    """Wspólne warunki CelZlozenia 1 i 2: okres to cały rok podatkowy, rok jest zakończony i podatnik
    podlega obowiązkowi za ten rok. `nazwa` i `cel` idą do komunikatu, `kod` to przedrostek kodu błędu.
    Każdy przypadek to odmowa przed zapisem pliku."""
    rok = od.year
    if od != date(rok, 1, 1) or do != date(rok, 12, 31):
        raise NieprawidloweDaneError(
            f"{nazwa} ({cel}) obejmuje cały rok podatkowy: od 1 stycznia do 31 grudnia {rok}. "
            "Podany okres nie jest całym rokiem. Plik za okres bez tej flagi ma CelZlozenia 0 (na żądanie).",
            kod=f"{kod}_niepelny_rok",
        )
    if dzisiaj <= do:
        raise NieprawidloweDaneError(
            f"Rok {rok} nie jest zakończony (dziś {dzisiaj.isoformat()}). {nazwa} "
            "przysługuje po zakończeniu roku podatkowego.",
            kod=f"{kod}_rok_niezakonczony",
        )
    profil = podatki_profil.obowiazujacy_na_koniec_roku(conn, rok)
    if not _obowiazek_jpk_ewp(profil, rok):
        raise NieprawidloweDaneError(
            f"Podatnik nie podlega obowiązkowi JPK_EWP(4) za {rok} r. Obowiązek: za 2026 r. "
            "tylko przy JPK_V7M (VAT czynny, rozliczenie miesięczne), od 2027 r. dla każdego "
            f"podatnika ryczałtu. Plik z {cel} nie został zapisany.",
            kod=f"{kod}_bez_obowiazku",
        )


def _jest_pierwszy_plik(conn: sqlite3.Connection, *, od: date, do: date) -> bool:
    """Czy dziennik ma zapisany plik CelZlozenia 1 za dokładnie ten okres. Dziennik trzyma
    `dane_po` jako JSON, więc czytamy go tutaj, a nie zapytaniem po polach JSON."""
    for (dane,) in conn.execute("SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'"):
        zapis = json.loads(dane) if dane else {}
        if (
            zapis.get("cel_zlozenia") == jpk_ewp.CEL_PIERWSZE_ZLOZENIE
            and zapis.get("od") == od.isoformat()
            and zapis.get("do") == do.isoformat()
        ):
            return True
    return False


def _sprawdz_pierwsze_zlozenie(conn: sqlite3.Connection, *, od: date, do: date, dzisiaj: date) -> None:
    """Pierwsze złożenie (CelZlozenia 1): cały rok podatkowy, zakończony, z obowiązkiem."""
    _sprawdz_zamkniety_rok_z_obowiazkiem(
        conn,
        od=od,
        do=do,
        dzisiaj=dzisiaj,
        nazwa="Pierwsze złożenie",
        cel="CelZlozenia 1",
        kod="ryczalt.pierwsze_zlozenie",
    )


def _sprawdz_korekte_jpk(conn: sqlite3.Connection, *, od: date, do: date, dzisiaj: date) -> None:
    """Korekta JPK_EWP (CelZlozenia 2) zastępuje obligatoryjny plik za rok, który wcześniej
    zapisano z CelZlozenia 1. Broszura MF: kod 2 dotyczy wyłącznie obligatoryjnego JPK, więc
    oprócz warunków pierwszego złożenia wymaga pierwszego pliku za ten rok w dzienniku."""
    _sprawdz_zamkniety_rok_z_obowiazkiem(
        conn,
        od=od,
        do=do,
        dzisiaj=dzisiaj,
        nazwa="Korekta JPK_EWP",
        cel="CelZlozenia 2",
        kod="ryczalt.korekta",
    )
    if not _jest_pierwszy_plik(conn, od=od, do=do):
        raise NieprawidloweDaneError(
            f"Korekta JPK_EWP (CelZlozenia 2) za {od.year} r. koryguje plik CelZlozenia 1, a w dzienniku "
            "nie ma zapisanego pierwszego pliku za ten rok. Najpierw zapisz plik z flagą pierwszego "
            "złożenia.",
            kod="ryczalt.korekta_bez_pierwotnego",
        )


def zapisz_jpk_ewp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    od: date,
    do: date,
    data_wytworzenia: datetime,
    dzisiaj: date,
    pierwsze_zlozenie: bool,
    korekta: bool = False,
) -> WynikJpkEwp:
    """Generuje JPK_EWP(4) za okres [od, do], waliduje go wobec schematu MF i zapisuje
    plik. Okres obejmuje jeden rok podatkowy. Okres bez wpisów to odmowa: schemat wymaga
    LiczbaWierszy większej od zera, więc pusty plik byłby odrzucony przez urząd.

    `pierwsze_zlozenie` daje CelZlozenia 1 (obligatoryjne złożenie po raz pierwszy).
    Wymaga pełnego, zakończonego roku, za który podatnik podlega obowiązkowi. Bez tej flagi
    plik ma CelZlozenia 0 (na żądanie).

    `korekta` daje CelZlozenia 2: korektę obligatoryjnego pliku za rok, który wcześniej
    zapisano z CelZlozenia 1. Ma te same warunki okresu i obowiązku co pierwsze złożenie,
    a dodatkowo wymaga pierwszego pliku w dzienniku. Obu flag naraz nie przyjmuje.

    Plik nazywa się z okresem i celem, więc ponowne wygenerowanie tego samego okresu
    i celu nadpisuje plik, a inny cel tworzy osobny plik. Każdy zapis ma wpis w dzienniku
    z SHA-256 pliku. Czas wytworzenia musi mieć strefę (`jpk_ewp.czas_utc`)."""
    wytworzenie = jpk_ewp.czas_utc(data_wytworzenia)
    if do < od:
        raise NieprawidloweDaneError(
            "Data końca okresu jest wcześniejsza niż data początku.", kod="ryczalt.okres_odwrocony"
        )
    if od.year != do.year:
        raise NieprawidloweDaneError(
            "Okres przechodzi przez koniec roku. Plik JPK_EWP(4) obejmuje jeden rok podatkowy, "
            "więc wygeneruj osobno za każdy rok.",
            kod="ryczalt.okres_przez_lata",
        )
    if pierwsze_zlozenie and korekta:
        raise NieprawidloweDaneError(
            "Pierwsze złożenie (CelZlozenia 1) i korekta (CelZlozenia 2) to różne cele. Wybierz jeden.",
            kod="ryczalt.cel_sprzeczny",
        )
    if korekta:
        cel = jpk_ewp.CEL_KOREKTA
        _sprawdz_korekte_jpk(conn, od=od, do=do, dzisiaj=dzisiaj)
    elif pierwsze_zlozenie:
        cel = jpk_ewp.CEL_PIERWSZE_ZLOZENIE
        _sprawdz_pierwsze_zlozenie(conn, od=od, do=do, dzisiaj=dzisiaj)
    else:
        cel = jpk_ewp.CEL_NA_ZADANIE

    wybrane = tuple(
        jpk_ewp.WierszEWP(
            lp=lp,
            data_wpisu=w.data_wpisu,
            data_uzyskania=w.data_uzyskania,
            numer_dowodu=w.numer_dowodu,
            kwota=w.kwota,
            stawka_procent=w.stawka_procent,
            nr_ksef=w.nr_ksef,
            kontrahent_kraj=w.kontrahent_kraj,
            kontrahent_id=w.kontrahent_id,
        )
        for lp, w in enumerate(_wiersze_roku_wg_wpisu(conn, od.year), start=1)
        if od <= w.data_uzyskania <= do
    )
    brak_deklaracji = tuple(
        w.id
        for w in _wiersze_roku_wg_wpisu(conn, od.year)
        if od <= w.data_uzyskania <= do and w.bez_kontrahenta is None
    )
    if brak_deklaracji and od.year >= _ROK_PIERWSZEGO_OBOWIAZKU:
        numery = ", ".join(str(n) for n in brak_deklaracji)
        raise NieprawidloweDaneError(
            f"JPK_EWP(4): wpisy nr {numery} nie mają danych kontrahenta (kolumny 5-7 wzoru ewidencji od "
            "1.01.2026 r.). Uzupełnij je poleceniem `ryczalt przychod kontrahent`; program nie zgaduje tych danych.",
            kod="ryczalt.jpk_ewp_brak_kontrahenta",
        )
    if not wybrane:
        raise PodatkiError(
            f"JPK_EWP(4): w okresie od {od.isoformat()} do {do.isoformat()} nie ma żadnego "
            "wpisu ewidencji. Schemat wymaga LiczbaWierszy większej od zera, więc plik bez "
            "wpisów byłby odrzucony; program go nie zapisuje.",
            kod="ryczalt.jpk_ewp_brak_wpisow",
        )
    # Forma sprawdzana na dacie uzyskania każdego wiersza, który trafia do pliku. Profil
    # zaczynający się w trakcie roku nie blokuje więc pliku, a wiersz z czasu bez ryczałtu
    # (po zmianie historii profili) nie przejdzie cicho.
    for dzien in sorted({w.data_uzyskania for w in wybrane}):
        _wymaga_formy_ryczalt(conn, dzien)

    suma = sum((w.kwota for w in wybrane), Decimal("0"))
    if abs(suma) > _MAKS_KWOTA:
        raise NieprawidloweDaneError(
            f"Suma przychodów za okres to {suma}, a schemat JPK_EWP(4) przyjmuje co do wartości "
            f"bezwzględnej najwyżej {_MAKS_KWOTA}. Plik nie został zapisany.",
            kod="ryczalt.suma_za_duza",
        )

    nip = cfg.firma_nip
    email = cfg.podatnik_email or None
    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=od,
        ostatni_dzien_okresu=do,
        data_wytworzenia=wytworzenie.date(),
    )
    xml = jpk_ewp.buduj_xml(
        wybrane,
        nip=nip,
        imie=cfg.podatnik_imie,
        nazwisko=cfg.podatnik_nazwisko,
        data_urodzenia=cfg.podatnik_data_urodzenia,
        email=email,
        kod_urzedu=kod_urzedu,
        data_od=od,
        data_do=do,
        data_wytworzenia=wytworzenie,
        cel_zlozenia=cel,
    )
    jpk_ewp.waliduj(xml, cfg.sciezka("xsd") / jpk_ewp.NAZWA_XSD)

    skrot = hashlib.sha256(xml).hexdigest()
    # Cel w nazwie: plik CelZlozenia 1 i plik CelZlozenia 0 za ten sam okres to dwa osobne
    # pliki, nie nadpisanie jednego drugim.
    sciezka = (
        cfg.sciezka("biezace")
        / str(od.year)
        / "jpk"
        / f"JPK_EWP_{od.isoformat()}_{do.isoformat()}_cel{cel}.xml"
    )

    with operacja(conn, kontekst):
        # Wpis i bajty pliku w jednej transakcji, plik po jej commicie (core.plik_wyniku).
        # Błąd zapisu na dysku zostawia wpis do ponowienia; tu wyjątek idzie jak dotąd jako
        # `PodatkiError` tej usługi, z treścią mówiącą o wpisie i poleceniu `plik ponow`.
        try:
            zapisz_wpis_z_plikiem(
                conn,
                operacja="ryczalt_jpk_ewp_zapisz",
                encja="jpk_ewp",
                sciezka=sciezka,
                bajty=xml,
                dane_po={
                    "od": od.isoformat(),
                    "do": do.isoformat(),
                    "cel_zlozenia": cel,
                    "liczba_wierszy": len(wybrane),
                    "suma": format(suma.quantize(_GROSZ), "f"),
                    "sciezka": str(sciezka),
                    "sha256": skrot,
                },
            )
        except PlikWynikuError as blad:
            raise PodatkiError(str(blad), kod="ryczalt.jpk_ewp_zapis") from blad
    return WynikJpkEwp(
        sciezka=sciezka,
        liczba_wierszy=len(wybrane),
        suma=suma,
        sha256=skrot,
        cel_zlozenia=cel,
    )


#: Zdanie przy każdej zaliczce miesięcznej i kwartalnej: program nie odlicza składek społecznych w miesiącu,
#: bo art. 11 ust. 1 nie podaje miesiąca odliczenia; odlicza je zeznanie roczne, które rozlicza nadpłatę.
TEKST_SKLADKI_SPOLECZNE_W_ZALICZCE = (
    "Składki na ubezpieczenie społeczne nie pomniejszają tej zaliczki; odlicza je zeznanie PIT-28 za rok "
    "(art. 11 ust. 1), które rozlicza ewentualną nadpłatę."
)


@dataclass(frozen=True)
class ZaliczkaRyczaltu:
    miesiac: str
    #: Suma kwot wierszy ewidencji za miesiąc, przed odliczeniem składki.
    przychod: Decimal
    odliczenie_zdrowotnej: Decimal
    #: Ryczałt miesiąca przed obcięciem do zera (art. 21 ust. 1), do grosza; może być ujemny przy korekcie
    #: większej niż przychód miesiąca. Z tych wartości liczy się zaliczka kwartalna, nie `zaliczka`.
    podatek: Decimal
    #: Zaliczka miesięczna do wpłaty, nigdy poniżej zera (przed zaokrągleniem do złotych).
    zaliczka: Decimal


@dataclass(frozen=True)
class SkladkaZdrowotnaRyczaltu:
    miesiac: str
    #: Przychody roku od 1 stycznia do końca miesiąca; od nich liczy się składka (art. 81 ust. 2f).
    przychod_narastajaco: Decimal
    #: Podstawa progu: przychody z działalności bez najmu prywatnego, pomniejszone o składki społeczne
    #: zapłacone (art. 81 ust. 2g). Od niej liczy się składka i idzie do DRA.
    przychod_do_progu: Decimal
    #: Podstawa wymiaru (procent przeciętnego wynagrodzenia), nie dochod z działalności.
    podstawa: Decimal
    #: Stawka składki (9 %), z którą liczy się `skladka`.
    stopa: Decimal
    skladka: Decimal
    #: Powód zerowej składki, gdy miesiąc jest zawieszony w całości; `None`, gdy składka jest liczona.
    powod: str | None = None


@dataclass(frozen=True)
class RozliczenieZdrowotnejRyczaltu:
    rok: int
    miesiace: int
    przychod_roku: Decimal
    #: Podstawa progu roku, jak w `SkladkaZdrowotnaRyczaltu.przychod_do_progu`.
    przychod_do_progu: Decimal
    skladka_roczna: Decimal
    #: Suma wpłat składki zdrowotnej, których dzień wpłaty mieści się w roku.
    zaplacona: Decimal

    @property
    def doplata(self) -> Decimal:
        return self.skladka_roczna - self.zaplacona


def _rok_i_miesiac(miesiac: str) -> tuple[int, int]:
    podatki_wplaty.sprawdz_okres(miesiac)
    rok, nr = int(miesiac[:4]), int(miesiac[5:7])
    if not 1 <= nr <= 12:
        raise NieprawidloweDaneError(
            f"Miesiąc „{miesiac}” ma numer spoza zakresu 01 do 12.", kod="ryczalt.miesiac_zly"
        )
    return rok, nr


def _ostatni_dzien_miesiaca(rok: int, nr: int) -> date:
    return date(rok, nr, calendar.monthrange(rok, nr)[1])


def _suma_kwot(wiersze: tuple[PrzychodRyczaltu, ...]) -> Decimal:
    return sum((w.kwota for w in wiersze), Decimal("0"))


def _pary_kwota_stawka(wiersze: tuple[PrzychodRyczaltu, ...]) -> tuple[tuple[Decimal, Decimal], ...]:
    return tuple((w.kwota, Decimal(w.stawka_procent) / Decimal("100")) for w in wiersze)


def _podzial_najmu(
    wiersze: tuple[PrzychodRyczaltu, ...],
) -> tuple[tuple[PrzychodRyczaltu, ...], tuple[PrzychodRyczaltu, ...]]:
    """Wiersze podzielone na `(przychody z działalności, najem prywatny)`. Najem prywatny to punkt 4
    z cechą najmu (art. 6 ust. 1a). Punkt 4 bez ustalonej cechy odmawia: bez niej nie wiadomo, czy
    odliczać składkę i według którego progu liczyć."""
    for w in wiersze:
        if w.punkt == podatki_ryczalt.PUNKT_PROGOWY and w.najem_prywatny is None:
            raise PodatkiError(
                f"Wpis nr {w.id} punktu 4 nie ma ustalonej cechy najmu prywatnego (art. 6 ust. 1a). "
                f"CO ZROBIĆ: ustal ją poleceniem `ryczalt przychod najem-ustaw --id {w.id} --najem tak|nie`, "
                "w oknie Ryczałt przyciskiem „Cecha najmu wpisu…” albo na stronie Ryczałt w sekcji "
                "„Cecha najmu wpisu punktu 4”.",
                kod="ryczalt.najem_nieustalony",
            )
    najem = tuple(w for w in wiersze if w.punkt == podatki_ryczalt.PUNKT_PROGOWY and w.najem_prywatny)
    dzialalnosc = tuple(w for w in wiersze if not (w.punkt == podatki_ryczalt.PUNKT_PROGOWY and w.najem_prywatny))
    return dzialalnosc, najem


def _zaliczki_roku_do(conn: sqlite3.Connection, rok: int, nr: int) -> list[ZaliczkaRyczaltu]:
    """Zaliczki za każdy miesiąc od stycznia do `nr` włącznie. Odliczenie składki zdrowotnej
    (art. 11 ust. 1a) idzie narastająco, więc miesiąc liczy się po poprzednich. Odliczenie i jego
    rozkład na stawki biorą tylko przychody z art. 6 ust. 1; najem prywatny (punkt 4) płaci zaliczkę
    bez odliczenia. Składka liczy się tylko za okresy na ryczałcie."""
    odliczona = Decimal("0")
    wyniki: list[ZaliczkaRyczaltu] = []
    for m in range(1, nr + 1):
        okres = f"{rok}-{m:02d}"
        wiersze = _wiersze(conn, date(rok, m, 1), _ostatni_dzien_miesiaca(rok, m))
        art_6, najem = _podzial_najmu(wiersze)
        zaplacona = podatki_wplaty.suma_zaplacona_do_miesiaca(
            conn,
            rodzaj=podatki_wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            rok=rok,
            do_miesiaca=okres,
            forma="ryczalt",
        )
        odliczenie = podatki_ryczalt.odliczenie_zdrowotnej(zaplacona, odliczona, _suma_kwot(art_6), rok)
        odliczona += odliczenie
        pary_art_6 = _pary_kwota_stawka(art_6)
        pary_najem = _pary_kwota_stawka(najem)
        podatek = podatki_ryczalt.podatek_miesiaca(pary_art_6, odliczenie) + podatki_ryczalt.podatek_miesiaca(
            pary_najem, Decimal("0")
        )
        zaliczka = podatki_ryczalt.zaliczka_miesieczna(pary_art_6, odliczenie) + podatki_ryczalt.zaliczka_miesieczna(
            pary_najem, Decimal("0")
        )
        wyniki.append(
            ZaliczkaRyczaltu(
                miesiac=okres,
                przychod=_suma_kwot(wiersze),
                odliczenie_zdrowotnej=odliczenie,
                podatek=podatek,
                zaliczka=zaliczka,
            )
        )
    return wyniki


def sposob_wplat(conn: sqlite3.Connection, *, miesiac: str) -> str:
    """`miesieczna` albo `kwartalna` z profilu obowiązującego dnia rozstrzygnięcia miesiąca `miesiac` (RRRR-MM).
    Zaleglosci i skrzynka biorą sposób stąd, a nie z drugiej kopii reguły."""
    dzien = _dzien_formy(conn, miesiac)
    _wymaga_formy_ryczalt(conn, dzien)
    return podatki_profil.obowiazujacy(conn, dzien).wplaty_ryczaltu


def _do_zlotych(kwota: Decimal) -> Decimal:
    """Kwota do wpłaty w pełnych złotych (art. 63 § 1 Ordynacji podatkowej: od 50 groszy w górę)."""
    return kwota.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def wplaty_kwartalne(conn: sqlite3.Connection, *, miesiac: str) -> bool:
    """Czy ryczałt za `miesiac` (RRRR-MM) płaci się kwartalnie (art. 21 ust. 1a), wg profilu obowiązującego tego dnia.
    Wymaga formy ryczałtu na ten dzień, więc wołać tylko dla okresów, które nią są."""
    return sposob_wplat(conn, miesiac=miesiac) == "kwartalna"


def zaliczka_miesiaca(conn: sqlite3.Connection, *, miesiac: str) -> ZaliczkaRyczaltu:
    """Ryczałt za `miesiac` (RRRR-MM) z ewidencji (art. 21 ust. 1) po odliczeniu 50 % składek
    zdrowotnych zapłaconych do końca miesiąca (art. 11 ust. 1a). Wymaga formy ryczałtu na
    pierwszy dzień miesiąca. Profil z wpłatami kwartalnymi odmawia: wtedy zaliczkę liczy się
    za kwartał (`zaliczka_kwartalna`), a miesięczna byłaby inną kwotą niż ta, którą podatnik wpłaca. Czysty odczyt."""
    rok, nr = _rok_i_miesiac(miesiac)
    if sposob_wplat(conn, miesiac=miesiac) == "kwartalna":
        raise PodatkiError(
            f"Profil na {miesiac} ma wpłaty ryczałtu kwartalne (art. 21 ust. 1a): zaliczkę liczy się "
            "za kwartał, poleceniem `ryczalt zaliczka-kwartalna`.",
            kod="ryczalt.wplaty_kwartalne",
        )
    zaliczka = _zaliczki_roku_do(conn, rok, nr)[-1]
    return replace(zaliczka, zaliczka=_do_zlotych(zaliczka.zaliczka))


@dataclass(frozen=True)
class ZaliczkaKwartalnaRyczaltu:
    rok: int
    kwartal: int
    #: Trzy miesiące kwartału z tej samej kalkulacji co miesięczna (odliczenie narastająco). Ich `podatek`
    #: nie jest kwotą do wpłaty: płatna jest tylko suma kwartału.
    miesiace: tuple[ZaliczkaRyczaltu, ...]
    #: Kwota, którą podatnik wpłaca za kwartał: ryczałt z wierszy całego kwartału, obcięty do zera i zaokrąglony do złotych.
    zaliczka: Decimal
    termin: date
    #: Podstawa prawa do wpłat kwartalnych (art. 21 ust. 1b) zapisana z wynikiem.
    podstawa: str
    tytul_przelewu: str


def miesiac_pierwszego_przychodu(conn: sqlite3.Connection, *, rok: int) -> str | None:
    """Miesiąc ('RRRR-MM') pierwszego przychodu w ewidencji ryczałtu w `rok` albo `None`, gdy
    ewidencja nie ma w tym roku żadnego wpisu. Korekty (`korygowany_id`) nie są przychodem pierwszym."""
    wiersz = conn.execute(
        "SELECT MIN(data_uzyskania) FROM ryczalt_przychod "
        "WHERE korygowany_id IS NULL AND data_uzyskania BETWEEN ? AND ?",
        (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
    ).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return str(wiersz[0])[:7]


def _przychod_roku_do_limitu(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Przychód roku z działalności do limitu z art. 21 ust. 1b: wpisy minus korekty wpisami (korekta niesie
    kwotę ujemną). Najem prywatny (punkt 4 z cechą najmu, art. 6 ust. 1a) odpada, bo limit dotyczy przychodów
    z działalności prowadzonej samodzielnie, a najem prywatny to najem składników majątku niezwiązanych
    z działalnością gospodarczą. Punkt 4 bez ustalonej cechy odmawia (`_podzial_najmu`), bo bez niej nie wiadomo,
    co odjąć od limitu.
    Kwot zmniejszeń z art. 11 ust. 4, 5, 8 i 9 ustawa nie uwzględnia w limicie, a program nie prowadzi ich jako
    osobnego rodzaju wpisu: korekta wpisem to zwykła korekta i obniża przychód roku."""
    dzialalnosc, _najem = _podzial_najmu(_wiersze(conn, date(rok, 1, 1), date(rok, 12, 31)))
    return _suma_kwot(dzialalnosc)


def _dzien_formy(conn: sqlite3.Connection, okres: str) -> date:
    """Dzień, którym rozstrzyga się forma za `okres` (RRRR-MM): tak jak w składkach i PIT
    (`profil.dzien_profilu_w_okresie`), z początkiem działalności z profilu. W miesiącu startu to dzień startu."""
    return podatki_profil.dzien_profilu_w_okresie(okres, podatki_profil.poczatek_dzialalnosci(conn, None))


def _przed_startem(conn: sqlite3.Connection, rok: int, nr: int) -> bool:
    """Czy miesiąc `rok`-`nr` kończy się przed rozpoczęciem działalności: wtedy nie ma formy ani składki."""
    return _ostatni_dzien_miesiaca(rok, nr) < podatki_profil.poczatek_dzialalnosci(conn, None)


def _pierwszy_dzien_roku(conn: sqlite3.Connection, rok: int) -> date:
    """1 stycznia roku albo dzień rozpoczęcia działalności, gdy przypada później (art. 7)."""
    return max(date(rok, 1, 1), podatki_profil.poczatek_dzialalnosci(conn, None))


def _przychod_roku_znany(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy program ma cały przychód roku `rok` z działalności (art. 21 ust. 1b): każdy miesiąc od startu
    jest na ryczałcie i ewidencja ma wpisy. Inna forma albo brak wpisów znaczy, że część przychodu jest poza
    programem, a suma z ewidencji byłaby zgadywaniem."""
    for m in range(1, 13):
        if _przed_startem(conn, rok, m):
            continue
        if podatki_deklaracja.forma_w_okresie(conn, f"{rok:04d}-{m:02d}") != _FORMA_RYCZALT:
            return False
    wpis = conn.execute(
        "SELECT 1 FROM ryczalt_przychod WHERE korygowany_id IS NULL AND data_uzyskania BETWEEN ? AND ? LIMIT 1",
        (date(rok, 1, 1).isoformat(), date(rok, 12, 31).isoformat()),
    ).fetchone()
    return wpis is not None


#: Encja dziennika dla potwierdzenia kompletności przychodu roku (art. 21 ust. 1b), wzorem `podmiot.pkd`.
_ENCJA_PRZYCHODU_ROKU = "ryczalt_przychod_roku"


def _przychod_roku_potwierdzony(conn: sqlite3.Connection, rok: int) -> bool:
    return any(json.loads(str(w["dane_po"]))["rok"] == rok for w in dziennik.wpisy(conn, _ENCJA_PRZYCHODU_ROKU))


def potwierdz_przychod_roku(conn: sqlite3.Connection, *, rok: int, kontekst: Kontekst) -> None:
    """Człowiek potwierdza, że ewidencja ryczałtu za `rok` ma cały przychód z działalności, choć pierwszy wpis jest
    po stycznii. Bez tego potwierdzenia suma roku nie wchodzi do limitu wpłat kwartalnych następnego roku."""
    pierwszy = miesiac_pierwszego_przychodu(conn, rok=rok)
    if pierwszy is None:
        raise NieprawidloweDaneError(
            f"Ewidencja ryczałtu za {rok} r. nie ma wpisów, więc nie ma czego potwierdzać.",
            kod="ryczalt.przychod_roku_brak_wpisow",
        )
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            operacja="ryczalt_przychod_roku_potwierdzony",
            encja=_ENCJA_PRZYCHODU_ROKU,
            dane_po={"rok": rok, "pierwszy_miesiac": pierwszy},
        )


def _podstawa_wplat_kwartalnych(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, kurs_euro: Decimal | None
) -> str:
    """Prawo do wpłat kwartalnych (art. 21 ust. 1b): rozpoczęcie działalności w roku (art. 7) albo
    przychód roku poprzedniego do 200 000 euro. Drugi warunek wymaga kursu NBP z pierwszego dnia roboczego
    października roku poprzedniego (art. 4 ust. 2 ustawy). Kurs podaje człowiek: `kurs_euro` z `--kurs-euro`
    albo kurs potwierdzony na rok (`maly-podatnik kurs zapisz`), ten sam dzień kursu co w
    `podatki.maly_podatnik.dzien_kursu`. Program nie pobiera kursu sam i nie zgaduje go. Przychodu roku poprzedniego
    nie wolno sumować z samej ewidencji ryczałtu, jeśli rok nie był w całości na ryczałcie."""
    if cfg.data_rozpoczecia.year == rok:
        return f"rozpoczęcie działalności w {rok} r. (art. 21 ust. 1b w zw. z art. 7)"
    if kurs_euro is None:
        potwierdzony = podatki_maly.kurs_potwierdzony(conn, rok)
        if potwierdzony is None:
            raise NieprawidloweDaneError(
                f"Wpłaty kwartalne przy działalności rozpoczętej przed {rok} r. wymagają sprawdzenia limitu "
                f"200 000 euro za {rok - 1} r. (art. 21 ust. 1b). Podaj kurs NBP euro z pierwszego dnia roboczego "
                f"października {rok - 1} r. (`--kurs-euro`) albo potwierdź go poleceniem "
                f"`maly-podatnik kurs zapisz --rok {rok}`.",
                kod="ryczalt.kurs_wymagany",
            )
        kurs_euro = potwierdzony.kurs
    pierwszy = miesiac_pierwszego_przychodu(conn, rok=rok - 1)
    if not _przychod_roku_znany(conn, rok - 1) or pierwszy is None:
        raise PodatkiError(
            f"Program nie zna całego przychodu za {rok - 1} r.: rok nie był w całości na ryczałcie z ewidencją "
            "w programie. Limit 200 000 euro liczy przychody z działalności prowadzonej samodzielnie "
            "(art. 21 ust. 1b), więc program nie zgaduje sumy. Wpłaty kwartalne nie są przyznane, zostają miesięczne.",
            kod="ryczalt.przychod_roku_poprzedniego_nieznany",
        )
    oczekiwany = max(date(rok - 1, 1, 1), cfg.data_rozpoczecia)
    if pierwszy > f"{oczekiwany:%Y-%m}" and not _przychod_roku_potwierdzony(conn, rok - 1):
        raise PodatkiError(
            f"Ewidencja ryczałtu za {rok - 1} r. ma pierwszy przychód dopiero w {pierwszy}, a działalność na "
            f"ryczałcie była od {oczekiwany:%Y-%m}. Program nie wie, czy przychody wcześniejszych miesięcy są poza "
            f"ewidencją, więc suma z ewidencji od {pierwszy} wymaga potwierdzenia kompletności. Potwierdź ją "
            f"przyciskiem „Potwierdź kompletność roku” w oknie albo na stronie Ryczałt, wybierając rok {rok - 1}, "
            f"albo poleceniem `ryczalt przychod-roku potwierdz --rok {rok - 1}`.",
            kod="ryczalt.przychod_roku_do_potwierdzenia",
        )
    limit_zl = przelicz_na_zlote(_LIMIT_WPLAT_KWARTALNYCH_EURO, kurs_euro)
    przychod = _przychod_roku_do_limitu(conn, rok - 1)
    if przychod > limit_zl:
        raise PodatkiError(
            f"Przychód ryczałtu za {rok - 1} r. ({przychod} zł) przekracza 200 000 euro, czyli {limit_zl} zł "
            f"przy kursie {kurs_euro}. Wpłaty kwartalne nie są dla tego podatnika (art. 21 ust. 1b): zostają miesięczne.",
            kod="ryczalt.limit_wplat_kwartalnych",
        )
    return (
        f"przychód {rok - 1} r. {przychod} zł nie przekracza 200 000 euro "
        f"({limit_zl} zł przy kursie {kurs_euro}), suma z ewidencji od {pierwszy}"
    )


def zaliczka_kwartalna_z_tekstu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, kwartal: int, kurs_euro: str | None
) -> ZaliczkaKwartalnaRyczaltu:
    """Wejście z formularza i z CLI: kurs euro jako tekst, z przecinkiem albo kropką, pusty albo `None`
    to brak kursu. Okno, strona i CLI wołają tę funkcję przez `klienci.polecenia`."""
    kurs: Decimal | None = None
    if kurs_euro is not None and kurs_euro.strip():
        try:
            kurs = Decimal(kurs_euro.strip().replace(",", "."))
        except InvalidOperation:
            raise NieprawidloweDaneError(
                "Kurs euro ma być liczbą, np. 4,3770.", kod="ryczalt.kurs_zly"
            ) from None
    return zaliczka_kwartalna(cfg, conn, rok=rok, kwartal=kwartal, kurs_euro=kurs)


def zaliczka_kwartalna(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kwartal: int,
    kurs_euro: Decimal | None,
) -> ZaliczkaKwartalnaRyczaltu:
    """Ryczałt za kwartał z ewidencji (art. 21 ust. 1a): liczony z wierszy całego kwartału, a nie z
    trzech obciętych miesięcy, bo korekta w jednym miesiącu zmniejsza cały kwartał. Wymaga profilu z wpłatami kwartalnymi przez wszystkie trzy
    miesiące i prawa z art. 21 ust. 1b. Czysty odczyt."""
    if kwartal not in (1, 2, 3, 4):
        raise NieprawidloweDaneError("Kwartał to liczba od 1 do 4.", kod="ryczalt.kwartal_zly")
    if kurs_euro is not None and kurs_euro <= 0:
        raise NieprawidloweDaneError("Kurs euro musi być większy od zera.", kod="ryczalt.kurs_niedodatni")
    ostatni_miesiac = 3 * kwartal
    # Miesiące przed rozpoczęciem działalności nie mają profilu ani sposobu wpłat, więc nie wchodzą do sprawdzenia
    # i do zaliczki.
    miesiace_kwartalu = [
        nr for nr in range(ostatni_miesiac - 2, ostatni_miesiac + 1) if not _przed_startem(conn, rok, nr)
    ]
    if not miesiace_kwartalu:
        raise PodatkiError(
            f"Kwartał {kwartal} {rok} r. kończy się przed rozpoczęciem działalności: za ten kwartał nie ma zaliczki.",
            kod="ryczalt.kwartal_przed_startem",
        )
    for nr in miesiace_kwartalu:
        if sposob_wplat(conn, miesiac=f"{rok:04d}-{nr:02d}") != "kwartalna":
            raise PodatkiError(
                f"Profil na {rok}-{nr:02d} ma wpłaty ryczałtu miesięczne. Zaliczkę za kwartał wpłaca się "
                "przy profilu z wpłatami kwartalnymi (art. 21 ust. 1a): ustaw je w profilu podatkowym.",
                kod="ryczalt.wplaty_miesieczne",
            )
    podstawa = _podstawa_wplat_kwartalnych(cfg, conn, rok, kurs_euro)
    miesiace = tuple(
        m for m in _zaliczki_roku_do(conn, rok, ostatni_miesiac)[-3:] if int(m.miesiac[5:7]) in miesiace_kwartalu
    )
    return ZaliczkaKwartalnaRyczaltu(
        rok=rok,
        kwartal=kwartal,
        miesiace=miesiace,
        zaliczka=_do_zlotych(max(sum((m.podatek for m in miesiace), Decimal("0")), Decimal("0"))),
        termin=terminarz_model.termin_zaliczki_za_okres(f"{rok:04d}-{ostatni_miesiac:02d}").data,
        podstawa=podstawa,
        tytul_przelewu=podatki_mikrorachunek.tytul_przelewu(
            podatki_mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU, rok=rok, kwartal=kwartal, nip=cfg.firma_nip
        ),
    )


def przychod_do_progu(conn: sqlite3.Connection, *, do_miesiaca: str) -> Decimal:
    """Podstawa progu składki zdrowotnej ryczałtu narastająco do `do_miesiaca` (RRRR-MM) włącznie:
    przychody z działalności roku, bez najmu prywatnego (art. 6 ust. 1a), pomniejszone o składki
    społeczne właściciela zapłacone do końca tego miesiąca za okresy na ryczałcie (art. 81 ust. 2g
    ustawy o świadczeniach). Składki wyższe od przychodu nie dają ujemnej podstawy: wynik poniżej zera
    to 0 zł, bo DRA (blok XI p13) i KEDU nie przyjmują kwoty ujemnej. To jedyna funkcja, która tu liczy:
    składkę miesięczną, roczną i DRA biorą tę samą kwotę."""
    rok, nr = _rok_i_miesiac(do_miesiaca)
    wiersze = _wiersze(conn, date(rok, 1, 1), _ostatni_dzien_miesiaca(rok, nr))
    dzialalnosc, _najem = _podzial_najmu(wiersze)
    skladki = podatki_wplaty.suma_zaplacona_do_miesiaca(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        rok=rok,
        do_miesiaca=do_miesiaca,
        forma="ryczalt",
    )
    return max(Decimal("0"), _suma_kwot(dzialalnosc) - skladki)


def przychod_miesiaca(conn: sqlite3.Connection, *, miesiac: str) -> Decimal:
    """Przychody ewidencji za sam `miesiac` (RRRR-MM), bez narastania. Czyta go zaległości dla miesięcy zawieszenia,
    bo za taki okres zaliczki nie ma, a przychód i tak do niej wchodzi (art. 21 ust. 1g ustawy o ryczałcie). Czysty odczyt."""
    rok, nr = _rok_i_miesiac(miesiac)
    return _suma_kwot(_wiersze(conn, date(rok, nr, 1), _ostatni_dzien_miesiaca(rok, nr)))


def skladka_zdrowotna_miesiaca(conn: sqlite3.Connection, *, miesiac: str) -> SkladkaZdrowotnaRyczaltu:
    """Składka zdrowotna ryczałtu należna za `miesiac` (RRRR-MM), liczona od podstawy progu
    (`przychod_do_progu`) narastająco od stycznia do końca tego miesiąca (art. 81 ust. 2f). Czysty odczyt."""
    rok, nr = _rok_i_miesiac(miesiac)
    _wymaga_formy_ryczalt(conn, _dzien_formy(conn, miesiac))
    przychod = _suma_kwot(_wiersze(conn, date(rok, 1, 1), _ostatni_dzien_miesiaca(rok, nr)))
    do_progu = przychod_do_progu(conn, do_miesiaca=miesiac)
    podstawa = podatki_ryczalt.podstawa_zdrowotna_ryczalt_miesieczna(rok, do_progu)
    stopa = podatki_ryczalt.stawka_zdrowotna_ryczalt(rok)
    # Zawieszenie obejmujące cały miesiąc zeruje składkę, jak w zaległościach; zawieszenie części miesiąca jej nie rusza.
    zawieszony = podatki_profil.zawieszony_caly_okres(conn, date(rok, nr, 1), _ostatni_dzien_miesiaca(rok, nr))
    return SkladkaZdrowotnaRyczaltu(
        miesiac=miesiac,
        przychod_narastajaco=przychod,
        przychod_do_progu=do_progu,
        podstawa=podstawa,
        stopa=stopa,
        skladka=Decimal("0") if zawieszony else podatki_ryczalt.skladka_zdrowotna_ryczalt_miesieczna(rok, do_progu),
        powod="działalność zawieszona cały miesiąc" if zawieszony else None,
    )


def rozliczenie_zdrowotnej_roku(
    conn: sqlite3.Connection, *, rok: int, miesiace: int
) -> RozliczenieZdrowotnejRyczaltu:
    """Roczna składka zdrowotna ryczałtu (art. 81 ust. 2e i 2g) i dopłata względem wpłat
    roku. `miesiace` to liczba miesięcy podlegania ubezpieczeniu w roku; program nie wyprowadza
    jej z ewidencji, więc podaje ją wołający. Czysty odczyt."""
    _wymaga_formy_ryczalt(conn, _pierwszy_dzien_roku(conn, rok))
    przychod = _suma_kwot(_wiersze(conn, date(rok, 1, 1), date(rok, 12, 31)))
    do_progu = przychod_do_progu(conn, do_miesiaca=f"{rok}-12")
    skladka_roczna = podatki_ryczalt.skladka_roczna_zdrowotna_ryczalt(rok, miesiace, do_progu)
    # Art. 81 ust. 2j: różnica wobec składek za poszczególne miesiące roku, więc wpłaty liczone są za okresy,
    # a nie według dnia przelewu. Grudzień zapłacony w styczniu należy do roku, którego dotyczy.
    zaplacona = podatki_wplaty.suma_zaplacona_za_okresy_do(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        rok=rok,
        do_miesiaca=f"{rok}-12",
        forma="ryczalt",
    )
    return RozliczenieZdrowotnejRyczaltu(
        rok=rok,
        miesiace=miesiace,
        przychod_roku=przychod,
        przychod_do_progu=do_progu,
        skladka_roczna=skladka_roczna,
        zaplacona=zaplacona,
    )


@dataclass(frozen=True)
class Pit28Ryczaltu:
    rok: int
    #: Przychód roku z ewidencji, wszystkie punkty, przed odliczeniem składki.
    przychod_roku: Decimal
    #: Suma 12 zaliczek miesięcznych z ewidencji (art. 21 ust. 1), po odliczeniu składki.
    zaliczki_roku: Decimal
    #: Połowa składki zdrowotnej zapłaconej w roku, najwyżej przychód roku z art. 6 ust. 1 (art. 11 ust. 1a), poz. 105.
    odliczenie_zdrowotnej_roku: Decimal
    #: Składki na ubezpieczenie społeczne zapłacone w roku za okresy na ryczałcie (art. 11 ust. 1), poz. 98.
    skladki_spoleczne_roku: Decimal
    #: Przychód roku według stawki w procentach (np. 17), bez punktu 4, czyli bez najmu prywatnego.
    przychod_wg_stawki: dict[Decimal, Decimal]
    #: Przychód punktu 4 (najem prywatny): zeznanie XML go nie obsługuje, wydruk pokazuje sumę.
    przychod_pkt_4: Decimal
    #: Zaliczka za każdy miesiąc w groszach (art. 21 ust. 1), przed zaokrągleniem do pełnych złotych.
    zaliczki_miesieczne: tuple[Decimal, ...]
    #: Zaliczki WPŁACONE za każdy miesiąc roku z wpłat rodzaju `zaliczka_ryczaltu` (PIT-28 poz. 236 to ich suma).
    wplacone_zaliczki_miesieczne: tuple[Decimal, ...]


KOD_PIT28_XML_NAJEM = "ryczalt.pit28_xml_najem"
KOD_PIT28_XML_SPOSOB = "ryczalt.pit28_xml_sposob_mieszany"
KOD_PIT28_XML_ADRES = "ryczalt.pit28_xml_brak_adresu"
KOD_PIT28_XML_ULGI = "ryczalt.pit28_xml_ulgi_czesci_b"


def _miesiace_ryczaltu(conn: sqlite3.Connection, rok: int) -> list[str]:
    """Miesiące `rok` z formą ryczałtu. Tylko za nie składki społeczne wchodzą do PIT-28,
    więc tylko za nie kontroluje się zapłatę. Miesiące przed rozpoczęciem działalności nie mają profilu i nie są w zeznaniu."""
    miesiace = [f"{rok:04d}-{m:02d}" for m in range(1, 13) if not _przed_startem(conn, rok, m)]
    return [m for m in miesiace if podatki_deklaracja.forma_w_okresie(conn, m) == _FORMA_RYCZALT]


def _zaliczki_pit_na_ryczalcie(conn: sqlite3.Connection, rok: int) -> tuple[str, ...]:
    """Okresy roku na ryczałcie, za które wpłacono zaliczkę PIT-36L. PIT-28 poz. 236 ich nie bierze,
    więc bez odmowy kwota znikniełaby z zeznania bez śladu."""
    pit = podatki_wplaty.sumy_po_okresach(conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT, rok=rok)
    okresy = []
    for okres in sorted(pit):
        if pit[okres] == 0:
            continue
        profil = podatki_profil.na_dzien_albo_brak(conn, _dzien_formy(conn, okres))
        if profil is not None and profil.forma_opodatkowania == _FORMA_RYCZALT:
            okresy.append(okres)
    return tuple(okresy)


def _wplacone_zaliczki_roku(conn: sqlite3.Connection, rok: int) -> tuple[Decimal, ...]:
    """Zaliczki ryczałtu WPŁACONE za każdy miesiąc roku (per okres, nie per dzień przelewu, art. 21 ust. 1).
    Brak wpłat to zera, a nie wyliczenie: PIT-28 poz. 236 pokazuje tylko to, co zapłacono. Wpłata zaliczki
    PIT-36L za miesiąc na ryczałcie odmawia: program nie zgaduje, czy to błąd rodzaju, czy inna forma."""
    na_ryczalcie = _zaliczki_pit_na_ryczalcie(conn, rok)
    if na_ryczalcie:
        # Wpłaty szuka się po okresie, nie po roku przelewu: zaliczka za grudzień zapłacona w styczniu też blokuje.
        numery = [w.id for w in podatki_wplaty.lista(conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT) if w.okres in na_ryczalcie]
        polecenia = "; ".join(f"`podatki wplata przeklasyfikuj --id {n} --potwierdzam`" for n in numery)
        raise PodatkiError(
            f"Wpłaty zaliczki PIT-36L za miesiące na ryczałcie w {rok} r.: {', '.join(na_ryczalcie)}. "
            "PIT-28 bierze tylko wpłaty zaliczki ryczałtu, więc te kwoty byłyby pominięte. "
            f"CO ZROBIĆ: po potwierdzeniu, że wpłata była zaliczką ryczałtu za ten miesiąc, przeklasyfikuj każdą z nich: {polecenia}. "
            "W oknie Podatki zaznacz wpłatę i wybierz „Zmień na zaliczkę ryczałtu”; na stronie Podatki jest ten sam przycisk przy wpłacie.",
            kod="ryczalt.wplata_pit_na_ryczalcie",
        )
    wplacone = podatki_wplaty.sumy_po_okresach(
        conn, rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_RYCZALTU, rok=rok
    )
    return tuple(wplacone.get(f"{rok}-{m:02d}", Decimal("0")) for m in range(1, 13))


def pit28_roczny(
    conn: sqlite3.Connection, *, rok: int, data_zakonczenia: date | None = None
) -> Pit28Ryczaltu:
    """Dane do PIT-28 za `rok` z ewidencji: przychód, suma zaliczek miesięcznych i odliczenie
    składki, a przy zeznaniu XML także przychód według stawek. Czysty odczyt; wymaga formy
    ryczałtu od 1 stycznia roku albo od startu działalności. Odmawia, gdy składka społeczna za miesiąc na ryczałcie nie
    jest zapłacona w całości, tak jak PIT-36L: inaczej poz. 98 byłaby zaniżona bez ostrzeżenia."""
    _wymaga_formy_ryczalt(conn, _pierwszy_dzien_roku(conn, rok))
    podatki_skladki_spoleczne.sprawdz_zaplacone_za_miesiace(
        conn, rok=rok, miesiace=_miesiace_ryczaltu(conn, rok), data_zakonczenia=data_zakonczenia
    )
    zaliczki = _zaliczki_roku_do(conn, rok, 12)
    wiersze = _wiersze(conn, date(rok, 1, 1), date(rok, 12, 31))
    art_6, najem = _podzial_najmu(wiersze)
    zaplacona = podatki_wplaty.suma_zaplacona_do_miesiaca(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        rok=rok,
        do_miesiaca=f"{rok}-12",
        forma="ryczalt",
    )
    skladki_spoleczne = podatki_wplaty.suma_zaplacona_do_miesiaca(
        conn,
        rodzaj=podatki_wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        rok=rok,
        do_miesiaca=f"{rok}-12",
        forma="ryczalt",
    )
    wg_stawki: dict[Decimal, Decimal] = {}
    for w in art_6:
        stawka = Decimal(w.stawka_procent)
        wg_stawki[stawka] = wg_stawki.get(stawka, Decimal("0")) + w.kwota
    pkt_4 = _suma_kwot(najem)
    return Pit28Ryczaltu(
        rok=rok,
        przychod_roku=_suma_kwot(wiersze),
        zaliczki_roku=sum((z.zaliczka for z in zaliczki), Decimal("0")),
        odliczenie_zdrowotnej_roku=podatki_ryczalt.odliczenie_zdrowotnej_roku(zaplacona, _suma_kwot(art_6), rok),
        skladki_spoleczne_roku=skladki_spoleczne,
        przychod_wg_stawki=wg_stawki,
        przychod_pkt_4=pkt_4,
        zaliczki_miesieczne=tuple(z.zaliczka for z in zaliczki),
        wplacone_zaliczki_miesieczne=_wplacone_zaliczki_roku(conn, rok),
    )


def tekst_pit28(dane: Pit28Ryczaltu) -> str:
    """Wydruk tekstowy danych do PIT-28. Kwoty bez zaokrągleń do pełnych złotych i bez
    wpłat, bo wzór PIT-28 za rok nie jest w programie; wydruk nie jest zeznaniem."""
    return "\n".join(
        [
            f"PIT-28 (ryczałt) za {dane.rok}: wydruk z ewidencji, nie zeznanie.",
            f"Przychód roku: {formatuj_kwote(dane.przychod_roku)} zł",
            "Zaliczki miesięczne (art. 21 ust. 1), suma 12 miesięcy: "
            f"{formatuj_kwote(dane.zaliczki_roku)} zł",
            "Odliczona połowa składki zdrowotnej (art. 11 ust. 1a): "
            f"{formatuj_kwote(dane.odliczenie_zdrowotnej_roku)} zł",
            "Składki na ubezpieczenie społeczne zapłacone w roku (art. 11 ust. 1): "
            f"{formatuj_kwote(dane.skladki_spoleczne_roku)} zł",
            "Zaokrąglenia do pełnych złotych i wpłaty zaliczek nie są w tym wydruku.",
            f"Symbol wpłaty zaliczki ryczałtu w mikrorachunku: {podatki_mikrorachunek.SYMBOL_ZALICZKA_RYCZALTU}.",
        ]
    )


@dataclass(frozen=True)
class ZeznaniePit28Xml:
    rok: int
    sciezka: Path
    ryczalt_nalezny: Decimal
    zaliczki_wplacone: Decimal
    do_zaplaty: Decimal
    nadplata: Decimal


def tekst_zeznania_pit28(zeznanie: ZeznaniePit28Xml, *, miejsce: str) -> str:
    """Komunikat po zapisie zeznania: miejsce pliku (`miejsce`, ścieżka albo nazwa na serwerze w oknie
    zdalnym) i pozycje 232 do 238 w pełnych złotych. Te same słowa w CLI, oknie i na stronie."""
    return "\n".join(
        [
            f"Zapisano zeznanie PIT-28 za {zeznanie.rok} r.: {miejsce}",
            f"Ryczałt należny (poz. 232): {int(zeznanie.ryczalt_nalezny)} zł",
            f"Zaliczki zapłacone (poz. 236): {int(zeznanie.zaliczki_wplacone)} zł",
            f"Do zapłaty (poz. 237): {int(zeznanie.do_zaplaty)} zł",
            f"Nadpłata (poz. 238): {int(zeznanie.nadplata)} zł",
        ]
    )


def zeznanie_pit28_xml(cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, dzis: date) -> ZeznaniePit28Xml:
    """Zeznanie PIT-28(28) w XML za `rok` z ewidencji ryczałtu, zwalidowane XSD wzoru 14369 PRZED
    zapisem. Dane podatnika z config.toml, adres z tabeli `zeznanie_pit36_dane` (brak = odmowa, ten
    sam wpis co dla PIT-36), urząd z profilu na dzień `dzis`. Plik:
    `cfg.sciezka("eksport") / "{rok}-pit28.xml"`. Po każdej odmowie i błędzie poprzedni plik
    tego roku dostaje nazwę `.nieaktualny`."""
    sciezka_pliku = cfg.sciezka("eksport") / f"{rok}-pit28.xml"
    try:
        return _zeznanie_pit28_xml_zapisz(cfg, conn, rok=rok, dzis=dzis, sciezka_pliku=sciezka_pliku)
    except BaseException as e:
        if zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_PIT28, str(rok)):
            # Złożony plik zostaje na dysku: nazwa `.nieaktualny` znaczyłaby, że już nie jest tym, który poszedł.
            raise
        if not isinstance(e, PlikWynikuError):
            porzuc_oczekujace(conn, sciezka_pliku)
        try:
            nieaktualny = oznacz_plik_nieaktualny(sciezka_pliku)
        except OSError as blad_nazwy:
            e.add_note(
                f"Nie udało się zmienić nazwy {sciezka_pliku}: {blad_nazwy}, plik ma "
                "stare kwoty, nie składaj go."
            )
        else:
            if nieaktualny is not None:
                e.add_note(
                    f"Poprzedni plik zeznania za {rok} miał dane sprzed tego błędu albo "
                    f"odmowy, więc zmieniono jego nazwę na {nieaktualny}, nie składaj go."
                )
        raise


def _zeznanie_pit28_xml_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    dzis: date,
    sciezka_pliku: Path,
) -> ZeznaniePit28Xml:
    if rok != pit28_xml.ROK_WZORU:
        raise PodatkiError(
            f"Wzór PIT-28(28) obowiązuje za {pit28_xml.ROK_WZORU} r., a zlecono rok {rok}. "
            "Brak wzoru dla tego roku, program nie zgaduje struktury.",
            kod=pit28_xml.KOD_BRAK_WZORU,
        )
    ulgi = pit36_ulgi.wczytaj(conn, rok)
    if ulgi.ikze or ulgi.darowizny or ulgi.internet is not None:
        raise PodatkiError(
            f"W {rok} r. są wpisy ulg z części B PIT/O (wpłaty na IKZE, darowizny albo internet). PIT-28 XML nie "
            "wpisuje ich do poz. 99 ani nie odlicza od ryczałtu, więc zeznanie z nimi byłoby zawyżone. "
            "Zeznanie XML nie powstaje. Ulgi z części B trzeba rozliczyć poza tym programem.",
            kod=KOD_PIT28_XML_ULGI,
        )
    dane = pit28_roczny(conn, rok=rok, data_zakonczenia=cfg.data_zakonczenia)
    if dane.przychod_pkt_4 != Decimal("0"):
        raise PodatkiError(
            "W roku są przychody najmu prywatnego (art. 6 ust. 1a, punkt 4 z cechą najmu). Zeznanie XML "
            "ich nie obsługuje. Przychody z działalności, także punktu 4, są w zeznaniu. "
            "Złóż zeznanie z wydruku `ryczalt pit28`.",
            kod=KOD_PIT28_XML_NAJEM,
        )
    # Miesiące przed rozpoczęciem działalności nie mają profilu, więc nie mają sposobu wpłat.
    sposoby = {
        sposob_wplat(conn, miesiac=f"{rok:04d}-{nr:02d}") for nr in range(1, 13) if not _przed_startem(conn, rok, nr)
    }
    if len(sposoby) != 1:
        raise PodatkiError(
            f"Profil w {rok} r. zmienia sposób wpłat ryczałtu (miesięczne i kwartalne). Zeznanie XML "
            "wpisuje jeden sposób dla całego roku, złóż zeznanie z wydruku `ryczalt pit28`.",
            kod=KOD_PIT28_XML_SPOSOB,
        )
    try:
        data_urodzenia = date.fromisoformat(str(cfg.podatnik_data_urodzenia))
    except ValueError:
        # Bez wartości w komunikacie: to dana osobowa, a komunikat idzie na stronę.
        raise KonfiguracjaError(
            "config.toml [podatnik] data_urodzenia: zły format RRRR-MM-DD.",
            kod="konfiguracja.podatnik_data_urodzenia_format",
        ) from None
    try:
        dane_adresu = pit36_dane.wczytaj(conn, rok)
    except PodatkiError:
        # Ten sam wpis co dla PIT-36, ale komunikat musi mówić, do czego brakuje adresu.
        raise PodatkiError(
            f"Zeznanie PIT-28 za {rok} bierze adres zamieszkania z tego samego wpisu co PIT-36, a go nie ma. "
            f"Wpisz go w danych zeznania PIT-36 za {rok} na ekranie Podatki (sekcja PIT-36).",
            kod=KOD_PIT28_XML_ADRES,
        ) from None
    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=dzis,
        ostatni_dzien_okresu=dzis,
        data_wytworzenia=dzis,
    )
    podatnik = pit36_xml.DanePodatnikaP36(
        nip=cfg.firma_nip,
        imie=cfg.podatnik_imie,
        nazwisko=cfg.podatnik_nazwisko,
        data_urodzenia=data_urodzenia,
        adres=dane_adresu.adres,
        kod_urzedu=kod_urzedu,
    )
    obl = pit28_xml.wylicz(
        pit28_xml.DanePit28(
            rok=rok,
            przychody=dane.przychod_wg_stawki,
            odliczenie_zdrowotnej=dane.odliczenie_zdrowotnej_roku,
            skladki_spoleczne=dane.skladki_spoleczne_roku,
            zaliczki=dane.wplacone_zaliczki_miesieczne,
            kwartalnie=sposoby == {"kwartalna"},
        )
    )
    xml = pit28_xml.buduj_xml(obl, podatnik, rok=rok, katalog_xsd=cfg.sciezka("xsd"))
    uslugi_zlozenia.sprawdz_ponowne_zlozenie(
        conn, warunek=zlozenia_model.WARUNEK_PIT28, dokument="PIT-28", rok=rok, xml=xml
    )
    sciezka_pliku.parent.mkdir(parents=True, exist_ok=True)
    # Plik urzędowy zapisuje się po commicie wpisu dziennika z SHA-256, jak eksport CIT-8 i JPK_EWP(4).
    zapisz_wpis_z_plikiem(
        conn,
        operacja="ryczalt_pit28_xml_zapisz",
        encja="ryczalt_pit28",
        sciezka=sciezka_pliku,
        bajty=xml,
        dane_po={"rok": rok, "sha256": hashlib.sha256(xml).hexdigest(), "plik": sciezka_pliku.name},
    )
    return ZeznaniePit28Xml(
        rok=rok,
        sciezka=sciezka_pliku,
        ryczalt_nalezny=obl.ryczalt_nalezny,
        zaliczki_wplacone=obl.zaliczki_wplacone,
        do_zaplaty=obl.do_zaplaty,
        nadplata=obl.nadplata,
    )


def punkty_do_wyboru() -> tuple[tuple[str, str], ...]:
    """Punkty art. 12 ust. 1 do wyboru na formularzu (strona i okno), jako pary
    (punkt, etykieta). Są tu także punkty, których program nie przyjmuje: wybór
    takiego punktu pokazuje przepis z odmowy, a nie znika z listy."""

    def klucz(punkt: str) -> tuple[int, str]:
        return int(punkt.rstrip("ab")), punkt

    punkty = sorted({*podatki_ryczalt.PUNKTY_PRZYJMOWANE, *podatki_ryczalt.ODMOWY_PUNKTOW}, key=klucz)
    return tuple(
        (
            p,
            f"pkt {p}"
            + ("" if p in podatki_ryczalt.PUNKTY_PRZYJMOWANE else " (program tego punktu nie przyjmuje)"),
        )
        for p in punkty
    )
