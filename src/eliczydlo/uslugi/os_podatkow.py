"""Oś podatków i progów do końca roku — jeden widok „gdzie jestem wobec
progów roku i kiedy je przekroczę przy obecnym tempie".

Cztery progi roku podatkowego:

- próg skali podatkowej (`rejestr_regul.PIT_SKALA_PROG`, art. 27 ust. 1
  ustawy o PIT) — forma „skala";
- roczny limit odliczenia składki zdrowotnej (`rejestr_regul
  .SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY`: kwota z obwieszczenia z
  art. 30c ust. 2c ustawy o PIT, samo odliczenie z art. 30c ust. 2 pkt 2) —
  forma „liniowy";
- próg daniny solidarnościowej (`rejestr_regul
  .PIT_DANINA_SOLIDARNOSCIOWA_PROG`, art. 30h ust. 2 ustawy o PIT) — formy
  „skala" i „liniowy";
- limit zwolnienia podmiotowego z VAT (`LIMIT_ZWOLNIENIA_VAT_ART113`, art. 113
  ust. 1 ustawy o VAT) — dla podatnika ze zwolnieniem, licznik z
  `uslugi.zwolnienie_vat.licznik`.

Kwoty progów pochodzą WYŁĄCZNIE z rejestru reguł i modułów stawek. Brak
wartości na rok to pozycja „nieznany" z powodem, nigdy kwota domyślna.
Funkcja jest czystym ODCZYTEM: nie zapisuje, nie wysyła, nie woła sieci.

Czas. Rejestr reguł i forma opodatkowania są wielkościami ROCZNYMI, więc
czytane są na 1 grudnia roku osi (konwencja `podatki.pit36_roczny` i
`podatki.danina_solidarnosciowa`), a nie na dzień odczytu. Brak profilu tego
dnia to forma „nieznana". Status VAT jest stanem NA DZIEŃ: czytany na dzień
odczytu obcięty do roku osi.

Dochód dla skali i daniny ma JEDNĄ definicję z silnikiem zaliczki: funkcję
`podatki.deklaracja.dochod_zamknietych_miesiecy` (tę samą co `wylicz_narastajaco`).
Liczy przychód minus koszty (kol. 12, 13, 16), minus składki społeczne ZAPŁACONE
do końca każdego zamkniętego miesiąca (`odliczenie_zaplacone_do_miesiaca`, kasowo,
nie należne za miesiąc), plus korekta remanentowa zamkniętych miesięcy. Odmowa
trybu składek za zamknięty miesiąc zwraca powód zamiast kwoty. Strata z lat
ubiegłych schodzi osobno (`_po_stracie`). Dochód z księgi to dolne oszacowanie: danina sumuje dochody
ze wszystkich źródeł, a program zna tylko księgę (zastrzeżenie w
`PozycjaProgu.zastrzezenie`, widoczne w każdym wyjściu).

Dwie wielkości, nie jedna. Status pozycji idzie z PEŁNEGO zużycia do dnia
odczytu (VAT: cały rok rejestru; składka: wpłaty do końca bieżącego miesiąca, bo
ziarnistość jest miesięczna). Tempo idzie z ZAMKNIĘTYCH miesięcy: suma z tych
miesięcy dzielona przez ich liczbę (VAT po okresach rejestru, składka po dacie
wpłaty). Założenie równego tempa do 31 grudnia to opis, nie przepis: idzie do widoku
jawnie (`ZALOZENIE_TEMPA`).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.podatki import danina_solidarnosciowa
from eliczydlo.podatki import deklaracja as podatki_deklaracja
from eliczydlo.podatki import obliczenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wspolnicy as podatki_wspolnicy
from eliczydlo.podatki import rejestr_regul

from eliczydlo.podatki import stawki
from eliczydlo.podatki import straty
from eliczydlo.podatki import wplaty
from eliczydlo.terminarz.model import Termin
from eliczydlo.uslugi import kalendarz as uslugi_kalendarz
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat

__all__ = [
    "DaneOsiPodatkow",
    "FORMA_NIEZNANA",
    "PozycjaProgu",
    "STATUS_NA_PROGU",
    "STATUS_NA_PROGU_WG_KSIEGI",
    "STATUS_NIE_DOTYCZY",
    "STATUS_NIEZNANY",
    "STATUS_PO_PROGU",
    "STATUS_PO_PROGU_WG_KSIEGI",
    "STATUS_PRAWO_UTRACONE",
    "STATUS_PRZED_PROGIEM",
    "STATUS_PRZED_PROGIEM_WG_KSIEGI",
    "ZALOZENIE_TEMPA",
    "os_podatkow",
]

_GROSZ = Decimal("0.01")
_ZERO = Decimal("0.00")
_ZLOTY = Decimal("1")

KOD_BRAK_PROFILU = "podatki.brak_profilu"
KOD_BRAK_REGULY = "podatki.brak_reguly"
KOD_BRAK_STAWEK_DLA_ROKU = "podatki.brak_stawek_dla_roku"

#: Forma, gdy profil nie obejmuje 1 grudnia roku osi. Napis, nie None, bo
#: wynik idzie wprost do okna, strony i wydruku.
FORMA_NIEZNANA = "nieznana"

#: Forma ryczałtu ewidencjonowanego, tak jak zapisuje ją profil (`profil.FORMY_OPODATKOWANIA`).
FORMA_RYCZALT = "ryczalt"

#: Formy, dla których silnik liczy dochód z księgi. Ryczałt ma przychód poza
#: tym wyliczeniem, więc dochodu dla niego nie liczymy.
_FORMY_Z_DOCHODEM = ("skala", "liniowy")

#: Założenie prognozy, pokazywane wprost obok wyniku w oknie, na stronie i w
#: CLI. Opisuje metodę; okresy i daty każdej pozycji są w jej `uzycie_opis`.
ZALOZENIE_TEMPA = (
    "Prognoza przy założeniu RÓWNEGO tempa: tempo to suma z zamkniętych miesięcy "
    "podzielona przez ich liczbę. Dla VAT i składki zdrowotnej prognoza końca roku "
    "to zużycie już wpisane (VAT: cały rok rejestru, składka: wpłaty do końca "
    "bieżącego miesiąca) plus tempo razy miesiące bez wpisu, licząc od miesiąca po "
    "ostatnim miesiącu z wpisem. Zamknięty miesiąc z wpisem liczy się jako wpisany "
    "w całości. Otwarty bieżący miesiąc VAT, już częściowo wpisany, liczy się jako "
    "większa z kwot: wpisane w nim albo tempo. Dla dochodu z księgi prognoza to "
    "tempo razy 12, pomniejszone raz o stratę z lat ubiegłych odliczoną w roku (nie więcej "
    "niż dochód); dla daniny liniowej jeszcze o składkę zdrowotną, która w każdym miesiącu "
    "jest ucięta limitem roku. W roku zakończonym "
    "prognozy nie ma: wynik roku to zużycie. "
    "To opis tego, co już wpisałeś do księgi, nie obietnica."
)

#: Statusy pozycji. Napisy, nie Enum — przechodzą do komórek tabeli okna i
#: wprost do szablonu strony. Dochód z księgi (skala, danina) ma statusy
#: „wg księgi": status mówi wprost, że to dolne oszacowanie.
STATUS_PRZED_PROGIEM = "przed progiem"
STATUS_NA_PROGU = "na progu"
STATUS_PO_PROGU = "po progu"
STATUS_PRZED_PROGIEM_WG_KSIEGI = "przed progiem wg księgi"
STATUS_NA_PROGU_WG_KSIEGI = "na progu wg księgi"
STATUS_PO_PROGU_WG_KSIEGI = "po progu wg księgi"
STATUS_NIEZNANY = "nieznany"
STATUS_NIE_DOTYCZY = "nie dotyczy"
STATUS_PRAWO_UTRACONE = "prawo utracone w poprzednim roku"

_STATUSY_PO = (STATUS_PO_PROGU, STATUS_PO_PROGU_WG_KSIEGI)
_STATUSY_NA = (STATUS_NA_PROGU, STATUS_NA_PROGU_WG_KSIEGI)

_ZASTRZEZENIE_KSIEGA = (
    "Dolne oszacowanie: liczony jest tylko dochód z księgi za zamknięte miesiące "
    "(wpisy z miesięcy otwartych nie wchodzą do dochodu). Dochody spoza księgi "
    "(np. etat, najem) mogą ten wynik zwiększyć, a program ich nie zna. Program "
    "nie uwzględnia też ulg ani innych odliczeń."
)

_ZASTRZEZENIE_DANINA_LINIOWY = (
    "Dolne oszacowanie: liczony jest tylko dochód z księgi za zamknięte miesiące "
    "(wpisy z miesięcy otwartych nie wchodzą do dochodu). Podstawa jest pomniejszona o "
    "składkę zdrowotną zapłaconą do końca miesiąca odczytu, nie więcej niż limit roku "
    "(art. 30h ust. 2 pkt 1 ustawy o PIT). Dochody spoza księgi (np. etat, najem) mogą "
    "ten wynik zwiększyć, a program ich nie zna. Program nie uwzględnia też ulg."
)

_POWOD_BRAK_PROFILU = (
    "Brak profilu podatkowego obejmującego 1.12.{rok}: program nie zna formy "
    "opodatkowania na ten dzień, więc tej pozycji nie liczy. Załóż profil "
    "podatkowy obejmujący ten dzień."
)


@dataclass(frozen=True)
class PozycjaProgu:
    """Jedna pozycja osi: próg, zużycie, zapas i prognoza.

    Pola liczbowe są wypełnione TYLKO dla statusów liczbowych (przed/na/po
    progiem); „nieznany", „nie dotyczy" i „prawo utracone" mówią zdaniem w
    `powod` i nie mają kwot, żeby nikt nie przeczytał zera jako wynik.

    `miesiac_przekroczenia` to 'RRRR-MM' pierwszego miesiąca, w którym przy
    równym tempie zużycie PRZEKRACZA próg. Przy dosięgnięciu progu dokładnie
    („na progu") przekroczenie wypada w miesiącu następnym. Gdy nawet do
    grudnia tempo nie sięga progu, pole jest None.

    `zastrzezenie` to ostrzeżenie o zakresie liczby (dolne oszacowanie dochodu
    z księgi dla skali i daniny). Okno, strona i CLI pokazują je w tekście
    widocznym, nie w podpowiedzi."""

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
    zastrzezenie: str | None


@dataclass(frozen=True)
class DaneOsiPodatkow:
    """Komplet ekranu osi: rok, dzień odczytu, forma opodatkowania (wg profilu
    na 1 grudnia roku albo `FORMA_NIEZNANA`), zamknięte miesiące, pozycje
    progów, terminy podatkowe do końca roku z terminarza programu i założenie
    prognozy."""

    rok: int
    na_dzien: date
    forma_opodatkowania: str
    miesiace_zamkniete: int
    pozycje: tuple[PozycjaProgu, ...]
    terminy: tuple[Termin, ...]
    zalozenie_tempa: str


def _forma_na_1_grudnia(conn: sqlite3.Connection, rok: int) -> str:
    """Forma opodatkowania z profilu obowiązującego 1 grudnia roku osi.

    `deklaracja.forma_na_dzien` przy braku profilu odmawia; tu oś tylko
    pokazuje formę, więc brak profilu to `FORMA_NIEZNANA`."""
    try:
        return podatki_profil.obowiazujacy(conn, date(rok, 12, 1)).forma_opodatkowania
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_PROFILU:
            raise
        return FORMA_NIEZNANA


def _miesiace_zamkniete(conn: sqlite3.Connection, rok: int, dzisiaj: date) -> tuple[str, ...]:
    """Zamknięte miesiące `rok` nie późniejsze niż miesiąc `dzisiaj`: miesiąc
    zamknięty PO dniu odczytu nie należy ani do dochodu, ani do tempa."""
    zamkniete: list[str] = []
    for numer in range(1, 13):
        if (rok, numer) > (dzisiaj.year, dzisiaj.month):
            break
        okres = f"{rok}-{numer:02d}"
        if kpir_zamkniecie.czy_zamkniety(conn, okres):
            zamkniete.append(okres)
    return tuple(zamkniete)


def _sumy_miesiaca(conn: sqlite3.Connection, miesiac: str) -> tuple[Decimal, Decimal]:
    """(przychód, koszty) wpisów KPiR za `miesiac`: kol. 11 oraz koszty do dochodu (kol. 12 + 13 + 16 minus natura).

    Suma idzie przez `Decimal` w Pythonie, nie przez SQLite `SUM`: kwoty w
    wierszach są tekstem, a `SUM` nad tekstem liczyłby na floatach. Fabryka
    wierszy połączenia jest ustawiana lokalnie i przywracana."""
    stara_fabryka = conn.row_factory
    try:
        conn.row_factory = sqlite3.Row
        wiersze = conn.execute(
            "SELECT kol11_razem_przychod FROM kpir_wpis WHERE miesiac = ?",
            (miesiac,),
        ).fetchall()
        # Koszty idą tą samą funkcją co pieczęć i ekran Księga: natura z kol. 14 jest już w kol. 12, 13 albo 16.
        # Funkcja sama ustawia fabrykę wierszy, więc liczy się wewnątrz tego samego `try`, przed przywróceniem.
        koszty = kpir_model.suma_kosztow_do_dochodu(conn, miesiac)
    finally:
        conn.row_factory = stara_fabryka
    przychod = sum((Decimal(str(w["kol11_razem_przychod"])) for w in wiersze), Decimal("0"))
    return przychod, koszty


def _otwarte_miesiace_z_wpisami(
    conn: sqlite3.Connection, rok: int, zamkniete: tuple[str, ...]
) -> tuple[str, ...]:
    """Miesiące `rok` bez zamknięcia, w których są wpisy księgi. Ich dochód nie wchodzi do
    dochodu z zamkniętych miesięcy, więc opis roku zakończonego ma je wskazać."""
    otwarte: list[str] = []
    for numer in range(1, 13):
        okres = f"{rok}-{numer:02d}"
        if okres in zamkniete:
            continue
        przychod, koszty = _sumy_miesiaca(conn, okres)
        if przychod != _ZERO or koszty != _ZERO:
            otwarte.append(okres)
    return tuple(otwarte)


def _dopisek_otwartych(otwarte: tuple[str, ...]) -> str:
    """Zdanie do opisu roku zakończonego: kwota obejmuje tylko zamknięte miesiące."""
    if not otwarte:
        return ""
    return (
        "; kwota obejmuje tylko zamknięte miesiące, a w otwartych są wpisy: "
        + ", ".join(otwarte)
        + ". Ich dochód nie wchodzi do wyniku; zamknij te miesiące, żeby go uwzględnić"
    )


def _granica_wplat_zdrowotnych(rok: int, dzisiaj: date) -> str | None:
    """Miesiąc graniczny wpłat składki zdrowotnej do dnia odczytu: rok bieżący
    — bieżący miesiąc (ziarnisto, miesiącami), rok miniony — cały rok, rok
    przyszły — wpłat jeszcze nie ma (None)."""
    if rok < dzisiaj.year:
        return f"{rok}-12"
    if rok == dzisiaj.year:
        return f"{rok}-{dzisiaj.month:02d}"
    return None


def _ostatni_numer(zamkniete: tuple[str, ...]) -> int:
    """Numer ostatniego zamkniętego miesiąca (0, gdy zamkniętych nie ma). Przy
    luce w zbiorze jest większy niż liczba zamkniętych miesięcy."""
    return int(zamkniete[-1][5:7]) if zamkniete else 0


def _dzien_statusu_vat(rok: int, dzisiaj: date) -> date:
    """Dzień, na który czytany jest status VAT: dzień odczytu obcięty do roku
    osi. Rok miniony ocenia się na 31 grudnia, rok przyszły na 1 stycznia.
    Status to stan na dzień, więc nie czyta się go na dzień odczytu poza rokiem."""
    return min(max(dzisiaj, date(rok, 1, 1)), date(rok, 12, 31))


def _prog_z_rejestru(klucz: str, rok: int) -> tuple[Decimal | None, str | None]:
    """Wartość rocznego progu z rejestru na 1 grudnia roku albo powód, czemu
    jej nie ma (skąd wziąć liczbę)."""
    try:
        return rejestr_regul.wartosc(klucz, date(rok, 12, 1)), None
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_REGULY:
            raise
        return None, f"Brak wartości w rejestrze reguł na 1.12.{rok}: {blad}"


def _suma_wplat_zamknietych(
    conn: sqlite3.Connection, rok: int, zamkniete: tuple[str, ...]
) -> Decimal:
    """Suma wpłat składki zdrowotnej liniowca, których DZIEŃ WPŁATY należy do zamkniętych
    miesięcy roku. Każdy miesiąc to różnica wpłat skumulowanych do niego i do
    poprzedniego miesiąca kalendarzowego, więc otwarty miesiąc w środku roku
    (luka) nie wchodzi do sumy, a sumę dzieli się przez liczbę zamkniętych."""
    suma = _ZERO
    for okres in zamkniete:
        rok_m, miesiac_m = int(okres[:4]), int(okres[5:7])
        poprzedni = f"{rok_m - 1:04d}-12" if miesiac_m == 1 else f"{rok_m:04d}-{miesiac_m - 1:02d}"
        do_teraz = wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok, do_miesiaca=okres, forma="liniowy"
        )
        do_poprzedni = wplaty.suma_zaplacona_do_miesiaca(
            conn, rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA, rok=rok, do_miesiaca=poprzedni, forma="liniowy"
        )
        suma += do_teraz - do_poprzedni
    return suma.quantize(_GROSZ)


def _tempo(baza: Decimal, miesiace: int) -> Decimal | None:
    """Kwota na jeden zamknięty miesiąc; None, gdy zamkniętych miesięcy nie ma
    — dzielenie przez zero byłoby wymyśloną prognozą."""
    if miesiace == 0:
        return None
    return baza / Decimal(miesiace)


def _numer_miesiaca_przekroczenia(
    prog: Decimal, baza: Decimal, miesiace: int, ostatni: int, strata: Decimal
) -> int | None:
    """Numer pierwszego miesiąca roku (od 1), w którym dochód narastająco PO odliczeniu straty
    PRZEKRACZA próg, albo None, gdy stanie się to dopiero po grudniu. Wywołujący gwarantuje
    `baza > 0` i `miesiace > 0`; próg jest dodatni (wartość z rejestru).

    `baza` to dochód z zamkniętych miesięcy PRZED stratą, więc dochód narastająco w miesiącu n
    wynosi `baza * n / miesiace`, a po stracie `baza * n / miesiace - strata` (nie mniej niż zero;
    gdy dochód przed stratą jest mniejszy od straty, wynik jest zerem i progu nie przekracza).
    Warunek `baza * n / miesiace - strata > prog` to `baza * n > (prog + strata) * miesiace`.
    Liczy się mnożeniem, bez dzielenia przez tempo, żeby granica nie zależała od zaokrąglenia
    Decimal. Miesiąc nie wskazuje już zamkniętego: szuka się od `ostatni` + 1, gdzie `ostatni` to
    numer ostatniego zamkniętego miesiąca (przy luce, np. zamknięte I i III, `ostatni` jest większy
    niż `miesiace`)."""
    for numer in range(ostatni + 1, 13):
        if baza * numer > (prog + strata) * miesiace:
            return numer
    return None


@dataclass(frozen=True)
class _SeriaDaniny:
    """Prognoza daniny liniowej z jednej serii: kwota na koniec roku, miesiąc
    przekroczenia i tempo dochodu wyświetlane obok. Wszystkie trzy wynikają z
    `P(n) = po_stracie(dochod / m * n) - min(zaplacone_zamkniete + tempo_wplat * (n - ostatni), limit)`,
    gdzie `po_stracie` to `_po_stracie` ze stratą `strata`: z tej samej definicji, nie z dwóch modeli."""

    prognoza_konca: Decimal
    numer_przekroczenia: int | None
    tempo_dochodu: Decimal


def _seria_daniny_liniowej(
    *,
    prog: Decimal,
    dochod: Decimal,
    strata: Decimal,
    miesiace: int,
    ostatni: int,
    zaplacone_zamkniete: Decimal,
    limit: Decimal,
) -> _SeriaDaniny:
    """Seria `P(n)` dla n = ostatni+1 .. 12 (patrz `_SeriaDaniny`). Odliczenie w każdym
    miesiącu jest ucięte limitem roku, więc wpłata roczna z góry nie rośnie ponad limit.
    Wywołujący gwarantuje `miesiace > 0`."""
    tempo_dochodu = dochod / Decimal(miesiace)
    tempo_wplat = zaplacone_zamkniete / Decimal(miesiace)

    def podstawa(n: int) -> Decimal:
        odliczenie = min(zaplacone_zamkniete + tempo_wplat * Decimal(n - ostatni), limit)
        return _po_stracie(tempo_dochodu * Decimal(n), strata) - odliczenie

    numer = next(
        (n for n in range(ostatni + 1, 13) if podstawa(n) > prog),
        None,
    )
    return _SeriaDaniny(
        prognoza_konca=podstawa(12),
        numer_przekroczenia=numer,
        tempo_dochodu=tempo_dochodu,
    )


def _numer_przekroczenia_rzutu(
    prog: Decimal, uzycie: Decimal, tempo: Decimal, ostatni: int
) -> int | None:
    """Numer pierwszego miesiąca roku, w którym seria `S(n)` PRZEKRACZA próg, gdzie
    `S(ostatni)` to zużycie (w tym dopełnienie bieżącego miesiąca) i każdy miesiąc
    po `ostatni` dokłada tempo. Jeśli zużycie już przekracza próg, przekroczenie wypadło
    w miesiącu `ostatni` (bieżącym), a nie w następnym. None, gdy tempo nie rośnie albo
    przekroczenie wypadłoby po grudniu."""
    if uzycie > prog:
        return ostatni
    if tempo <= 0:
        return None
    k = int((prog - uzycie) // tempo) + 1
    numer = ostatni + k
    return numer if numer <= 12 else None


def _dopelnienie_biezacego_vat(tempo: Decimal, wpisane_biezacy: Decimal) -> Decimal:
    """Ile tempa dokłada się do BIEŻĄCEGO miesiąca VAT, który jest zwykle tylko częściowo
    wpisany: różnica między tempem a wpisanym w nim, nie mniej niż zero. Bieżący
    miesiąc liczy się jako większa z kwot (wpisane albo tempo); miesiące po nim dostają
    pełne tempo osobno, w `_prognoza`."""
    return max(_ZERO, tempo - wpisane_biezacy)


def _prognoza(
    *,
    status: str,
    prog: Decimal,
    uzycie: Decimal,
    baza: Decimal,
    miesiace: int,
    ostatni: int,
    rok: int,
    z_ksiegi: bool,
    skutek_przekroczenia: str | None = None,
    dopelnienie_biezacego: Decimal = _ZERO,
    rok_zakonczony: bool = False,
    seria: _SeriaDaniny | None = None,
    strata: Decimal = _ZERO,
    otwarte_z_wpisami: tuple[str, ...] = (),
) -> tuple[Decimal | None, str | None, str | None]:
    """(prognoza_konca_roku, miesiac_przekroczenia, opis), zawsze spójne ze
    statusem. Bez zamkniętych miesięcy tempa nie ma, więc nie ma prognozy.

    `dopelnienie_biezacego` (VAT): tempo brakujące do bieżącego, częściowo
    wpisanego miesiąca, dolicza się do zużycia; miesiące po nim dostają pełne tempo.

    Dla liczników narastających (VAT, składka) prognoza końca roku nie spada
    poniżej zużycia już wpisanego. Dla dochodu z księgi (`z_ksiegi`) nie ma
    takiej podłogi, bo dochód może być ujemny, a zdania mówią „przy tempie z
    księgi" i „nie wiadomo bez innych dochodów"."""
    tempo = _tempo(baza, miesiace) if seria is None else seria.tempo_dochodu
    if tempo is None:
        return None, None, None
    if rok_zakonczony:
        # Rok miniony: nie ma czego prognozować. Wynik roku to zużycie, a miesiąc
        # przekroczenia (jeśli był) już minął, więc nie wskazuje się go jako przyszłego.
        dopisek = _dopisek_otwartych(otwarte_z_wpisami)
        if status in _STATUSY_PO:
            return uzycie.quantize(_GROSZ), None, (
                "próg przekroczony w roku, który się zakończył" + dopisek
            )
        return uzycie.quantize(_GROSZ), None, (
            "rok zakończony: zużycie to wynik roku, bez prognozy" + dopisek
        )
    if seria is not None:
        # Danina liniowa: kwota, miesiąc i tempo z jednej serii `_SeriaDaniny`.
        prognoza_konca = seria.prognoza_konca.quantize(_GROSZ)
    elif z_ksiegi:
        prognoza_konca = _po_stracie(tempo * Decimal("12"), strata).quantize(_GROSZ)
    else:
        # Pełny rzut: zużycie już wpisane plus tempo na miesiące bez wpisu.
        prognoza_konca = (
            uzycie + dopelnienie_biezacego + tempo * Decimal(12 - ostatni)
        ).quantize(_GROSZ)
    tempo_slowo = "przy tempie z księgi" if z_ksiegi else "przy założeniu tempa"

    if status in _STATUSY_PO:
        if z_ksiegi:
            opis = (
                "próg już przekroczony wg księgi; przy tempie z księgi przekroczenie "
                "utrzyma się do końca roku, nie wiadomo bez innych dochodów"
            )
        else:
            opis = (
                f"próg już przekroczony; {skutek_przekroczenia}"
                if skutek_przekroczenia
                else "próg już przekroczony"
            )
        return prognoza_konca, None, opis

    if seria is not None:
        numer = seria.numer_przekroczenia
    elif z_ksiegi:
        numer = (
            _numer_miesiaca_przekroczenia(prog, baza, miesiace, ostatni, strata)
            if baza > 0
            else None
        )
    else:
        numer = _numer_przekroczenia_rzutu(
            prog, uzycie + dopelnienie_biezacego, tempo, ostatni
        )

    if status in _STATUSY_NA:
        if numer is None:
            return prognoza_konca, None, "próg dosięgnięty; każda dalsza kwota go przekroczy"
        miesiac = f"{rok}-{numer:02d}"
        opis = (
            f"próg dosięgnięty; każda dalsza kwota go przekroczy, {tempo_slowo} "
            f"przekroczenie wypada w miesiącu {miesiac}"
        )
        if z_ksiegi:
            opis += "; nie wiadomo bez innych dochodów"
        return prognoza_konca, miesiac, opis

    if numer is None:
        if z_ksiegi:
            opis = "przy tempie z księgi nie wiadomo, czy próg zostanie przekroczony: nie wiadomo bez innych dochodów"
        elif tempo <= 0:
            opis = (
                "przy założeniu tempa z zamkniętych miesięcy (zero albo strata) próg nie "
                "zostanie przekroczony w tym roku"
            )
        else:
            opis = (
                "przy założeniu: zużycie wpisane plus tempo na miesiące bez wpisu, próg "
                "nie zostanie przekroczony do 31 grudnia"
            )
        return prognoza_konca, None, opis

    miesiac = f"{rok}-{numer:02d}"
    opis = f"{tempo_slowo} próg zostanie przekroczony w miesiącu {miesiac}"
    if z_ksiegi:
        opis += "; nie wiadomo bez innych dochodów"
    return prognoza_konca, miesiac, opis


def _pozycja_bez_liczb(
    *, status: str, nazwa: str, klucz: str, przepis: str, miesiace: int, powod: str
) -> PozycjaProgu:
    """Pozycja bez kwot: „nieznany", „nie dotyczy" albo „prawo utracone".
    Jej liczby żyją w `powod` jako zdanie, nie jako rubryki."""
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
        zastrzezenie=None,
    )


def _pozycja_z_prog(
    *,
    nazwa: str,
    klucz: str,
    przepis: str,
    uzycie_opis: str,
    uzycie: Decimal,
    baza: Decimal,
    prog: Decimal,
    miesiace: int,
    ostatni: int,
    rok: int,
    z_ksiegi: bool,
    zastrzezenie: str | None,
    skutek_przekroczenia: str | None = None,
    dopelnienie_biezacego: Decimal = _ZERO,
    rok_zakonczony: bool = False,
    seria: _SeriaDaniny | None = None,
    strata: Decimal = _ZERO,
    otwarte_z_wpisami: tuple[str, ...] = (),
) -> PozycjaProgu:
    """Pozycja liczbowa: status z porównania PEŁNEGO zużycia z progiem, zapas i
    prognoza z tempa (`baza` z zamkniętych miesięcy).

    Porównanie jest ścisłe: równość to „na progu", a przekroczenie to „po
    progu". Dla dochodu z księgi (`z_ksiegi`, skala i danina) porównuje się po
    zaokrągleniu do pełnych złotych ROUND_HALF_UP, jak podstawę w rocznym
    silniku PIT, a statusy mają końcówkę „wg księgi". VAT i składka porównują
    się co do grosza."""
    if z_ksiegi:
        porownywane = uzycie.quantize(_ZLOTY, rounding=ROUND_HALF_UP)
        if porownywane > prog:
            status = STATUS_PO_PROGU_WG_KSIEGI
        elif porownywane == prog:
            status = STATUS_NA_PROGU_WG_KSIEGI
        else:
            status = STATUS_PRZED_PROGIEM_WG_KSIEGI
    else:
        porownywane = uzycie.quantize(_GROSZ)
        if porownywane > prog:
            status = STATUS_PO_PROGU
        elif porownywane == prog:
            status = STATUS_NA_PROGU
        else:
            status = STATUS_PRZED_PROGIEM

    tempo = _tempo(baza, miesiace) if seria is None else seria.tempo_dochodu
    prognoza_konca, miesiac, opis = _prognoza(
        status=status,
        prog=prog,
        uzycie=porownywane,
        baza=baza,
        miesiace=miesiace,
        ostatni=ostatni,
        rok=rok,
        z_ksiegi=z_ksiegi,
        skutek_przekroczenia=skutek_przekroczenia,
        dopelnienie_biezacego=dopelnienie_biezacego,
        rok_zakonczony=rok_zakonczony,
        seria=seria,
        strata=strata,
        otwarte_z_wpisami=otwarte_z_wpisami,
    )
    return PozycjaProgu(
        nazwa=nazwa,
        klucz_reguly=klucz,
        przepis=przepis,
        status=status,
        uzycie_opis=uzycie_opis,
        uzycie=porownywane.quantize(_GROSZ),
        prog=prog.quantize(_GROSZ),
        zapas_do_progu=(prog - porownywane).quantize(_GROSZ),
        miesiace_zamkniete=miesiace,
        tempo=None if tempo is None else tempo.quantize(_GROSZ),
        prognoza_konca_roku=prognoza_konca,
        miesiac_przekroczenia=miesiac,
        prognoza_opis=opis,
        powod=None,
        zastrzezenie=zastrzezenie,
    )


def _pozycja_prog_skaly(
    *,
    forma: str,
    dochod: Decimal | None,
    strata: Decimal | None,
    powod_dochodu: str | None,
    miesiace: int,
    ostatni: int,
    rok: int,
    rok_zakonczony: bool,
    otwarte_z_wpisami: tuple[str, ...] = (),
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
                f"Forma opodatkowania na 1.12.{rok} to {forma} — progresja 12%/32% "
                "powyżej progu dotyczy wyłącznie skali; podatek liniowy (19% bez progu) "
                "jej nie rozstrzyga."
            ),
        )
    prog, powod_progu = _prog_z_rejestru(klucz, rok)
    if prog is None:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=powod_progu or "—",
        )
    if dochod is None or strata is None:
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
            "dochód narastająco za zamknięte miesiące księgi (kol. 11 − kol. 12/13/16 "
            "− składki społeczne zapłacone − straty z lat ubiegłych, najwyżej do dochodu), zaokrąglony do pełnych "
            "złotych jak w rocznym silniku PIT"
        ),
        uzycie=_po_stracie(dochod, strata),
        baza=dochod,
        strata=strata,
        prog=prog,
        miesiace=miesiace,
        ostatni=ostatni,
        rok=rok,
        z_ksiegi=True,
        zastrzezenie=_ZASTRZEZENIE_KSIEGA,
        rok_zakonczony=rok_zakonczony,
        otwarte_z_wpisami=otwarte_z_wpisami,
    )


def _pozycja_limit_zdrowotnej(
    *,
    conn: sqlite3.Connection,
    forma: str,
    rok: int,
    dzisiaj: date,
    zamkniete: tuple[str, ...],
) -> PozycjaProgu:
    nazwa = "Limit odliczenia składki zdrowotnej (liniowy)"
    klucz = rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    przepis = rejestr_regul.gdzie_szukac(klucz)
    miesiace = len(zamkniete)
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
                f"Forma opodatkowania na 1.12.{rok} to {forma} — odliczenie składki "
                "zdrowotnej od dochodu przysługuje wyłącznie na liniowym (art. 30c ust. 2 "
                "pkt 2 ustawy o PIT); na skali składka nie jest odliczana."
                if forma == "skala"
                else f"Forma opodatkowania na 1.12.{rok} to {forma}: inna zasada odliczenia "
                "składki zdrowotnej, bez rocznego limitu osi."
            ),
        )
    prog, powod_progu = _prog_z_rejestru(klucz, rok)
    if prog is None:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=powod_progu or "—",
        )
    granica = _granica_wplat_zdrowotnych(rok, dzisiaj)
    try:
        uzycie = (
            wplaty.suma_zaplacona_do_miesiaca(
                conn,
                rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
                rok=rok,
                do_miesiaca=granica,
                forma="liniowy",
            )
            if granica is not None
            else _ZERO
        )
        baza = _suma_wplat_zamknietych(conn, rok, zamkniete)
        ostatni_wpisany = max(
            _ostatni_numer(zamkniete),
            wplaty.ostatni_miesiac_wplat(
                conn,
                rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
                rok=rok,
                do_miesiaca=granica,
                forma="liniowy",
            )
            if granica is not None
            else 0,
        )
    except PodatkiError as blad:
        # Wpłata za okres bez profilu nie wiadomo, czy należy do formy liniowej: pozycja jest nieznana.
        if blad.kod != KOD_BRAK_PROFILU:
            raise
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=str(blad),
        )
    return _pozycja_z_prog(
        nazwa=nazwa,
        klucz=klucz,
        przepis=przepis,
        uzycie_opis=(
            "składka zdrowotna ZAPŁACONA w roku (ewidencja wpłat, do dnia odczytu z "
            "dokładnością do miesiąca) — odliczeniu podlega zapłacona, nie należna "
            "(art. 30c ust. 2 pkt 2 ustawy o PIT)"
        ),
        uzycie=uzycie,
        baza=baza,
        prog=prog,
        miesiace=miesiace,
        ostatni=ostatni_wpisany,
        rok=rok,
        z_ksiegi=False,
        zastrzezenie=None,
        skutek_przekroczenia=(
            "kolejne wpłaty ponad limit nie obniżają podatku (art. 30c ust. 2 pkt 2 "
            "ustawy o PIT)"
        ),
        rok_zakonczony=rok < dzisiaj.year,
    )


def _odliczenie_zdrowotnej(
    conn: sqlite3.Connection, *, forma: str, rok: int, dzisiaj: date, zamkniete: tuple[str, ...]
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None, str | None]:
    """Odliczenie składki zdrowotnej, które danina odejmuje od dochodu (art. 30h ust. 2
    pkt 1 ustawy o PIT): (do dnia odczytu, z wpłat zamkniętych miesięcy po limicie, suma
    wpłat zamkniętych miesięcy PRZED limitem, limit roku, powód braku). Liczy je ta sama
    funkcja co zeznanie roczne, `obliczenia.odliczenie_skladki_zdrowotnej`, z limitem roku
    czytanym na 1 grudnia. Prognozy odliczenia nie liczy tu: liczy ją seria daniny, z tej
    samej sumy i limitu. Odliczenie ma tylko forma liniowa."""
    if forma != "liniowy":
        return _ZERO, _ZERO, _ZERO, _ZERO, None
    klucz = rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY
    limit, powod = _prog_z_rejestru(klucz, rok)
    if limit is None:
        return None, None, None, None, powod or "—"
    granica = _granica_wplat_zdrowotnych(rok, dzisiaj)
    try:
        zaplacona_do_dnia = (
            wplaty.suma_zaplacona_do_miesiaca(
                conn,
                rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
                rok=rok,
                do_miesiaca=granica,
                forma="liniowy",
            )
            if granica is not None
            else _ZERO
        )
        zaplacona_zamknietych = _suma_wplat_zamknietych(conn, rok, zamkniete)
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_PROFILU:
            raise
        return None, None, None, None, str(blad)
    odliczenie_zamknietych = obliczenia.odliczenie_skladki_zdrowotnej(
        zaplacona_zamknietych, limit_roczny=limit
    )
    return (
        obliczenia.odliczenie_skladki_zdrowotnej(zaplacona_do_dnia, limit_roczny=limit),
        odliczenie_zamknietych,
        zaplacona_zamknietych,
        limit,
        None,
    )


def _pozycja_danina(
    *,
    forma: str,
    dochod: Decimal | None,
    strata: Decimal | None,
    powod_dochodu: str | None,
    odliczenie_do_dnia: Decimal | None,
    odliczenie_zamknietych: Decimal | None,
    zaplacona_zamknietych: Decimal | None,
    limit_zdrowotnej: Decimal | None,
    powod_odliczenia: str | None,
    miesiace: int,
    ostatni: int,
    rok: int,
    rok_zakonczony: bool,
    otwarte_z_wpisami: tuple[str, ...] = (),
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
    if forma == FORMA_RYCZALT:
        # Podstawa daniny (art. 30h ust. 2 ustawy o PIT) to dochody z art. 27 ust. 1, 9, 9a, 30b,
        # 30c i 30f. Ryczałt ewidencjonowany nie jest na tej liście (ma własną ustawę o
        # zryczałtowanym podatku dochodowym), więc danina z tej formy nie dotyczy.
        return _pozycja_bez_liczb(
            status=STATUS_NIE_DOTYCZY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                "Forma ryczałt: przychód z ryczałtu nie wchodzi do podstawy daniny solidarnościowej "
                "(art. 30h ust. 2 ustawy o PIT: podstawa to dochody z art. 27 ust. 1, 9, 9a, "
                "art. 30b, art. 30c i art. 30f)."
            ),
        )
    if forma not in _FORMY_Z_DOCHODEM:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                f"Forma opodatkowania na 1.12.{rok} to {forma} — silnik programu nie liczy "
                "dochodu tej formy, więc porównanie z progiem daniny byłoby zgadnięciem."
            ),
        )
    prog, powod_progu = _prog_z_rejestru(klucz, rok)
    if prog is None:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=powod_progu or "—",
        )
    if dochod is None or strata is None:
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=powod_dochodu or "—",
        )
    # Strata odejmuje się od dochodu przed tempem i prognozą (`baza` to dochód przed stratą), a bieżące
    # zużycie zostaje po stracie. Składka zdrowotna na liniowym idzie w `uzycie`, po stracie.
    dochod_po_stracie = _po_stracie(dochod, strata)
    uzycie_daniny = dochod_po_stracie
    baza_daniny = dochod
    seria: _SeriaDaniny | None = None
    dopisek = ""
    if forma == "liniowy":
        if (
            odliczenie_do_dnia is None
            or odliczenie_zamknietych is None
            or zaplacona_zamknietych is None
            or limit_zdrowotnej is None
        ):
            return _pozycja_bez_liczb(
                status=STATUS_NIEZNANY,
                nazwa=nazwa,
                klucz=klucz,
                przepis=przepis,
                miesiace=miesiace,
                powod=powod_odliczenia or "—",
            )
        uzycie_daniny = max(dochod_po_stracie - odliczenie_do_dnia, _ZERO)
        baza_daniny = max(dochod - odliczenie_zamknietych, _ZERO)
        if miesiace > 0:
            seria = _seria_daniny_liniowej(
                prog=prog,
                dochod=dochod,
                strata=strata,
                miesiace=miesiace,
                ostatni=ostatni,
                zaplacone_zamkniete=zaplacona_zamknietych,
                limit=limit_zdrowotnej,
            )
        dopisek = (
            "; podstawa pomniejszona o składkę zdrowotną zapłaconą do dnia odczytu, nie "
            "więcej niż limit roku (art. 30h ust. 2 pkt 1 ustawy o PIT)"
        )
    return _pozycja_z_prog(
        nazwa=nazwa,
        klucz=klucz,
        przepis=przepis,
        uzycie_opis=(
            "dochód narastająco za zamknięte miesiące księgi"
            + (
                " po odliczeniu strat z lat ubiegłych"
                if rok >= danina_solidarnosciowa.ROK_PIERWSZEJ_DANINY_ZE_STRATA
                else " przed stratą z lat ubiegłych"
            )
            + " — DOLNE oszacowanie: "
            "art. 30h ust. 2 ustawy o PIT sumuje dochody ze WSZYSTKICH źródeł (także "
            "etat, najem), a program zna tylko działalność z księgi" + dopisek
        ),
        uzycie=uzycie_daniny,
        baza=baza_daniny,
        prog=prog,
        miesiace=miesiace,
        ostatni=ostatni,
        rok=rok,
        z_ksiegi=True,
        zastrzezenie=(
            _ZASTRZEZENIE_DANINA_LINIOWY if forma == "liniowy" else _ZASTRZEZENIE_KSIEGA
        ),
        rok_zakonczony=rok_zakonczony,
        seria=seria,
        strata=strata,
        otwarte_z_wpisami=otwarte_z_wpisami,
    )


def _pozycja_vat(
    *,
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    rok: int,
    dzisiaj: date,
    zamkniete: tuple[str, ...],
) -> PozycjaProgu:
    nazwa = "Limit zwolnienia z VAT (art. 113)"
    klucz = rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113
    przepis = rejestr_regul.gdzie_szukac(klucz)
    miesiace = len(zamkniete)
    # Przed startem działalności nie ma za ten rok sprzedaży ani limitu, więc powód jest data startu, a nie status VAT.
    if cfg.data_rozpoczecia.year > rok:
        return _pozycja_bez_liczb(
            status=STATUS_NIE_DOTYCZY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=(
                f"Działalność rozpoczęła się {cfg.data_rozpoczecia:%d.%m.%Y}, więc w {rok} r. "
                "nie ma sprzedaży ani limitu."
            ),
        )
    try:
        licznik = uslugi_zwolnienie_vat.licznik(
            cfg, conn, rok=rok, dzisiaj=_dzien_statusu_vat(rok, dzisiaj)
        )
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
    if isinstance(licznik, uslugi_zwolnienie_vat.NieustalonaUtrata):
        return _pozycja_bez_liczb(
            status=STATUS_NIEZNANY,
            nazwa=nazwa,
            klucz=klucz,
            przepis=przepis,
            miesiace=miesiace,
            powod=licznik.zdanie(
                spolka=uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg),
                status_w_configu=not cfg.status_vat_do_uzupelnienia,
            ),
        )
    baza = uslugi_zwolnienie_vat.sprzedaz_okresow(conn, zamkniete)
    ostatni_wpisany = max(
        _ostatni_numer(zamkniete),
        uslugi_zwolnienie_vat.ostatni_miesiac_sprzedazy(conn, rok),
    )
    dopelnienie = _ZERO
    if (
        rok == dzisiaj.year
        and ostatni_wpisany >= dzisiaj.month
        and _ostatni_numer(zamkniete) < dzisiaj.month
    ):
        # Bieżący miesiąc jest otwarty i leży na lub przed ostatnim wpisanym, więc `12 - ostatni`
        # go nie obejmuje, a jest on zwykle tylko częściowo wpisany: brakująca część tempa
        # dochodzi do niego. Gdy bieżący miesiąc nie ma wpisu i nie ma późniejszego, ostatni
        # wpisany jest wcześniejszy, a pełne tempo już jest w `12 - ostatni`, więc nie
        # dopisujemy go drugi raz. Wpisy późniejsze niż bieżący miesiąc są w zużyciu jako wpisane.
        wpisane_biezacy = uslugi_zwolnienie_vat.sprzedaz_okresow(
            conn, (f"{rok}-{dzisiaj.month:02d}",)
        )
        tempo_vat = _tempo(
            uslugi_zwolnienie_vat.sprzedaz_okresow(conn, zamkniete), miesiace
        )
        if tempo_vat is not None:
            dopelnienie = _dopelnienie_biezacego_vat(tempo_vat, wpisane_biezacy)
    return _pozycja_z_prog(
        nazwa=nazwa,
        klucz=klucz,
        przepis=przepis,
        uzycie_opis=(
            "sprzedaż netto z rejestru VAT za cały rok kalendarzowy, bez cięcia po dniu "
            "odczytu; limit jest już po "
            "proporcji z art. 113 ust. 9 ustawy o VAT (start działalności w trakcie roku), "
            "liczonej przez `uslugi.zwolnienie_vat`"
        ),
        uzycie=licznik.uzycie,
        baza=baza,
        prog=licznik.limit,
        miesiace=miesiace,
        ostatni=ostatni_wpisany,
        rok=rok,
        z_ksiegi=False,
        zastrzezenie=None,
        skutek_przekroczenia=(
            "zwolnienie traci moc od czynności, która przekroczyła limit (art. 113 ust. 5 "
            "ustawy o VAT), więc od niej trzeba naliczać VAT"
        ),
        dopelnienie_biezacego=dopelnienie,
        rok_zakonczony=rok < dzisiaj.year,
    )


def _po_stracie(dochod: Decimal, strata: Decimal) -> Decimal:
    """Dochód po odliczeniu straty z lat ubiegłych. Strata schodzi najwyżej do wysokości dochodu, więc
    nie daje wyniku ujemnego (art. 9 ust. 3 ustawy o PIT); dochód ujemny zostaje bez zmian. Tak liczy zaliczka
    (`deklaracja.wylicz_narastajaco`)."""
    return dochod - min(strata, max(dochod, _ZERO))


def _strata_roku(
    conn: sqlite3.Connection, rok: int, dochod: Decimal | None, powod: str | None
) -> tuple[Decimal | None, str | None]:
    """Strata z lat ubiegłych odliczona w `rok` albo powód, czemu jej nie ma. Kwota nie jest przycinana do
    dochodu: przycina ją `_po_stracie` przy każdym punkcie liczenia. Bez dochodu nie ma czego pomniejszać,
    więc powód dochodu przechodzi dalej. Ewidencja strat, która nie przechodzi kontroli, to odmowa pozycji z powodem."""
    if dochod is None:
        return None, powod
    try:
        return straty.suma_odliczen_roku(conn, rok), None
    except PodatkiError as blad:
        return None, str(blad)


def _dochod_z_ksiegi(
    conn: sqlite3.Connection,
    rok: int,
    zamkniete: tuple[str, ...],
    forma: str,
    data_zakonczenia: date | None = None,
) -> tuple[Decimal | None, str | None]:
    """Dochód z księgi za zamknięte miesiące (dolne oszacowanie) albo powód,
    czemu go nie ma. Liczy się tylko dla form, w których silnik liczy dochód.

    Liczy go ta sama funkcja co silnik zaliczki (`deklaracja.dochod_zamknietych_miesiecy`):
    składki społeczne ZAPŁACONE do końca miesiąca, nie należne, i korekta remanentowa. Składka należna, a niezapłacona,
    nie zmniejsza dochodu. Gdy za któryś miesiąc program nie zna składki z kartoteki (brak kartoteki, zbieg bez
    podstawy z etatu, zakres składek, którego program nie liczy), zwraca powód zamiast kwoty, tak jak przy braku
    modułu stawek: pozycje dochodowe dostają „nieznany", reszta osi liczy się dalej."""
    if forma not in _FORMY_Z_DOCHODEM:
        return None, None
    try:
        stawki.pobierz_modul_stawek(rok)  # brak stawek roku to powód zamiast kwoty, poniżej
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_STAWEK_DLA_ROKU:
            raise
        return None, (
            f"Brak zakodowanych stawek podatkowych dla roku {rok} — bez modułu stawek "
            "program nie policzy dochodu do progu tego roku. "
            f"Dopisz podatki/stawki_{rok}.py."
        )
    if not zamkniete:
        return None, (
            "brak zamkniętych miesięcy księgi w tym roku: nie ma dochodu do porównania, "
            "a wpisy z miesięcy otwartych nie są liczone"
        )
    try:
        dochod = podatki_deklaracja.dochod_zamknietych_miesiecy(
            conn, rok=rok, zamkniete=zamkniete, data_zakonczenia=data_zakonczenia
        )
    except (PodatkiError, NieprawidloweDaneError) as blad:
        return None, str(blad)
    return dochod.quantize(_GROSZ), None


def os_podatkow(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, dzisiaj: date
) -> DaneOsiPodatkow:
    """Komplet osi progów roku `rok` na dzień `dzisiaj` — czysty odczyt.

    Odmowy w górę (bez zamiany na kwoty): `uslugi.kpir.wymagaj_kpir` dla ksiąg
    handlowych. Odmowa składek społecznych (`odliczenie_miesiaca`) nie odmawia osi:
    pozycje dochodowe (skala, danina) dostają „nieznany" z powodem, a VAT i terminy
    liczą się dalej.

    Brak profilu obejmującego 1 grudnia roku nie odmawia całej osi: pozycje
    zależne od formy dostają „nieznany" z powodem. Brak modułu stawek dla roku
    też nie odmawia całości: pozycje dochodowe dostają „nieznany", a pozycje z
    progiem czytanym z rejestru liczą się dalej."""
    uslugi_kpir.wymagaj_kpir(cfg)

    forma = _forma_na_1_grudnia(conn, rok)
    zamkniete = _miesiace_zamkniete(conn, rok, dzisiaj)
    miesiace = len(zamkniete)
    ostatni = _ostatni_numer(zamkniete)
    dochod, powod_dochodu = _dochod_z_ksiegi(conn, rok, zamkniete, forma, cfg.data_zakonczenia)
    strata, powod_straty = _strata_roku(conn, rok, dochod, powod_dochodu)
    # Danina od 2027 odlicza stratę z art. 9 (art. 30h ust. 2 pkt 1 lit. a w brzmieniu Dz.U. 2026 poz. 1585),
    # za 2026 podstawa jest przed stratą, tak jak w `danina_solidarnosciowa.wylicz`.
    if rok >= danina_solidarnosciowa.ROK_PIERWSZEJ_DANINY_ZE_STRATA:
        strata_daniny, powod_daniny = strata, powod_straty
    else:
        strata_daniny, powod_daniny = _ZERO, powod_dochodu
    (
        odliczenie_do_dnia,
        odliczenie_zamknietych,
        zaplacona_zamknietych,
        limit_zdrowotnej,
        powod_odliczenia,
    ) = _odliczenie_zdrowotnej(
        conn, forma=forma, rok=rok, dzisiaj=dzisiaj, zamkniete=zamkniete
    )

    rok_zakonczony = rok < dzisiaj.year
    otwarte_z_wpisami = _otwarte_miesiace_z_wpisami(conn, rok, zamkniete) if rok_zakonczony else ()
    pozycje = (
        _pozycja_prog_skaly(
            forma=forma,
            dochod=dochod,
            strata=strata,
            powod_dochodu=powod_straty,
            miesiace=miesiace,
            ostatni=ostatni,
            rok=rok,
            rok_zakonczony=rok_zakonczony,
            otwarte_z_wpisami=otwarte_z_wpisami,
        ),
        _pozycja_limit_zdrowotnej(
            conn=conn, forma=forma, rok=rok, dzisiaj=dzisiaj, zamkniete=zamkniete
        ),
        _pozycja_danina(
            forma=forma,
            dochod=dochod,
            strata=strata_daniny,
            powod_dochodu=powod_daniny,
            odliczenie_do_dnia=odliczenie_do_dnia,
            odliczenie_zamknietych=odliczenie_zamknietych,
            zaplacona_zamknietych=zaplacona_zamknietych,
            limit_zdrowotnej=limit_zdrowotnej,
            powod_odliczenia=powod_odliczenia,
            miesiace=miesiace,
            ostatni=ostatni,
            rok=rok,
            rok_zakonczony=rok_zakonczony,
            otwarte_z_wpisami=otwarte_z_wpisami,
        ),
        _pozycja_vat(conn=conn, cfg=cfg, rok=rok, dzisiaj=dzisiaj, zamkniete=zamkniete),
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


@dataclass(frozen=True)
class DochodRoku:
    """Dochód roku z zamkniętych miesięcy księgi: kwota albo `None` z powodem, i liczba miesięcy, które weszły do sumy."""

    kwota: Decimal | None
    zamkniete_miesiace: int
    powod: str | None


def dochod_roku(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, dzisiaj: date) -> DochodRoku:
    """Dochód roku `rok` z zamkniętych miesięcy księgi, z liczbą tych miesięcy, albo powód, czemu go nie ma.

    Dla JDG ta sama funkcja co w osi podatków (`_dochod_z_ksiegi`), więc karta sytuacji i oś liczą jedną kwotę. To dolne
    oszacowanie roku: wpisy miesięcy otwartych się w nim nie liczą. Forma spoza skali i liniowego nie ma dochodu z księgi.

    Dla spółki cywilnej to dochód spółki z KPiR od stycznia do ostatniego zamkniętego miesiąca, przed podziałem na
    wspólników (`podatki.wspolnicy.dochod_spolki_narastajaco`). Udział wspólnika nakłada na nią wołający."""
    if cfg.forma_prawna == "sp_cywilna":
        zamkniete = _miesiace_zamkniete(conn, rok, dzisiaj)
        if not zamkniete:
            return DochodRoku(
                kwota=None,
                zamkniete_miesiace=0,
                powod=f"Nie ma zamkniętego miesiąca księgi spółki w {rok} roku, więc program nie zna jej dochodu.",
            )
        dochod_spolki = podatki_wspolnicy.dochod_spolki_narastajaco(conn, zamkniete[-1])
        return DochodRoku(kwota=dochod_spolki, zamkniete_miesiace=len(zamkniete), powod=None)
    uslugi_kpir.wymagaj_kpir(cfg)
    forma = _forma_na_1_grudnia(conn, rok)
    zamkniete = _miesiace_zamkniete(conn, rok, dzisiaj)
    dochod_ksiegi, powod_ksiegi = _dochod_z_ksiegi(conn, rok, zamkniete, forma, cfg.data_zakonczenia)
    return DochodRoku(kwota=dochod_ksiegi, zamkniete_miesiace=len(zamkniete), powod=powod_ksiegi)


def forma_roku(conn: sqlite3.Connection, rok: int) -> str:
    """Forma opodatkowania z profilu obowiązującego 1 grudnia roku albo `FORMA_NIEZNANA`. Ta sama reguła co oś podatków."""
    return _forma_na_1_grudnia(conn, rok)


def formatuj(dane: DaneOsiPodatkow) -> str:
    """Wydruk czytelny dla człowieka — konsola, pole tekstowe okna i odpowiedź
    CLI. Ta funkcja NICZEGO nie liczy: kwoty bierze gotowe z pozycji i tylko
    formatuje. Pozycje bez liczb pokazują jedno zdanie z `powod`."""
    linie = [
        f"Oś podatków i progów na {dane.na_dzien.isoformat()}, rok podatkowy {dane.rok}",
        (
            f"forma opodatkowania (wg profilu na 1.12.{dane.rok}): "
            f"{dane.forma_opodatkowania}; zamknięte miesiące księgi: {dane.miesiace_zamkniete}"
        ),
        "",
    ]
    for p in dane.pozycje:
        linie.append(f"{p.nazwa} — {p.status}")
        linie.append(f"  przepis: {p.przepis} (klucz rejestru: {p.klucz_reguly})")
        if p.uzycie is not None and p.prog is not None:
            linie.append(
                f"  {p.uzycie_opis}: {formatuj_kwote(p.uzycie)} z {formatuj_kwote(p.prog)} zł"
            )
            if p.zapas_do_progu is not None:
                linie.append(f"  zapas do progu: {formatuj_kwote(p.zapas_do_progu)} zł")
            if p.tempo is not None and p.prognoza_konca_roku is not None:
                linie.append(
                    f"  tempo: {formatuj_kwote(p.tempo)} zł na zamknięty miesiąc; "
                    f"prognoza końca roku przy tym tempie: "
                    f"{formatuj_kwote(p.prognoza_konca_roku)} zł"
                )
            if p.prognoza_opis is not None:
                linie.append(f"  prognoza: {p.prognoza_opis}")
            if p.zastrzezenie is not None:
                linie.append(f"  zastrzeżenie: {p.zastrzezenie}")
        elif p.powod is not None:
            linie.append(f"  {p.powod}")
        linie.append("")
    if dane.terminy:
        linie.append(f"Terminy z terminarza programu do 31.12.{dane.rok}:")
        for t in dane.terminy:
            wiersz = f"  {t.data.isoformat()}  {t.opis}"
            if t.data_ustawowa != t.data:
                wiersz += f" (ustawowo {t.data_ustawowa.isoformat()})"
            linie.append(wiersz)
    else:
        linie.append(
            f"Terminy z terminarza programu do 31.12.{dane.rok}: brak pozycji "
            "(dzień odczytu jest po końcu tego roku albo nie ma nic do pokazania)."
        )
    linie.append("")
    linie.append(dane.zalozenie_tempa)
    return "\n".join(linie)
