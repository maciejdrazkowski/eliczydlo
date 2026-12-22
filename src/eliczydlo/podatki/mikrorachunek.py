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
from eliczydlo.bledy import NieprawidloweDaneError

_BANK_ROZLICZENIOWY = "10100071"
_NUMER_UZUPELNIAJACY = "222"
_IDENTYFIKATOR_NIP = "2"
#: ISO 7064 MOD 97-10 (IBAN): "PL" zamienione na cyfry wg A=10..Z=35
#: (P=25, L=21), plus prowizoryczne "00" w miejscu cyfry kontrolnej.
_KRAJ_PL_I_ZERA = "252100"


def _oczysc_nip(nip: str) -> str:
    oczyszczony = nip.strip().replace("-", "").replace(" ", "")
    if len(oczyszczony) != 10 or not oczyszczony.isdigit():
        raise NieprawidloweDaneError(
            f"NIP „{nip}” musi mieć dokładnie 10 cyfr, żeby policzyć "
            "mikrorachunek podatkowy.", kod="podatki.mikrorachunek_nip"
        )
    return oczyszczony


def suma_kontrolna(korpus: str) -> str:
    """Dwie cyfry kontrolne ISO 7064 MOD 97-10 dla 24-cyfrowego korpusu
    NRB — ta sama arytmetyka, którą liczy `numer`, wyłożona osobno, żeby
    kod QR przelewu (`podatki.przelew_qr`) sprawdzał nią rachunek
    przepisany z e-Płatnika (rachunek składkowy ZUS): przepisanie z
    omyłką ma odmówić zanim numer trafi do kodu kierującego przelew.
    Korpus przychodzi już zwalidowany na 24 cyfry — `numer` składa go
    sam, a `przelew_qr` sprawdza długość przed wołaniem; sama arytmetyka
    nie ma tu drugiej odmowy."""
    do_kontroli = int(korpus + _KRAJ_PL_I_ZERA)
    return f"{98 - (do_kontroli % 97):02d}"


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
    return f"PL{suma_kontrolna(korpus)}{korpus}"


def numer_z_odstepami(nip: str) -> str:
    """`numer` sformatowany spacjami co 4 znaki — tak jak wydruk MF
    pokazuje wynik („PL74 1010 0071 2222 1111 1111 1100"), czytelniej do
    przepisania na przelewie niż jeden ciąg 28 znaków."""
    surowy = numer(nip)
    prefiks, reszta = surowy[:4], surowy[4:]
    grupy = [reszta[i : i + 4] for i in range(0, len(reszta), 4)]
    return prefiks + " " + " ".join(grupy)

#: Symbol formularza (pole 12 formularza polecenia przelewu na rachunek
#: organu podatkowego) dla zobowiązań zestawianych w kroku „Płatności”.
#: Wynika z wykazu rodzajów podatków i opłat płaconych na mikrorachunek
#: podatkowy (rozporządzenie MF z 25.09.2025, Dz.U. 2025 poz. 1305, od
#: 1.01.2027 zastąpione rozporządzeniem z listopada 2026 r., Dz.U. 2026
#: poz. 1510, z tymi samymi symbolami): zaliczka miesięczna podatku liniowego
#: to `PPL`, zaliczka miesięczna przy skali to `PIT`, zaliczka miesięczna CIT
#: to `CIT`, deklaracja miesięczna VAT
#: to `JPK-V7M`, a deklaracja KWARTALNA (mały podatnik, art. 99 ust. 2 i 3
#: ustawy o VAT) to `JPK-V7K` — wykaz część IV, Lp. 1 (Dz.U. 2025 poz. 1305,
#: od 1.01.2027 Dz.U. 2026 poz. 1510 z tymi samymi symbolami). Symbole
#: `PIT-36L` i `CIT-8` należą do zeznań rocznych, a `VAT-7` do dawnej
#: deklaracji „VAT” — przelew opisany nimi trafia w urzędzie na inne
#: zobowiązanie niż to, które program wyliczył; przelew kwartalny opisany
#: symbolem miesięcznym księguje się tak samo źle, bo deklaracja JPK_V7K
#: to inne zobowiązanie niż JPK_V7M.
SYMBOL_ZALICZKA_PIT_LINIOWY = "PPL"
SYMBOL_ZALICZKA_PIT_SKALA = "PIT"
SYMBOL_ZALICZKA_CIT = "CIT"
SYMBOL_VAT_MIESIECZNY = "JPK-V7M"
SYMBOL_VAT_KWARTALNY = "JPK-V7K"
#: Zaliczki PIT płatnika (art. 42 ust. 1 ustawy o PIT): wykaz MF, część II, Lp. 2, „PIT-4R”
#: (rozporządzenie z 17.11.2026, Dz.U. 2026 poz. 1510; ten sam symbol w Dz.U. 2025 poz. 1305).
SYMBOL_PIT4R = "PIT-4R"
#: Zryczałtowany podatek od zleceń i dzieł do progu 200 zł (wiersz 6 PIT-8AR, art. 30 ust. 1 pkt 5a
#: ustawy o PIT), wpłacany do 20. dnia miesiąca następującego po wypłacie (art. 42 ust. 1): wykaz MF,
#: część II, Lp. 4, „PIT-8AR” (rozporządzenie z 17.11.2026, Dz.U. 2026 poz. 1510; ten sam symbol w
#: Dz.U. 2025 poz. 1305). Wykaz opisuje Lp. 4 przez deklarację roczną; miesięczną wpłatę podatku
#: pobranego przy wypłacie program księguje pod tym symbolem, jak zaliczkę PIT-4 pod Lp. 2.
SYMBOL_PIT8AR = "PIT-8AR"
#: Zeznania roczne z wykazu (część II, Lp. 8, 7 i 5; Dz.U. 2026 poz. 1510): dopłata
#: z zeznania idzie pod symbolem formularza zależnym od formy opodatkowania.
SYMBOL_ZEZNANIE_PIT36L = "PIT-36L"
SYMBOL_ZEZNANIE_PIT36 = "PIT-36"
SYMBOL_ZEZNANIE_PIT28 = "PIT-28"
#: Zaliczka na zryczałtowany podatek od przychodów ewidencjonowanych (art. 21 ust. 1 ustawy o ryczałcie):
#: wykaz MF, część II, Lp. 21, „PPE” (rozporządzenie z 17.11.2026, Dz.U. 2026 poz. 1510).
SYMBOL_ZALICZKA_RYCZALTU = "PPE"


