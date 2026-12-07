"""Oś podatków i progów do końca roku — jeden widok „gdzie jestem wobec
progów roku i kiedy je przekroczę przy obecnym tempie".

Cztery progi jednego roku podatkowego:

- próg skali podatkowej (`rejestr_regul.PIT_SKALA_PROG`, art. 27 ust. 1
  ustawy o PIT) — dla formy „skala";
- roczny limit odliczenia składki zdrowotnej dla liniowca
  (`rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY`,
  art. 30c ust. 2c ustawy o PIT) — dla formy „liniowy";
- próg daniny solidarnościowej (`rejestr_regul
  .PIT_DANINA_SOLIDARNOSCIOWA_PROG`, art. 30h ustawy o PIT);
- limit zwolnienia podmiotowego z VAT (`LIMIT_ZWOLNIENIA_VAT_ART113`,
  art. 113 ust. 1 ustawy o VAT) — wyłącznie, gdy podatnik ze zwolnienia
  korzysta (odczyt przez `uslugi.zwolnienie_vat.licznik`, który sam czyta
  moduł `podatki.stawki_*` zbudowany z rejestru reguł).

Kwoty progów pochodzą WYŁĄCZNIE z rejestru reguł i modułów stawek. Brak
wartości na rok to pozycja „nieznana" z powodem (skąd wziąć liczbę), nigdy
kwota domyślna. Funkcja jest czystym ODCZYTEM: nie zapisuje, nie wysyła,
nie woła sieci.

Tempo i prognoza: dotychczasową kwotę pozycji (dochód, sprzedaż, wpłaty
składki — każda pozycja mówi samą w `uzycie_opis`) dzieli przez liczbę
ZAMKNIĘTYCH miesięcy księgi i przyjmuje to tempo bez zmiany do 31 grudnia.
Założenie równego tempa jest decyzją opisową, nie przepisem, i idzie do
widoku jawnie (`DaneOsiPodatkow.zalozenie_tempa`), żeby nigdzie nie
przeczytać prognozy jako obietnicy.

Dochód ma tu JEDNĄ definicję z silnikiem zaliczki (`podatki.deklaracja`):
przychód (kol. 11) minus koszty (kol. 12 + 13 + 16) minus składki
społeczne z działalności wg modułu stawek roku. Podobnie jak silnik, wolno
tę ostatnią kwotę uznać za znaną tylko przy potwierdzonym zbiegu tytułów
(`wymagaj_zbiegu_tytulow`) — bez zbiegu widok odmawia pozycji dochodowych,
bo dochód byłby zgadnięty. Sumy idą po ZAMKNIĘTYCH miesiącach (nie po
wszystkich wpisach), żeby mianownik tempa liczył dokładnie te miesiące co
licznik."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_FLOOR

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.podatki import obliczenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import stawki
from eliczydlo.podatki import wplaty
from eliczydlo.podatki.ubezpieczenie import wymagaj_zbiegu_tytulow
from eliczydlo.terminarz.model import Termin
from eliczydlo.uslugi import kalendarz as uslugi_kalendarz
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

__all__ = [
    "DaneOsiPodatkow",
    "PozycjaProgu",
    "STATUS_NA_PROGU",
    "STATUS_NIEZNANY",
    "STATUS_PO_PROGIEM",
    "STATUS_PRAWO_UTRACONE",
    "STATUS_PRZED_PROGIEM",
    "STATUS_NIE_DOTYCZY",
    "ZALOZENIE_TEMPA",
    "os_podatkow",
]

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0.00")
_ZLOTY = Decimal("1")

KOD_BRAK_PROFILU = "podatki.brak_profilu"
KOD_BRAK_STAWEK_DLA_ROKU = "podatki.brak_stawek_dla_roku"

#: Forma, gdy profil nie obejmuje 1 grudnia roku osi. Napis, nie None, bo
#: wynik idzie wprost do okna, strony i wydruku.
FORMA_NIEZNANA = "nieznana"

_POWOD_BRAK_PROFILU = (
    "Brak profilu podatkowego obejmującego 1.12.{rok}: program nie zna formy "
    "opodatkowania na ten dzień, więc tej pozycji nie liczy. Załóż profil "
    "podatkowy obejmujący ten dzień."
)

#: Założenie prognozy, pokazywane wprost obok wyniku w oknie, na stronie i
#: w CLI. Jedno zdanie dla całej osi: każda pozycja ma własny opis licznika
#: (`PozycjaProgu.uzycie_opis`), więc to zdanie mówi tylko o metodzie.
ZALOZENIE_TEMPA = (
    "Prognoza przy założeniu RÓWNEGO tempa: dotychczasowa kwota podzielona "
    "przez liczbę zamkniętych miesięcy księgi, dalej bez zmiany do 31 grudnia. "
    "To opis tego, co już wpisałeś do księgi, nie obietnica."
)

#: Statusy pozycji. Napisy, nie Enum — przechodzą do komórek tabeli okna
#: i wprost do szablonu strony (ten sam argument co w `uslugi.podatki`
#: przy statusach listy kontrolnej rocznej).
STATUS_PRZED_PROGIEM = "przed progiem"
STATUS_NA_PROGU = "na progu"
STATUS_PO_PROGIEM = "po progiem"
STATUS_NIEZNANY = "nieznany"
STATUS_NIE_DOTYCZY = "nie dotyczy"
STATUS_PRAWO_UTRACONE = "prawo utracone w poprzednim roku"


@dataclass(frozen=True)
class PozycjaProgu:
    """Jedna pozycja osi: próg, zużycie, zapas i prognoza.

    Pola liczbowe są wypełnione TYLKO dla statusów liczbowych (przed/na/po
    progiem); „nieznany", „nie dotyczy" i „prawo utracone" mówią zdaniem
    w `powod` i celowo nie mają kwot, żeby nikt nie przeczytał zera jako
    wynik. `miesiac_przekroczenia` to 'RRRR-MM' pierwszego miesiąca, w
    którym przy równym tempie zużycie PRZEKRACZA próg — przy dosięgnięciu
    progu dokładnie („na progu") przekroczenie wypada w miesiącu
    następnym. Gdy nawet 12 równych miesięcy nie sięga progu, pole jest
    None, a `prognoza_opis` mówi o braku przekroczenia do 31 grudnia."""

    nazwa: str
    klucz_reguly: str
    przepis: str
    status: str
    uzycie_opis: str
    uzycie: Decimal | None
    prog: Decimal | None
    zapas_do_progu: Decimal | None
    miesiace_zamkniete: int
    tempo: Decimal | None
    prognoza_konca_roku: Decimal | None
    miesiac_przekroczenia: str | None
    prognoza_opis: str | None
    powod: str | None


@dataclass(frozen=True)
class DaneOsiPodatkow:
    """Komplet ekranu osi: rok, dzień odczytu, forma opodatkowania,
    zamknięte miesiące, pozycje progów i terminy podatkowe do końca roku
    z terminarza programu."""

    rok: int
    na_dzien: date
    forma_opodatkowania: str
    miesiace_zamkniete: int
    pozycje: tuple[PozycjaProgu, ...]
    terminy: tuple[Termin, ...]
    zalozenie_tempa: str


def _forma_na_1_grudnia(conn: sqlite3.Connection, rok: int) -> str:
    """Forma opodatkowania z profilu obowiazujacego 1 grudnia roku osi.

    Wielkosci roczne czyta sie na tym dniu (konwencja `podatki.pit36_roczny`
    i `podatki.danina_solidarnosciowa`), a nie na dzien odczytu. Brak profilu
    na ten dzien zwraca FORMA_NIEZNANA: `deklaracja.forma_na_dzien` po cichu
    zaklada "liniowy", a osi nie wolno zgadnac formy."""
    try:
        return podatki_profil.obowiazujacy(conn, date(rok, 12, 1)).forma_opodatkowania
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_PROFILU:
            raise
        return FORMA_NIEZNANA


def _miesiace_zamkniete(conn: sqlite3.Connection, rok: int, dzisiaj: date) -> tuple[str, ...]:
    """Zamknięte miesiące `rok` nie późniejsze niż miesiąc `dzisiaj`:
    miesiąc zamknięty PO dniu odczytu nie jest „dotychczasowym" i nie
    należy ani do licznika dochodu, ani do mianownika tempa."""
    zamkniete: list[str] = []
    for numer in range(1, 13):
        if (rok, numer) > (dzisiaj.year, dzisiaj.month):
            break
        okres = f"{rok}-{numer:02d}"
        if kpir_zamkniecie.czy_zamkniety(conn, okres):
            zamkniete.append(okres)
    return tuple(zamkniete)


def _sumy_miesiaca(conn: sqlite3.Connection, miesiac: str) -> tuple[Decimal, Decimal]:
    """(przychód, koszty) wpisów KPiR za `miesiac` — te same kolumny co
    `podatki.deklaracja._suma_przychodu_miesiaca`/`_suma_kosztow_miesiaca`,
    tu na jednym SELECT-ie. Suma idzie przez `Decimal` w Pythonie, nie przez
    SQLite `SUM`: kwoty w wierszach są tekstem, a `SUM` nad tekstem liczyłby
    na floatach, gdzie dwie dziesiąte grosza rozstrzygają status progu.
    `sqlite3.Row` ustawiany lokalnie i przywracany — wątek bazy trzyma
    własną fabrykę wierszy, której tu nie ruszamy."""
    stara_fabryka = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            "SELECT kol11_razem_przychod, kol12_zakup_towarow, "
            "kol13_koszty_uboczne_zakupu, kol16_razem_wydatki "
            "FROM kpir_wpis WHERE miesiac = ?",
            (miesiac,),
        ).fetchall()
    finally:
        conn.row_factory = stara_fabryka
    przychod = sum((Decimal(str(w["kol11_razem_przychod"])) for w in wiersze), Decimal("0"))
    koszty = sum(
        (
            Decimal(str(w["kol12_zakup_towarow"]))
            + Decimal(str(w["kol13_koszty_uboczne_zakupu"]))
            + Decimal(str(w["kol16_razem_wydatki"]))
            for w in wiersze
        ),
        Decimal("0"),
    )
    return przychod, koszty


def _granica_wplat_zdrowotnych(rok: int, dzisiaj: date) -> str | None:
    """Miesiąc graniczny wpłat składki liczonej KASEM do dnia: rok bieżący
    — bieżący miesiąc (data przelewu nie może być z przyszłości), rok
    miniony — cały rok, rok przyszły — wpłat nie ma (None)."""
    if rok < dzisiaj.year:
        return f"{rok}-12"
    if rok == dzisiaj.year:
        return f"{rok}-{dzisiaj.month:02d}"
    return None


def _numer_miesiaca_przekroczenia(prog: Decimal, tempo: Decimal) -> int:
    """Numer pierwszego miesiąca, w którym tempo narastająco PRZEKRACZA
    próg. Przy dosięgnięciu progu dokładnie (tempo × n == próg) miesiąc n
    jest jeszcze „na progu", więc przekroczenie to n+1: podłoga z
    `prog/tempo` plus jeden daje to samo w obu przypadkach. Numer może
    wyjść poza rok (>12) — wtedy prognoza mówi o braku przekroczenia do
    31 grudnia, a 'RRRR-MM' wcale nie powstaje."""
    n = int((prog / tempo).to_integral_value(rounding=ROUND_FLOOR))
    return n + 1


def _prognoza(
    *, status: str, prog: Decimal, tempo: Decimal | None, rok: int
) -> tuple[Decimal | None, str | None, str | None]:
    """(prognoza_konca_roku, miesiac_przekroczenia, opis) — zawsze spójne
    ze statusem: „po progiem" nie prognozuje przekroczenia (już je ma),
    a brak tempa (zero zamkniętych miesięcy) to brak prognozy, nie zero."""
    if tempo is None:
        return None, None, None
    prognoza_konca = (tempo * Decimal("12")).quantize(_GROSZ)
    if status == STATUS_PO_PROGIEM:
        return (
            prognoza_konca,
            None,
            "próg już przekroczony; przy równym tempie przekroczenie utrzyma się do końca roku",
        )
    if tempo == _ZERO:
        return (
            prognoza_konca,
            None,
            "przy obecnym tempie (zero na zamknięty miesiąc) próg nie zostanie przekroczony",
        )
    numer = _numer_miesiaca_przekroczenia(prog, tempo)
    if numer > 12:
        return (
            prognoza_konca,
            None,
            "do 31 grudnia przy równym tempie próg nie zostanie przekroczony",
        )
    miesiac = f"{rok}-{numer:02d}"
    if status == STATUS_PRZED_PROGIEM:
        opis = f"przy równym tempie próg zostanie przekroczony w miesiącu {miesiac}"
    else:
        opis = f'jest „na progu"; przy równym tempie przekroczenie wypada w miesiącu {miesiac}'
    return prognoza_konca, miesiac, opis


def _tempo(uzycie: Decimal, miesiace: int) -> Decimal | None:
    """Kwota na jeden zamknięty miesiąc; None, gdy miesięcy nie ma —
    dzielenie przez zero byłoby wymyśloną prognozą."""
    if miesiace == 0:
        return None
    return uzycie / Decimal(miesiace)


def _pozycja_bez_liczb(
    *, status: str, nazwa: str, klucz: str, przepis: str, miesiace: int, powod: str
) -> PozycjaProgu:
    """Pozycja bez kwot: „nieznany" (brak wartości na rok), „nie dotyczy"
    (inna forma/status VAT) albo „prawo utracone" — liczby tej pozycji
    żyją w `powod` jako zdanie, nie jako rubryki do przepisania."""
    return PozycjaProgu(
        nazwa=nazwa,
        klucz_reguly=klucz,
        przepis=przepis,
        status=status,
        uzycie_opis="—",
        uzycie=None,
        prog=None,
        zapas_do_progu=None,
        miesiace_zamkniete=miesiace,
        tempo=None,
        prognoza_konca_roku=None,
        miesiac_przekroczenia=None,
        prognoza_opis=None,
        powod=powod,
    )


def _pozycja_z_prog(
    *,
    nazwa: str,
    klucz: str,
    przepis: str,
    uzycie_opis: str,
    uzycie: Decimal,
    prog: Decimal,
    miesiace: int,
    rok: int,
) -> PozycjaProgu:
    """Pozycja liczbowa: status z porównania zużycia z progiem, zapas i
    prognoza. Porównanie jest ścisłe w obie strony: równość to „na progu"
    — art. 113 ust. 1 ustawy o VAT czyta „nie przekroczyła", więc równość
    prawa do zwolnienia nie odbiera, a to samo rozróżnienie przy skali i
    daninie jest zgodne z ich treścią; przekroczenie to „po progiem"."""
    if uzycie > prog:
        status = STATUS_PO_PROGIEM
    elif uzycie == prog:
        status = STATUS_NA_PROGU
    else:
        status = STATUS_PRZED_PROGIEM
    tempo = _tempo(uzycie, miesiace)
    prognoza_konca, miesiac, opis = _prognoza(status=status, prog=prog, tempo=tempo, rok=rok)
    return PozycjaProgu(
        nazwa=nazwa,
        klucz_reguly=klucz,
        przepis=przepis,
        status=status,
        uzycie_opis=uzycie_opis,
        uzycie=uzycie.quantize(_GROSZ),
        prog=prog.quantize(_GROSZ),
        zapas_do_progu=(prog - uzycie).quantize(_GROSZ),
        miesiace_zamkniete=miesiace,
        tempo=None if tempo is None else tempo.quantize(_GROSZ),
        prognoza_konca_roku=prognoza_konca,
        miesiac_przekroczenia=miesiac,
        prognoza_opis=opis,
        powod=None,
    )


def _pozycja_prog_skaly(
    *,
    forma: str,
    dochod: Decimal | None,
    powod_dochodu: str | None,
    miesiace: int,
    rok: int,
    dzisiaj: date,
) -> PozycjaProgu:
    nazwa = "Próg skali podatkowej"
    klucz = rejestr_regul.PIT_SKALA_PROG
    przepis = rejestr_regul.gdzie_szukac(klucz)
    if forma == FORMA_NIEZNANA:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=_POWOD_BRAK_PROFILU.format(rok=rok),
        )
    if forma != "skala":
        return _pozycja_bez_liczb(
            status=STATUS_NIE_DOTYCZY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                f"Forma opodatkowania na 1.12.{rok} to {forma} — progresja "
                "12%/32% powyżej progu dotyczy wyłącznie skali; podatek liniowy "
                "(19% bez progu) jej nie rozstrzyga."
            ),
        )
    try:
        prog = rejestr_regul.wartosc(klucz, date(rok, 12, 1))
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_reguly":
            raise
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=f"Brak wartości w rejestrze reguł na 1.12.{rok}: {blad}",
        )
    if dochod is None or powod_dochodu is not None:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=powod_dochodu or "—",
        )
    return _pozycja_z_prog(
        nazwa=nazwa,
        klucz=klucz,
        przepis=przepis,
        uzycie_opis=(
            "dochód narastająco za zamknięte miesiące księgi "
            "(kol. 11 − kol. 12/13/16 − składki społeczne)"
        ),
        uzycie=dochod,
        prog=prog,
        miesiace=miesiace,
        rok=rok,
    )


