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
  (kody 311, 312, 313, 319, 327); miesiąc w rozumieniu okresów miesięcznych to 30 dni;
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

Nieobsługiwane w tym module, więc odmowa z nazwanym powodem: podstawa z art. 37 (niezdolność przed
pełnym miesiącem ubezpieczenia) oraz z art. 36 ust. 2 (niezdolność przed pełnymi 12 miesiącami).
Uzupełnienie z art. 37 ust. 2 wpisuje płatnik, program go nie wylicza. Przypadków, których program nie liczy, usługa nie wpisuje: odmawia z nazwanym przepisem, zanim
powstanie kwota (`PRZYPADKI_ART_31`, kod 329 w `KODY_POZA_ZAKRESEM`). Dotyczy to 70 % za część urlopu rodzicielskiego zastrzeżoną dla
drugiego rodzica i za nieużyty urlop w pierwszym roku (art. 31 ust. 3f-3g), zasiłku ojca przy matce
nieobjętej ubezpieczeniem (ust. 3h), jednorazowego wyrównania do 100 % (ust. 4) i zmniejszenia przy
łączeniu urlopu z pracą (ust. 4a). Podwyższenie do świadczenia rodzicielskiego (art. 31 ust. 3a i 3c) program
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

GROSZ = Decimal("0.01")

#: art. 36 ust. 1: 12 miesięcy kalendarzowych poprzedzających miesiąc niezdolności.
MIESIECY_PODSTAWY = 12
#: art. 11 ust. 5 i art. 36 ust. 3: miesiąc zasiłkowy to 30 dni, dzień to 1/30 podstawy.
DNI_W_MIESIACU_ZASILKOWYM = 30
#: art. 11 ust. 4: dni w miesiącu kalendarzowym, za które przysługuje zasiłek z ubezpieczenia chorobowego.
DNI_W_MIESIACU_KALENDARZOWYM = 31
#: art. 11 ust. 1: podstawowa stopa zasiłku chorobowego.
STOPA_ZASILKU_PODSTAWOWA = Decimal("0.80")
#: art. 11 ust. 2: zasiłek chorobowy w przypadkach wymienionych w tym ustępie wynosi 100 % podstawy.
STOPA_ZASILKU_100 = Decimal("1.00")
#: Przyczyny z art. 11 ust. 2 (kod 313). `brak` to zasiłek 80 %, pozostałe 100 %. Brak wpisu to odmowa.
PRZYCZYNY_ART_11_2: dict[str, str] = {
    "brak": "żadna z przyczyn z art. 11 ust. 2: zasiłek 80 %",
    "ciaza": "art. 11 ust. 2 pkt 1: niezdolność przypada w okresie ciąży",
    "dawca": "art. 11 ust. 2 pkt 2: badania kandydata na dawcę albo pobranie komórek, tkanek i narządów",
    "wypadek_w_drodze": "art. 11 ust. 2 pkt 3: wypadek w drodze do pracy lub z pracy",
}
#: art. 3 pkt 4 i art. 45 ust. 1: odliczenie 13,71 % od przychodu niepracownika i od minimum.
ODLICZENIE_NA_ZASILEK = Decimal("0.1371")
#: art. 61 ust. 1 pkt 1: płatnik wypłaca zasiłki, gdy zgłasza powyżej 20 ubezpieczonych.
PROG_LICZBY_UBEZPIECZONYCH = 20
#: Stopa zasiłku wypadkowego (314): 100 % podstawy (art. 9 ust. 1 ustawy wypadkowej, t.j.
#: Dz.U. 2025 poz. 1644, s. 10). Podstawa jak przy chorobowym (art. 9 ust. 3 pkt 1 tej ustawy).
STOPA_ZASILKU_WYPADKOWEGO = Decimal("1.00")
#: Stopa wynagrodzenia płatnika od zasiłku chorobowego (DRA V.02): § 1 rozporządzenia MPiPS z
#: 14.12.1998 (Dz.U. 1998 nr 153 poz. 1005), 0,1 % kwoty prawidłowo wypłaconych świadczeń.
STOPA_WYNAGRODZENIA_PLATNIKA = Decimal("0.001")
#: Art. 31 ust. 1: zasiłek macierzyński za urlop macierzyński, uzupełniający i ojcowski (311, 327).
STOPA_MACIERZYNSKI_100 = Decimal("1.00")
#: Art. 31 ust. 2: zasiłek macierzyński za urlop rodzicielski (319).
STOPA_RODZICIELSKI_70 = Decimal("0.70")
#: Art. 31 ust. 3: wniosek z art. 30a, 81,5 % za urlop macierzyński i rodzicielski (311 i 319).
STOPA_WNIOSEK_ART_30A = Decimal("0.815")
#: Art. 35 ust. 1: miesięczny zasiłek opiekuńczy wynosi 80 % podstawy (312).
STOPA_OPIEKUNCZEGO = Decimal("0.80")

