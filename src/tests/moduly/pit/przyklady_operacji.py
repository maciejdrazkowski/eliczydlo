"""Przykłady operacji PIT dla wspólnego testu wejść: zapis odpowiedzi o rozliczeniu kosztów w KPiR.

Zapis nie odmawia w firmie na KPiR, bo dostępność tej operacji wymaga tej księgi. Przykłady wpisują dwie odpowiedzi
za rok 2026, a wynik to rok zapisu. Sprawdzenie odpowiedzi i zastępowania zapisu jest w `test_usluga_koszt.py`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit import usluga_odliczenia
from eliczydlo.moduly.pit.dane_odliczenia import ListaOdliczen, WynikOdliczenia
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis odpowiedzi tworzy wpis sam, więc przykład nie przygotowuje stanu."""


def _ikze_2026(k: Kontekst) -> None:
    # Pierwszy wpis tabeli dostaje numer 1, na nim działają przykłady cofnięcia.
    usluga_odliczenia.dodaj_ikze(k, date(2026, 3, 1), Decimal("1000"), None)


def _internet_2026(k: Kontekst) -> None:
    usluga_odliczenia.dodaj_internet(k, 2026, Decimal("500"), 2026, None)


def _bez_configu(klucz: str, teksty: tuple[tuple[str, str], ...]) -> PrzykladOperacji:
    """Config firmy nie istnieje. Program sprawdza go przed polami, więc odmowa idzie na każdym wejściu tym samym kodem."""
    return PrzykladOperacji(
        klucz=klucz,
        opis="Config firmy nie istnieje, więc operacja odmawia przed wykonaniem.",
        przygotuj=_bez_stanu,
        teksty=teksty,
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    )


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="pit.rozliczenie_kosztow_zapisz",
        opis="KPiR, firma stale rozdziela koszty na lata: odpowiedź za 2026 rok zostaje zapisana.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("memorialowe", "tak")),
        wynik=2026,
    ),
    PrzykladOperacji(
        klucz="pit.rozliczenie_kosztow_zapisz",
        opis="KPiR, koszty bez rozdzielania na lata: odpowiedź za 2026 rok zostaje zapisana.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("memorialowe", "nie")),
        wynik=2026,
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_ikze_dodaj",
        opis="JDG na skali, wpłata na IKZE 16 957 zł w 2026 r.: wpis zostaje zapisany, a limit liczy zeznanie.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-03-15"), ("kwota", "16957.00")),
        wynik=WynikOdliczenia(id=1, zdanie="Zapisano wpłatę na IKZE za 2026."),
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_ikze_dodaj",
        opis="Wpłata ujemna na IKZE: odmowa, nic nie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-03-15"), ("kwota", "-1.00")),
        wynik=None,
        kod_odmowy="pit.kwota_ujemna",
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_zwiazki_dodaj",
        opis="Składki na związki zawodowe 800 zł w 2026 r.: wpis zostaje zapisany.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-06-30"), ("kwota", "800.00")),
        wynik=WynikOdliczenia(id=1, zdanie="Zapisano składki na związki za 2026."),
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_zwiazki_dodaj",
        opis="Składki na związki ujemne: odmowa, nic nie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-06-30"), ("kwota", "-5.00")),
        wynik=None,
        kod_odmowy="pit.kwota_ujemna",
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_internet_dodaj",
        opis="Internet za 2026 r. z pierwszym rokiem 2026: ulga przysługuje, wpis zostaje zapisany.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("kwota", "500.00"), ("pierwszy_rok", "2026")),
        wynik=WynikOdliczenia(id=1, zdanie="Zapisano odliczenie za internet za 2026."),
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_internet_dodaj",
        opis="Internet za 2026 r. z pierwszym rokiem 2000: ulga nie przysługuje, nic nie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("kwota", "500.00"), ("pierwszy_rok", "2000")),
        wynik=None,
        kod_odmowy="pit.internet_brak_prawa",
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_internet_dodaj",
        opis="Internet za 2026 r. bez pierwszego roku ulgi: odmowa, pole pierwszego roku jest wymagane.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"), ("kwota", "500.00")),
        wynik=None,
        kod_odmowy="pit.internet_brak_roku",
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_internet_dodaj",
        opis="Drugi czynny wpis internetu za ten sam rok i osobę: odmowa bazy, pierwszy wpis zostaje.",
        przygotuj=_internet_2026,
        teksty=(("rok", "2026"), ("kwota", "500.00"), ("pierwszy_rok", "2026")),
        wynik=None,
        kod_odmowy="baza.jest_czynny",
    ),
    PrzykladOperacji(
        klucz="pit.darowizna_dodaj",
        opis="Krew 0,45 l bez kraju obdarowanego: darowizna zostaje zapisana, a kwotę liczy reguła z litrów.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-05-20"), ("rodzaj", "KREW"), ("litry", "0.45")),
        wynik=WynikOdliczenia(id=1, zdanie="Zapisano darowiznę z 20.05.2026."),
    ),
    PrzykladOperacji(
        klucz="pit.darowizna_dodaj",
        opis="Darowizna na kult bez kraju obdarowanego: odmowa, program wskazuje pole kraju.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-05-20"), ("rodzaj", "KULT"), ("kwota", "500.00")),
        wynik=None,
        kod_odmowy="pit.darowizna_brak_kraju",
    ),
    PrzykladOperacji(
        klucz="pit.darowizna_dodaj",
        opis="Krew z siedmioma miejscami po przecinku: odmowa, ilość krwi ma najwyżej sześć miejsc.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-05-20"), ("rodzaj", "KREW"), ("litry", "0.1234567")),
        wynik=None,
        kod_odmowy="pit.darowizna_brak_ilosci",
    ),
    PrzykladOperacji(
        klucz="pit.darowizna_dodaj",
        opis="Darowizna bez rodzaju: brakuje wymaganego pola, program odmawia bez wyjątku.",
        przygotuj=_bez_stanu,
        teksty=(("data", "2026-05-20"), ("kwota", "500.00"), ("kraj", "PL")),
        wynik=None,
        kod_odmowy="operacje.brak_pola",
    ),
    PrzykladOperacji(
        klucz="pit.rehabilitacja_dodaj",
        opis="Turnus rehabilitacyjny 3000 zł z dofinansowaniem 1200 zł: wydatek zostaje zapisany.",
        przygotuj=_bez_stanu,
        teksty=(
            ("data", "2026-07-10"),
            ("rodzaj", "BEZ_LIMITU"),
            ("kwota", "3000.00"),
            ("dofinansowanie", "1200.00"),
            ("orzeczenie", "tak"),
            ("dochod_osoby_w_limicie", "tak"),
        ),
        wynik=WynikOdliczenia(id=1, zdanie="Zapisano wydatek rehabilitacyjny z 10.07.2026."),
    ),
    PrzykladOperacji(
        klucz="pit.rehabilitacja_dodaj",
        opis="Dofinansowanie większe niż wydatek: odmowa, nic nie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(
            ("data", "2026-07-10"),
            ("rodzaj", "BEZ_LIMITU"),
            ("kwota", "100.00"),
            ("dofinansowanie", "101.00"),
        ),
        wynik=None,
        kod_odmowy="pit.dofinansowanie_za_duze",
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_cofnij",
        opis="Wpis IKZE z błędną kwotą zostaje cofnięty: cofnięcie dostaje własny numer, a wpis zostaje w bazie.",
        przygotuj=_ikze_2026,
        teksty=(("id", "1"), ("powod", "Pomyłka w kwocie.")),
        wynik=WynikOdliczenia(id=2, zdanie="Cofnięto wpis odliczenia."),
    ),
    PrzykladOperacji(
        klucz="pit.odliczenie_cofnij",
        opis="Wpis o numerze, którego nie ma: odmowa, nic nie zostaje cofnięte.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "Pomyłka w kwocie.")),
        wynik=None,
        kod_odmowy="pit.odliczenie_brak_wpisu",
    ),
    PrzykladOperacji(
        klucz="pit.odliczenia",
        opis="Rok bez wpisów odliczeń: lista jest pusta, a uwaga mówi, że limity liczy zeznanie.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"),),
        wynik=ListaOdliczen(
            wiersze=(),
            uwagi=("Lista pokazuje wpisy. Limity i wybór formy liczy zeznanie.",),
        ),
    ),
    PrzykladOperacji(
        klucz="pit.odliczenia",
        opis="Rok 1800 jest przed założeniem firmy: odmowa firma.brak_cech, zanim sprawdzi się rok.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "1800"),),
        wynik=None,
        kod_odmowy="firma.brak_cech",
    ),
    _bez_configu(
        "pit.wydatek_koszt",
        (("dzien", "2026-01-01"), ("rodzaj", "REPREZENTACJA"), ("kwota", "100.00")),
    ),
    _bez_configu(
        "pit.wierzytelnosc_nabyta",
        (
            ("okres_od", "2026-01-01"),
            ("okres_do", "2026-01-01"),
            ("nabycie", "PAKIET"),
            ("liczba", "1"),
            ("cena", "100.00"),
            ("przychod_okresu", "100.00"),
            ("oplaty_i_odsetki", "100.00"),
            ("potracone_wczesniej", "100.00"),
        ),
    ),
    _bez_configu("pit.informacje", (("rok", "1"), ("wspolnik_id", "Test"))),
    _bez_configu(
        "pit.informacja_dodaj",
        (
            ("rok", "1"),
            ("rodzaj", "PIT_11"),
            ("platnik_nazwa", "Test"),
            ("platnik_nip", "Test"),
            ("zrodlo", "STOSUNEK_PRACY"),
            ("przychod", "100.00"),
            ("koszty", "100.00"),
            ("zaliczka", "100.00"),
            ("skladki_spoleczne", "100.00"),
            ("wspolnik_id", "Test"),
        ),
    ),
    _bez_configu("pit.informacja_wycofaj", (("id", "1"),)),
    _bez_configu("pit.informacje_zestawienie", (("rok", "1"), ("wspolnik_id", "Test"))),
    _bez_configu(
        "pit.inwestycja_dodaj",
        (
            ("podstawa", "SSE"),
            ("numer", "Test"),
            ("dzien_wszczecia", "2026-01-01"),
            ("dzien_wydania", "2026-01-01"),
            ("dzien_konca", "2026-01-01"),
            ("rodzaj_pomocy", "INWESTYCJA"),
            ("max_pomoc", "100.00"),
        ),
    ),
    _bez_configu(
        "pit.inwestycja_zmien",
        (
            ("inwestycja_id", "1"),
            ("numer", "Test"),
            ("dzien_wszczecia", "2026-01-01"),
            ("dzien_wydania", "2026-01-01"),
            ("dzien_konca", "2026-01-01"),
            ("max_pomoc", "100.00"),
        ),
    ),
    _bez_configu("pit.inwestycja_wycofaj", (("inwestycja_id", "1"),)),
    _bez_configu(
        "pit.inwestycja_kwota_zapisz",
        (
            ("inwestycja_id", "1"),
            ("miesiac", "Test"),
            ("przychod", "100.00"),
            ("koszty", "100.00"),
            ("podatek_zwolniony", "100.00"),
            ("na_terenie_z_decyzji", "tak"),
            ("obejscie_prawa", "tak"),
        ),
    ),
    _bez_configu("pit.inwestycja_kwota_cofnij", (("kwota_id", "1"), ("powod", "Test"))),
    _bez_configu("pit.inwestycja_pomoc_zapisz", (("inwestycja_id", "1"), ("rok", "1"), ("pozostalo", "100.00"))),
    _bez_configu("pit.inwestycja_pomoc_cofnij", (("pomoc_id", "1"), ("powod", "Test"))),
    _bez_configu("pit.inwestycja_lista", (("rok", "1"),)),
    _bez_configu("pit.inwestycja_zwolnienie", (("rok", "1"),)),
    _bez_configu("pit.metoda_kasowa", (("rok", "1"),)),
    _bez_configu("pit.metoda_kasowa_zapisz", (("rok", "1"), ("stosuje", "tak"))),
    _bez_configu(
        "pit.ulga_abolicyjna",
        (
            ("rok", "1"),
            ("wspolnik_id", "Test"),
            ("podatek_proporcjonalny", "100.00"),
            ("podatek_z_wylaczeniem", "100.00"),
            ("zrodlo_objete", "tak"),
            ("praca_poza_ladem", "tak"),
        ),
    ),
    _bez_configu(
        "pit.opp",
        (("rok", "1"), ("wspolnik_id", "Test"), ("krs", "Test"), ("podatek_nalezny", "100.00")),
    ),
    _bez_configu(
        "pit.zeznanie_termin",
        (("rok", "1"), ("wspolnik_id", "Test"), ("rezydencja", "POLSKA")),
    ),
    _bez_configu(
        "pit.zeznanie_wyjazd_zapisz",
        (("rok", "1"), ("wspolnik_id", "Test"), ("dzien", "2026-01-01"), ("zwykly_termin_7a", "tak")),
    ),
    _bez_configu(
        "pit.uproszczona_podstawa_zapisz",
        (("rok_dochodu", "1"), ("zlozono", "2026-01-01"), ("korekta", "tak"), ("wspolnik_id", "Test")),
    ),
    _bez_configu(
        "pit.forma_oswiadczenie",
        (("rok", "1"), ("rodzaj", "LINIOWY"), ("zlozono", "2026-01-01")),
    ),
    _bez_configu("pit.forma", (("rok", "1"),)),
    _bez_configu(
        "pit.zeznanie_kwota_zapisz",
        (
            ("rok", "1"),
            ("wspolnik_id", "Test"),
            ("rodzaj", "ZAGRANICA_DOCHOD"),
            ("kwota", "100.00"),
        ),
    ),
    _bez_configu("pit.zeznanie_kwota_cofnij", (("kwota_id", "1"), ("powod", "Test"))),
    _bez_configu("pit.zeznanie_kwoty", (("rok", "1"), ("wspolnik_id", "Test"))),
    _bez_configu("pit.zaliczki_dane_zapisz", (("rok", "1"), ("wspolnik_id", "Test"))),
)
