"""Wyliczenia PIT-36L (liniowy 19%) i składki zdrowotnej
(moduł `podatki`: "czysty konsument", czyta zamknięte dane KPIR, niczego
nie księguje).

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

#: Art. 44 ust. 15 ustawy o PIT: różnica między podatkiem należnym narastająco a sumą wpłaconych
#: zaliczek do 1000 zł włącznie nie podlega wpłacie; powyżej wpłacie podlega cała różnica.
PROG_WPLATY_ZALICZKI_PIT = Decimal("1000")


def podlega_wplacie_zaliczki(roznica: Decimal, *, uproszczona: bool) -> bool:
    """Jedna reguła art. 44 ust. 15 dla silnika miesięcznego i dla rozliczenia zaległości. Próg dotyczy
    zaliczek z ust. 3 i 3f–3h; uproszczone (ust. 6b–6j) go nie mają, więc wpłacie podlega każda dodatnia kwota."""
    return roznica > (Decimal("0") if uproszczona else PROG_WPLATY_ZALICZKI_PIT)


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


def dochod_po_odliczeniu_skladki(
    dochod_narastajaco: Decimal,
    suma_skladki_zdrowotnej_zaplaconej_narastajaco: Decimal,
    *,
    limit_roczny: Decimal,
) -> Decimal:
    """Dochód narastająco po odliczeniu składki zdrowotnej (w granicach
    limitu), nie mniej niż zero, NIE zaokrąglony. To jedyne miejsce tego
    odejmowania: `podstawa_zaliczki` zaokrągla tę samą wielkość do złotych,
    a danina solidarnościowa dodaje ją nieobciążoną do składnika z PIT-11 i
    zaokrągla sumę raz (art. 63 § 1 Ordynacji podatkowej)."""
    odliczenie = odliczenie_skladki_zdrowotnej(
        suma_skladki_zdrowotnej_zaplaconej_narastajaco, limit_roczny=limit_roczny
    )
    return max(dochod_narastajaco - odliczenie, Decimal("0.00"))


def podstawa_zaliczki(
    dochod_narastajaco: Decimal,
    suma_skladki_zdrowotnej_zaplaconej_narastajaco: Decimal,
    *,
    limit_roczny: Decimal,
) -> Decimal:
    """Podstawa opodatkowania liniowego = dochód narastająco - odliczona
    składka zdrowotna (w granicach limitu), nie mniej niż zero (odliczenie
    nie może wygenerować ujemnej podstawy), zaokrąglona do pełnych złotych.

    Zaokrąglenie podstawy jest PRZED stawką: art. 63 § 1 Ordynacji
    podatkowej zaokrągla podstawy opodatkowania do pełnych złotych, a art.
    30c ust. 2 ustawy o PIT podaje podstawę już po odliczeniu składki.
    Podatek liczony od podstawy z groszami dawałby inny wynik (1313,20 zł
    → 250 zł, a 1313 zł → 249 zł przy 19%)."""
    podstawa = dochod_po_odliczeniu_skladki(
        dochod_narastajaco,
        suma_skladki_zdrowotnej_zaplaconej_narastajaco,
        limit_roczny=limit_roczny,
    )
    return podstawa.quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def podatek_liniowy(podstawa: Decimal, *, stawka_pit: Decimal) -> Decimal:
    """Podatek liniowy od podstawy już zaokrąglonej do pełnych złotych
    (`podstawa_zaliczki`), sam zaokrąglony do pełnych złotych: art. 63 § 1
    Ordynacji podatkowej zaokrągla kwoty podatków tak samo jak podstawy."""
    return (podstawa * stawka_pit).quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def podstawa_skali(dochod_narastajaco: Decimal) -> Decimal:
    """Podstawa opodatkowania na skali = dochód narastająco WPROST (bez
    odliczenia składki, zob. docstring `zaliczka_narastajaco_calkowita_skala`),
    nie mniej niż zero, zaokrąglona do pełnych złotych (art. 63 § 1 Ordynacji
    podatkowej) PRZED progami skali."""
    return max(dochod_narastajaco, Decimal("0.00")).quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def zaliczka_narastajaco_calkowita(
    dochod_narastajaco: Decimal,
    suma_skladki_zdrowotnej_zaplaconej_narastajaco: Decimal,
    *,
    stawka_pit: Decimal,
    limit_odliczenia_roczny: Decimal,
) -> Decimal:
    """Zaliczka PIT-36L narastająco od początku roku, CAŁKOWITA (przed
    odjęciem zaliczek należnych za poprzednie miesiące) — `stawka_pit`
    podstawy zaokrąglonej do pełnych złotych (`podstawa_zaliczki`), wynik
    zaokrąglony do pełnych złotych. Wydzielona z
    `zaliczka_pit_narastajaco`, bo `podatki.deklaracja` potrzebuje tej
    wartości osobno: od niej odejmuje sumę należnych zaliczek, żeby policzyć
    zaliczkę bieżącą (art. 44 ust. 3f ustawy o PIT)."""
    podstawa = podstawa_zaliczki(
        dochod_narastajaco,
        suma_skladki_zdrowotnej_zaplaconej_narastajaco,
        limit_roczny=limit_odliczenia_roczny,
    )
    return podatek_liniowy(podstawa, stawka_pit=stawka_pit)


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
    return podatek_skali_z_groszami(
        dochod_narastajaco,
        stawka_i=stawka_i,
        stawka_ii=stawka_ii,
        prog=prog,
        kwota_zmniejszajaca_roczna=kwota_zmniejszajaca_roczna,
    ).quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def podatek_skali_z_groszami(
    dochod_narastajaco: Decimal,
    *,
    stawka_i: Decimal,
    stawka_ii: Decimal,
    prog: Decimal,
    kwota_zmniejszajaca_roczna: Decimal,
) -> Decimal:
    """Podatek roczny wg skali (wzór jak w `zaliczka_narastajaco_calkowita_skala`), z groszami,
    bez zaokrąglenia do pełnych złotych. Zeznanie PIT-36 (P_296, P_301, P_304) podaje podatek
    z groszami, a zaokrągla dopiero P_306 (art. 63 § 1 Ordynacji). Wspólne rozliczenie mnoży tę
    kwotę przez dwa po obliczeniu, więc zaokrąglenie przed mnożeniem zmieniałoby wynik o złotówkę."""
    podstawa = podstawa_skali(dochod_narastajaco)
    if podstawa <= prog:
        podatek = podstawa * stawka_i - kwota_zmniejszajaca_roczna
    else:
        podatek = (
            prog * stawka_i
            - kwota_zmniejszajaca_roczna
            + (podstawa - prog) * stawka_ii
        )
    return max(podatek, Decimal("0")).quantize(_GROSZ, rounding=ROUND_HALF_UP)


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