def _pozycja_limit_zdrowotnej(
    *, conn: sqlite3.Connection, forma: str, rok: int, dzisiaj: date, miesiace: int
) -> PozycjaProgu:
    nazwa = "Limit odliczenia składki zdrowotnej (liniowy)"
    klucz = rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    przepis = rejestr_regul.gdzie_szukac(klucz)
    if forma == FORMA_NIEZNANA:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=_POWOD_BRAK_PROFILU.format(rok=rok),
        )
    if forma != "liniowy":
        return _pozycja_bez_liczb(
            status=STATUS_NIE_DOTYCZY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                f"Forma opodatkowania na 1.12.{rok} to {forma} — odliczenie "
                "składki zdrowotnej od dochodu przysługuje wyłącznie na liniowym "
                "(art. 30c ust. 2c ustawy o PIT); na skali składka nie jest odliczana."
            ),
        )
    try:
        prog = rejestr_regul.wartosc(klucz, date(rok, 12, 1))
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_reguly":
            raise
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=f"Brak wartości w rejestrze reguł na 1.12.{rok}: {blad}",
        )
    granica = _granica_wplat_zdrowotnych(rok, dzisiaj)
    uzycie = (
        wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok, do_miesiaca=granica
        )
        if granica is not None
        else Decimal("0.00")
    )
    return _pozycja_z_prog(
        nazwa=nazwa,
        klucz=klucz,
        przepis=przepis,
        uzycie_opis=(
            "składka zdrowotna ZAPŁACONA w roku (ewidencja wpłat, kasem do dnia) — "
            "odliczeniu podlega zapłacona, nie należna (art. 30c ust. 2 ustawy o PIT)"
        ),
        uzycie=uzycie,
        prog=prog,
        miesiace=miesiace,
        rok=rok,
    )


