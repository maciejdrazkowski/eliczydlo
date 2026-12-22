"""Wpłata na PFRON za miesiąc: art. 21 ust. 1 i 2 ustawy o rehabilitacji zawodowej i społecznej.

Pracodawca zatrudniający co najmniej 25 pracowników w przeliczeniu na pełny wymiar czasu pracy
wpłaca za każdy etat brakujący do wskaźnika 6 % osób niepełnosprawnych: 40,65 % przeciętnego
wynagrodzenia (komunikat GUS za kwartał, art. 2 pkt 4) razy liczba brakujących etatów. Przy
wskaźniku co najmniej 6 % wpłaty nie ma.

Moduł liczy na etatach, które dostaje od wołającego (kartoteka płacowa). Nie czyta bazy i nie
zgaduje: brak wartości w rejestrze to wyjątek `PodatkiError`, a nie kwota zero."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul

_DWA_MIEJSCA = Decimal("0.01")


def zaokraglij_etaty(etaty: Decimal) -> Decimal:
    """Etaty w DEK-I-0 (poz. 16, 17 i 32) wykazuje się z dokładnością do dwóch miejsc po przecinku, z połówką
    w górę (wyjaśnienia PFRON do DEK-I-0, pozycja 16 i blok D). Bez tego 30,0322… etatu daje grosze wpłaty."""
    return etaty.quantize(_DWA_MIEJSCA, rounding=ROUND_HALF_UP)


#: Wpłata zaokrąglana do pełnych złotych: art. 49 ust. 1 ustawy o rehabilitacji odsyła do przepisów OP, a art. 63 § 1 OP
#: zaokrągla kwoty do pełnych złotych (końcówka poniżej 50 gr pomijana, 50 gr i więcej podwyższana).
_PELNY_ZLOTY = Decimal("1")


@dataclass(frozen=True)
class WplataPfron:
    """Wynik wyliczenia za jeden miesiąc. `kwota` to zero, gdy obowiązku nie ma; `powod_braku`
    mówi wtedy, który próg go wyłączył, żeby zestawienie nie zostawiało zera bez wyjaśnienia."""

    okres: str
    etaty_zatrudnienia: Decimal
    etaty_niepelnosprawnych: Decimal
    obowiazek: bool
    brakujace_etaty: Decimal
    przecietne_wynagrodzenie: Decimal | None
    stawka: Decimal | None
    kwota: Decimal
    powod_braku: str
    #: Etaty osób wyłączonych ze stanu za miesiąc (art. 21 ust. 5), podane przez człowieka; zero, gdy nie było.
    wylaczone_etaty: Decimal = Decimal("0")
    #: Z tych wyłączonych etatów te osób z orzeczeniem (urlop bezpłatny). Wychodzą też z licznika niepełnosprawnych.
    wylaczone_z_orzeczeniem: Decimal = Decimal("0")
    #: Zastrzeżenie przy każdej wpłacie: program nie zna rodzaju jednostki (ust. 2a, 2b, 2e), certyfikatu dostępności (ust. 8),
    #: obniżenia z art. 22 ani schorzeń szczególnych (art. 21 ust. 4). Pusty, gdy obowiązku nie ma i nie ma wpłaty.
    zastrzezenie: str = ""


def wymaga_wylaczen(etaty_zatrudnienia: Decimal, dzien: date) -> bool:
    """Stan bez wyłączeń sięga progu obowiązku. Wtedy wpłaty nie wolno policzyć bez liczby etatów osób
    wyłączonych, bo wyłączenia mogą obniżyć stan poniżej progu albo zmienić wpłatę."""
    return etaty_zatrudnienia >= rejestr_regul.wartosc(rejestr_regul.PFRON_PROG_ZATRUDNIENIA, dzien)


def wylaczenia_maja_skutek(etaty_zatrudnienia: Decimal, wylaczone_etaty: Decimal, dzien: date) -> bool:
    """Czy liczba wyłączonych etatów ma wpływ na wynik: po wyłączeniach stan nadal sięga progu. Poniżej
    progu wynik to brak obowiązku, więc liczba osób z orzeczeniem nie jest potrzebna."""
    return etaty_zatrudnienia - wylaczone_etaty >= rejestr_regul.wartosc(rejestr_regul.PFRON_PROG_ZATRUDNIENIA, dzien)


def oblicz(
    *,
    okres: str,
    etaty_zatrudnienia: Decimal,
    etaty_niepelnosprawnych: Decimal,
    dzien: date,
    wylaczone_etaty: Decimal = Decimal("0"),
    wylaczone_z_orzeczeniem: Decimal = Decimal("0"),
    niepelnosprawni_ze_stopniem: int = 0,
) -> WplataPfron:
    """Wpłata za `okres` (RRRR-MM). `dzien` wybiera wartości z rejestru: pierwszy dzień miesiąca,
    bo kwartalny komunikat GUS wchodzi od pierwszego dnia miesiąca. Brak wartości z rejestru
    (np. kwartał jeszcze nieogłoszony) podnosi `PodatkiError` z opisem, czego brakuje.

    Próg i wskaźnik liczą się od stanu pomniejszonego o `wylaczone_etaty` (art. 21 ust. 5 ustawy o rehabilitacji).
    Licznik osób niepełnosprawnych pomniejsza się o `wylaczone_z_orzeczeniem`: osoba z orzeczeniem wyłączona
    ze stanu wychodzi też z licznika. Wołający sprawdza, że 0 <= wylaczone_z_orzeczeniem <= wylaczone_etaty
    i wylaczone_z_orzeczeniem <= etaty_niepelnosprawnych."""
    etaty_zatrudnienia = zaokraglij_etaty(etaty_zatrudnienia)
    etaty_niepelnosprawnych = zaokraglij_etaty(etaty_niepelnosprawnych)
    prog = rejestr_regul.wartosc(rejestr_regul.PFRON_PROG_ZATRUDNIENIA, dzien)
    do_wskaznika = etaty_zatrudnienia - wylaczone_etaty
    niepelnosprawni = etaty_niepelnosprawnych - wylaczone_z_orzeczeniem
    if do_wskaznika < prog:
        return _bez_obowiazku(
            okres,
            etaty_zatrudnienia,
            etaty_niepelnosprawnych,
            f"zatrudnienie {do_wskaznika} etatu po wyłączeniach z art. 21 ust. 5, a obowiązek od {prog} (art. 21 ust. 1)",
            wylaczone_etaty=wylaczone_etaty,
            wylaczone_z_orzeczeniem=wylaczone_z_orzeczeniem,
        )
    wskaznik = rejestr_regul.wartosc(rejestr_regul.PFRON_WSKAZNIK_ZATRUDNIENIA, dzien)
    wymagane = do_wskaznika * wskaznik
    if niepelnosprawni >= wymagane:
        return _bez_obowiazku(
            okres,
            etaty_zatrudnienia,
            etaty_niepelnosprawnych,
            f"wskaźnik zatrudnienia osób niepełnosprawnych co najmniej {wskaznik * 100:.0f} % (art. 21 ust. 2)",
            wylaczone_etaty=wylaczone_etaty,
            wylaczone_z_orzeczeniem=wylaczone_z_orzeczeniem,
        )
    brakujace = zaokraglij_etaty(wymagane - niepelnosprawni)
    przecietne = rejestr_regul.wartosc(rejestr_regul.PRZECIETNE_KWARTALNE_PFRON, dzien)
    stawka = rejestr_regul.wartosc(rejestr_regul.PFRON_STAWKA_WPLATY, dzien)
    kwota = (przecietne * stawka * brakujace).quantize(_PELNY_ZLOTY, rounding=ROUND_HALF_UP)
    return WplataPfron(
        okres=okres,
        etaty_zatrudnienia=etaty_zatrudnienia,
        etaty_niepelnosprawnych=etaty_niepelnosprawnych,
        obowiazek=True,
        brakujace_etaty=brakujace,
        przecietne_wynagrodzenie=przecietne,
        stawka=stawka,
        kwota=kwota,
        powod_braku="",
        wylaczone_etaty=wylaczone_etaty,
        wylaczone_z_orzeczeniem=wylaczone_z_orzeczeniem,
        zastrzezenie=_zastrzezenie_wplaty(niepelnosprawni_ze_stopniem),
    )


_ZASTRZEZENIE_OBNIZEN = (
    "program liczy wskaźnik 6 % i pełną wpłatę; nie uwzględnia wskaźnika 2 % dla niektórych jednostek "
    "(art. 21 ust. 2a i 2b ustawy o rehabilitacji), zwolnienia niedziałających dla zysku (ust. 2e), "
    "obniżenia o 5 % przy certyfikacie dostępności (ust. 8) ani obniżenia z art. 22; jeśli któreś z tego "
    "dotyczy pracodawcy, wpłata jest za wysoka."
)


def _zastrzezenie_wplaty(ze_stopniem: int) -> str:
    """Każda wpłata niesie zastrzeżenie o obniżeniach, których program nie zna. Schorzenia dokłada się tylko
    wtedy, gdy są osoby ze stopniem, bo tylko one mogą je mieć."""
    schorzenia = _zastrzezenie_schorzen(ze_stopniem)
    return _ZASTRZEZENIE_OBNIZEN + (f" {schorzenia}" if schorzenia else "")


def _zastrzezenie_schorzen(ze_stopniem: int) -> str:
    """Wzór DEK-I-0 (poz. 32) liczy osobę ze schorzeniem szczególnym w stopniu znacznym trzy razy, a w umiarkowanym
    dwa razy (poz. 20 i 22). Program tych schorzeń nie zapisuje, więc kwota zakłada, że ich nie ma: przy osobach
    ze stopniem wpis to zastrzeżenie, a nie cicha kwota."""
    if ze_stopniem == 0:
        return ""
    return (
        f"program nie zna schorzeń szczególnych (art. 21 ust. 4 ustawy o rehabilitacji) u {ze_stopniem} os. ze stopniem "
        "znacznym albo umiarkowanym; jeśli któraś ma takie schorzenie, wpłata jest za wysoka (poz. 32 DEK-I-0 liczy ją 3 albo 2 razy)"
    )


def _bez_obowiazku(
    okres: str,
    zatrudnienie: Decimal,
    niepelnosprawni: Decimal,
    powod: str,
    *,
    wylaczone_etaty: Decimal,
    wylaczone_z_orzeczeniem: Decimal,
) -> WplataPfron:
    return WplataPfron(
        okres=okres,
        etaty_zatrudnienia=zatrudnienie,
        etaty_niepelnosprawnych=niepelnosprawni,
        obowiazek=False,
        brakujace_etaty=Decimal("0"),
        przecietne_wynagrodzenie=None,
        stawka=None,
        kwota=Decimal("0.00"),
        powod_braku=powod,
        wylaczone_etaty=wylaczone_etaty,
        wylaczone_z_orzeczeniem=wylaczone_z_orzeczeniem,
    )
