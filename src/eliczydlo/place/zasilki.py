"""Zasiłki wypłacane przez płatnika: chorobowy (313), macierzyński (311, 319, 327), opiekuńczy (312)
oraz wypadkowy (314). Wymiar, kwota, limity i wynagrodzenie płatnika.

Czyste funkcje na `Decimal`, bez `sqlite3`. Wszystkie odmowy wyrażone są
wyjątkiem `NieprawidloweDaneError`, który wydaje ten moduł; usługa i ekrany mają
przekazać jego komunikat dalej bez zgadywania wartości.

Podstawy przepisów (ustawa z dnia 25 czerwca 1999 r. o świadczeniach
pieniężnych z ubezpieczenia społecznego w razie choroby i macierzyństwa,
jednolity tekst Dz.U. 2026 poz. 854):
- art. 3 pkt 3 i 4: wynagrodzenie to przychód stanowiący podstawę wymiaru
  składek na ubezpieczenie chorobowe, po odliczeniu składek emerytalnej,
  rentowej i chorobowej; dla osób innych niż pracownicy odlicza się 13,71 %;
- art. 11 ust. 1 i 2: miesięczny zasiłek chorobowy wynosi 80 % podstawy,
  a 100 % w wymienionych przypadkach (ciąża, pobranie komórek, wypadek w drodze);
- art. 11 ust. 4 i 5: zasiłek przysługuje za każdy dzień, także za 31. dzień miesiąca
  (kody 311, 312, 313, 319, 327); miesiąc w rozumieniu okresów miesięcznych to 30 dni. Kod 314 ma ten sam
  limit 31 dni przez art. 7 ustawy wypadkowej, bo jej wysokość i wypłatę ustala się odpowiednio według ustawy zasiłkowej;
- art. 36 ust. 1 i 3: podstawa to przeciętne miesięczne wynagrodzenie za 12
  miesięcy kalendarzowych przed miesiącem niezdolności; za jeden dzień
  jedna trzydziesta tej podstawy;
- art. 38 ust. 1: przeciętne wynagrodzenie dzieli się przez liczbę miesięcy,
  w których je osiągnięto; ust. 2 pkt 1 i 2 oraz ust. 3: miesiąc z mniej niż połową czasu pracy
  wypada, a gdy takich miesięcy jest 12, wchodzą wszystkie po uzupełnieniu z art. 37 ust. 2;
- art. 45 ust. 1: przy pełnym wymiarze czasu pracy podstawa nie jest niższa
  niż minimalne wynagrodzenie po odliczeniu 13,71 % tego wynagrodzenia;
- art. 61 ust. 1 pkt 1 i 2 lit. a oraz ust. 2: wypłaca płatnik zgłaszający
  do ubezpieczenia chorobowego powyżej 20 ubezpieczonych, według stanu na
  30 listopada poprzedniego roku; przy mniejszej liczbie wypłaca ZUS.

Zasiłek wypadkowy (314) ma 100 % podstawy według ustawy z dnia 30 października 2002 r.
o ubezpieczeniu społecznym z tytułu wypadków przy pracy i chorób zawodowych (t.j. Dz.U. 2025
poz. 1644, art. 9 ust. 1 i 3 pkt 1, s. 10; art. 58 w zakresie dni: ustawa zasiłkowa).

Zasiłki 311, 312, 319, 327 (art. 31 ust. 1-3, art. 35 ust. 1, art. 33 ust. 1-2, art. 47 odsyła
do art. 36-42 i 45) mają tę samą podstawę co 313. Stopy zależą od kodu i wariantu wniosku.
Okres macierzyński i opiekuńczy podaje wołający (daty z jego wniosku); program nie wylicza
urlopów z Kodeksu pracy.

Art. 36 ust. 2 (niezdolność przed pełnymi 12 miesiącami): podstawa to średnia za pełne miesiące kalendarzowe
ubezpieczenia, a miesiące przed nimi i niepełny pierwszy miesiąc nie wchodzą do średniej. Art. 37 ust. 1 (niezdolność
przed pierwszym pełnym miesiącem) to odmowa z nazwanym przepisem.
Uzupełnienie z art. 37 ust. 2 wpisuje płatnik, program go nie wylicza. Przypadków, których program nie liczy, usługa nie wpisuje: odmawia z nazwanym przepisem, zanim
powstanie kwota (`PRZYPADKI_ART_31`, kod 329 w `KODY_POZA_ZAKRESEM`). Dotyczy to zasiłku ojca przy matce
nieobjętej ubezpieczeniem (ust. 3h). Ust. 3f, 3g, 4 i 4a liczy `kwota_macierzynskiego` z pól wpisanych przy zasiłku. Podwyższenie do świadczenia rodzicielskiego (art. 31 ust. 3a i 3c) program
liczy sam (`podwyzszenie_do_swiadczenia_rodzicielskiego`), w kwocie zasiłku. Wariant `art_30a` wymaga daty porodu
i daty złożenia wniosku; program liczy termin z art. 30a ust. 1 (21 dni po porodzie) i odmawia po terminie. Samo oświadczenie wołającego o dacie wniosku nie wystarcza: program sprawdza termin
sam, a bez daty porodu odmawia.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import rejestr_regul

GROSZ = Decimal("0.01")

#: Najdłuższy miesiąc kalendarzowy: zasiłek przysługuje za każdy dzień, także wolny od pracy (art. 11 ust. 4).
#: To długość kalendarza, nie wartość z ustawy, więc stała zostaje w module.
DNI_W_MIESIACU_KALENDARZOWYM = 31
#: Przyczyny z art. 11 ust. 2 (kod 313). `brak` to zasiłek 80 %, pozostałe 100 %. Brak wpisu to odmowa.
PRZYCZYNY_ART_11_2: dict[str, str] = {
    "brak": "żadna z przyczyn z art. 11 ust. 2: zasiłek 80 %",
    "ciaza": "art. 11 ust. 2 pkt 1: niezdolność przypada w okresie ciąży",
    "dawca": "art. 11 ust. 2 pkt 2: badania kandydata na dawcę albo pobranie komórek, tkanek i narządów",
    "wypadek_w_drodze": "art. 11 ust. 2 pkt 3: wypadek w drodze do pracy lub z pracy",
}

#: Kody RSA z ubezpieczenia chorobowego (załącznik nr 24, Dz.U. 2026 poz. 518, część XI): DRA V.01 i V.02.
KODY_Z_UBEZPIECZENIA_CHOROBOWEGO = ("311", "312", "313", "319", "327")
#: Kody liczone za każdy dzień miesiąca kalendarzowego (do 31 dni): z ubezpieczenia chorobowego (art. 11 ust. 4)
#: i wypadkowy 314, bo art. 7 ustawy wypadkowej stosuje do niego odpowiednio przepisy ustawy zasiłkowej.
KODY_ZA_KAZDY_DZIEN_MIESIACA = (*KODY_Z_UBEZPIECZENIA_CHOROBOWEGO, "314")
#: Warianty wysokości zasiłku macierzyńskiego: `standard` (art. 31 ust. 1 i 2) albo `art_30a` (ust. 3).
WARIANTY_MACIERZYNSKIE = ("standard", "art_30a")
#: Przypadki art. 31, których program nie liczy (311, 319, 327). Zgłoszony przypadek to odmowa.
#: Ust. 3f, 3g, 4 i 4a program liczy z pól wpisanych przy zasiłku (`kwota_macierzynskiego`).
PRZYPADKI_ART_31: dict[str, str] = {
    "3h": "art. 31 ust. 3h: zasiłek ojca, gdy matka nie jest objęta ubezpieczeniem chorobowym",
}
#: Kody RSA spoza zakresu programu, z nazwanym przepisem odmowy (kod 329: art. 31 ust. 3a-3c).
KODY_POZA_ZAKRESEM: dict[str, str] = {
    "329": "osobna wypłata podwyższenia do świadczenia rodzicielskiego po zasiłku (art. 31 ust. 3a-3c ustawy zasiłkowej); program wlicza podwyższenie w kwotę zasiłku",
}

#: Rodzaj opieki (312, art. 32 ust. 1 ustawy zasiłkowej) i grupa limitu z art. 33 ust. 1: `A` to
#: pkt 1 i 2, `B` to pkt 2a i 2b, `C` to pkt 3. Limity dni są w rejestrze reguł (`ZASILEK_OPIEKA_LIMIT_*`).
RODZAJE_OPIEKI: dict[str, str] = {
    "dziecko_do_8": "A",
    "chore_dziecko_do_14": "A",
    # Pkt 2a: chore dziecko z orzeczeniem; wyjątek z art. 34 zdanie drugie dotyczy go przy wieku do 2 lat ("chorym dzieckiem").
    # Pkt 2b: dziecko z orzeczeniem bez słowa o chorobie; wyjątek z art. 34 go nie obejmuje.
    "dziecko_niepelnosprawne_2a": "B",
    "dziecko_niepelnosprawne_2b": "B",
    "inny_czlonek": "C",
}
#: Klucz rejestru z limitem dni w roku dla każdej grupy (art. 33 ust. 1).
_KLUCZ_LIMITU_GRUPY: dict[str, str] = {
    "A": rejestr_regul.ZASILEK_OPIEKA_LIMIT_GRUPA_A,
    "B": rejestr_regul.ZASILEK_OPIEKA_LIMIT_GRUPA_B,
    "C": rejestr_regul.ZASILEK_OPIEKA_LIMIT_GRUPA_C,
}


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(GROSZ, rounding=ROUND_HALF_UP)


def _liczba(klucz: str, na_dzien: date) -> int:
    """Liczba całkowita z rejestru (dni, miesięcy, limit): ten sam odczyt, co `wartosc`, z odmową przy braku."""
    return int(rejestr_regul.wartosc(klucz, na_dzien))


def wynagrodzenie_do_podstawy(
    podstawa_spoeczna: Decimal,
    emerytalne_ubezpieczonego: Decimal,
    rentowe_ubezpieczonego: Decimal,
    chorobowe_ubezpieczonego: Decimal,
) -> Decimal:
    """Wynagrodzenie w rozumieniu art. 3 pkt 3 ustawy zasiłkowej za jeden miesiąc.

    `podstawa_spoeczna` to przychód po wyłączeniu wynagrodzenia za czas choroby
    (ta podstawa nie zawiera kodu 331), a składki to te, które płatnik potrącił
    z tej podstawy. Odejmujemy je, bo ustawa mówi „po odliczeniu potrąconych
    składek”, a nie o stawce procentowej.
    """
    wynik = podstawa_spoeczna - emerytalne_ubezpieczonego - rentowe_ubezpieczonego - chorobowe_ubezpieczonego
    if wynik < 0:
        raise NieprawidloweDaneError("Składki potrącone z miesiąca są większe niż podstawa składek.")
    return wynik


@dataclass(frozen=True)
class MiesiacPodstawy:
    """Jeden z 12 miesięcy przed niezdolnością (art. 36 ust. 1).

    `wynagrodzenie` to kwota z listy po odliczeniu składek. `polowa` to odpowiedź płatnika, czy pracownik
    przepracował co najmniej połowę obowiązującego go czasu pracy (art. 38 ust. 2 pkt 1 i 2); `None` to brak
    odpowiedzi. `uzupelnienie` to kwota z art. 37 ust. 2 wpisana przez płatnika (0,00, gdy wynagrodzenie nie było
    obniżone nieobecnością); `None` to brak kwoty. Program nie wylicza uzupełnienia sam.
    """

    miesiac: str
    wynagrodzenie: Decimal
    polowa: bool | None
    uzupelnienie: Decimal | None


#: Odmowa art. 37 ust. 1: nie ma pełnego miesiąca ubezpieczenia przed niezdolnością, więc program nie zna podstawy.
_BRAK_PELNEGO_MIESIACA = (
    "Niezdolność powstaje przed upływem pierwszego pełnego miesiąca ubezpieczenia (art. 37 ust. 1 ustawy "
    "zasiłkowej). Podstawę liczy się wtedy z wynagrodzenia za pełny miesiąc, którego program nie wylicza: "
    "wpisuje ją płatnik. Program odmawia, nie zgaduje."
)


def pelne_miesiace_ubezpieczenia(miesiace: Sequence[str], poczatek: date) -> tuple[str, ...]:
    """Miesiące (`RRRR-MM`), które wchodzą do podstawy: pełne miesiące kalendarzowe ubezpieczenia (art. 36 ust. 2).

    Miesiąc jest pełny, gdy jego pierwszy dzień nie jest przed `poczatek` (początkiem nieprzerwanego ubezpieczenia).
    Gdy przed niezdolnością nie ma żadnego pełnego miesiąca, to art. 37 ust. 1: odmowa."""
    pelne = tuple(m for m in miesiace if date(int(m[:4]), int(m[5:7]), 1) >= poczatek)
    if not pelne:
        raise NieprawidloweDaneError(_BRAK_PELNEGO_MIESIACA, kod="place.zasilek")
    return pelne


def podstawa_wymiaru(
    miesiace: Sequence[MiesiacPodstawy],
    *,
    minimalne_wynagrodzenie: Decimal,
    pelny_wymiar: bool,
    na_dzien: date,
) -> Decimal:
    """Podstawa wymiaru zasiłku chorobowego pracownika (art. 36 ust. 1, art. 38 ust. 1-3, art. 45 ust. 1).

    `miesiace` to po jednym wpisie za każdy pełny miesiąc ubezpieczenia z 12 poprzedzających (`pelne_miesiace_ubezpieczenia`):
    12 wpisów to art. 36 ust. 1, mniej to art. 36 ust. 2. Miesiąc, w którym pracownik
    przepracował mniej niż połowę czasu pracy, wypada ze średniej (art. 38 ust. 2 pkt 1). Gdy takich miesięcy nie
    ma, do średniej wchodzą miesiące z odpowiedzią „tak” po uzupełnieniu (pkt 2). Gdy wszystkie 12 są „nie”,
    wchodzą wszystkie po uzupełnieniu (ust. 3). Brak odpowiedzi albo kwoty uzupełnienia, tam gdzie są potrzebne, to odmowa.
    """
    miesiecy = _liczba(rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, na_dzien)
    if not miesiace:
        raise NieprawidloweDaneError(_BRAK_PELNEGO_MIESIACA, kod="place.zasilek")
    if len(miesiace) > miesiecy:
        raise NieprawidloweDaneError(
            f"Podstawa liczy się z najwyżej {miesiecy} miesięcy ubezpieczenia z listy, a jest {len(miesiace)}.",
            kod="place.zasilek",
        )
    for m in miesiace:
        if m.polowa is None:
            raise NieprawidloweDaneError(
                f"Za {m.miesiac} nie ma odpowiedzi, czy pracownik przepracował co najmniej połowę czasu pracy "
                "(art. 38 ust. 2 pkt 1). Bez odpowiedzi program nie liczy podstawy.",
                kod="place.zasilek",
            )
    wchodzace = [m for m in miesiace if m.polowa] or list(miesiace)
    suma = Decimal("0")
    for m in wchodzace:
        if m.uzupelnienie is None:
            raise NieprawidloweDaneError(
                f"Za {m.miesiac} nie ma kwoty uzupełnienia z art. 37 ust. 2 (wpisz 0,00, gdy wynagrodzenie nie było "
                "obniżone). Bez kwoty program nie liczy podstawy.",
                kod="place.zasilek",
            )
        po_uzupelnieniu = m.wynagrodzenie + m.uzupelnienie
        if po_uzupelnieniu <= 0:
            raise NieprawidloweDaneError(
                f"Za {m.miesiac} pracownik przepracował połowę czasu pracy, a wynagrodzenie po uzupełnieniu wynosi zero. "
                "Taki miesiąc musi mieć wynagrodzenie (art. 38 ust. 2 pkt 2).",
                kod="place.zasilek",
            )
        suma += po_uzupelnieniu
    srednia = _grosz(suma / len(wchodzace))
    if not pelny_wymiar:
        return srednia
    # art. 45 ust. 1: dolna granica przy pełnym wymiarze po odliczeniu 13,71 %.
    odliczenie = rejestr_regul.wartosc(rejestr_regul.ZASILEK_ODLICZENIE_OD_PRZYCHODU, na_dzien)
    dolna = _grosz(minimalne_wynagrodzenie * (Decimal("1") - odliczenie))
    return max(srednia, dolna)


def maks_dni_w_miesiacu(kod_swiadczenia: str, *, na_dzien: date) -> int:
    """Najwięcej dni zasiłkowych w miesiącu kalendarzowym: 31 dla zasiłków z ubezpieczenia chorobowego
    i wypadkowego (art. 11 ust. 4 i art. 7 ustawy wypadkowej), a dla pozostałych kodów miesiąc zasiłkowy
    z rejestru (30 dni, art. 11 ust. 5)."""
    if kod_swiadczenia in KODY_ZA_KAZDY_DZIEN_MIESIACA:
        return DNI_W_MIESIACU_KALENDARZOWYM
    return _liczba(rejestr_regul.ZASILEK_DNI_MIESIACA_ZASILKOWEGO, na_dzien)


def liczba_dni_zasilkowych(okres_od: date, okres_do: date, *, maks_dni: int) -> int:
    """Dni zasiłkowe okresu zawartego w jednym miesiącu (art. 11 ust. 4 i 5).

    Liczy się każdy dzień niezdolności, także wolny od pracy. Wynik jest najwyżej `maks_dni`, czyli
    `maks_dni_w_miesiacu` dla kodu zasiłku.
    """
    if okres_do < okres_od:
        raise NieprawidloweDaneError("Koniec zasiłku jest przed jego początkiem.", kod="place.okres")
    return min((okres_do - okres_od).days + 1, maks_dni)


def kwota_zasilku(podstawa: Decimal, dni: int, stopa: Decimal, *, na_dzien: date) -> Decimal:
    """Zasiłek za `dni` dni niezdolności przy stopie `stopa` (80 % chorobowy, art. 11 ust. 1;
    100 % wypadkowy, art. 9 ust. 1 ustawy wypadkowej).

    Kwota = podstawa / 30 × dni × stopa. Pełny miesiąc 30-dniowy daje więc `stopa` podstawy
    (art. 11 ust. 5). Zaokrąglenie do grosza dotyczy wyniku końcowego, nie dziennej stawki,
    żeby suma dni nie gubiła groszy.
    """
    if podstawa <= 0:
        raise NieprawidloweDaneError("Podstawa wymiaru musi być dodatnia.")
    if not 1 <= dni <= DNI_W_MIESIACU_KALENDARZOWYM:
        raise NieprawidloweDaneError(
            f"Liczba dni zasiłkowych w miesiącu musi być w przedziale 1-{DNI_W_MIESIACU_KALENDARZOWYM}, jest {dni}."
        )
    return _grosz(podstawa * dni * stopa / _liczba(rejestr_regul.ZASILEK_DNI_MIESIACA_ZASILKOWEGO, na_dzien))


def stopa_wynagrodzenia_chorobowego(przyczyna: str | None, *, na_dzien: date) -> Decimal:
    """Art. 92 § 1 pkt 1-3 Kodeksu pracy: płatnik wypłaca za czas choroby 80 % wynagrodzenia, a 100 %
    przy przyczynie wymienionej w pkt 2 i 3 (ciąża, wypadek w drodze, badania i pobranie komórek). Te
    przyczyny są tym samym zbiorem co w art. 11 ust. 2 ustawy zasiłkowej, więc słownik `PRZYCZYNY_ART_11_2`
    jest wspólny. Brak przyczyny to odmowa: program nie zgaduje stopy."""
    if przyczyna is None:
        raise NieprawidloweDaneError(
            "Wynagrodzenie za czas choroby wymaga przyczyny (brak, ciaza, dawca, wypadek_w_drodze). "
            "Bez przyczyny program nie wybiera stopy 80 % albo 100 %.",
            kod="place.nieobecnosci",
        )
    if przyczyna not in PRZYCZYNY_ART_11_2:
        raise NieprawidloweDaneError(
            f"Przyczyna „{przyczyna}” nie jest przyczyną choroby z art. 92 § 1 Kodeksu pracy. Dozwolone: "
            f"{', '.join(PRZYCZYNY_ART_11_2)}.",
            kod="place.nieobecnosci",
        )
    klucz = rejestr_regul.ZASILEK_CHOROBOWY_STOPA if przyczyna == "brak" else rejestr_regul.ZASILEK_CHOROBOWY_STOPA_100
    return rejestr_regul.wartosc(klucz, na_dzien)


def limit_dni_chorobowego(data_urodzenia: date, rok: int, *, zwykly: int, po_50: int) -> int:
    """Art. 92 § 1 pkt 1 i § 5 Kodeksu pracy: limit dni wynagrodzenia za czas choroby w roku kalendarzowym.

    `zwykly` (33) i `po_50` (14) to wartości z rejestru reguł. Pracownik, który ukończył 50 lat w roku
    `data_urodzenia.year + 50`, ma limit 14 dni dopiero w latach po tym roku (§ 5), więc w roku ukończenia
    obowiązuje jeszcze limit zwykły."""
    if rok > data_urodzenia.year + 50:
        return po_50
    return zwykly


#: Art. 8 ust. 1 ustawy zasiłkowej: zasiłek chorobowy przysługuje najwyżej przez 182 dni, a przy niezdolności
#: w trakcie ciąży (i przy gruźlicy, której program nie zna) przez 270 dni.
LIMIT_DNI_CHOROBOWEGO = 182
LIMIT_DNI_CHOROBOWEGO_CIAZA = 270
#: Art. 9 ust. 2 ustawy zasiłkowej: poprzednia niezdolność wchodzi do okresu zasiłkowego, gdy przerwa po niej nie
#: przekracza 60 dni.
PRZERWA_OKRESU_ZASILKOWEGO_DNI = 60


def _bloki_przed(
    wczesniej: Sequence[tuple[date, date, str | None]], okres_od: date
) -> list[tuple[date, date, bool]]:
    """Niezdolności sprzed `okres_od` jako rozłączne bloki (od, do, w_ciazy), od najwcześniejszego.

    Nakładające się wpisy (równoległe umowy tej samej osoby, ten sam dzień na dwóch umowach) łączą się w jeden blok,
    więc każdy dzień wchodzi do okresu raz. Dni od `okres_od` w górę pomija: nowy zasiłek liczy je sam. `w_ciazy` to
    niezdolność w trakcie ciąży w którymkolwiek wpisie bloku."""
    koniec = okres_od - timedelta(days=1)
    odcinki = sorted(
        (od, min(do, koniec), przyczyna == "ciaza") for od, do, przyczyna in wczesniej if od <= koniec
    )
    bloki: list[tuple[date, date, bool]] = []
    for od, do, w_ciazy in odcinki:
        if bloki and od <= bloki[-1][1] + timedelta(days=1):
            poczatek, koniec_bloku, ciaza_bloku = bloki[-1]
            bloki[-1] = (poczatek, max(koniec_bloku, do), ciaza_bloku or w_ciazy)
        else:
            bloki.append((od, do, w_ciazy))
    return bloki


def sprawdz_okres_zasilkowy(
    wczesniej: Sequence[tuple[date, date, str | None]],
    okres_od: date,
    okres_do: date,
    przyczyna_100: str | None,
) -> None:
    """Art. 8 ust. 1 i art. 9 ust. 1-2 ustawy zasiłkowej: nowy zasiłek chorobowy nie może przekroczyć limitu
    okresu zasiłkowego. Do okresu wchodzą wcześniejsze niezdolności połączone przerwą do 60 dni, liczone dzień
    po dniu, od najbliższej do najdalszej; dłuższa przerwa kończy okres. Gdy niezdolność po przerwie (także nowy
    zasiłek) wystąpiła w trakcie ciąży, niezdolności sprzed tej przerwy nie wchodzą, nawet przy przerwie do 60 dni
    (art. 9 ust. 2 zd. 2). Każda wcześniejsza niezdolność z ciążą podnosi limit do 270 dni. `wczesniej` to
    (od, do, przyczyna) niezdolności tej osoby; przyczyna `None` to niezdolność bez ciąży. Dni nakładające się na
    siebie i na nowy zasiłek liczą się raz."""
    ciaza = przyczyna_100 == "ciaza"
    # Niezdolność po ostatniej policzonej przerwie: nowy zasiłek na początku, potem cofamy się blok po bloku.
    po_przerwie_ciaza = ciaza
    wczesniej_dni = 0
    poczatek = okres_od
    for od, do, w_ciazy in reversed(_bloki_przed(wczesniej, okres_od)):
        przerwa = (poczatek - do).days - 1
        if przerwa > PRZERWA_OKRESU_ZASILKOWEGO_DNI or (przerwa > 0 and po_przerwie_ciaza):
            break
        wczesniej_dni += (do - od).days + 1
        ciaza = ciaza or w_ciazy
        po_przerwie_ciaza = w_ciazy
        poczatek = od
    limit = LIMIT_DNI_CHOROBOWEGO_CIAZA if ciaza else LIMIT_DNI_CHOROBOWEGO
    nowe = (okres_do - okres_od).days + 1
    if wczesniej_dni + nowe > limit:
        pozostalo = max(limit - wczesniej_dni, 0)
        raise NieprawidloweDaneError(
            f"Okres zasiłkowy miałby {wczesniej_dni + nowe} dni zasiłku chorobowego: {wczesniej_dni} z wcześniejszych "
            f"niezdolności i {nowe} z tego zasiłku, a przysługuje najwyżej {limit} dni (art. 8 ust. 1 i art. 9 ust. 1-2 "
            f"ustawy zasiłkowej). Pozostało {pozostalo} dni. Zasiłek nie zostaje zapisany.",
            kod="place.okres_zasilkowy",
        )


def wynagrodzenie_platnika_od_zasilkow(kwota_zasilkow: Decimal, *, na_dzien: date) -> Decimal:
    """DRA V.02: wynagrodzenie płatnika od kwoty zasiłków chorobowych (313), do których płatnik
    dopisał wynagrodzenie. § 1 rozporządzenia z 14.12.1998 (Dz.U. 1998 nr 153 poz. 1005): 0,1 %
    kwoty prawidłowo wypłaconych świadczeń. Zaokrąglenie do grosza jak wszystkie kwoty DRA
    (połówka w górę). Bez zasiłków V.02 wynosi 0,00.
    """
    if kwota_zasilkow < 0:
        raise NieprawidloweDaneError("Kwota zasiłków nie może być ujemna.", kod="place.zasilek")
    stopa = rejestr_regul.wartosc(rejestr_regul.ZASILEK_WYNAGRODZENIE_PLATNIKA_STOPA, na_dzien)
    return _grosz(kwota_zasilkow * stopa)


#: Art. 31 ust. 1-3 i ust. 3a-3c: zasiłek macierzyński, do którego stosuje się podwyższenie do świadczenia rodzicielskiego.
KODY_ZASILKU_MACIERZYNSKIEGO = ("311", "319", "327")

def termin_wniosku_30a(data_porodu: date) -> date:
    """Ostatni dzień, w którym wniosek z art. 30a ust. 1 jest jeszcze w terminie: dzień porodu plus 21 dni."""
    dni = _liczba(rejestr_regul.ZASILEK_TERMIN_WNIOSKU_30A_DNI, data_porodu)
    return data_porodu + timedelta(days=dni)


def podwyzszenie_do_swiadczenia_rodzicielskiego(
    kwota_miesieczna: Decimal, swiadczenie: Decimal, dni: int, *, na_dzien: date
) -> Decimal:
    """Art. 31 ust. 3a i 3c: gdy miesięczna kwota zasiłku macierzyńskiego jest niższa niż świadczenie rodzicielskie,
    zasiłek podwyższa się do tej kwoty. Za część miesiąca podwyższenie ustala się proporcjonalnie do okresu
    (art. 31 ust. 3c). Zwraca samo podwyższenie za `dni`, które dolicza się do kwoty zasiłku.

    Ust. 3a nie wymienia zaliczki na podatek, więc podwyższenie nie jest pomniejszane o zaliczkę PIT.

    Dzielnik 30 dni nie wynika z przepisów wprost. Art. 31 ust. 3c mówi tylko „proporcjonalnie”, a art. 11 ust. 5
    (miesiąc to 30 dni) dotyczy zasiłku chorobowego; art. 31 ust. 5 do zasiłku macierzyńskiego włącza art. 11 ust. 4,
    nie ust. 5. Program przyjmuje 30 dni jako konwencję zasiłkową, tak jak dla kwoty za dni, i zaokrągla do grosza
    z połówką w górę; ustawa zasiłkowa tego zaokrąglenia nie podaje.
    """
    brak = swiadczenie - kwota_miesieczna
    if brak <= 0:
        return Decimal("0.00")
    return _grosz(brak * dni / _liczba(rejestr_regul.ZASILEK_DNI_MIESIACA_ZASILKOWEGO, na_dzien))


def zasilek_bezrobotny_po_zaliczce(kwota: Decimal) -> Decimal:
    """Art. 17c ust. 6 ustawy o świadczeniach rodzinnych: kwota zasiłku dla bezrobotnych pomniejszona o zaliczkę na PIT,
    zaokrąglona do grosza. Program nie liczy zaliczki od zasiłku, więc kwota przychodzi od wołającego i nie jest
    zgadywana. Ujemna kwota to błąd wpisu.
    """
    if kwota < 0:
        raise NieprawidloweDaneError(
            "Kwota zasiłku dla bezrobotnych nie może być ujemna.", kod="zasilki.bezrobotny"
        )
    return _grosz(kwota)


def swiadczenie_przy_zasilku_bezrobotnym(swiadczenie: Decimal, zasilek_po_zaliczce: Decimal) -> Decimal:
    """Art. 17c ust. 6 ustawy o świadczeniach rodzinnych (t.j. Dz.U. 2026 poz. 1240): gdy matka pobiera zasiłek dla
    bezrobotnych w okresie z art. 225 ust. 1 ustawy o rynku pracy (albo w ciągu 30 dni po jego końcu, albo w przedłużeniu
    z art. 225 ust. 2), świadczenie rodzicielskie przysługuje „w wysokości różnicy między kwotą świadczenia rodzicielskiego
    a kwotą pobieranego zasiłku dla bezrobotnych pomniejszonego o zaliczkę na podatek dochodowy”.

    `swiadczenie` to kwota z art. 17c ust. 5 (1000,00 zł), `zasilek_po_zaliczce` to zasiłek już pomniejszony o zaliczkę,
    czyli kwota, którą wpisał wołający. Różnica nie schodzi poniżej zera: zasiłek równy albo wyższy od świadczenia
    daje 0,00, bo nie ma świadczenia w ujemnej wysokości.
    """
    return _grosz(max(swiadczenie - zasilek_po_zaliczce, Decimal("0")))


def platnik_wyplaca_zasilki(liczba_ubezpieczonych: int, *, na_dzien: date) -> bool:
    """Art. 61 ust. 1 pkt 1 i 2 lit. a oraz ust. 2: czy płatnik wypłaca zasiłek.

    Liczbę ustala usługa z kartoteki (stan na 30 listopada poprzedniego roku albo,
    przy zerze, pierwszy miesiąc zgłoszenia, ust. 2 zdanie drugie). Tu zero nie ma
    znaczenia progowego, więc jest błędem wołającego, a nie wynikiem "ZUS wypłaca".
    Ponad 20 wypłaca płatnik (True), do 20 wypłaca ZUS (False).
    """
    if liczba_ubezpieczonych < 1:
        raise NieprawidloweDaneError(
            "Liczba ubezpieczonych do chorobowego musi być dodatnia: program nie wylicza progu z zera.",
            kod="zasilki.liczba",
        )
    return liczba_ubezpieczonych > _liczba(rejestr_regul.ZASILEK_PROG_LICZBY_UBEZPIECZONYCH, na_dzien)


@dataclass(frozen=True)
class PolaMacierzynskiego:
    """Pola zasiłku macierzyńskiego z art. 31 ust. 3f-4a, wpisane przez człowieka. Bez wartości domyślnych:
    `None` znaczy, że pola nie wpisano (albo nie dotyczą kodu), a nie „nie”."""

    #: Dni zasiłku tego wpisu przypadające na część urlopu rodzicielskiego drugiego rodzica (art. 182^1a § 4 KP).
    dni_czesci_drugiego_rodzica: int | None
    #: Wymiar czasu pracy, w którym pracownik łączy urlop rodzicielski z pracą u tego pracodawcy, ułamek etatu 0 do 1.
    wymiar_pracy: Decimal | None
    #: Czy w pierwszym roku życia dziecka nie wykorzystano ani jednego dnia zasiłku za urlop rodzicielski (ust. 3g). Dotyczy 319.
    nie_wykorzystano_urlopu_rodzicielskiego: bool | None
    #: Czy pracownik złożył wniosek o jednorazowe wyrównanie do 100 % za urlop macierzyński (ust. 4). `None` to brak wniosku,
    #: czyli zasiłek 81,5 % bez wyrównania; wyrównanie to świadczenie na wniosek, nie odpowiedź o stan faktyczny.
    wyrownanie_do_100: bool | None


def sprawdz_pola_macierzynskiego(
    kod_swiadczenia: str, wariant_wniosku: str | None, dni: int, pola: PolaMacierzynskiego
) -> None:
    """Odmowa, gdy pól brak albo nie pasują do kodu i wariantu. Program nie zgaduje, czy część urlopu jest
    zastrzeżona albo czy urlop łączy się z pracą.

    319 (urlop rodzicielski) pyta zawsze o trzy rzeczy: część drugiego rodzica, wymiar pracy i brak wykorzystania
    urlopu w pierwszym roku, bo każda z nich zmienia stopę albo kwotę zasiłku. 311 z wariantem `art_30a` przyjmuje
    tylko wniosek o wyrównanie (ust. 4), bez wniosku zasiłek zostaje 81,5 %. Pozostałe kody i 311 ze standardowym
    wariantem takich pól nie mają."""
    if kod_swiadczenia == "319":
        if pola.dni_czesci_drugiego_rodzica is None:
            raise NieprawidloweDaneError(
                "Zasiłek za urlop rodzicielski (319) wymaga liczby dni przypadających na część drugiego rodzica "
                "(art. 31 ust. 3f). Wpisz 0, gdy żaden dzień nie przypada na tę część. Program nie zgaduje.",
                kod="place.nieobecnosci",
            )
        if not 0 <= pola.dni_czesci_drugiego_rodzica <= dni:
            raise NieprawidloweDaneError(
                f"Dni części drugiego rodzica ({pola.dni_czesci_drugiego_rodzica}) muszą mieścić się w "
                f"długości zasiłku ({dni} dni).",
                kod="place.nieobecnosci",
            )
        if pola.wymiar_pracy is None:
            raise NieprawidloweDaneError(
                "Zasiłek za urlop rodzicielski (319) wymaga wymiaru czasu pracy, w którym pracownik łączy urlop z pracą "
                "(art. 31 ust. 4a). Wpisz 0, gdy nie pracuje. Program nie zgaduje.",
                kod="place.nieobecnosci",
            )
        if not Decimal("0") <= pola.wymiar_pracy < Decimal("1"):
            raise NieprawidloweDaneError(
                f"Wymiar czasu pracy ({pola.wymiar_pracy}) to ułamek etatu z przedziału 0 do mniej niż 1.",
                kod="place.nieobecnosci",
            )
        if pola.nie_wykorzystano_urlopu_rodzicielskiego is None:
            raise NieprawidloweDaneError(
                "Zasiłek za urlop rodzicielski (319) wymaga odpowiedzi, czy w pierwszym roku życia dziecka nie "
                "wykorzystano ani jednego dnia zasiłku za urlop rodzicielski (art. 31 ust. 3g). Program nie zgaduje.",
                kod="place.nieobecnosci",
            )
        if pola.wyrownanie_do_100 is not None:
            raise NieprawidloweDaneError(
                "Wyrównanie do 100 % (art. 31 ust. 4) dotyczy zasiłku za urlop macierzyński (311), a kod 319 go nie ma.",
                kod="place.nieobecnosci",
            )
        return
    if kod_swiadczenia == "311" and wariant_wniosku == "art_30a":
        if pola.dni_czesci_drugiego_rodzica is not None or pola.wymiar_pracy is not None:
            raise NieprawidloweDaneError(
                "Dni części drugiego rodzica i wymiar czasu pracy dotyczą zasiłku za urlop rodzicielski (319), "
                "a 311 z wariantem art_30a ich nie ma.",
                kod="place.nieobecnosci",
            )
        if pola.nie_wykorzystano_urlopu_rodzicielskiego is not None:
            raise NieprawidloweDaneError(
                "Brak wykorzystania urlopu rodzicielskiego (ust. 3g) dotyczy zasiłku za urlop rodzicielski (319), "
                "a 311 z wariantem art_30a go nie ma.",
                kod="place.nieobecnosci",
            )
        return
    pusta = [
        nazwa
        for nazwa, wartosc in (
            ("dni części drugiego rodzica", pola.dni_czesci_drugiego_rodzica),
            ("wymiar czasu pracy", pola.wymiar_pracy),
            ("brak wykorzystania urlopu rodzicielskiego", pola.nie_wykorzystano_urlopu_rodzicielskiego),
            ("wyrównanie do 100 %", pola.wyrownanie_do_100),
        )
        if wartosc is not None
    ]
    if pusta:
        raise NieprawidloweDaneError(
            f"Pola {', '.join(pusta)} dotyczą zasiłku za urlop rodzicielski (319) albo macierzyński przy wniosku "
            f"z art. 30a (311, wariant art_30a), a kod {kod_swiadczenia} z wariantem {wariant_wniosku} ich nie ma.",
            kod="place.nieobecnosci",
        )


def czesci_macierzynskiego(
    kod_swiadczenia: str, wariant_wniosku: str | None, dni: int, pola: PolaMacierzynskiego, *, na_dzien: date
) -> tuple[tuple[int, Decimal], ...]:
    """Podział dni zasiłku na części o różnej stopie (art. 31 ust. 1-3 i 3f-3g). Każda część to (dni, stopa).

    311 standard: 100 %. 311 z art. 30a: 81,5 % (ust. 3; wyrównanie do 100 % dolicza `kwota_macierzynskiego`).
    319 standard: 70 % (ust. 2). 319 z art. 30a: 81,5 % poza częścią drugiego rodzica, a 70 % w tej części (ust. 3f);
    gdy nie wykorzystano urlopu rodzicielskiego w pierwszym roku, całość 70 % (ust. 3g)."""
    stopa_100 = rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100, na_dzien)
    stopa_rodzicielska = rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_RODZICIELSKI, na_dzien)
    stopa_art_30a = rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_ART_30A, na_dzien)
    if kod_swiadczenia == "311":
        return ((dni, stopa_art_30a),) if wariant_wniosku == "art_30a" else ((dni, stopa_100),)
    if kod_swiadczenia == "319":
        if wariant_wniosku != "art_30a" or pola.nie_wykorzystano_urlopu_rodzicielskiego:
            return ((dni, stopa_rodzicielska),)
        czesc = pola.dni_czesci_drugiego_rodzica or 0
        return tuple(
            (d, s) for d, s in ((czesc, stopa_rodzicielska), (dni - czesc, stopa_art_30a)) if d > 0
        )
    return ((dni, stopa_100),)


def kwota_macierzynskiego(
    podstawa: Decimal,
    dni: int,
    kod_swiadczenia: str,
    wariant_wniosku: str | None,
    pola: PolaMacierzynskiego,
    *,
    na_dzien: date,
) -> Decimal:
    """Kwota zasiłku macierzyńskiego za `dni` dni przed podwyższeniem z art. 31 ust. 3a (ono idzie osobno).

    Suma części z `czesci_macierzynskiego`. Wyrównanie do 100 % (ust. 4) tu nie wchodzi: jest osobną kwotą
    (`kwota_wyrownania_macierzynskiego`). Potem zmniejszenie z ust. 4a: zasiłek pomniejsza się o ułamek etatu,
    w którym pracownik łączy urlop z pracą. Każda część zaokrąglana osobno do grosza."""
    sprawdz_pola_macierzynskiego(kod_swiadczenia, wariant_wniosku, dni, pola)
    kwota = sum(
        (kwota_zasilku(podstawa, d, s, na_dzien=na_dzien) for d, s in czesci_macierzynskiego(
            kod_swiadczenia, wariant_wniosku, dni, pola, na_dzien=na_dzien)),
        Decimal("0"),
    )
    if kod_swiadczenia == "319" and pola.wymiar_pracy:
        kwota = _grosz(kwota * (Decimal("1") - pola.wymiar_pracy))
    return _grosz(kwota)


def kwota_wyrownania_macierzynskiego(podstawa: Decimal, dni: int, pobrana: Decimal, *, na_dzien: date) -> Decimal:
    """Jednorazowe wyrównanie do 100 % za urlop macierzyński (art. 31 ust. 4): 100 % podstawy za te same dni minus kwota
    faktycznie pobrana za te dni (81,5 % z podwyższeniem z art. 31 ust. 3a). Nie może być ujemne: nadpłaty nie ma czego
    wyrównywać. Płaci się je osobno, po pierwszym roku życia dziecka, i nie wchodzi do kwoty miesięcznej."""
    stopa_100 = rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100, na_dzien)
    return max(kwota_zasilku(podstawa, dni, stopa_100, na_dzien=na_dzien) - pobrana, Decimal("0"))


def koniec_pierwszego_roku_zycia(data_porodu: date) -> date:
    """Pierwsza rocznica porodu, od której wyrównanie z art. 31 ust. 4 może się należeć. 29 lutego przechodzi na 1 marca."""
    try:
        return data_porodu.replace(year=data_porodu.year + 1)
    except ValueError:
        return date(data_porodu.year + 1, 3, 1)


def stopa_srednia_macierzynskiego(
    kod_swiadczenia: str, wariant_wniosku: str | None, dni: int, pola: PolaMacierzynskiego, *, na_dzien: date
) -> Decimal:
    """Stopa za cały miesiąc ważona dniami: wejście do porównania z art. 31 ust. 3a, które dotyczy miesięcznej
    kwoty z ust. 1-3 (bez wyrównania i bez zmniejszenia z ust. 4a)."""
    czesci = czesci_macierzynskiego(kod_swiadczenia, wariant_wniosku, dni, pola, na_dzien=na_dzien)
    return sum((Decimal(d) * s for d, s in czesci), Decimal("0")) / Decimal(dni)


def stopa_zasilku(
    kod_swiadczenia: str, wariant_wniosku: str | None, przyczyna_100: str | None = None, *, na_dzien: date
) -> Decimal:
    """Stopa zasiłku (procent podstawy za miesiąc) dla kodu RSA, wariantu wniosku i przyczyny z art. 11 ust. 2.

    313: art. 11 ust. 1 (80 %), a 100 % w przypadkach z art. 11 ust. 2; bez przyczyny to odmowa, a przyczyna przy
    innym kodzie też. 314: ustawa wypadkowa art. 9 ust. 1 (100 %). 312: art. 35 ust. 1 (80 %).
    327: art. 31 ust. 1 (100 %). 311 i 319 zależą od wariantu, który wpisuje wołający: `standard` to
    100 % (art. 31 ust. 1) albo 70 % (art. 31 ust. 2), a `art_30a` to 81,5 % (art. 31 ust. 3). Brak
    wariantu przy 311 i 319 albo wariant przy innym kodzie to odmowa: program nie zgaduje, czy
    złożono wniosek.
    """
    if kod_swiadczenia == "313":
        if przyczyna_100 is None:
            raise NieprawidloweDaneError(
                "Zasiłek chorobowy 313 wymaga przyczyny z art. 11 ust. 2 (brak, ciaza, dawca, wypadek_w_drodze). "
                "Brak przyczyny to odmowa: program nie zgaduje stopy 80 % albo 100 %.",
                kod="place.nieobecnosci",
            )
        if przyczyna_100 not in PRZYCZYNY_ART_11_2:
            raise NieprawidloweDaneError(
                f"Przyczyna „{przyczyna_100}” nie jest przyczyną z art. 11 ust. 2. Dozwolone: "
                f"{', '.join(PRZYCZYNY_ART_11_2)}.",
                kod="place.nieobecnosci",
            )
        if wariant_wniosku is not None:
            raise NieprawidloweDaneError(
                "Wariant wysokości dotyczy tylko zasiłku macierzyńskiego (311, 319), a kod 313 go nie ma.",
                kod="place.nieobecnosci",
            )
        klucz = (
            rejestr_regul.ZASILEK_CHOROBOWY_STOPA if przyczyna_100 == "brak" else rejestr_regul.ZASILEK_CHOROBOWY_STOPA_100
        )
        return rejestr_regul.wartosc(klucz, na_dzien)
    if przyczyna_100 is not None:
        raise NieprawidloweDaneError(
            f"Przyczyna z art. 11 ust. 2 dotyczy tylko zasiłku chorobowego 313, a kod {kod_swiadczenia} jej nie ma.",
            kod="place.nieobecnosci",
        )
    if kod_swiadczenia in ("311", "319"):
        if wariant_wniosku not in WARIANTY_MACIERZYNSKIE:
            raise NieprawidloweDaneError(
                f"Zasiłek macierzyński {kod_swiadczenia} wymaga wariantu wysokości: standard albo art_30a "
                "(wniosek z art. 30a ustawy zasiłkowej, 81,5 %). Program nie zgaduje, czy wniosek złożono.",
                kod="place.nieobecnosci",
            )
        if wariant_wniosku == "art_30a":
            return rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_ART_30A, na_dzien)
        if kod_swiadczenia == "311":
            return rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100, na_dzien)
        return rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_RODZICIELSKI, na_dzien)
    if wariant_wniosku is not None:
        raise NieprawidloweDaneError(
            f"Wariant wysokości dotyczy tylko zasiłku macierzyńskiego (311, 319), a kod {kod_swiadczenia} go nie ma.",
            kod="place.nieobecnosci",
        )
    if kod_swiadczenia == "327":
        return rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100, na_dzien)
    if kod_swiadczenia == "312":
        return rejestr_regul.wartosc(rejestr_regul.ZASILEK_OPIEKUNCZY_STOPA, na_dzien)
    if kod_swiadczenia == "314":
        return rejestr_regul.wartosc(rejestr_regul.ZASILEK_WYPADKOWY_STOPA, na_dzien)
    raise NieprawidloweDaneError(f"Kod świadczenia {kod_swiadczenia} nie ma stopy zasiłku.", kod="place.nieobecnosci")


def sprawdz_limit_opieki(dni_w_roku: dict[str, int], *, rok: int) -> None:
    """Art. 33 ust. 1-2: limity zasiłku opiekuńczego w roku kalendarzowym.

    `dni_w_roku` to dni zasiłkowe (art. 11 ust. 4-5) według rodzaju opieki, z zasiłkami wpisanymi
    w roku i z nowym zasiłkiem. Grupa A (pkt 1 i 2) ma 60 dni, B (pkt 2a i 2b) 30 dni, C (pkt 3) 14 dni.
    Łącznie 60 dni, a 30 dni, gdy nie ma grupy A.
    """
    dzien = date(rok, 1, 1)
    grupy: dict[str, int] = {}
    for rodzaj, dni in dni_w_roku.items():
        grupa = RODZAJE_OPIEKI[rodzaj]
        grupy[grupa] = grupy.get(grupa, 0) + dni
        limit = _liczba(_KLUCZ_LIMITU_GRUPY[grupa], dzien)
        if grupy[grupa] > limit:
            raise NieprawidloweDaneError(
                f"Zasiłek opiekuńczy przekracza limit grupy {grupa} z art. 33 ust. 1 ({limit} dni w roku): "
                f"wyszłoby {grupy[grupa]} dni.",
                kod="place.limit_opieki",
            )
    razem = sum(dni_w_roku.values())
    limit_razem = _liczba(
        rejestr_regul.ZASILEK_OPIEKA_LIMIT_LACZNY if "A" in grupy else rejestr_regul.ZASILEK_OPIEKA_LIMIT_BEZ_GRUPY_A,
        dzien,
    )
    if razem > limit_razem:
        raise NieprawidloweDaneError(
            f"Zasiłek opiekuńczy przekracza łączny limit roku z art. 33 ust. 2 ({limit_razem} dni): "
            f"wyszłoby {razem} dni.",
            kod="place.limit_opieki",
        )

KODY_ZASILKU_ZUS = ("311", "312", "313", "314", "319", "327")

#: Urlopy z art. 22 ust. 2 ustawy Prawo przedsiębiorców, po których przedsiębiorca zatrudniający
#: wyłącznie pracowników na takim urlopie może zawiesić działalność. Klucz wpisuje się w CLI i w oknie.
URLOPY_ART_22 = {
    "macierzynski": "urlop macierzyński",
    "na_warunkach_macierzynskiego": "urlop na warunkach urlopu macierzyńskiego",
    "uzupelniajacy_macierzynski": "uzupełniający urlop macierzyński",
    "wychowawczy": "urlop wychowawczy",
    "opiekunczy": "urlop opiekuńczy",
    "rodzicielski": "urlop rodzicielski, gdy pracownik nie łączy go z pracą u tego pracodawcy",
}

#: Warunek z art. 22 ust. 2 ustawy Prawo przedsiębiorców w jednym miejscu: pomoc CLI, odmowa, okno i strona
#: biorą tekst stąd. Rodzaj `rodzicielski` to oświadczenie, a zasiłek 319 z wymiarem pracy powyżej 0 blokuje.
WARUNEK_ART_22 = (
    "Przedsiębiorca zatrudniający wyłącznie pracowników na urlopie może zawiesić działalność, gdy żaden z nich "
    "nie łączy urlopu rodzicielskiego z pracą u tego pracodawcy. Dla każdego pracownika w okresie podaj numer "
    "umowy i rodzaj urlopu. Rodzaj „rodzicielski” to oświadczenie, że pracownik nie łączy go z pracą u tego "
    "pracodawcy; program zapisze je w dzienniku. Zasiłek 319 (urlop rodzicielski) z wymiarem pracy powyżej 0, "
    "obejmujący początek zawieszenia, blokuje zawieszenie."
)