def _pozycja_danina(
    *,
    forma: str,
    dochod: Decimal | None,
    powod_dochodu: str | None,
    miesiace: int,
    rok: int,
    dzisiaj: date,
) -> PozycjaProgu:
    nazwa = "Danina solidarnościowa"
    klucz = rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG
    przepis = rejestr_regul.gdzie_szukac(klucz)
    if forma == FORMA_NIEZNANA:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=_POWOD_BRAK_PROFILU.format(rok=rok),
        )
    if forma not in ("skala", "liniowy"):
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                f"Forma opodatkowania na 1.12.{rok} to {forma} — silnik "
                "programu nie liczy dochodu tej formy, więc porównanie z progiem "
                "daniny byłoby zgadnięciem."
            ),
        )
    try:
        prog = rejestr_regul.wartosc(klucz, date(rok, 12, 1))
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_reguly":
            raise
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=f"Brak wartości w rejestrze reguł na 1.12.{rok}: {blad}",
        )
    if dochod is None or powod_dochodu is not None:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=powod_dochodu or "—",
        )
    return _pozycja_z_prog(
        nazwa=nazwa,
        klucz=klucz,
        przepis=przepis,
        uzycie_opis=(
            "dochód narastająco za zamknięte miesiące księgi — DOLNE oszacowanie: "
            "art. 30h ustawy o PIT sumuje dochody ze WSZYSTKICH źródeł (także etat, "
            "najem), a program zna tylko działalność z księgi"
        ),
        uzycie=dochod,
        prog=prog,
        miesiace=miesiace,
        rok=rok,
    )


