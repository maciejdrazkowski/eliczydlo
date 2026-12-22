"""Model informacji VAT-UE i VAT-UEK (art. 100-101 ustawy o VAT).

Czysty moduł: bez bazy i bez I/O. Mówi, jak wygląda pozycja informacji
(klucz) i jak z dwóch stanów (BYŁO, JEST) powstaje lista zmian. Liczenie z
rejestru jest w `vat_ue.dane`, budowa XML w `vat_ue.xml`.

Klucz pozycji: (grupa, kraj, nr_vat, flaga).
  * grupa 'WDT' — dostawa wewnątrzwspólnotowa (Grupa1 w schemie, P_D*),
    flaga 1 zwykła, 2 pośrednik w uproszczonej procedurze trójstronnej
    (P_Dd). Flaga jest częścią klucza: ten sam kontrahent z flagą 1
    i z flagą 2 to dwie pozycje (xsd:unique w schemie);
  * grupa 'USL' — usługa art. 28b na rzecz podatnika UE (Grupa3, P_U*),
    flaga zawsze 0, bo schema nie ma dla niej P_xd.

  * grupa 'WNT': wewnątrzwspólnotowe nabycie towarów (Grupa2 w schemie, P_N*),
    źródło: rejestr nabyńĪ (`rejestr_vat.nabycie`), flaga zawsze 1, bo program
    nie prowadzi trójstronnych nabyńĪ.
  * grupa 'CO': przemieszczenie towarów w procedurze call-off stock z Polski (Grupa4 w
    schemie, P_C*), bez kwoty: schema nie ma pola kwoty. W klucz wpisujemy wartość 1 jako
    znacznik obecności pozycji. Flaga 1 to wysyłka do magazynu w miesiącu wysyłki, flaga 2 to
    powrót towaru do Polski (P_Cd = 2) w miesiącu powrotu (art. 100 ust. 3 pkt 2). Oba stany to
    osobne pozycje, bo różnią się P_Cd w xsd:unique.

Kwoty w PEŁNYCH ZŁOTYCH: TKwotaC to xsd:integer. Zaokrąglenie half-up jest
JEDNO, na sumie pozycji (doradca, 07.12.2026), nie na każdej fakturze.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

GRUPA_WDT = "WDT"
GRUPA_WNT = "WNT"
GRUPA_USL = "USL"
GRUPA_CALL_OFF = "CO"

#: Kolejność grup w XML (Grupa1, potem Grupa2, 3 i 4): schema wymaga jej wprost.
KOLEJNOSC_GRUP: tuple[str, ...] = (GRUPA_WDT, GRUPA_WNT, GRUPA_USL, GRUPA_CALL_OFF)

FLAGA_ZWYKLA = 1
FLAGA_POSREDNIK = 2
FLAGA_USLUGA = 0
#: Grupa 4 z P_Cd = 2: pozycja dotyczy powrotnego przemieszczenia (schema VAT-UE(5) v2-0E).
FLAGA_CO_POWROT = 2

#: Klucz pozycji: (grupa, kraj VAT UE, numer VAT UE bez prefiksu, flaga).
Klucz = tuple[str, str, str, int]

RODZAJE_INFORMACJI: tuple[str, ...] = ("VAT-UE", "VAT-UEK")


def zaokr_do_zlotych(suma: Decimal) -> int:
    """Suma pozycji w złotych i groszach zaokrąglona raz do pełnych złotych,
    half-up. Wołający podaje sumę już dodaną; ujemnych sum nie zaokrągla —
    to odmowa wcześniej (`vat_ue.dane`)."""
    if suma < 0:
        raise ValueError(f"Ujemna suma pozycji {suma} nie wchodzi do informacji.")
    return int(suma.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def klucz_sortowania(klucz: Klucz) -> tuple[int, str, str, int]:
    """Porządek deterministyczny: grupa (WDT przed USL), potem kraj, numer,
    flaga. Ten sam zbiór pozycji daje bajt w bajt ten sam XML."""
    grupa, kraj, nr, flaga = klucz
    return (KOLEJNOSC_GRUP.index(grupa), kraj, nr, flaga)


def zmiany(
    byly: dict[Klucz, int], jest: dict[Klucz, int]
) -> tuple[tuple[Klucz, int, int], ...]:
    """Pozycje, w których BYŁO różni się od JEST, z obiema kwotami.

    Pozycja obecna tylko w jednym stanie ma w drugim kwotę 0. Pozycja o tej
    samej kwocie w obu stanach nie wchodzi do korekty (schema VAT-UEK niesie
    tylko zmiany)."""
    wynik: list[tuple[Klucz, int, int]] = []
    for klucz in sorted(set(byly) | set(jest), key=klucz_sortowania):
        byl = byly.get(klucz, 0)
        nowy = jest.get(klucz, 0)
        if byl != nowy:
            wynik.append((klucz, byl, nowy))
    return tuple(wynik)
