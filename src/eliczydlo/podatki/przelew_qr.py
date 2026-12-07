"""Kod QR przelewu w standardzie ZBP 2D — ciąg do zakodowania i obraz PNG.

Format ciągu i parametry kodu pochodzą z „Rekomendacji Związku Banków
Polskich dotyczącej kodu dwuwymiarowego („2D"), umożliwiającego realizację
polecenia przelewu oraz aktywację usług bankowych na rynku polskim",
wersja 1.0, grudzień 2013 (§2.1-2.3 i przykłady rozdziału 3). To jest ten
standard, który czytają aplikacje mobilne polskich banków przy polach
„zapłać kodem" na wezwaniach i fakturach.

## Zawartość kodu (§2.3)

Siedemnaście pól rozdzielonych znakiem `|`, tu z treścią, którą ten moduł
jest w stanie wypełnić uczciwie:

    (identyfikator odbiorcy)|PL|(nr rachunku, 26 cyfr)|(kwota w groszach)|
    (nazwa odbiorcy, do 20 znaków)|(tytuł płatności, do 32 znaków)|||

## Odstępstwo od §2.3: puste pole 1 (identyfikator odbiorcy)

Rekomendacja każe wypełniać pole 1 NIP-em odbiorcy dla odbiorcy typu 1
(klient instytucjonalny) i pozwala zostawić je puste dla typu 2, a
przykład 3.3 dowodzi, że czytelny kod zaczyna się od samego separatora
(`|PL|92124012340001567890123456|001200|Odbiorca 1|Przelew ekspress|||`) —
aplikacje bankowe muszą taki kod czytać, bo bez pola typu w kodzie nie
odróżnią odbiorcy typu 1 od typu 2.

Odbiorcami zobowiązań tu kodowanych są urząd skarbowy i ZUS. Urzędy
skarbowe mają NIP-y, ale program nie ma ich ZWERYFIKOWANEGO źródła:
wykaz urzędów (XSD `KodyUrzedowSkarbowych` z MF) niesie wyłącznie kod i
nazwę, a drugiego rejestru program nie utworzy bez weryfikacji — a
zgadywanie identyfikatora przy przelewie jest zakazane („numer wyliczony
błędnie jest gorszy niż puste pole"). Pole 1 zostaje więc PUSTE dla
wszystkich pozycji; zamknięcie odchylenia (opcjonalne `nip_urzedu` w
profilu podatkowym, wpisywane ręcznie razem z nazwą i adresem urzędu) to
osobne rozszerzenie kartoteki profilu. Koszt odchylenia: pole
identyfikacyjne nie pomaga bankowi potwierdzić odbiorcy; rachunek
(mikrorachunek podatkowy, rachunek składkowy ZUS) pozostaje jedynym
nośnikiem adresu przelewu — tak jak dziś przy ręcznym przepisywaniu.

## Limity treści a ucinanie

Pole 9 (nazwa odbiorcy) mieści 20 znaków, pole 11 (tytuł) — 32. Nazwy
urzędów i ZUS są dłuższe, więc nazwa ucina się do granicy wyrazu: rachunek
identyfikuje odbiorcę, a nazwa w kodzie jest opisem formularza banku, nie
daną księgową. Tytuł NIE ucina się nigdy — ucięty w pół (np. NIP bez
ostatniej cyfry) wyglądałby na gotowy, a byłby zepsuty; tytuł do kodu
buduje `uslugi.przelew_qr` w formie, która mieści się w limicie.

Kwota w pole 7 idzie w groszach, z zerami wiodącymi do 6 cyfr (dłuższe
kwoty rekomendacja dopuszcza — kosztem rezerwy 3). Kwoty 0,00 zł kod nie
przyjmie: ciąg `000000` znaczy w rekomendacji „kwotę wpisze płatnik
ręcznie", więc kod z zerem byłby zaproszeniem do wpisania dowolnej kwoty,
nie potwierdzeniem, że nie ma czego płacić."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO

import segno

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import mikrorachunek

__all__ = [
    "lancuch",
    "nazwa_do_kodu",
    "normalizuj_rachunek",
    "png",
    "tytul_przelewu",
    "tytul_z_okresem",
]

#: Limity pól 9 i 11 rekomendacji (§2.3).
_LIMIT_NAZWY_ODBIORCY = 20
_LIMIT_TYTULU = 32

#: Kod kraju z pole 3 rekomendacji (przykład 3.1: `PL`).
_KOD_KRAJU = "PL"

#: Dopuszczalne znaki treści (§2.1): litery łacińskie, cyfry, spacja,
#: interpunkcja `,./\` i `-@#&*_`, plus polskie litery — w liście
#: rekomendacji zapisane częściowo starej tablicą znaków, odtworzone
#: zgodnie z jej zamiarem (³, æ, ê i podobne to uszkodzone kodowanie
#: ł, ć, ę). Treść spoza tego zbioru odmawia, zamiast trafić do kodu
#: „jakoś": bank może takiego znaku nie odczytać tak samo.
_ZNAKI_DOZWOLONE = frozenset(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789"
    " ,./\\-@#&*_"
    "ąćęłńóśźżĄĆĘŁŃŚŻÓŹ"
)

#: Parametry QR z §2.1 i §2.2: korekcja błędów L, kodowanie UTF-8 (segno
#: koduje napis unicode wprost do trybu bajtowego), ramka 4 moduły.
#: Przykłady w rozdziale 3 pokazują ramkę 1 — §2.2 podaje 4 jako parametr
#: opcjonalny i ta wartość jest bezpieczniejsza przy druku; skala 6 daje
#: obraz o boku powyżej minimalnych 250 pikseli §2.1.
_KOREKCJA_BLEDOW = "l"
_SKALA = 6
_RAMKA = 4

_DWA_MIEJSCA = Decimal("0.01")
_ZERO = Decimal("0")


def normalizuj_rachunek(napis: str) -> str:
    """Numer rachunku odbiorcy (pole 5) w postaci 26 cyfr NRB.

    Przyjmuje zapis ze spacjami albo myślnikami, z prefiksem `PL` albo
    bez (tak pokazuje go mikrorachunek na wydruku MF i tak wpisuje się
    rachunek składkowy z e-Płatnika). Zwraca same cyfry. Odmawia, gdy
    po oczyszczeniu nie zostało dokładnie 26 cyfr albo gdy dwie pierwsze
    (liczba kontrolna ISO 7064 MOD 97-10, ta sama arytmetyka co
    `podatki.mikrorachunek.suma_kontrolna`) nie zgadzają się z resztą:
    przepisany z omyłką numer kieruje przelew na cudze konto, więc
    odmawia zanim kod powstanie, nie przy zatwierdzaniu w banku."""
    czysty = napis.strip().replace(" ", "").replace("-", "").upper()
    if czysty.startswith("PL"):
        czysty = czysty[2:]
    if len(czysty) != 26 or not (czysty.isascii() and czysty.isdigit()):
        raise PodatkiError(
            f"Numer rachunku odbiorcy musi mieć 26 cyfr (NRB), a po "
            f"oczyszczeniu ze spacji, myślników i prefiksu zostało: "
            f"„{napis.strip()}”.",
            kod="przelew_qr.rachunek_format",
        )
    if mikrorachunek.suma_kontrolna(czysty[2:]) != czysty[:2]:
        raise PodatkiError(
            "Numer rachunku odbiorcy ma błędną liczbę kontrolną — sprawdz "
            "cyfry, bo taki kod skierowałby przelew pod zły adres.",
            kod="przelew_qr.rachunek_kontrolna",
        )
    return czysty


def nazwa_do_kodu(odbiorca: str) -> str:
    """Nazwa odbiorcy (pole 9) ucięta do 20 znaków na granicy wyrazu.

    Ucinanie jest tu legalne, bo nazwa w kodzie wypełnia pole formularza
    banku, a odbiorcę jednoznacznie wskazuje numer rachunku; twardy
    kroknięty w pół wyrazu wyglądałby na literówkę. Gdyby już PIERWSZY
    wyraz przekraczał limit, tnie się go na 20 znakach — pole ma być
    niepuste (§2.3: parametr obligatoryjny)."""
    wyrazy = odbiorca.split()
    wynik = ""
    for wyraz in wyrazy:
        kandydat = wyraz if not wynik else f"{wynik} {wyraz}"
        if len(kandydat) > _LIMIT_NAZWY_ODBIORCY:
            break
        wynik = kandydat
    if not wynik and wyrazy:
        wynik = wyrazy[0][:_LIMIT_NAZWY_ODBIORCY]
    return wynik


def tytul_przelewu(symbol: str, okres: str, nip: str) -> str:
    """Tytuł płatności (pole 11) w formie mieszczącej się w 32 znakach.

    Te same dane, które FAQ MF podaje jako zawartość formularza
    przelewu podatkowego (rodzaj formularza, okres, kwota — kwotę niesie
    osobne pole kodu), w układzie `symbol MM.RRRR NIP nip`: okres
    liczbowy jak w polu „Okres" formularzy bankowych, a nie jak w tytule
    kroku 6 („JPK-V7M 26M08 / NIP ..."), który niesie okres w zapisie
    formularza JPK; ten kod zostaje przy MM.RRRR, jak w polu „Okres”
    formularzy bankowych. Dłuższy napis to błąd wołającego, nie materiał do
    cięcia."""
    rok, miesiac = okres.split("-")
    return tytul_z_okresem(symbol, f"{miesiac}.{rok}", nip)


def tytul_z_okresem(symbol: str, okres_pola: str, nip: str) -> str:
    """Tytuł w układzie `symbol okres NIP nip` z gotowym polem okresu:
    `MM.RRRR` dla miesiąca, `RRKk` dla kwartału (`mikrorachunek.okres_przelewu_kwartalny`).
    Ten sam limit 32 znaków co `tytul_przelewu`."""
    tytul = f"{symbol} {okres_pola} NIP {nip}"
    if len(tytul) > _LIMIT_TYTULU:
        raise PodatkiError(
            f"Tytuł płatności „{tytul}” ma {len(tytul)} znaków, a pole 11 "
            f"kodu ZBP 2D mieści {_LIMIT_TYTULU}. Skróć symbol albo okres, "
            "zamiast dopuszczać ucięty tytuł w kodzie.",
            kod="przelew_qr.tytul_dlugi",
        )
    return tytul


def _sprawdz_znaki(pole: str, nazwa_pola: str) -> None:
    niedozwolone = sorted(znak for znak in set(pole) if znak not in _ZNAKI_DOZWOLONE)
    if niedozwolone:
        raise PodatkiError(
            f"{nazwa_pola} zawiera znaki spoza zbioru dozwolonego w kodzie "
            f"ZBP 2D: {' '.join(niedozwolone)}. Popraw pole u źródła "
            "(profil podatkowy, config), zamiast kodować znak, którego "
            "bank może nie odczytać.",
            kod="przelew_qr.znaki",
        )


def _kwota_groszy(kwota: Decimal) -> int:
    if kwota < _ZERO:
        raise PodatkiError(
            f"Kwota przelewu nie może być ujemna ({kwota} zł) — kod QR "
            "kieruje wpłatę, nie zwrot.",
            kod="przelew_qr.kwota_ujemna",
        )
    if kwota != kwota.quantize(_DWA_MIEJSCA):
        raise PodatkiError(
            f"Kwota {kwota} zł ma więcej niż dwa miejsca po przecinku — "
            "pole 7 kodu ZBP 2D liczy grosze.",
            kod="przelew_qr.kwota_grosze",
        )
    grosze = int(kwota.quantize(_DWA_MIEJSCA) * 100)
    if grosze == 0:
        raise PodatkiError(
            "Kwota 0,00 zł nie idzie do kodu: ciąg „000000” w polu 7 "
            "rekomendacji ZBP znaczy „kwotę wpisz ręcznie”, więc taki kod "
            "zapraszałby do wpisania dowolnej kwoty zamiast potwierdzać, "
            "że nie ma czego płacić.",
            kod="przelew_qr.kwota_zero",
        )
    return grosze


def lancuch(
    *,
    rachunek: str,
    kwota: Decimal,
    nazwa_odbiorcy: str,
    tytul: str,
) -> str:
    """Ciąg do zakodowania (§2.3) — wszystkie odmowy przed złożeniem.

    Pole 1 (identyfikator odbiorcy) zostaje puste — patrz docstring
    modułu; pola rezerwy 1-3 zostają puste, bo program nie ma identyfikatora
    polecenia zapłaty ani Invobill, a czwarte wolne pole rekomendacji nie
    zmieści żądania „do 24 znaków" bez zgadywania jego przeznaczenia."""
    nazwa = nazwa_do_kodu(nazwa_odbiorcy)
    if not nazwa:
        raise PodatkiError(
            f"Z napisu „{nazwa_odbiorcy}” nie da się złożyć nazwy odbiorcy "
            "(pole 9 kodu jest obligatoryjne).",
            kod="przelew_qr.nazwa_pusta",
        )
    if not tytul.strip():
        raise PodatkiError(
            "Tytuł płatności (pole 11 kodu) jest obligatoryjny — pusty "
            "tytuł zostawiłby wpłatę bez wskazania, na co ją zaliczyć.",
            kod="przelew_qr.tytul_pusty",
        )
    _sprawdz_znaki(nazwa, "Nazwa odbiorcy")
    _sprawdz_znaki(tytul, "Tytuł płatności")
    rachunek_nrb = normalizuj_rachunek(rachunek)
    grosze = _kwota_groszy(kwota)
    return (
        f"|{_KOD_KRAJU}|{rachunek_nrb}|{grosze:06d}|{nazwa}|{tytul}|||"
    )


def png(tresc: str) -> bytes:
    """Obraz PNG z kodem QR (§2.1): korekcja błędów L, treść w UTF-8,
    ramka 4 moduły (§2.2) i skala dająca bok powyżej 250 pikseli."""
    bufor = BytesIO()
    segno.make(tresc, error=_KOREKCJA_BLEDOW).save(
        bufor, kind="png", scale=_SKALA, border=_RAMKA
    )
    return bufor.getvalue()