def _pozycja_vat(
    *, conn: sqlite3.Connection, cfg: Konfiguracja, rok: int, dzisiaj: date, miesiace: int
) -> PozycjaProgu:
    nazwa = "Limit zwolnienia z VAT (art. 113)"
    klucz = rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113
    przepis = rejestr_regul.gdzie_szukac(klucz)
    try:
        licznik = uslugi_zwolnienie_vat.licznik(cfg, conn, rok=rok, dzisiaj=dzisiaj)
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_STAWEK_DLA_ROKU:
            raise
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=str(blad),
        )
    if licznik is None:
        return _pozycja_bez_liczb(
            status=STATUS_NIE_DOTYCZY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                "Podatnik jest czynnym podatnikiem VAT — zwolnienie z art. 113 ust. 1 "
                "ustawy o VAT go nie dotyczy."
            ),
        )
    if isinstance(licznik, uslugi_zwolnienie_vat.UtrataPrawaWRoku):
        return _pozycja_bez_liczb(
            status=STATUS_PRAWO_UTRACONE,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                f"{licznik.zdanie_naruszenia()}; w {licznik.rok} r. zwolnienie nie "
                "przysługuje od 1 stycznia, bo art. 113 ust. 1 ustawy o VAT liczy "
                'sprzedaż „w poprzednim ani bieżącym roku podatkowym", a ponowne '
                f"skorzystanie jest możliwe najwcześniej od 1 stycznia "
                f"{licznik.najwczesniejszy_powrot} r. (art. 113 ust. 11)."
            ),
        )
    return _pozycja_z_prog(
        nazwa=nazwa,
        klucz=klucz,
        przepis=przepis,
        uzycie_opis=(
            "sprzedaż netto z rejestru VAT za rok; limit jest już po proporcji "
            "z art. 113 ust. 9 ustawy o VAT (start działalności w trakcie roku), "
            "liczonej przez `uslugi.zwolnienie_vat`"
        ),
        uzycie=licznik.uzycie,
        prog=licznik.limit,
        miesiace=miesiace,
        rok=rok,
    )


