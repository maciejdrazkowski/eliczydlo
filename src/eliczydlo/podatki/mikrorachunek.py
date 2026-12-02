"""Numer mikrorachunku podatkowego — wyliczany deterministycznie z NIP,
wg wzoru Ministerstwa Finansów.

## Dlaczego to w ogóle wolno liczyć programem

Do dwa miejsca w kodzie (`uslugi/rozliczenie.py:platnosci_miesiaca`,
/31) zostawiały ten numer pusty z
uzasadnieniem „program NIE generuje samego numeru — to jest usługa
urzędu, nie dana wyliczalna programem". To było przedwczesne: MF opisuje
algorytm jako w pełni deterministyczny (ten sam NIP zawsze daje ten sam
numer), a generator na `podatki.gov.pl` tylko WYŚWIETLA wynik, nie
przypisuje niczego nowego ani nie rezerwuje numeru. Liczenie go tutaj
jest więc dokładnie tym samym rachunkiem, który zrobiłby właściciel na
tamtej stronie.

## Skąd ten algorytm — zweryfikowano NA ŻYWO, nie z pamięci

Opisy w internecie (blogi księgowe, kalkulatory firm trzecich) NIE
zgadzają się między sobą co do jednego szczegółu: czy 10-cyfrowy NIP
wewnątrz 12-cyfrowej strefy identyfikatora jest dopełniany zerami Z
PRZODU czy Z TYŁU. Dwa niezależne źródła twierdziły „z przodu", dwa inne
„z tyłu" — sprzeczność, której nie wolno rozstrzygnąć zgadywaniem przy
numerze rachunku bankowego (patrz też ostrzeżenie w,
: „numer wyliczony błędnie jest gorszy niż puste pole, bo puste
pole widać, a błędny wygląda na gotowy").

Rozstrzygnięcie: dwa zapytania NA ŻYWO do oficjalnego generatora
(https://www.podatki.gov.pl/generator-mikrorachunku-podatkowego),
z syntetycznymi (nie prawdziwymi) numerami NIP:

* NIP `1111111111` -> `PL74 1010 0071 2222 1111 1111 1100`
* NIP `2134567890` -> `PL77 1010 0071 2222 2134 5678 9000`

Oba wyniki mają NIP dopisany BEZPOŚREDNIO po cyfrze identyfikatora typu
(`2` dla NIP), a zera dopełniające strefę do 12 cyfr są NA KOŃCU — nie z
przodu. Oba wyniki zweryfikowano też liczbowo (algorytm niżej odtwarza
dokładnie `74` i `77`) — to są teraz stałe regresyjne w
`tests/test_podatki_mikrorachunek.py`, nie tylko przykłady w
docstringu.

## Struktura (26 znaków NRB + prefiks `PL`)

Cytat z oficjalnego FAQ MF (`https://podatki-arch.mf.gov.pl/
mikrorachunek-podatkowy/pytania-i-odpowiedzi/`, pytanie 5): „Twój
mikrorachunek podatkowy składa się z 26 znaków:
LK10100071222YXXXXXXXXXXXX", gdzie:

* `LK` — liczba kontrolna (2 cyfry, algorytm ISO 7064 MOD 97-10, ten sam
  co przy walidacji IBAN).
* `10100071` — stały numer rozliczeniowy w NBP.
* `222` — stały numer uzupełniający w NBP.
* `Y` — `1` dla PESEL, `2` dla NIP. Ten moduł liczy WYŁĄCZNIE wariant
  NIP — `Konfiguracja.firma_nip` jest jedynym identyfikatorem podatnika,
  jakiego program zna; PESEL nigdzie w `src/eliczydlo/` się nie
  pojawia, więc wariant PESEL byłby kodem bez wywołania (YAGNI).
* 12 ostatnich cyfr — NIP (10 cyfr) dopełniony DWOMA zerami na końcu.

Cyfra kontrolna liczona jak przy IBAN: do 24-cyfrowego korpusu (bez
`LK`) dopisuje się kod kraju zamieniony na cyfry (`P`=25, `L`=21) i
prowizoryczne `00`, całość dzieli się przez 97, a wynik odejmuje od 98."""

from __future__ import annotations

_BANK_ROZLICZENIOWY = "10100071"
_NUMER_UZUPELNIAJACY = "222"
_IDENTYFIKATOR_NIP = "2"
#: ISO 7064 MOD 97-10 (IBAN): "PL" zamienione na cyfry wg A=10..Z=35
#: (P=25, L=21), plus prowizoryczne "00" w miejscu cyfry kontrolnej.
_KRAJ_PL_I_ZERA = "252100"


class NieprawidlowyNipError(ValueError):
    """NIP nie ma dokładnie 10 cyfr — mikrorachunku nie da się z niego
    złożyć. Komunikat pisany pod odbiorcę w oknie/terminalu, jak każdy
    inny wyjątek domenowy w tym programie."""


def _oczysc_nip(nip: str) -> str:
    oczyszczony = nip.strip().replace("-", "").replace(" ", "")
    if len(oczyszczony) != 10 or not oczyszczony.isdigit():
        raise NieprawidlowyNipError(
            f"NIP „{nip}” musi mieć dokładnie 10 cyfr, żeby policzyć "
            "mikrorachunek podatkowy."
        )
    return oczyszczony


def numer(nip: str) -> str:
    """Mikrorachunek podatkowy (26 znaków NRB z prefiksem `PL`, bez
    spacji) dla podatnika o danym NIP.

    Czysta funkcja — bez dostępu do bazy ani sieci, bez efektów
    ubocznych. Deterministyczna: ten sam NIP zawsze daje ten sam numer,
    tak jak generator MF."""
    nip_oczyszczony = _oczysc_nip(nip)
    korpus = (
        _BANK_ROZLICZENIOWY
        + _NUMER_UZUPELNIAJACY
        + _IDENTYFIKATOR_NIP
        + nip_oczyszczony
        + "00"
    )
    do_kontroli = int(korpus + _KRAJ_PL_I_ZERA)
    cyfra_kontrolna = 98 - (do_kontroli % 97)
    return f"PL{cyfra_kontrolna:02d}{korpus}"


def numer_z_odstepami(nip: str) -> str:
    """`numer` sformatowany spacjami co 4 znaki — tak jak wydruk MF
    pokazuje wynik („PL74 1010 0071 2222 1111 1111 1100"), czytelniej do
    przepisania na przelewie niż jeden ciąg 28 znaków."""
    surowy = numer(nip)
    prefiks, reszta = surowy[:4], surowy[4:]
    grupy = [reszta[i : i + 4] for i in range(0, len(reszta), 4)]
    return prefiks + " " + " ".join(grupy)