def okres_przelewu(rok: int, miesiac: int) -> str:
    """Pole „okres” przelewu na rachunek organu podatkowego za miesiąc.

    Z objaśnień do wzoru formularza (rozporządzenie MF z 8.04.2026,
    Dz.U. 2026 poz. 537): rok, typ okresu i numer okresu bez znaków
    rozdzielających; `M` oznacza miesiąc, a numer okresu ma dwie cyfry
    (wzór z objaśnień: `25M02` za luty 2025). Miesiąc spoza roku to błąd
    wywołującego, nie wartość do zgadywania.
    """
    if not 1 <= miesiac <= 12:
        raise ValueError(
            f"Miesiąc {miesiac} nie istnieje, więc okresu przelewu nie da się zapisać."
        )
    return f"{rok % 100:02d}M{miesiac:02d}"


def okres_przelewu_kwartalny(rok: int, kwartal: int) -> str:
    """Pole „okres” przelewu za KWARTAŁ, ten sam wzór co `okres_przelewu`
    wyżej: `R` dla roku, `K` dla kwartału, `M` dla miesiąca (objaśnienia
    do wzoru formularza, rozporządzenie MF z 8.04.2026, Dz.U. 2026 poz. 537,
    przykład z objaśnień: `25K03` za 3 kwartał 2025). Kwartał spoza 1-4
    to błąd wywołującego, nie wartość do zgadywania."""
    if not 1 <= kwartal <= 4:
        raise ValueError(
            f"Kwartał {kwartal} nie istnieje, więc okresu przelewu nie da się zapisać."
        )
    return f"{rok % 100:02d}K{kwartal:02d}"


def okres_przelewu_roczny(rok: int) -> str:
    """Pole „okres” przelewu za ROK podatkowy (dopłata z zeznania): `R` oznacza rok,
    bez numeru okresu (objaśnienia do wzoru formularza, Dz.U. 2026 poz. 537, pole 11),
    np. `26R` za 2026."""
    return f"{rok % 100:02d}R"


def tytul_przelewu(
    symbol: str,
    *,
    rok: int,
    miesiac: int | None = None,
    kwartal: int | None = None,
    roczny: bool = False,
    nip: str,
) -> str:
    """Tytuł przelewu podatkowego na mikrorachunek w układzie `symbol okres / NIP nip`.

    Okres podaje się dokładnie jednym z dwóch sposobów: `miesiac` daje pole
    `RRMMM` (np. `26M08`), `kwartal` daje pole `RRKk` (np. `26K03`), `roczny`
    daje pole `RRR` (np. `26R`). Zapisy są z rozporządzenia MF z 8.04.2026 (Dz.U.
    2026 poz. 537, pole 11, objaśnienia: rok, typ okresu i numer okresu bez znaków
    rozdzielających). Jedna funkcja dla krok 6, płatności, zaległości i kodu QR: nie
    ma drugiego składania tytułu w innym formacie. Podanie zero albo kilku okresów
    to błąd wołającego, nie wartość do zgadywania."""
    wybrane = (miesiac is not None) + (kwartal is not None) + roczny
    if wybrane != 1:
        raise ValueError("Tytuł przelewu wymaga dokładnie jednego okresu: miesiąca, kwartału albo roku.")
    if miesiac is not None:
        okres = okres_przelewu(rok, miesiac)
    elif kwartal is not None:
        okres = okres_przelewu_kwartalny(rok, kwartal)
    else:
        okres = okres_przelewu_roczny(rok)
    return f"{symbol} {okres} / NIP {nip}"


def tytul_zaliczki(
    symbol: str,
    *,
    rok: int,
    miesiac: int,
    kwartalna: bool,
    nip: str,
) -> str:
    """Tytuł zaliczki za miesiąc `miesiac`. Przy kwartalnych zaliczkach płatna jest tylko zaliczka za ostatni
    miesiąc kwartału (art. 44 ust. 6 ustawy o PIT), więc jej tytuł niesie kwartał (`RRKk`), a nie miesiąc: urząd
    księguje wpłatę na zobowiązanie, które opisuje tytuł. Miesiąc bez zaliczki kwartalnej dostaje tytuł miesięczny,
    jak dotychczas; kwota za niego i tak wynosi zero."""
    if kwartalna and miesiac % 3 == 0:
        return tytul_przelewu(symbol, rok=rok, kwartal=miesiac // 3, nip=nip)
    return tytul_przelewu(symbol, rok=rok, miesiac=miesiac, nip=nip)