def os_podatkow(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, dzisiaj: date
) -> DaneOsiPodatkow:
    """Komplet osi progów roku `rok` na dzień `dzisiaj` — czysty odczyt.

    Odmowy w górę (bez zamiany na kwoty): `uslugi.kpir.wymagaj_kpir` dla
    ksiąg handlowych (oś liczy dochód z KPiR) oraz `BrakOkresu
    UbezpieczeniaError` i sąsiednie z `wymagaj_zbiegu_tytulow`, gdy
    składki społeczne nie mają potwierdzonego zbiegu tytułów — dochód
    byłby wtedy zgadnięty (ta sama odmowa, którą silnik zaliczki podnosi
    na tym samym miejscu). Brak modułu stawek dla `rok` NIE odmawia całej
    osi: pozycje dochodowe dostają „nieznany" z powodem, bo bez modułu nie
    zna kwoty składek społecznych dochodu tego roku, a pozycje z progiem
    czytanym bezpośrednio z rejestru liczą się dalej."""
    uslugi_kpir.wymagaj_kpir(cfg)

    forma = _forma_na_1_grudnia(conn, rok)
    zamkniete = _miesiace_zamkniete(conn, rok, dzisiaj)
    miesiace = len(zamkniete)

    dochod: Decimal | None
    powod_dochodu: str | None
    dochod: Decimal | None
    powod_dochodu: str | None
    try:
        modul_stawek = stawki.pobierz_modul_stawek(rok)
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_STAWEK_DLA_ROKU:
            raise
        modul_stawek = None
    if modul_stawek is None:
        dochod = None
        powod_dochodu = (
            f"Brak zakodowanych stawek podatkowych dla roku {rok} — bez modułu "
            "stawek program nie zna kwoty składek społecznych wchodzącej do dochodu "
            f"tego roku. Dopisz podatki/stawki_{rok}.py."
        )
    elif not zamkniete:
        dochod, powod_dochodu = _ZERO, None
    else:
        wymagaj_zbiegu_tytulow(conn, zamkniete[0], zamkniete[-1])
        przychod = Decimal("0")
        koszty = Decimal("0")
        for okres in zamkniete:
            przychod_m, koszty_m = _sumy_miesiaca(conn, okres)
            przychod += przychod_m
            koszty += koszty_m
        # SKLADKI_SPOLECZNE_Z_DZIALALNOSCI jest kwota MIESIECZNA (deklaracja.py,
        # skladki_spoleczne_miesiac), wiec odejmuje sie ja za kazdy zamkniety miesiac.
        skladki = modul_stawek.SKLADKI_SPOLECZNE_Z_DZIALALNOSCI * len(zamkniete)
        dochod = obliczenia.dochod(
            przychod,
            koszty,
            Decimal("0"),
            Decimal("0"),
            skladki,
        ).quantize(_GROSZ)
        powod_dochodu = None

    pozycje = (
        _pozycja_prog_skaly(
            forma=forma,
            dochod=dochod,
            powod_dochodu=powod_dochodu,
            miesiace=miesiace,
            rok=rok,
            dzisiaj=dzisiaj,
        ),
        _pozycja_limit_zdrowotnej(
            conn=conn, forma=forma, rok=rok, dzisiaj=dzisiaj, miesiace=miesiace
        ),
        _pozycja_danina(
            forma=forma,
            dochod=dochod,
            powod_dochodu=powod_dochodu,
            miesiace=miesiace,
            rok=rok,
            dzisiaj=dzisiaj,
        ),
        _pozycja_vat(conn=conn, cfg=cfg, rok=rok, dzisiaj=dzisiaj, miesiace=miesiace),
    )

    if dzisiaj <= date(rok, 12, 31):
        terminy = uslugi_kalendarz.terminy_w_okresie(cfg, conn, dzisiaj, date(rok, 12, 31))
    else:
        terminy = ()

    return DaneOsiPodatkow(
        rok=rok,
        na_dzien=dzisiaj,
        forma_opodatkowania=forma,
        miesiace_zamkniete=miesiace,
        pozycje=pozycje,
        terminy=terminy,
        zalozenie_tempa=ZALOZENIE_TEMPA,
    )


