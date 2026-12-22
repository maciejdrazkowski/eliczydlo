"""Danina solidarnościowa za rok podatkowy: art. 30h ustawy o PIT, 4% nadwyżki
podstawy ponad 1 000 000 zł.

## Podstawa: suma dwóch składników (art. 30h ust. 2)

Podstawę tworzy suma dochodów z katalogu art. 30h ust. 2:

- z działalności: skala (`pit36_roczny`, art. 27 ust. 1) albo liniowo
  (`pit36l_roczny`, art. 30c). Forma działalności musi być jednolita przez
  cały rok, bo oba moduły nie rozdzielają roku na dwie formy;
- z umowy o pracę i innych źródeł skali: wpisy PIT-11, PIT-11A i PIT-40A
  z `podatki.pit37`. Każdy wpis wchodzi jako dochód minus składki społeczne
  z art. 26 ust. 1 pkt 2 (składki wpisuje płatnik w dokumencie).

Sumę zaokrągla się RAZ, do pełnych złotych (art. 63 § 1 ustawy Ordynacja
podatkowa). Porównuje się ją z progiem.

Składnik z PIT-11 jest zawsze skalą, więc forma działalności go nie zmienia.
Program nie rozdziela wpisów na źródła w podstawie: wszystkie idą do sumy.

## Zakres: odliczenia od dochodu (art. 30h ust. 2 pkt 1)

Składki społeczne z działalności (art. 26 ust. 1 pkt 2 i 2a) odlicza się w kwocie zapłaconej w roku,
wyliczonej z kartoteki ubezpieczeń (`podatki.skladki_spoleczne`). Przy zbiegu tytułów (działalność płaci
tylko zdrowotną) składek nie ma. Przy innym tytule ubezpieczenia bez zapisanej podstawy preferencyjnej program
odmawia; z podstawą liczy składki z tego tytułu z kartoteki. Składka zdrowotna z art. 30c
ust. 2 pkt 2 odlicza się od dochodu liniowego, do limitu rocznego z rejestru
reguł; to odliczenie robi `pit36l_roczny`. Od dochodu skali program jej nie
odlicza: art. 30c ust. 2 pkt 2 lit. a obejmuje tylko działalność opodatkowaną
liniowo.

## Zakres: straty (art. 9)

Za rok 2026 strata z art. 9 NIE pomniejsza podstawy daniny: art. 30h ust. 2 w
brzmieniu z Dz.U. 2026 poz. 592 wymienia tylko składki i kwoty z art. 30f
ust. 5. Program liczy więc podstawę PRZED odliczeniem straty
(`podstawa_przed_strata` w PIT-36 i PIT-36L). Od daniny za rok 2027 strata
pomniejsza podstawę (art. 30h ust. 2 pkt 1 lit. a w brzmieniu z Dz.U. 2026
poz. 1585, po raz pierwszy do daniny z terminem zapłaty 2.05.2028); wtedy strata
pomniejsza sumę dochodów skali (działalność i PIT-11), tak jak w PIT-36, a na
liniowym dochodu z działalności: kwotę już sprawdzoną przez
`straty.odliczone_w_roku`: wobec ksiąg, limitów i dochodu roku. Dochodu z kapitałów pieniężnych (art. 30b), z zagranicznej jednostki
kontrolowanej (art. 30f) i od daniny za rok 2027 z IP Box (art. 30ca ust. 3)
program nie prowadzi, więc są w obliczeniu nieobecne — patrz zastrzeżenia.

## Odmowy (kolejność, ta sama co w `pit36_roczny`/`pit36l_roczny`)

1. Moduł stawek dla roku (`podatki.brak_stawek_dla_roku`).
2. Kompletny rok (`kpir.rok_niekompletny`).
3. Jednolita forma działalności (`podatki.rok_o_formie_niejednolitej`).
4. Wpisy PIT-11 (`podatki.pit11_dochod_ujemny`,
   `podatki.brak_pit11_umowa_o_prace`): przy zbiegu tytułów w roku musi
   być PIT-11 z umowy o pracę, a strata w PIT-11 nie ma miejsca w podstawie.
5. Próg i stawka w `rejestr_regul` (`podatki.brak_reguly`).

Program nie zgaduje: brak danych to odmowa, nie zero.

## Składnik PIT-11 i PIT-36

Na skali podstawa to `pit36_roczny.podstawa_przed_strata` (2026) albo
`pit36_roczny.podstawa_opodatkowania` (od 2027), czyli suma z działalności i PIT-11 po
składkach społecznych (i stracie); część z działalności to ta podstawa minus PIT-11.
Na liniowym dochodem z działalności jest `pit36l_roczny.dochod_po_odliczeniu`, przed zaokrągleniem.
Dochód Z PRACY bierze się z `pit37.skladnik_skali`, tego samego miejsca, z
którego czyta `pit36_roczny.wylicz`. Danina nie ma własnej sumy PIT-11, więc
nie ma co zsumować dwa razy. Test `test_pit36_roczny_nie_liczy_pracy_podwojnie`
pilnuje, że PIT-36 dodaje PIT-11 dokładnie raz.

Moduł czyta tylko: `kpir.zamkniecie_roku`, `podatki.pit36_roczny`,
`podatki.pit36l_roczny`, `podatki.pit37`, `podatki.rejestr_regul`,
`podatki.stawki`. Niczego nie księguje.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import pit36_roczny, pit36l_roczny, pit37, rejestr_regul, stawki

_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")

__all__ = ["PodatkiError", "DaninaSolidarnosciowa", "wylicz", "formatuj_wydruk"]


@dataclass(frozen=True)
class DaninaSolidarnosciowa:
    rok: int
    #: Forma opodatkowania DZIAŁALNOŚCI roku: 'skala' albo 'liniowy'.
    forma: str
    #: Część podstawy z działalności PRZED zaokrągleniem: na skali podstawa PIT-36
    #: (po składkach społecznych i, od 2027, po stracie) minus PIT-11, więc może być
    #: ujemna, gdy składki przewyższają działalność. Na liniowym `dochod_po_odliczeniu`
    #: z PIT-36L (po składce zdrowotnej), od 2027 pomniejszony o stratę, nie poniżej zera.
    podstawa_dzialalnosci: Decimal
    #: Suma (dochód minus składki społeczne) wpisów PIT-11, PIT-11A i PIT-40A
    #: za rok. Grosze, bez zaokrąglania.
    podstawa_pit11: Decimal
    #: Suma obu składników zaokrąglona RAZ do pełnych złotych. Ją porównuje
    #: się z progiem. Za rok 2026 przed odliczeniem straty, od 2027 po.
    podstawa_zrodlowa: Decimal
    prog: Decimal
    stawka: Decimal
    #: `max(podstawa_zrodlowa - prog, 0)`. Zero, gdy podstawa nie przekracza
    #: progu: NORMALNY wynik dla jednoosobowej działalności bez umowy.
    nadwyzka: Decimal
    danina_nalezna: Decimal
    #: Składki społeczne z działalności ZAPŁACONE w roku, już odjęte w `podstawa_dzialalnosci` (art. 26 ust. 1
    #: pkt 2 lit. a): `odliczenie_skladek_spolecznych` z PIT-36 albo PIT-36L. Pokazuje się w tabeli wydruku.
    skladki_spoleczne_odliczone: Decimal = Decimal("0")
    #: Strata z lat ubiegłych odjęta od daniny (art. 30h ust. 2 pkt 1 lit. a, od 2027). Zero za 2026.
    strata_odliczona: Decimal = Decimal("0")

    @property
    def czy_nalezna(self) -> bool:
        """Prawda tylko przy kwocie > 0. Stan „nie należy się" jest wynikiem,
        nie brakiem, więc nie jest mylony z błędem wyliczenia."""
        return self.danina_nalezna > 0


#: Pierwszy rok, od którego strata z art. 9 pomniejsza podstawę daniny: Dz.U. 2026
#: poz. 1585, art. 1 pkt 14 lit. a (nowe brzmienie art. 30h ust. 2 z pkt 1 lit. a) w
#: zw. z art. 4 ust. 1 pkt 4 — stosuje się po raz pierwszy do daniny z terminem zapłaty
#: 2 maja 2028 r., czyli do daniny za 2027. Za rok 2026 strata nie pomniejsza podstawy.
ROK_PIERWSZEJ_DANINY_ZE_STRATA = 2027


def wylicz(
    conn: sqlite3.Connection,
    rok: int,
    *,
    od_dzialalnosci: date | None = None,
    data_zakonczenia: date | None = None,
) -> DaninaSolidarnosciowa:
    """Liczy daninę solidarnościową za `rok`. Kolejność odmów w docstringu
    modułu, sekcja „Odmowy”."""
    stawki.pobierz_modul_stawek(rok)
    kpir_zamkniecie_roku.waliduj_kompletnosc_roku(conn, rok)

    formy = pit36_roczny.formy_wystepujace_w_roku(conn, rok, od_dzialalnosci=od_dzialalnosci)
    pit: pit36_roczny.DaneRoczneP36 | pit36l_roczny.DaneRoczneP36L
    podstawa_skali: Decimal | None = None
    if formy == {"skala"}:
        forma = "skala"
        pit = pit36_roczny.wylicz(
            conn, rok, od_dzialalnosci=od_dzialalnosci, data_zakonczenia=data_zakonczenia
        )
        # Skala: składki i strata odejmują się od SUMY z działalności i PIT-11, więc podstawę
        # daje PIT-36 w całości (art. 30h ust. 2 pkt 1 w zw. z art. 9 ust. 1a ustawy o PIT).
        # Za 2026 strata nie pomniejsza podstawy daniny, więc bierze się podstawę przed stratą.
        podstawa_skali = (
            pit.podstawa_przed_strata if rok < ROK_PIERWSZEJ_DANINY_ZE_STRATA else pit.podstawa_opodatkowania
        )
        podstawa_dzialalnosci = pit.dochod_dzialalnosci  # nadpisywane niżej, od podstawy skali minus PIT-11
    elif formy == {"liniowy"}:
        forma = "liniowy"
        pit = pit36l_roczny.wylicz(
            conn, rok, od_dzialalnosci=od_dzialalnosci, data_zakonczenia=data_zakonczenia
        )
        podstawa_dzialalnosci = pit.dochod_po_odliczeniu
    else:
        raise PodatkiError(
            f"Rok {rok} obejmuje formę/formy działalności {sorted(formy)!r}. Danina "
            "sumuje dochód z działalności z dochodem z PIT-11, a dochód z działalności "
            "w roku o dwóch formach nie jest jeszcze rozdzielany (to samo ograniczenie "
            "co `pit36_roczny`/`pit36l_roczny`/`skladka_roczna`).",
            kod="podatki.rok_o_formie_niejednolitej",
        )
    # Składnik z PIT-11 (ten sam, z którego czyta PIT-36 skali). Odmowy o stracie
    # i o brakującym PIT-11 przy zbiegu tytułów rozstrzyga `pit37.skladnik_skali`.
    podstawa_pit11 = pit37.skladnik_skali(conn, rok).podstawa

    # Strata z lat ubiegłych pomniejsza podstawę dopiero od daniny za 2027
    # (art. 30h ust. 2 pkt 1 lit. a w brzmieniu z Dz.U. 2026 poz. 1585); za 2026
    # podstawa jest przed odliczeniem straty, nawet gdy PIT ją odliczył. Kwota
    # jest sprawdzona przez `straty.odliczone_w_roku` wobec ksiąg, limitów i
    # dochodu roku. Na liniowym odejmuje się ją od działalności, bo tam składka
    # zdrowotna idzie przed stratą; odjęcie obniża się do zera (nie poniżej zera).
    if podstawa_skali is None:
        if rok >= ROK_PIERWSZEJ_DANINY_ZE_STRATA:
            podstawa_dzialalnosci = max(podstawa_dzialalnosci - pit.strata_odliczona, Decimal("0"))
    # Dzień odczytu progu i stawki: 1 grudnia `rok`, ten sam co w
    # `pit36_roczny`/`pit36l_roczny`, żeby nie mieszać dwóch wersji przepisów.
    dzien_odczytu_progow = date(rok, 12, 1)
    prog = rejestr_regul.wartosc(rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_PROG, dzien_odczytu_progow)
    stawka_daniny = rejestr_regul.wartosc(
        rejestr_regul.PIT_DANINA_SOLIDARNOSCIOWA_STAWKA, dzien_odczytu_progow
    )

    if podstawa_skali is not None:
        # Podstawa skali już zaokrąglona raz do pełnych złotych w PIT-36. Część z działalności to
        # różnica tej podstawy i PIT-11: ujemna, gdy składki przewyższają dochód z działalności.
        podstawa_zrodlowa = podstawa_skali
        podstawa_dzialalnosci = podstawa_skali - podstawa_pit11
    else:
        # Jedno zaokrąglenie sumy do pełnych złotych (art. 63 § 1 Ordynacji).
        # Zaokrąglanie składników osobno dałoby inny wynik przy groszach z PIT-11.
        podstawa_zrodlowa = (podstawa_dzialalnosci + podstawa_pit11).quantize(
            _ZLOTY, rounding=ROUND_HALF_UP
        )
    nadwyzka = max(podstawa_zrodlowa - prog, Decimal("0"))
    # Kwota daniny też do pełnych złotych: art. 63 § 1 Ordynacji podatkowej stosowany
    # do daniny odpowiednio przez art. 30i ust. 1 ustawy o PIT („kwoty podatków”). Liczba
    # w DSF-1 i wpłacie to pełne złote, więc grosze z 4% nie wychodzą poza program.
    danina_nalezna = (nadwyzka * stawka_daniny).quantize(_ZLOTY, rounding=ROUND_HALF_UP)

    return DaninaSolidarnosciowa(
        rok=rok,
        forma=forma,
        podstawa_dzialalnosci=podstawa_dzialalnosci,
        podstawa_pit11=podstawa_pit11,
        podstawa_zrodlowa=podstawa_zrodlowa,
        prog=prog,
        stawka=stawka_daniny,
        nadwyzka=nadwyzka,
        danina_nalezna=danina_nalezna,
        skladki_spoleczne_odliczone=pit.odliczenie_skladek_spolecznych,
        strata_odliczona=(
            pit.strata_odliczona if rok >= ROK_PIERWSZEJ_DANINY_ZE_STRATA else Decimal("0")
        ),
    )


def _grosze(kwota: Decimal) -> str:
    return str(kwota.quantize(_GROSZ))


def rozstrzygniecie(dane: DaninaSolidarnosciowa) -> str:
    """Jedno zdanie wyniku, to samo w wydruku, oknie i na stronie. Stan „nie
    należy się” jest wynikiem, nie brakiem, więc mówi wprost, czego dotyczy."""
    if dane.czy_nalezna:
        return f"Danina należna: {dane.danina_nalezna} zł."
    if dane.nadwyzka > 0:
        return (
            f"Danina wynosi 0 zł: podstawa przekracza próg o {dane.nadwyzka} zł, "
            "ale 4% tej nadwyżki po zaokrągleniu do pełnych złotych (art. 63 § 1 Ordynacji) daje 0 zł."
        )
    return "Danina się nie należy: podstawa nie przekracza progu."


def zastrzezenia(dane: DaninaSolidarnosciowa) -> tuple[str, ...]:
    """Czego liczba daniny NIE obejmuje. Ta sama lista na wydruku, w oknie i na
    stronie: to zastrzeżenie dotyczy też wyniku „nie należy się”, bo dochody
    spoza programu mogą przesunąć podstawę ponad próg."""
    if dane.rok >= ROK_PIERWSZEJ_DANINY_ZE_STRATA:
        strata_punkt = (
            "Straty z art. 9 odliczone w roku pomniejszają podstawę daniny (art. 30h "
            "ust. 2 pkt 1 lit. a w brzmieniu z Dz.U. 2026 poz. 1585). Program odlicza "
            "je z ewidencji strat tak samo jak PIT-36 albo PIT-36L."
        )
    else:
        strata_punkt = (
            f"Straty z art. 9 za rok {dane.rok} NIE pomniejszają podstawy daniny "
            "(art. 30h ust. 2 w brzmieniu z Dz.U. 2026 poz. 592 ich nie wymienia). "
            "Podstawa jest więc PRZED odliczeniem straty, nawet gdy PIT-36 albo "
            "PIT-36L odlicza stratę z lat ubiegłych."
        )
    if dane.forma == "liniowy":
        wspolne = (
            "Wspólne rozliczenie z małżonkiem (art. 6 ust. 2) i samotne wychowywanie dziecka "
            "(art. 6 ust. 4c–4d) nie mają zastosowania do przychodów opodatkowanych liniowo: "
            "art. 6 ust. 8 pkt 1 lit. a wyłącza te sposoby, gdy któryś z małżonków, rodzic albo "
            "dziecko stosuje art. 30c. Program ich nie oblicza."
        )
    else:
        wspolne = (
            "Wspólne rozliczenie z małżonkiem (art. 6 ust. 2) i samotne wychowywanie dziecka "
            "(art. 6 ust. 4c–4d) to sposoby obliczenia podatku skalą. Art. 30h ust. 2 nie odsyła "
            "do art. 6, a program liczy daninę od dochodów jednej osoby i nie wie, czy taki "
            "przypadek zachodzi. Przy takim rozliczeniu sprawdź kwotę daniny ręcznie."
        )
    pozycje: list[str] = [
        "Dochód z kapitałów pieniężnych (art. 30b), z zagranicznej jednostki "
        "kontrolowanej (art. 30f) i, od daniny za rok 2027, z IP Box (art. 30ca ust. 3). "
        "Program nie prowadzi ewidencji tych dochodów. Kwota jest przez to ZANIŻONA, "
        "jeżeli podatnik takie dochody miał.",
        "Dochody z zagranicy łączone z krajowymi z odliczeniem podatku zapłaconego za granicą "
        "(art. 27 ust. 9 i 9a) wchodzą do podstawy daniny (art. 30h ust. 2). Program ich nie "
        "prowadzi, więc kwota jest zaniżona, jeżeli takie dochody były.",
        strata_punkt,
        "Składki społeczne z działalności (art. 26 ust. 1 pkt 2 i 2a) są odliczone tylko w kwocie "
        "zapłaconej w roku, wyliczonej z kartoteki ubezpieczeń (wiersz „Składki społeczne z działalności "
        "odliczone w roku” w tabeli). Składki niezapłacone nie są odliczone. Przy zbiegu tytułów z umową "
        "o pracę, gdy działalność płaci tylko zdrowotną, składek nie ma. Przy innym tytule "
        "ubezpieczenia bez zapisanej podstawy preferencyjnej program odmawia obliczenia i nie podaje kwoty; "
        "z podstawą liczy składki z tego tytułu z kartoteki.",
        wspolne,
        "Wpisy PIT-40A (roczne obliczenie podatku organu rentowego), PIT-11A i PIT-11 wchodzą do "
        "sumy każdy osobno, także od tego samego płatnika. Program odmawia drugiego wpisu o tym "
        "samym rodzaju, płatniku i źródle, ale nie sprawdza, czy ten sam przychód nie jest w dwóch "
        "dokumentach o innym rodzaju lub źródle, ani warunku z art. 30h ust. 3 pkt 1 (dochody z "
        "rocznego obliczenia podatku liczą się, gdy podatek z niego wynikający jest należny). "
        "Przed złożeniem zeznania porównaj wpisy z dokumentami płatnika.",
    ]
    return tuple(pozycje)


def formatuj_wydruk(dane: DaninaSolidarnosciowa) -> str:
    """Wydruk czytelny dla człowieka. Dane do PRZEPISANIA do deklaracji
    DSF-1 w e-Deklaracje/e-US. Program NIE wysyła deklaracji samodzielnie."""
    forma_nazwa = "skala podatkowa" if dane.forma == "skala" else "podatek liniowy"
    suma = dane.podstawa_dzialalnosci + dane.podstawa_pit11
    pit36 = "PIT-36" if dane.forma == "skala" else "PIT-36L"

    if dane.czy_nalezna:
        werdykt = (
            f"## Danina solidarnościowa NALEŻNA za rok {dane.rok}: "
            f"**{dane.danina_nalezna} zł**\n\n"
            f"Podstawa {dane.podstawa_zrodlowa} zł przekracza próg {dane.prog} zł "
            f"o {dane.nadwyzka} zł (dochód z działalności i z PIT-11, łącznie); "
            f"{dane.danina_nalezna} zł = {dane.nadwyzka} zł × {dane.stawka * 100}%, "
            "zaokrąglone do pełnych złotych (art. 63 § 1 Ordynacji podatkowej)."
        )
    else:
        if dane.nadwyzka > 0:
            opis = (
                f"Podstawa obliczenia daniny ({dane.podstawa_zrodlowa} zł) PRZEKRACZA próg "
                f"{dane.prog} zł o {dane.nadwyzka} zł, ale 4% tej nadwyżki po zaokrągleniu "
                "do pełnych złotych (art. 63 § 1 Ordynacji podatkowej) daje 0 zł."
            )
        else:
            opis = (
                f"Podstawa obliczenia daniny ({dane.podstawa_zrodlowa} zł) NIE PRZEKRACZA "
                f"progu {dane.prog} zł (art. 30h ust. 2 ustawy o PIT), więc nadwyżka wynosi "
                "0 zł i danina wynosi 0 zł."
            )
        werdykt = (
            f"## Danina solidarnościowa NIE JEST należna za rok {dane.rok}\n\n"
            f"{opis} Podstawa to dochód z działalności "
            "i z umowy o pracę (PIT-11), obie części w tabeli niżej."
        )

    zastrzezenia_tekst = "\n".join(f"- {punkt}" for punkt in zastrzezenia(dane))
    # Strata z art. 9 pomniejsza podstawę daniny dopiero od daniny za 2027 (patrz `zastrzezenia`).
    wiersz_straty = (
        f"\n| Strata z lat ubiegłych odliczona od podstawy (art. 30h ust. 2 pkt 1 lit. a) | {_grosze(dane.strata_odliczona)} zł |"
        if dane.rok >= ROK_PIERWSZEJ_DANINY_ZE_STRATA
        else ""
    )
    skladka_liniowy = (
        "\nNa liniowym odlicza się składkę zdrowotną do limitu rocznego (art. 30c ust. 2 pkt 2). "
        "Składka zdrowotna na skali: program jej nie odlicza od podstawy daniny, bo art. 30c "
        "ust. 2 pkt 2 lit. a obejmuje składkę tylko z działalności opodatkowaną liniowo.\n"
    )

    return f"""# Danina solidarnościowa za rok {dane.rok} (art. 30h ustawy o PIT)