#: Kody RSA z ubezpieczenia chorobowego (załącznik nr 24, Dz.U. 2026 poz. 518, część XI): DRA V.01 i V.02.
KODY_Z_UBEZPIECZENIA_CHOROBOWEGO = ("311", "312", "313", "319", "327")
#: Warianty wysokości zasiłku macierzyńskiego: `standard` (art. 31 ust. 1 i 2) albo `art_30a` (ust. 3).
WARIANTY_MACIERZYNSKIE = ("standard", "art_30a")
#: Przypadki art. 31, których program nie liczy (311, 319, 327). Zgłoszony przypadek to odmowa.
PRZYPADKI_ART_31: dict[str, str] = {
    "3f": "art. 31 ust. 3f: 70 % za część urlopu rodzicielskiego zastrzeżoną dla drugiego rodzica",
    "3g": "art. 31 ust. 3g: 70 % za nieużyty urlop rodzicielski w pierwszym roku życia dziecka",
    "3h": "art. 31 ust. 3h: zasiłek ojca, gdy matka nie jest objęta ubezpieczeniem chorobowym",
    "4": "art. 31 ust. 4: jednorazowe wyrównanie zasiłku macierzyńskiego do 100 % na wniosek",
    "4a": "art. 31 ust. 4a: zmniejszenie zasiłku przy łączeniu urlopu rodzicielskiego z pracą",
}
#: Kody RSA spoza zakresu programu, z nazwanym przepisem odmowy (kod 329: art. 31 ust. 3a-3c).
KODY_POZA_ZAKRESEM: dict[str, str] = {
    "329": "osobna wypłata podwyższenia do świadczenia rodzicielskiego po zasiłku (art. 31 ust. 3a-3c ustawy zasiłkowej); program wlicza podwyższenie w kwotę zasiłku",
}

#: Rodzaj opieki (312, art. 32 ust. 1 ustawy zasiłkowej) i grupa limitu art. 33 ust. 1: `A` to
#: pkt 1 i 2 (60 dni), `B` to pkt 2a i 2b (30 dni), `C` to pkt 3 (14 dni).
RODZAJE_OPIEKI: dict[str, tuple[str, int]] = {
    "dziecko_do_8": ("A", 60),
    "chore_dziecko_do_14": ("A", 60),
    # Limit grupy B (pkt 2a i 2b) to 30 dni w roku kalendarzowym (art. 33 ust. 1 pkt 1a). Grupa A (pkt 1 i 2)
    # ma 60 dni (art. 33 ust. 1 pkt 1), grupa C 14 dni (pkt 2), a łącznie najwyżej 60 dni, a 30 bez grupy A (ust. 2).
    # Pkt 2a: chore dziecko z orzeczeniem; wyjątek z art. 34 zdanie drugie dotyczy go przy wieku do 2 lat ("chorym dzieckiem").
    # Pkt 2b: dziecko z orzeczeniem bez słowa o chorobie; wyjątek z art. 34 go nie obejmuje.
    "dziecko_niepelnosprawne_2a": ("B", 30),
    "dziecko_niepelnosprawne_2b": ("B", 30),
    "inny_czlonek": ("C", 14),
}
#: Art. 33 ust. 2: łącznie 60 dni w roku, a 30, gdy opieka dotyczy tylko grup B i C.
LIMIT_OPIEKI_LACZNIE = 60
LIMIT_OPIEKI_BEZ_GRUPY_A = 30


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(GROSZ, rounding=ROUND_HALF_UP)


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


