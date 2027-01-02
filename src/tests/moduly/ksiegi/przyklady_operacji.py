"""Przykłady operacji modułu ksiegi dla wspólnego testu wejść.

Firma z przykładów to JDG na KPiR, więc operacje ksiąg rachunkowych odmawiają na wejściu, zanim czytają lata,
konta albo politykę. Odmowa przychodzi przed zapisem, więc przykłady nie przygotowują stanu, a ich wiersze wstępne
(rok obrotowy, konto, polityka) nie są potrzebne do kodu odmowy. Jedyny wynik to lista lat obrotowych, która jest
pusta i podaje propozycję pierwszego roku od dnia zegara.
"""

from __future__ import annotations

from eliczydlo.moduly.ksiegi.dane_okres import WynikOkresow
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odmowa przychodzi przed odczytem albo zapisem, więc przykład nie przygotowuje stanu firmy."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ksiegi.okres_otworz",
        opis="JDG na KPiR otwiera rok 2026: księgi rachunkowe tej firmy nie są prowadzone, więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nazwa", "2026"),
            ("od", "2026-01-01"),
            ("do", "2026-12-31"),
            ("rodzaj", "ZWYKLY"),
        ),
        wynik=None,
        kod_odmowy="ksiegi.nie_prowadzi_ksiag",
    ),
    PrzykladOperacji(
        klucz="ksiegi.okres_zakoncz",
        opis="Rok obrotowy o numerze 999 nie istnieje: odmowa, nic nie zostaje skrócone.",
        przygotuj=_bez_stanu,
        teksty=(
            ("okres_obrotowy_id", "999"),
            ("do", "2026-12-31"),
            ("podstawa_zamkniecia", "ZAKONCZENIE_DZIALALNOSCI"),
        ),
        wynik=None,
        kod_odmowy="ksiegi.brak_okresu_obrotowego",
    ),
    PrzykladOperacji(
        klucz="ksiegi.okres_usun",
        opis="Rok obrotowy o numerze 999 nie istnieje: odmowa, nic nie zostaje usunięte.",
        przygotuj=_bez_stanu,
        teksty=(("okres_obrotowy_id", "999"),),
        wynik=None,
        kod_odmowy="ksiegi.brak_okresu_obrotowego",
    ),
    PrzykladOperacji(
        klucz="ksiegi.okresy",
        opis="Firma bez lat obrotowych: lista jest pusta, a uwaga podaje rok do otwarcia od dnia zegara.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=WynikOkresow(wiersze=(), uwagi=("Można otworzyć kolejny rok od 31.12.2026.",)),
    ),
    PrzykladOperacji(
        klucz="ksiegi.konta",
        opis="JDG na KPiR pyta o plan kont na 31.12.2026: plan kont rachunkowych tej firmy nie istnieje, więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-12-31"),),
        wynik=None,
        kod_odmowy="ksiegi.nie_prowadzi_ksiag",
    ),
    PrzykladOperacji(
        klucz="ksiegi.konto_dodaj",
        opis="JDG na KPiR dodaje konto 200 do planu: odmowa, plan kont jest tylko dla ksiąg rachunkowych.",
        przygotuj=_bez_stanu,
        teksty=(("numer", "200"), ("nazwa", "Rozrachunki z odbiorcami")),
        wynik=None,
        kod_odmowy="ksiegi.nie_prowadzi_ksiag",
    ),
    PrzykladOperacji(
        klucz="ksiegi.konto_zmien",
        opis="JDG na KPiR zmienia nazwę konta nr 1: odmowa, konta nie ma w planie tej firmy.",
        przygotuj=_bez_stanu,
        teksty=(("konto_id", "1"), ("nazwa", "Kasa"), ("w_dniu", "nie")),
        wynik=None,
        kod_odmowy="ksiegi.nie_prowadzi_ksiag",
    ),
    PrzykladOperacji(
        klucz="ksiegi.plan_wzorcowy",
        opis="JDG na KPiR wczytuje wzorcowy plan kont: odmowa, wzorzec jest tylko dla ksiąg rachunkowych.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="ksiegi.nie_prowadzi_ksiag",
    ),
    PrzykladOperacji(
        klucz="ksiegi.polityka",
        opis="Firma bez polityki rachunkowości na 31.12.2026: karta polityki jest pusta, więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-12-31"),),
        wynik=None,
        kod_odmowy="ksiegi.brak_polityki",
    ),
    PrzykladOperacji(
        klucz="ksiegi.polityka_ustal",
        opis="Próg RMK z ujemną kwotą: odmowa przy polu progu, zanim program sprawdzi rok obrotowy.",
        przygotuj=_bez_stanu,
        teksty=(
            ("od", "2027-01-01"),
            ("uchwala_data", "2026-12-15"),
            ("uchwala_oznaczenie", "Uchwała nr 1/2026"),
            ("zalacznik_sprawozdania", "ZAL_1"),
            ("wariant_rzis", "POROWNAWCZY"),
            ("odroczony_podatek", "nie"),
            ("amortyzacja_podatkowa", "nie"),
            ("prog_rmk", "-1.00"),
            ("leasing_podatkowy", "nie"),
            ("rachunek_przeplywow", "nie"),
            ("bez_sprawozdania_z_dzialalnosci", "nie"),
            ("metoda_wyceny", "Cena zakupu"),
            ("rezygnacja_z_ostroznosci", "nie"),
            ("eksploatacja_od", "2027-01-01"),
            ("ochrona_danych", "Procedura ochrony danych"),
        ),
        wynik=None,
        kod_odmowy="ksiegi.prog_rmk_zla_kwota",
    ),
    PrzykladOperacji(
        klucz="ksiegi.polityka_ustal",
        opis="Uchwała z oznaczeniem z samych spacji: odmowa przy budowaniu polecenia, pole jest wymagane.",
        przygotuj=_bez_stanu,
        teksty=(
            ("od", "2027-01-01"),
            ("uchwala_data", "2026-12-15"),
            ("uchwala_oznaczenie", "   "),
            ("zalacznik_sprawozdania", "ZAL_1"),
            ("wariant_rzis", "POROWNAWCZY"),
            ("odroczony_podatek", "nie"),
            ("amortyzacja_podatkowa", "nie"),
            ("prog_rmk", "1000000.00"),
            ("leasing_podatkowy", "nie"),
            ("rachunek_przeplywow", "nie"),
            ("bez_sprawozdania_z_dzialalnosci", "nie"),
            ("metoda_wyceny", "Cena zakupu"),
            ("rezygnacja_z_ostroznosci", "nie"),
            ("eksploatacja_od", "2027-01-01"),
            ("ochrona_danych", "Procedura ochrony danych"),
        ),
        wynik=None,
        kod_odmowy="operacje.brak_pola",
    ),
    PrzykladOperacji(
        klucz="ksiegi.polityka_dokument",
        opis="Firma bez polityki rachunkowości na 31.12.2026: dokumentacji nie ma z czego zbudować, więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-12-31"),),
        wynik=None,
        kod_odmowy="ksiegi.brak_polityki",
    ),
    PrzykladOperacji(
        klucz="ksiegi.osoba_ustaw",
        opis="Osoba odpowiedzialna wpisana samymi spacjami: odmowa przy budowaniu polecenia, pole jest wymagane.",
        przygotuj=_bez_stanu,
        teksty=(("osoba", "   "), ("od", "2027-01-01")),
        wynik=None,
        kod_odmowy="operacje.brak_pola",
    ),
    PrzykladOperacji(
        klucz="ksiegi.inwentaryzacja_odstapienie",
        opis="JDG na KPiR pyta o odstąpienie od inwentaryzacji przy połączeniu: ksiąg rachunkowych nie ma, więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("powod", "POLACZENIE_LUB_PODZIAL"),
            ("umowa_pisemna", "tak"),
            ("zawieszona_caly_rok", "nie"),
            ("odpisy_lub_inne_zdarzenia", "nie"),
        ),
        wynik=None,
        kod_odmowy="ksiegi.nie_prowadzi_ksiag",
    ),
    PrzykladOperacji(
        klucz="ksiegi.obowiazek_ksiag",
        opis="JDG pyta o obowiązek ksiąg za 2026 rok bez kursu euro w bazie: odmowa, program nie zgaduje kursu.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rok_od", "2026-01-01"),
            ("przychody_ze_sprzedazy", "1000000.00"),
            ("przychody_podatkowe", "1000000.00"),
            ("chce_dobrowolnie", "nie"),
        ),
        wynik=None,
        kod_odmowy="rdzen.brak_kursu",
    ),
)