Dokument roboczy wygenerowany programem. Program NIE wysyła deklaracji
DSF-1 do urzędu. Poniższe dane służą do ręcznego przepisania.

{werdykt}

## Ustalenie podstawy

| Pozycja | Kwota |
|---|---|
| Forma opodatkowania działalności | {forma_nazwa} |
| Składki społeczne z działalności odliczone w roku (art. 26 ust. 1 pkt 2 lit. a, zapłacone) | {_grosze(dane.skladki_spoleczne_odliczone)} zł |
| Dochód z działalności przed zaokrągleniem, część podstawy ({pit36}, po składkach społecznych) | {_grosze(dane.podstawa_dzialalnosci)} zł |{wiersz_straty}
| Dochód z PIT-11 po odliczeniu składek społecznych (art. 26 ust. 1 pkt 2) | {_grosze(dane.podstawa_pit11)} zł |
| Suma przed zaokrągleniem | {_grosze(suma)} zł |
| Podstawa obliczenia (suma zaokrąglona do pełnych złotych, art. 63 § 1 Ordynacji) | {dane.podstawa_zrodlowa} zł |
| Próg (art. 30h ust. 2) | {dane.prog} zł |
| Nadwyżka ponad próg | {dane.nadwyzka} zł |
| Stawka (art. 30h ust. 1) | {dane.stawka * 100}% |
| **Danina należna (do pełnych złotych)** | **{dane.danina_nalezna} zł** |

## Zastrzeżenia: czego ta liczba NIE obejmuje

{zastrzezenia_tekst}
{skladka_liniowy}
Rok musi mieć JEDNOLITĄ formę opodatkowania działalności przez cały okres.
Składnik z PIT-11 jest zawsze skalą i nie zmienia tego warunku.
"""