def formatuj(dane: DaneOsiPodatkow) -> str:
    """Wydruk czytelny dla człowieka — te dane dla konsoli, dla pola tekstowego
    okna i dla odpowiedzi CLI. Ta funkcja NICZEGO nie liczy: kwoty bierze
    gotowe z pozycji i tylko formatuje, a pozycje bez liczb („nieznany",
    „nie dotyczy", „prawo utracone") pokazują jedno zdanie z `powod` zamiast
    rubryk, których nie ma."""
    linie = [
        f"Oś podatków i progów na {dane.na_dzien.isoformat()}, rok podatkowy {dane.rok}",
        (
            f"forma opodatkowania: {dane.forma_opodatkowania}; "
            f"zamknięte miesiące księgi: {dane.miesiace_zamkniete}"
        ),
        "",
    ]
    for p in dane.pozycje:
        linie.append(f"{p.nazwa} — {p.status}")
        linie.append(f"  przepis: {p.przepis} (klucz rejestru: {p.klucz_reguly})")
        if p.uzycie is not None and p.prog is not None:
            linie.append(
                f"  {p.uzycie_opis}: {formatuj_kwote(p.uzycie)} z "
                f"{formatuj_kwote(p.prog)} zł"
            )
            if p.zapas_do_progu is not None:
                linie.append(f"  zapas do progu: {formatuj_kwote(p.zapas_do_progu)} zł")
            if p.tempo is not None:
                linie.append(
                    f"  tempo: {formatuj_kwote(p.tempo)} zł na zamknięty miesiąc; "
                    f"przy 12 miesiącach: {formatuj_kwote(p.prognoza_konca_roku)} zł"
                )
            if p.prognoza_opis is not None:
                # Miesiąc przekroczenia już jest w opisie („…w miesiącu RRRR-MM"),
                # więc tu go nie powtarzamy — `miesiac_przekroczenia` zostaje
                # polem do testów i prognoz wyliczanych dalej.
                linie.append(f"  prognoza: {p.prognoza_opis}")
        elif p.powod is not None:
            linie.append(f"  {p.powod}")
        linie.append("")
    if dane.terminy:
        linie.append(f"Terminy podatkowe do 31.12.{dane.rok} (terminarz programu):")
        for t in dane.terminy:
            wiersz = f"  {t.data.isoformat()}  {t.opis}"
            if t.data_ustawowa != t.data:
                wiersz += f" (ustawowo {t.data_ustawowa.isoformat()})"
            linie.append(wiersz)
    else:
        linie.append(
            f"Terminy podatkowe do 31.12.{dane.rok}: brak pozycji w terminarzu "
            "(dzień odczytu jest po końcu tego roku albo nie ma nic do pokazania)."
        )
    linie.append("")
    linie.append(dane.zalozenie_tempa)
    return "\n".join(linie)
