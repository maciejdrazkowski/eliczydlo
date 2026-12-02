"""Wyliczenia PIT-36L (liniowy 19%) i składki zdrowotnej —
(moduł `podatki`: "czysty konsument", czyta zamknięte dane KPIR, niczego
nie księguje) i zadanie

Wszystkie kwoty jako `Decimal`. Zaokrąglenia:

- zaliczka na PIT — do pełnych złotych, ROUND_HALF_UP (art. 63 
  Ordynacji podatkowej: podstawy opodatkowania oraz kwoty podatków
  zaokrągla się do pełnych złotych, przy czym końcówki wynoszące mniej
  niż 50 groszy pomija się, a wynoszące 50 groszy i więcej zaokrągla się
  w górę).
- składka zdrowotna — do pełnych groszy, ROUND_HALF_UP (kwota pieniężna
  zwykła, bez przepisu o zaokrąglaniu do pełnych złotych).

STAWKI PODATKOWE NIE SĄ TU IMPORTOWANE Z ŻADNEGO KONKRETNEGO ROKU —
naprawa defektu („silnik liczy 2026
niezależnie od roku wyliczenia"). Każda funkcja, której wynik zależy od
stawki roku (`stawka`, `minimum`, `limit_roczny`, `stawka_pit`), przyjmuje
ją jako WYMAGANY parametr nazwany — bez wartości domyślnej. Domyślna
wartość wskazująca na konkretny rok odtwarzałaby dokładnie ten sam tryb
awarii, tylko ukryty w sygnaturze funkcji zamiast w linii importu.
Wywołujący (`podatki.deklaracja`, `podatki.pit36l_roczny`,
`uslugi.podatki`) rozstrzyga stawki przez
`podatki.stawki.pobierz_modul_stawek(rok)` i przekazuje je tutaj jawnie."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")


def dochod(
    przychod_kol11: Decimal,
    koszty_kol12: Decimal,
    koszty_kol13: Decimal,
    koszty_kol16: Decimal,
    skladki_spoleczne: Decimal = Decimal("0.00"),
) -> Decimal:
    """Dochód = przychód (kol. 11) - koszty (kol. 12 + 13 + 16) - składki
    społeczne z działalności. Reguła sumowania (pułapka kol. 16) opisana
    w i kpir/kolumny.py — kolumny 12 i
    13 NIE wchodzą do "Razem wydatki" (kol. 16), ale wchodzą tutaj wprost."""
    return przychod_kol11 - koszty_kol12 - koszty_kol13 - koszty_kol16 - skladki_spoleczne


def skladka_zdrowotna_miesieczna(
    dochod_miesiac: Decimal,
    *,
    stawka: Decimal,
    minimum: Decimal,
) -> Decimal:
    """`stawka` × dochód miesiąca, nie mniej niż `minimum`. Dochód ujemny
    traktowany jak zero (składka to i tak nie mniej niż minimum). `stawka`
    i `minimum` pochodzą z modułu stawek właściwego roku
    (`podatki.stawki.pobierz_modul_stawek(rok)`) — wymagane, bez
    domyślnej wartości."""
    podstawa = max(dochod_miesiac, Decimal("0.00"))
    obliczona = (podstawa * stawka).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    return max(obliczona, minimum)


def odliczenie_skladki_zdrowotnej(
    suma_skladki_zdrowotnej_zaplaconej_narastajaco: Decimal,
    *,
    limit_roczny: Decimal,
) -> Decimal:
    """Odliczenie od podstawy zaliczki PIT-36L jest ograniczone rocznym
    limitem właściwym dla roku wyliczenia, niezależnie od tego, ile
    faktycznie zapłacono składki zdrowotnej."""
    return min(
        suma_skladki_zdrowotnej_zaplaconej_narastajaco,
        limit_roczny,
    )


def podstawa_zaliczki(
    dochod_narastajaco: Decimal,
    suma_skladki_zdrowotnej_zaplaconej_narastajaco: Decimal,
    *,
    limit_roczny: Decimal,
) -> Decimal:
    """Podstawa opodatkowania = dochód narastająco - odliczona składka
    zdrowotna (w granicach limitu), nie mniej niż zero (odliczenie nie
    może wygenerować ujemnej podstawy)."""
    odliczenie = odliczenie_skladki_zdrowotnej(
        suma_skladki_zdrowotnej_zaplaconej_narastajaco, limit_roczny=limit_roczny
    )
    return max(dochod_narastajaco - odliczenie, Decimal("0.00"))


def zaliczka_narastajaco_calkowita(
    dochod_narastajaco: Decimal,
    suma_skladki_zdrowotnej_zaplaconej_narastajaco: Decimal,
    *,
    stawka_pit: Decimal,
    limit_odliczenia_roczny: Decimal,
) -> Decimal:
    """Zaliczka PIT-36L narastająco od początku roku, CAŁKOWITA (przed
    odjęciem zaliczek zapłaconych w poprzednich miesiącach) — `stawka_pit`
    podstawy, zaokrąglona do pełnych złotych. Wydzielona z
    `zaliczka_pit_narastajaco`, bo `podatki.deklaracja` potrzebuje tej
    wartości osobno: żeby policzyć zaliczkę bieżącą kolejnego miesiąca,
    trzeba znać zaliczkę narastającą CAŁKOWITĄ miesiąca poprzedniego, nie
    tylko jego kwotę "do zapłaty"."""
    podstawa = podstawa_zaliczki(
        dochod_narastajaco,
        suma_skladki_zdrowotnej_zaplaconej_narastajaco,
        limit_roczny=limit_odliczenia_roczny,
    )
    return (podstawa * stawka_pit).quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def zaliczka_narastajaco_calkowita_skala(
    dochod_narastajaco: Decimal,
    *,
    stawka_i: Decimal,
    stawka_ii: Decimal,
    prog: Decimal,
    kwota_zmniejszajaca_roczna: Decimal,
) -> Decimal:
    """Zaliczka PIT narastająco wg SKALI PODATKOWEJ (12%/32%), CAŁKOWITA —
    odpowiednik `zaliczka_narastajaco_calkowita`, ale dla innej formy
    opodatkowania. Dwie różnice wobec liniowego, obie są przepisem,
    nie wyborem implementacyjnym:

    1. **Podstawą jest dochód narastająco WPROST**, bez wywołania
       `podstawa_zaliczki`/`odliczenie_skladki_zdrowotnej` — od 2022 r.
       (Polski Ład) składka zdrowotna NIE pomniejsza podstawy opodatkowania
       na skali (w przeciwieństwie do liniowego, gdzie odliczenie działa w
       granicach rocznego limitu). Dlatego ta funkcja, inaczej niż
       `zaliczka_narastajaco_calkowita`, nie przyjmuje w ogóle parametru
       składki zdrowotnej zapłaconej — nie ma czego by nim pomniejszyć.
    2. **`kwota_zmniejszajaca_roczna` jest odejmowana w PEŁNEJ rocznej
       wysokości** od podatku narastająco, poczynając od pierwszego
       miesiąca, w którym podstawa jest dodatnia — nie w ratach 1/12
       miesięcznie. Ten rozkład na raty (300 zł/miesiąc) dotyczy WYŁĄCZNIE
       poboru zaliczek przez zakład pracy na podstawie PIT-2 (art. 32 ust.
       3 ustawy o PIT); przedsiębiorca liczący zaliczkę samodzielnie
       (art. 44 ust. 3 pkt 1) stosuje kwotę w całości od razu — patrz
       źródło reguły `rejestr_regul.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA`.

    Wzór (art. 27 ust. 1 ustawy o PIT): podstawa do `prog` włącznie →
    `podstawa × stawka_i - kwota_zmniejszajaca_roczna`; nadwyżka ponad
    `prog` → `prog × stawka_i - kwota_zmniejszajaca_roczna + nadwyżka ×
    stawka_ii`. Wynik nigdy ujemny (nadpłata nie jest tu — jest w
    rozliczeniu rocznym) i zaokrąglony do pełnych złotych, tak samo jak
    zaliczka liniowa."""
    podstawa = max(dochod_narastajaco, Decimal("0.00"))
    if podstawa <= prog:
        podatek = podstawa * stawka_i - kwota_zmniejszajaca_roczna
    else:
        podatek = (
            prog * stawka_i
            - kwota_zmniejszajaca_roczna
            + (podstawa - prog) * stawka_ii
        )
    return max(podatek, Decimal("0")).quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def zaliczka_pit_narastajaco(
    dochod_narastajaco: Decimal,
    suma_skladki_zdrowotnej_zaplaconej_narastajaco: Decimal,
    zaliczki_zaplacone_wczesniej: Decimal = Decimal("0"),
    *,
    stawka_pit: Decimal,
    limit_odliczenia_roczny: Decimal,
) -> Decimal:
    """Zaliczka PIT-36L za bieżący miesiąc = zaliczka narastająco od
    początku roku (`stawka_pit` podstawy, zaokrąglona do pełnych złotych)
    minus zaliczki już zapłacone w poprzednich miesiącach tego roku. Wynik
    nie może być ujemny (nadpłata rozlicza się w kolejnych miesiącach/
    roku, nie zwraca ujemnej zaliczki)."""
    zaliczka_narastajaco = zaliczka_narastajaco_calkowita(
        dochod_narastajaco,
        suma_skladki_zdrowotnej_zaplaconej_narastajaco,
        stawka_pit=stawka_pit,
        limit_odliczenia_roczny=limit_odliczenia_roczny,
    )
    zaliczka_biezaca = zaliczka_narastajaco - zaliczki_zaplacone_wczesniej
    return max(zaliczka_biezaca, Decimal("0"))