def podstawa_wymiaru(
    miesiace: Sequence[MiesiacPodstawy],
    *,
    minimalne_wynagrodzenie: Decimal,
    pelny_wymiar: bool,
) -> Decimal:
    """Podstawa wymiaru zasiłku chorobowego pracownika (art. 36 ust. 1, art. 38 ust. 1-3, art. 45 ust. 1).

    `miesiace` to po jednym wpisie za każdy z 12 poprzedzających miesięcy. Miesiąc, w którym pracownik
    przepracował mniej niż połowę czasu pracy, wypada ze średniej (art. 38 ust. 2 pkt 1). Gdy takich miesięcy nie
    ma, do średniej wchodzą miesiące z odpowiedzią „tak” po uzupełnieniu (pkt 2). Gdy wszystkie 12 są „nie”,
    wchodzą wszystkie po uzupełnieniu (ust. 3). Brak odpowiedzi albo kwoty uzupełnienia, tam gdzie są potrzebne, to odmowa.
    """
    if len(miesiace) != MIESIECY_PODSTAWY:
        raise NieprawidloweDaneError(
            f"Podstawa wymaga {MIESIECY_PODSTAWY} pełnych miesięcy wynagrodzenia z zatwierdzonych list, "
            f"a jest {len(miesiace)}."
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
    dolna = _grosz(minimalne_wynagrodzenie * (Decimal("1") - ODLICZENIE_NA_ZASILEK))
    return max(srednia, dolna)


def maks_dni_w_miesiacu(kod_swiadczenia: str) -> int:
    """Najwięcej dni zasiłkowych w miesiącu kalendarzowym: 31 dla zasiłków z ubezpieczenia chorobowego
    (art. 11 ust. 4), a dla wypadkowego 314 zostaje 30 dni."""
    if kod_swiadczenia in KODY_Z_UBEZPIECZENIA_CHOROBOWEGO:
        return DNI_W_MIESIACU_KALENDARZOWYM
    return DNI_W_MIESIACU_ZASILKOWYM


def liczba_dni_zasilkowych(okres_od: date, okres_do: date, *, maks_dni: int) -> int:
    """Dni zasiłkowe okresu zawartego w jednym miesiącu (art. 11 ust. 4 i 5).

    Liczy się każdy dzień niezdolności, także wolny od pracy. Wynik jest najwyżej `maks_dni`, czyli
    `maks_dni_w_miesiacu` dla kodu zasiłku.
    """
    if okres_do < okres_od:
        raise NieprawidloweDaneError("Koniec zasiłku jest przed jego początkiem.", kod="place.okres")
    return min((okres_do - okres_od).days + 1, maks_dni)


def kwota_zasilku(podstawa: Decimal, dni: int, stopa: Decimal) -> Decimal:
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
    return _grosz(podstawa * dni * stopa / DNI_W_MIESIACU_ZASILKOWYM)


def stopa_wynagrodzenia_chorobowego(przyczyna: str | None) -> Decimal:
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
    return STOPA_ZASILKU_PODSTAWOWA if przyczyna == "brak" else STOPA_ZASILKU_100


def limit_dni_chorobowego(data_urodzenia: date, rok: int, *, zwykly: int, po_50: int) -> int:
    """Art. 92 § 1 pkt 1 i § 5 Kodeksu pracy: limit dni wynagrodzenia za czas choroby w roku kalendarzowym.

    `zwykly` (33) i `po_50` (14) to wartości z rejestru reguł. Pracownik, który ukończył 50 lat w roku
    `data_urodzenia.year + 50`, ma limit 14 dni dopiero w latach po tym roku (§ 5), więc w roku ukończenia
    obowiązuje jeszcze limit zwykły."""
    if rok > data_urodzenia.year + 50:
        return po_50
    return zwykly


def wynagrodzenie_platnika_od_zasilkow(kwota_zasilkow: Decimal) -> Decimal:
    """DRA V.02: wynagrodzenie płatnika od kwoty zasiłków chorobowych (313), do których płatnik
    dopisał wynagrodzenie. § 1 rozporządzenia z 14.12.1998 (Dz.U. 1998 nr 153 poz. 1005): 0,1 %
    kwoty prawidłowo wypłaconych świadczeń. Zaokrąglenie do grosza jak wszystkie kwoty DRA
    (połówka w górę). Bez zasiłków V.02 wynosi 0,00.
    """
    if kwota_zasilkow < 0:
        raise NieprawidloweDaneError("Kwota zasiłków nie może być ujemna.", kod="place.zasilek")
    return _grosz(kwota_zasilkow * STOPA_WYNAGRODZENIA_PLATNIKA)


#: Art. 31 ust. 1-3 i ust. 3a-3c: zasiłek macierzyński, do którego stosuje się podwyższenie do świadczenia rodzicielskiego.
KODY_ZASILKU_MACIERZYNSKIEGO = ("311", "319", "327")
#: Art. 30a ust. 1 ustawy zasiłkowej: wniosek z art. 30a składa się niepóźniej niż 21 dni po porodzie.
TERMIN_WNIOSKU_30A_DNI = 21


def termin_wniosku_30a(data_porodu: date) -> date:
    """Ostatni dzień, w którym wniosek z art. 30a ust. 1 jest jeszcze w terminie: dzień porodu plus 21 dni."""
    return data_porodu + timedelta(days=TERMIN_WNIOSKU_30A_DNI)


def podwyzszenie_do_swiadczenia_rodzicielskiego(kwota_miesieczna: Decimal, swiadczenie: Decimal, dni: int) -> Decimal:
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
    return _grosz(brak * dni / DNI_W_MIESIACU_ZASILKOWYM)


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


def platnik_wyplaca_zasilki(liczba_ubezpieczonych: int) -> bool:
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
    return liczba_ubezpieczonych > PROG_LICZBY_UBEZPIECZONYCH


def stopa_zasilku(
    kod_swiadczenia: str, wariant_wniosku: str | None, przyczyna_100: str | None = None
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
        return STOPA_ZASILKU_PODSTAWOWA if przyczyna_100 == "brak" else STOPA_ZASILKU_100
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
            return STOPA_WNIOSEK_ART_30A
        return STOPA_MACIERZYNSKI_100 if kod_swiadczenia == "311" else STOPA_RODZICIELSKI_70
    if wariant_wniosku is not None:
        raise NieprawidloweDaneError(
            f"Wariant wysokości dotyczy tylko zasiłku macierzyńskiego (311, 319), a kod {kod_swiadczenia} go nie ma.",
            kod="place.nieobecnosci",
        )
    if kod_swiadczenia == "327":
        return STOPA_MACIERZYNSKI_100
    if kod_swiadczenia == "312":
        return STOPA_OPIEKUNCZEGO
    if kod_swiadczenia == "314":
        return STOPA_ZASILKU_WYPADKOWEGO
    raise NieprawidloweDaneError(f"Kod świadczenia {kod_swiadczenia} nie ma stopy zasiłku.", kod="place.nieobecnosci")


def sprawdz_limit_opieki(dni_w_roku: dict[str, int]) -> None:
    """Art. 33 ust. 1-2: limity zasiłku opiekuńczego w roku kalendarzowym.

    `dni_w_roku` to dni zasiłkowe (art. 11 ust. 4-5) według rodzaju opieki, z zasiłkami wpisanymi
    w roku i z nowym zasiłkiem. Grupa A (pkt 1 i 2) ma 60 dni, B (pkt 2a i 2b) 30 dni, C (pkt 3) 14 dni.
    Łącznie 60 dni, a 30 dni, gdy nie ma grupy A.
    """
    grupy: dict[str, int] = {}
    for rodzaj, dni in dni_w_roku.items():
        grupa, limit = RODZAJE_OPIEKI[rodzaj]
        grupy[grupa] = grupy.get(grupa, 0) + dni
        if grupy[grupa] > limit:
            raise NieprawidloweDaneError(
                f"Zasiłek opiekuńczy przekracza limit grupy {grupa} z art. 33 ust. 1 ({limit} dni w roku): "
                f"wyszłoby {grupy[grupa]} dni.",
                kod="place.limit_opieki",
            )
    razem = sum(dni_w_roku.values())
    limit_razem = LIMIT_OPIEKI_LACZNIE if "A" in grupy else LIMIT_OPIEKI_BEZ_GRUPY_A
    if razem > limit_razem:
        raise NieprawidloweDaneError(
            f"Zasiłek opiekuńczy przekracza łączny limit roku z art. 33 ust. 2 ({limit_razem} dni): "
            f"wyszłoby {razem} dni.",
            kod="place.limit_opieki",
        )
