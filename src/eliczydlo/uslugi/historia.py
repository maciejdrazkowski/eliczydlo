"""Historia: ODCZYTOWY widok dziennika zdarzeń.

Ta warstwa CZYTA i nic więcej. `dziennik_zdarzen` jest dziennikiem
audytowym typu append-only (`core.dziennik`) — widok, który przy okazji
coś w nim zmienia, unieważnia jedyny ślad, po którym da się odtworzyć,
co program zrobił. Żadna funkcja tego modułu nie wykonuje INSERT,
UPDATE ani DELETE, a `test_uslugi_historia.py` sprawdza to porównaniem
`conn.total_changes` przed i po, nie deklaracją w docstringu.

## Pusta historia jest normalnym stanem, nie błędem

Świeża baza po migracjach ma dziennik pusty i to nie jest awaria —
`strona` zwraca wtedy pustą listę z `liczba_wszystkich=0`, nigdy
wyjątku. Odmowa z instrukcją należy się tam, gdzie program ma odmówić
OPERACJI (zamknięcie miesiąca bez rozstrzygniętych prób, wysyłka bez
kompletu danych) — nie tam, gdzie po prostu nie ma jeszcze czego
pokazać. `StronaHistorii.pusta_z_filtru` rozróżnia dwa różne zera:
„dziennik jest pusty" od „filtr wyciął wszystko" — bez tego ekran
pokazałby świeżej instalacji zdanie o źle dobranym filtrze, a
właścicielowi szukającemu jednej operacji zdanie o pustej bazie.

## Czego tu ŚWIADOMIE nie ma

Ekran Historia ma cztery filtry: `Okres`, `Typ`, `Status`, `Źródło`.
Każdy ma odpowiednik w kolumnach `dziennik_zdarzen`
(`ts`, `encja`/`operacja`, sufiks `.nieudana`, `source`). Filtra
`Wersja: Pierwotna i korekty` nie ma: dziennik nie wersjonuje
wpisów i nie wiąże korekty z korygowanym wpisem (korekta jest osobnym
zdarzeniem, D-90). Filtr, który udawałby, że taka oś
istnieje, byłby zmyśleniem — dlatego go tu nie ma.

Nie ma też filtru po PODMIOCIE. Każdy podmiot ma własną bazę (migracja
0016, znacznik pochodzenia `entity_id`), więc w obrębie jednego
połączenia wszystkie wpisy należą do tego samego podmiotu i filtr
zwracałby zawsze wszystko albo nic. Podmiot jest w makiecie w panelu
szczegółów, nie w filtrach, i tam należy — pochodzi z
`uslugi.podmiot.zapewnij_podmiot`, nie z tego modułu.

Panel z plikami wysyłek (UPO, XML) też nie powstaje tutaj:
pliki wysyłek żyją w `jpk`/`ksef` i mają własne bramy. Ten moduł
odpowiada wyłącznie na pytanie „co się działo i kiedy"."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki.momenty import czas_w_polsce, poczatek_okresu_utc

__all__ = [
    "Status",
    "FiltrHistorii",
    "WpisHistorii",
    "StronaHistorii",
    "ROZMIAR_STRONY",
    "strona",
    "wpis",
    "dostepne_okresy",
    "dostepne_encje",
    "dostepne_operacje",
    "dostepne_zrodla",
    "NAPIS_WSZYSTKIE",
    "opis_operacji",
    "opis_encji",
    "opis_zrodla",
    "opis_danych",
    "opcje_filtru",
    "opcje_okresu",
]

#: Ile wpisów na stronę, gdy wołający nie powie inaczej. Dwadzieścia
#: pięć mieści
#: się w jednym ekranie listy i nie wymusza przewijania paginatora przy
#: kilkuset zdarzeniach miesiąca.
ROZMIAR_STRONY = 25

#: Napis pozycji „nie zawężaj” w każdej liście filtru (okno i strona). Wartość tej pozycji to pusty napis.
NAPIS_WSZYSTKIE = "Wszystkie"

#: Operacje zapisywane do `dziennik_zdarzen`, po polsku, z opisem tego, co się stało.
#: Nazwa z sufiksem `.nieudana` dostaje w `opis_operacji` prefiks „Nieudana próba: ”, więc tu jest tylko podstawa.
#: Nazwa spoza słownika zostaje surowa: nic nie znika.
OPISY_OPERACJI: dict[str, str] = {
    "adres_podatnika_zapisany": "Zapisano adres podatnika",
    "aktualizacja_kopia": "Wykonano kopię przed aktualizacją",
    "aktualizacja_sprawdz": "Sprawdzono dostępność aktualizacji",
    "backup_pliki": "Zapisano pliki kopii zapasowej",
    "backup_retencja": "Usunięto stare kopie zapasowe (retencja)",
    "backup_sprawdz_integralnosc": "Sprawdzono integralność bazy danych",
    "backup_testuj_odtworzenie": "Sprawdzono odtwarzanie z kopii zapasowej",
    "backup_wyslij": "Wysłano kopię zapasową",
    "backup_zrzut": "Wykonano zrzut kopii zapasowej",
    "bank_propozycja_cofnieta": "Cofnięto propozycję dopasowania z banku",
    "bank_propozycja_odrzucona": "Odrzucono propozycję dopasowania z banku",
    "bank_propozycja_zatwierdzona": "Zatwierdzono propozycję dopasowania z banku",
    "bank_regula_dodana": "Dodano regułę bankową",
    "bank_regula_usunieta": "Usunięto regułę bankową",
    "bank_rozjazd_rozstrzygniety": "Rozstrzygnięto rozjazd salda",
    "brak_wyplat_potwierdzony": "Potwierdzono brak wypłat",
    "ciaglosc_zgloszenia_iwa_potwierdzona": "Potwierdzono ciągłość zgłoszenia IWA",
    "cit8_eksport": "Wyeksportowano CIT-8",
    "cit8_odpowiedz_zapisana": "Zapisano odpowiedź do CIT-8",
    "cit_strata_odliczenie_usuniete": "Usunięto odliczenie straty CIT",
    "cit_strata_odliczona": "Odliczono stratę CIT",
    "cit_strata_usunieta": "Usunięto stratę CIT",
    "cit_strata_zaktualizowana": "Zaktualizowano stratę CIT",
    "cit_strata_zapisana": "Zapisano stratę CIT",
    "cofniecie_rozliczenia": "Cofnięto rozliczenie rozrachunku",
    "cofniecie_wyceny_zobowiazania": "Cofnięto wycenę zobowiązania",
    "czynnosc_cywilnoprawna.wycofaj": "Wycofano czynność cywilnoprawną",
    "czynnosc_cywilnoprawna.zapisz": "Zapisano czynność cywilnoprawną",
    "dane_pit36_zapisane": "Zapisano dane PIT-36",
    "dane_zgloszenia_osoby_zapisane": "Zapisano dane zgłoszenia osoby",
    "data_zlecenia_ustawiona": "Ustawiono datę zlecenia przelewu",
    "decyzja_organu_dodana": "Dodano decyzję organu",
    "decyzja_organu_rata_zaplacona": "Zapisano zapłatę raty decyzji organu",
    "decyzja_organu_usunieta": "Usunięto decyzję organu",
    "decyzja_paczki_wycofana": "Wycofano odpowiedź do pozycji paczki",
    "decyzja_paczki_zapisana": "Zapisano odpowiedź do pozycji paczki",
    "paczka_przyjeta": "Przyjęto pozycje paczki",
    "sytuacja_decyzja": "Zapisano decyzję w sprawie podatkowej",
    "sytuacja_odpowiedz": "Zapisano odpowiedź w sprawie podatkowej",
    "dodanie_konta": "Dodano konto do planu kont",
    "dokumentacja_polityki": "Zapisano dokumentację polityki rachunkowości",
    "dokument_data_zmieniona": "Zmieniono datę dokumentu",
    "dokument_odwiazany": "Odłączono dokument od encji",
    "dokument_powiazany": "Powiązano dokument z encją",
    "dokument_zarejestrowany": "Zarejestrowano dokument",
    "dopasowanie_platnosci": "Dopasowano płatność do faktury automatycznie",
    "dopasowanie_platnosci_brak": "Oznaczono pozycję wyciągu jako bez dopasowania",
    "dopasowanie_platnosci_brak_cofniete": "Cofnięto oznaczenie pozycji wyciągu jako bez dopasowania",
    "dopasowanie_platnosci_cofniete": "Cofnięto dopasowanie płatności",
    "dopasowanie_platnosci_reczne": "Dopasowano płatność do faktury ręcznie",
    "duplikat_dokumentu_odrzucony": "Odrzucono podejrzenie duplikatu dokumentu",
    "duplikat_dokumentu_oznaczony": "Oznaczono dokument jako duplikat",
    "dywidenda_wpis": "Dodano wpis dywidendy",
    "dzialalnosc_zakonczenie": "Zakończono działalność",
    "dziennik_wydruk": "Wydrukowano dziennik księgowań",
    "edeklaracje_numer_referencyjny": "Zapisano numer referencyjny e-Deklaracji",
    "edeklaracje_odpytywanie_przerwane": "Przerwano odpytywanie o wynik e-Deklaracji (wynik nieznany)",
    "edeklaracje_wynik": "Zapisano wynik e-Deklaracji",
    "edeklaracje_wysylka_rozpoczeta": "Rozpoczęto wysyłkę e-Deklaracji",
    "ekwiwalent_urlopu_zapisany": "Zapisano ekwiwalent za urlop",
    "estonski.cit8e.generuj": "Wygenerowano CIT-8E",
    "estonski.cit8e.nadpisanie": "Nadpisano dane CIT-8E estońskiego CIT",
    "estonski.oswiadczenie": "Zapisano oświadczenie estońskiego CIT",
    "estonski.podstawa": "Zapisano podstawę estońskiego CIT",
    "estonski.podstawa_usunieta": "Usunięto podstawę estońskiego CIT",
    "estonski.ryczalt_przeliczony": "Przeliczono ryczałt estońskiego CIT",
    "estonski.status_roku": "Zapisano status stawki roku estońskiego CIT",
    "estonski.status_roku_zmiana": "Zmieniono status stawki roku estońskiego CIT",
    "estonski.wplata_cofnieta": "Cofnięto wpłatę estońskiego CIT",
    "estonski.zaplata": "Zapisano zapłatę estońskiego CIT",
    "estonski.zawiadomienie": "Zapisano zawiadomienie estońskiego CIT",
    "ewidencja_czasu_pracy_zapisana": "Zapisano ewidencję czasu pracy",
    "faktura_dekretacja": "Dekretacja faktury",
    "faktura_dokonczenie_dekretacji": "Dokończono dekretację faktury",
    "faktura_dokonczenie_ksiegowania": "Dokończono księgowanie faktury",
    "faktura_dosylka_ksef": "Dosłano fakturę offline do KSeF",
    "faktura_email_wyslana": "Wysłano fakturę e-mailem",
    "faktura_email_wyslana.proba": "Rozpoczęto wysyłkę faktury e-mailem",
    "faktura_korygujaca_zaksiegowana": "Zaksięgowano fakturę korygującą",
    "faktura_korygujaca_zaksiegowanie": "Księgowanie faktury korygującej",
    "faktura_nr_ksef_z_sesji": "Zapisano numer KSeF z sesji",
    "faktura_numer_zajety_recznie": "Ręcznie oznaczono numer faktury jako zajęty",
    "faktura_odpieto_zastepowana": "Odpięto fakturę zastępowaną",
    "faktura_odrzucona_ksef": "KSeF odrzucił fakturę",
    "faktura_offline": "Wystawiono fakturę offline",
    "faktura_offline_przypadek": "Ustalono przypadek faktury offline",
    "faktura_potwierdzenie_9a": "Potwierdzono warunek art. 9a ustawy o PIT",
    "faktura_potwierdzenie_prog_oss": "Potwierdzono przesunięcie progu OSS",
    "faktura_proba_rozstrzygnieta": "Rozstrzygnięto próbę wysyłki faktury",
    "faktura_proba_rozstrzygnieta_recznie": "Rozstrzygnięto ręcznie próbę wysyłki faktury",
    "faktura_rodzaj_zal15": "Zmieniono rodzaj towaru ZAL-15",
    "faktura_sprzedazy_kurs_pit_uzupelniony": "Uzupełniono kurs PIT faktury sprzedaży",
    "faktura_srodowisko_offline_ustawione": "Ustawiono środowisko offline faktury",
    "faktura_storno_odrzuconej_nieudane": "Nieudana próba storna odrzuconej faktury",
    "faktura_szkic_zamkniety": "Zamknięto szkic faktury",
    "faktura_uzupelnienie_daty_wystawienia": "Uzupełniono datę wystawienia faktury",
    "faktura_wykonanie_zaliczki": "Zapisano wykonanie zaliczki faktury",
    "faktura_wyslana_ksef": "Wysłano fakturę do KSeF",
    "faktura_zaksiegowanie": "Księgowanie faktury sprzedaży",
    "faktura_zaksiegowanie.odmowa_kpir": "KPiR odmówił wpisu przy księgowaniu faktury",
    "faktura_zaksiegowanie.nie_dokonczono": "Po wysyłce faktury nie dokończono zapisów (księgowanie)",
    "faktura_dokonczenie_ksiegowania.odmowa_kpir": "KPiR odmówił wpisu przy dokończeniu księgowania faktury",
    "faktura_dokonczenie_ksiegowania.nie_dokonczono": "Nie dokończono księgowania faktury po wysyłce",
    "faktura_korygujaca_zaksiegowanie.odmowa_kpir": "KPiR odmówił wpisu przy księgowaniu faktury korygującej",
    "faktura_korygujaca_zaksiegowanie.nie_dokonczono": "Nie dokończono księgowania faktury korygującej",
    "faktura_dosylka_ksef.nie_dokonczono": "Po dosłaniu faktury do KSeF nie dokończono zapisów",
    "faktura_dekretacja.nie_dokonczono": "Po wysyłce faktury nie dokończono zapisów (dekretacja)",
    "faktura_dokonczenie_dekretacji.nie_dokonczono": "Nie dokończono zapisu przy dokańczaniu dekretacji faktury",
    "faktura_zakupu_kurs_uzupelniony": "Uzupełniono kurs faktury zakupu",
    "faktura_zakupu_kurs_vat_uzupelniony": "Uzupełniono kurs VAT faktury zakupu",
    "faktura_zakupu_pominiecie_cofniete": "Cofnięto pominięcie faktury zakupu",
    "faktura_zakupu_pominieta": "Pominięto fakturę zakupu",
    "faktura_zakupu_wycofana_art17": "Wycofano fakturę zakupu spoza KSeF",
    "faktura_zakupu_zaplata_ustawiona": "Ustawiono datę zapłaty faktury zakupu",
    "faktura_zbudowana": "Zbudowano XML faktury",
    "generacja_jpk_pkpir": "Wygenerowano JPK_PKPIR",
    "generacja_jpk_st": "Wygenerowano JPK_ST",
    "generacja_jpk_v7k": "Wygenerowano JPK_V7K",
    "generacja_jpk_v7m": "Wygenerowano JPK_V7M",
    "import_historii_faktury": "Zaimportowano historię faktury",
    "import_pozycji_wyciagu": "Zaimportowano pozycję wyciągu",
    "import_wyciagu": "Zaimportowano wyciąg bankowy",
    "informacja_pit_usunieta": "Usunięto informację PIT",
    "informacja_pit_zapisana": "Zapisano informację PIT",
    "interpretacja_dni_wylaczone": "Zmieniono dni wyłączone z biegu interpretacji",
    "interpretacja_dodana": "Dodano wniosek o interpretację",
    "interpretacja_doreczona": "Odnotowano doręczenie interpretacji",
    "interpretacja_uniewazniono": "Unieważniono wpis interpretacji",
    "interpretacja_wydana": "Odnotowano wydanie interpretacji",
    "interpretacja_zamknieta": "Zamknięto interpretację",
    "interpretacja_zmieniona": "Zmieniono interpretację",
    "ioss_brak_sprzedazy_cofnij": "Cofnięto oznaczenie braku sprzedaży IOSS",
    "ioss_zestawienie_usuniete": "Usunięto zestawienie IOSS",
    "jpk.kr_pd.generuj": "Wygenerowano JPK_KR_PD",
    "jpk.kr_pd.korekta": "Skorygowano JPK_KR_PD",
    "jpk.kr_pd.nadpisanie": "Nadpisano plik JPK_KR_PD",
    "jpk.kr_pd.potwierdz_zakres": "Potwierdzono zakres JPK_KR_PD",
    "jpk.kr_pd.potwierdz_zera": "Potwierdzono zerowe pozycje JPK_KR_PD",
    "jpk_nadwyzka_otwarcia_ustawiona": "Ustawiono nadwyżkę otwarcia JPK",
    "jpk_proba_zamknieta_recznie": "Zamknięto próbę wysyłki JPK ręcznie",
    "jpk_srodowisko_jednorazowe": "Użyto jednorazowo innego środowiska JPK",
    "jpk_upo_przeniesione": "Przeniesiono UPO JPK",
    "kalendarz_zapisany": "Zapisano kalendarz",
    "kolejka_blad": "Zadanie w kolejce zakończyło się błędem",
    "kolejka_porzucono": "Porzucono zadanie w kolejce",
    "kolejka_zakonczono": "Zakończono zadanie w kolejce",
    "kolejka_zlecono": "Zlecono zadanie do kolejki",
    "konto_w_sprawozdaniu": "Zmieniono przypisanie konta w sprawozdaniu",
    "kontrahent_podmiot_powiazany": "Zapisano, czy kontrahent jest podmiotem powiązanym",
    "kontrahent_zapisany_recznie": "Zapisano kontrahenta ręcznie",
    "kontrola_miesiaca.zakonczona": "Zakończono kontrolę miesiąca",
    "korekta_kosztu_rr_w_kpir": "Skorygowano koszt RR w KPiR",
    "korekta_kosztu_vat_po_utracie": "Skorygowano koszt VAT po utracie prawa do odliczenia",
    "korekta_kosztu_vat_poza_programem": "Zapisano korektę kosztu VAT poza programem (zamknięty miesiąc KPiR)",
    "korekta_rr": "Zapisano korektę faktury VAT RR",
    "korekta_statusu_vat_spolki": "Skorygowano status VAT spółki",
    "korekta_vat_bez_zmiany_kosztu": "Zmieniono VAT w koszcie bez zmiany kosztu KPiR (zaokrąglenie po limicie samochodu)",
    "kurs_ebc_waluty_skorygowany": "Skorygowano kurs EBC",
    "kurs_ebc_waluty_zapisany": "Zapisano kurs EBC",
    "kurs_euro_sme_skorygowany": "Skorygowano kurs euro (SME)",
    "kurs_euro_sme_zapisany": "Zapisano kurs euro (SME)",
    "kurs_maly_podatnik": "Zapisano kurs dla małego podatnika",
    "kurs_nbp_pobrano": "Pobrano kurs NBP",
    "kurs_oryginalu_korekty_zapisany": "Zapisano kurs faktury pierwotnej korekty",
    "kurs_oryginalu_korekty_rozny_od_wpisu": "Kurs faktury pierwotnej z programu różni się od wpisanego ręcznie",
    "kurs_roku_art38ae": "Zapisano kurs roku (art. 38ae)",
    "odpowiedz_art38ae": "Zapisano odpowiedź w sprawie art. 38ae",
    "potwierdzenie_stawki_cit": "Potwierdzono stawkę CIT",
    "ksef_identyfikator_zbiorczy_wygenerowany": "Wygenerowano identyfikator zbiorczy KSeF",
    "ksef_ponowienie": "Ponowiono wysyłkę do KSeF",
    "ksef_pull_faktura": "Pobrano fakturę zakupu z KSeF",
    "ksef_pull_koniec": "Zakończono pobieranie z KSeF",
    "ksef_pull_kwarantanna": "Odłożono fakturę z KSeF na kwarantannę",
    "ksef_pull_naprawa_blad": "Odnotowano błąd naprawy faktury z KSeF",
    "ksef_pull_naprawa_skrotu": "Naprawiono skrót faktury z KSeF",
    "ksef_pull_skrot_niezgodny": "Stwierdzono niezgodny skrót faktury z KSeF",
    "ksef_pull_start": "Rozpoczęto pobieranie z KSeF",
    "ksef_srodowisko_jednorazowe": "Użyto jednorazowo innego środowiska KSeF",
    "ksef_zmiana_srodowiska": "Zmieniono środowisko KSeF",
    "ksiegowanie_faktury_zakupu": "Zaksięgowano fakturę zakupu w KPiR",
    "ksiegowanie_faktury_zakupu_tylko_vat": "Zaksięgowano VAT faktury zakupu",
    "ksiegowanie_listy_plac_kpir": "Zaksięgowano listę płac w KPiR",
    "ksiegowanie_przychodu": "Zaksięgowano przychód w KPiR",
    "ksiegowanie_roznicy_kursowej_kpir": "Zaksięgowano różnicę kursową w KPiR",
    "ksiegowanie_wynagrodzenia_platnika_kpir": "Zaksięgowano wynagrodzenie płatnika w KPiR",
    "lista_plac_przekazanie_ppk": "Przekazano listę płac do PPK",
    "lista_plac_przeliczona": "Przeliczono roboczą listę płac",
    "lista_plac_usunieta": "Usunięto listę płac",
    "lista_plac_utworzona": "Utworzono listę płac",
    "lista_plac_zatwierdzona": "Zatwierdzono listę płac",
    "mdr_otrzymanie_wpisane": "Wpisano otrzymanie MDR",
    "mdr_przekazana": "Odnotowano przekazanie MDR",
    "mdr_schemat_dodany": "Dodano informację o schemacie MDR",
    "mdr_stosowanie_dodane": "Dodano informację o stosowaniu schematu MDR",
    "mdr_uniewazniono": "Unieważniono wpis MDR",
    "monitoring_potwierdzony": "Potwierdzono monitoring",
    "naprawa_limitu_odpisu_samochodu": "Naprawiono nkup z limitu odpisu samochodu",
    "nieobecnosc_listy_plac_dodana": "Dodano nieobecność na liście płac",
    "nieobecnosc_listy_plac_usunieta": "Usunięto nieobecność z listy płac",
    "nieobecnosc_zus_rsa_dodana": "Dodano nieobecność ZUS RSA",
    "nieobecnosc_zus_rsa_usunieta": "Usunięto nieobecność ZUS RSA",
    "obnizenie_zobowiazania_vat_dodane": "Dodano obniżenie zobowiązania VAT",
    "obnizenie_zobowiazania_vat_usuniete": "Usunięto obniżenie zobowiązania VAT",
    "odpiecie_dekretu_listy": "Odpięto dekret od listy płac",
    "odpis_amortyzacyjny": "Zapisano odpis amortyzacyjny",
    "odpis_amortyzacyjny_bilansowy": "Zapisano odpis amortyzacyjny bilansowy",
    "odpis_amortyzacyjny_storno": "Wystornowano odpis amortyzacyjny",
    "odsetki_wspolnika_wpis": "Dodano wpis odsetek wspólnika",
    "ogloszenie_likwidacji": "Zapisano ogłoszenie o likwidacji",
    "okres_ubezpieczenia_podstawa": "Zmieniono podstawę okresu ubezpieczenia",
    "okres_ubezpieczenia_usuniety": "Usunięto okres ubezpieczenia",
    "okres_ubezpieczenia_zamkniety": "Zamknięto okres ubezpieczenia",
    "okres_ubezpieczenia_zapisany": "Zapisano okres ubezpieczenia",
    "okres_wspolnika_chorobowa": "Zmieniono chorobowe okresu wspólnika",
    "okres_wspolnika_poprawiony": "Poprawiono okres wspólnika",
    "okres_wspolnika_tytul_skladek": "Zmieniono tytuł składek okresu wspólnika",
    "okres_wspolnika_usuniety": "Usunięto okres wspólnika",
    "okres_wspolnika_zamkniety": "Zamknięto okres wspólnika",
    "okres_wspolnika_zapisany": "Zapisano okres wspólnika",
    "oss_kurs_ebc_skorygowany": "Skorygowano kurs EBC dla OSS",
    "oss_kurs_ebc_zapisany": "Zapisano kurs EBC dla OSS",
    "oss_kwota_spoza_faktur_usunieta": "Cofnięto kwotę sprzedaży spoza faktur (OSS)",
    "oss_kwota_spoza_faktur_zapisana": "Zapisano kwotę sprzedaży spoza faktur (OSS)",
    "oss_rejestracja_skorygowana": "Skorygowano rejestrację OSS",
    "oss_rejestracja_zapisana": "Zapisano rejestrację OSS",
    "otwarcie_likwidacji": "Otwarto likwidację",
    "otwarcie_okresu_obrotowego": "Otwarto okres obrotowy",
    "otwarcie_rozrachunku": "Otwarto rozrachunek",
    "pelnomocnictwo_dodane": "Dodano pełnomocnictwo",
    "pelnomocnictwo_odwolane": "Odwołano pełnomocnictwo",
    "pelnomocnictwo_uniewazniono": "Unieważniono wpis pełnomocnictwa",
    "pismo_dodane": "Dodano pismo",
    "pismo_dowod_otrzymania": "Zapisano dowód otrzymania pisma",
    "pismo_odebrane": "Odnotowano odebranie pisma",
    "pismo_uniewazniono": "Unieważniono wpis pisma",
    "pismo_zalatwione": "Oznaczono pismo jako załatwione",
    "pit11_korekta": "Skorygowano PIT-11",
    "pit11_wniosek": "Zapisano wniosek PIT-11",
    "pit11_wydany": "Wydano PIT-11",
    "pit4r_zapisany": "Zapisano plik PIT-4R",
    "pit8ar_przychod": "Zapisano przychód PIT-8AR",
    "pit8ar_przychod_usuniecie": "Usunięto przychód PIT-8AR",
    "pit8ar_zapisany": "Zapisano plik PIT-8AR",
    "plan_faktury_cofniety": "Cofnięto plan faktury",
    "plan_faktury_odrzucony": "Odrzucono plan faktury",
    "plan_faktury_porzucony": "Porzucono plan faktury",
    "plan_faktury_powiazany": "Powiązano plan faktury z fakturą",
    "plan_faktury_wstawiony": "Wstawiono plan faktury",
    "plan_faktury_wystawianie": "Rozpoczęto wystawianie z planu faktury",
    "plan_faktury_wystawiony": "Wystawiono fakturę z planu",
    "podatek_lokalny.zapisz_decyzje": "Zapisano decyzję w podatku lokalnym",
    "podmiot.pkd.potwierdz": "Potwierdzono PKD podmiotu",
    "podmiot.zalozony": "Założono podmiot",
    "podmiot.zdarzenie.uchwala_zatwierdzenia": "Zapisano uchwałę zatwierdzającą sprawozdanie",
    "podmiot.zdarzenie.umowa_spolki": "Zapisano datę umowy spółki",
    "podmiot.zdarzenie.wpis_krs": "Zapisano datę wpisu do KRS",
    "podmiot.zdarzenie.wykreslenie": "Zapisano wykreślenie z KRS",
    "podmiot.zdarzenie.wycofanie": "Wycofano zdarzenie podmiotu",
    "podmiot.zdarzenie.zbycie_udzialow": "Zapisano zbycie udziałów",
    "podmiot.zdarzenie.zmiana_krs": "Zapisano zmianę danych w KRS",
    "podmiot.zmiana_danych": "Zmieniono dane podmiotu",
    "podstawa_etatu_zamknieta": "Zamknięto podstawę etatu",
    "podstawa_etatu_poprawiona": "Poprawiono podstawę z etatu",
    "podstawa_etatu_usunieta": "Usunięto podstawę z etatu",
    "podstawa_etatu_zapisana": "Zapisano podstawę etatu",
    "podstawa_mzp_zapisana": "Zapisano podstawę MZP",
    "podsumowanie_email_wyslane": "Wysłano podsumowanie e-mailem",
    "podsumowanie_email_wyslane.proba": "Rozpoczęto wysyłkę podsumowania e-mailem",
    "podsumowanie_pdf_zapisane": "Zapisano podsumowanie PDF",
    "podzial_korekty_zakupu": "Podzielono korektę zakupu",
    "poprawa_okresu_obrotowego": "Poprawiono okres obrotowy",
    "poprawka_osoby_odpowiedzialnej": "Poprawiono osobę odpowiedzialną za księgi",
    "postepowanie_dodane": "Dodano postępowanie",
    "postepowanie_doreczenie": "Odnotowano doręczenie w postępowaniu",
    "postepowanie_zakonczenie_anulowane": "Anulowano zakończenie postępowania",
    "postepowanie_zakonczone": "Zakończono postępowanie",
    "pozycja_kartoteki_cena": "Zmieniono cenę pozycji kartoteki",
    "pozycja_kartoteki_dodana": "Dodano pozycję kartoteki",
    "pozycja_kartoteki_stan": "Zmieniono stan pozycji kartoteki",
    "pozycja_listy_plac_autorskie": "Zapisano pozycję autorską listy płac",
    "pozycja_listy_plac_dodana": "Dodano pozycję listy płac",
    "pozycja_listy_plac_podstawa_chorobowa": "Zapisano podstawę chorobową pozycji listy płac",
    "pozycja_listy_plac_rodzaj_umowy": "Zapisano rodzaj umowy pozycji listy płac",
    "pozycja_listy_plac_usunieta": "Usunięto pozycję listy płac",
    "pozyczka_wspolnika_usuniecie": "Usunięto pożyczkę wspólnika",
    "pozyczka_wspolnika_wpis": "Dodano wpis pożyczki wspólnika",
    "profil_podatkowy_metoda_kasowa": "Zmieniono metodę kasową w profilu podatkowym",
    "profil_podatkowy_poprawiony": "Poprawiono profil podatkowy",
    "profil_podatkowy_zapisany": "Zapisano profil podatkowy",
    "profil_podatkowy_zmiana_zaplanowana": "Zaplanowano zmianę profilu podatkowego",
    "przepisz_sciezki": "Przepisano ścieżki plików",
    "przeksztalcenie": "Zapisano przekształcenie",
    "przeksztalcenie.korekta": "Skorygowano przekształcenie",
    "przychod_maly_podatnik": "Zapisano przychód małego podatnika",
    "przyjecie_srodka_trwalego": "Przyjęto środek trwały",
    "qr_przelew_zapisany": "Zapisano przelew QR",
    "rachunek_bankowy_dezaktywuj": "Dezaktywowano rachunek bankowy",
    "rachunek_bankowy_dodaj": "Dodano rachunek bankowy",
    "rachunek_bankowy_ustaw_domyslny": "Ustawiono domyślny rachunek bankowy",
    "rachunek_bankowy_ustaw_walute": "Ustawiono walutę rachunku bankowego",
    "regula_zakupu_dodana": "Dodano regułę zakupu",
    "regula_zakupu_propozycja_odrzucona": "Odrzucono propozycję reguły zakupu",
    "regula_zakupu_usunieta": "Usunięto regułę zakupu",
    "regula_konta_zakupu_dodana": "Dodano regułę konta kosztu zakupu",
    "regula_konta_zakupu_usunieta": "Usunięto regułę konta kosztu zakupu",
    "rejestr_vat.call_off.anulowanie": "Anulowano wysyłkę do magazynu call-off",
    "rejestr_vat.call_off_zdarzenie.anulowanie": "Anulowano zdarzenie wysyłki call-off",
    "rejestr_vat.dokument_wewnetrzny.anulowanie": "Anulowano dokument wewnętrzny rejestru VAT",
    "rejestr_vat.dokument_wewnetrzny.zapis": "Zapisano dokument wewnętrzny rejestru VAT",
    "rejestr_vat.dostawa_art17_anulowanie": "Anulowano zakup spoza KSeF w rejestrze VAT",
    "rejestr_vat.przemieszczenie.anulowanie": "Anulowano przemieszczenie w rejestrze VAT",
    "rejestr_vat.przemieszczenie.dowod": "Zapisano dowód przemieszczenia w rejestrze VAT",
    "rejestr_vat.przemieszczenie.stawka": "Zmieniono stawkę przemieszczenia w rejestrze VAT",
    "rejestr_vat.raport_kasy.storno": "Wystornowano raport kasy w rejestrze VAT",
    "rejestr_vat_dowod_wycofany": "Wycofano dowód w rejestrze VAT",
    "rejestr_vat_dowod_zapisany": "Zapisano dowód w rejestrze VAT",
    "rejestr_vat_import_uslug_odliczenie": "Zmieniono odliczenie przy imporcie usług",
    "rejestr_vat_import_uslug_zasilony": "Zasilono rejestr VAT z importu usług",
    "rejestr_vat_nabycie_odliczenie": "Zmieniono odliczenie nabycia",
    "rejestr_vat_nabycie_usuniete": "Usunięto nabycie w rejestrze VAT",
    "rejestr_vat_nabycie_wycofane": "Wycofano nabycie w rejestrze VAT",
    "rejestr_vat_nabycie_zapisane": "Zapisano nabycie w rejestrze VAT",
    "rejestr_vat_sprzedaz_przeliczona_oss": "Przeliczono sprzedaż OSS w rejestrze VAT",
    "rejestr_vat_sprzedaz_wycofany": "Wycofano sprzedaż w rejestrze VAT",
    "rejestr_vat_sprzedaz_zostawiona_zamknieta": "Zostawiono zamkniętą sprzedaż w rejestrze VAT",
    "rejestr_vat_srodek_korekty_poprawiony": "Poprawiono korektę środka trwałego w rejestrze VAT",
    "rejestr_vat_srodek_korekty_zapisany": "Zapisano korektę środka trwałego w rejestrze VAT",
    "rejestr_vat_srodek_nabycia_poprawiony": "Poprawiono nabycie środka trwałego w rejestrze VAT",
    "rejestr_vat_srodek_nabycia_zapisany": "Zapisano nabycie środka trwałego w rejestrze VAT",
    "rejestr_vat_stawka_krajowa": "Zmieniono stawkę krajową w rejestrze VAT",
    "rejestr_vat_zakup_mk_uzupelnij": "Uzupełniono MK w zakupie rejestru VAT",
    "rejestr_vat_zakup_popraw_odliczenie": "Poprawiono odliczenie zakupu",
    "rejestr_vat_zakup_uzupelnij_podstawe": "Uzupełniono podstawę zakupu w rejestrze VAT",
    "rejestr_vat_zakup_wycofany": "Wycofano zakup w rejestrze VAT",
    "remanent_koncowy": "Zapisano remanent końcowy",
    "remanent_miesieczny": "Zapisano remanent miesięczny",
    "remanent_miesieczny_wycofanie": "Wycofano remanent miesięczny",
    "remanent_niezgodnosc_ciaglosci": "Stwierdzono niezgodność ciągłości remanentu",
    "remanent_poczatkowy": "Zapisano remanent początkowy",
    "rezerwacja_numeru_faktury": "Zarezerwowano numer faktury",
    "rezydencja_odbiorcy_ustaw": "Ustawiono rezydencję odbiorcy",
    "rozliczenie_miesiac_domkniety": "Domknięto miesiąc rozliczenia",
    "rozliczenie_rozrachunku": "Rozliczono rozrachunek",
    "roznica_kursowa_popraw_kwote_waluty": "Poprawiono kwotę waluty różnicy kursowej",
    "roznica_kursowa_usunieta_przy_wycofaniu": "Usunięto różnicę kursową przy wycofaniu",
    "roznica_kursowa_uzupelniona": "Uzupełniono różnicę kursową",
    "rr_rozliczenie_korekty": "Rozliczono korektę RR",
    "rr_zaplata_cofnieta": "Cofnięto zapłatę RR",
    "ryczalt_jpk_ewp_zapisz": "Zapisano JPK EWP ryczałtu",
    "ryczalt_najem_ustal": "Zapisano, czy najem jest prywatny",
    "ryczalt_pit28_xml_zapisz": "Zapisano XML PIT-28",
    "ryczalt_przychod_dodaj": "Dodano przychód ryczałtu",
    "ryczalt_przychod_kontrahent": "Przypisano kontrahenta do przychodu ryczałtu",
    "ryczalt_przychod_roku_potwierdzony": "Potwierdzono kompletność przychodu roku ryczałtu",
    "ryczalt_przychod_skoryguj": "Skorygowano przychód ryczałtu",
    "sme_informacja_zlozona_zapisana": "Zapisano złożenie informacji SME",
    "serwis_migruj": "Przeprowadzono migrację serwisu",
    "skladka_reczna_zapisana": "Zapisano składkę ręcznie",
    "skrocenie_okresu_obrotowego": "Skrócono okres obrotowy",
    "spolka.skladki.zapisz": "Zapisano składki wspólników spółki",
    "spolka.wspolnik.dodaj": "Dodano wspólnika spółki",
    "spolka.wspolnik.popraw": "Poprawiono wspólnika spółki",
    "spolka.wspolnik.usun": "Usunięto wspólnika spółki",
    "spolka.wspolnik.zakoncz": "Zakończono udział wspólnika spółki",
    "spolka.zaliczka.cofnij": "Cofnięto zaliczkę spółki",
    "spolka.zaliczka.policz": "Policzono zaliczkę spółki",
    "sprawdzenie_gus": "Sprawdzono w bazie GUS",
    "sprawdzenie_vies": "Sprawdzono w bazie VIES",
    "sprawozdanie_eksport": "Wyeksportowano sprawozdanie",
    "sprawozdanie_xml": "Zapisano XML sprawozdania",
    "srodek_korekta_roznicy_kursowej": "Korekta wartości środka trwałego o różnicę kursową",
    "srodek_korekta_roznicy_kursowej_zdjeta": "Zdjęcie korekty wartości środka trwałego o różnicę kursową",
    "status_osoby_zapisany": "Zapisano status osoby",
    "status_roku_poprzedniego": "Zapisano status roku poprzedniego",
    "stopa_wypadkowa_skorygowana": "Skorygowano stopę wypadkową",
    "stopa_wypadkowa_zakonczona": "Zakończono stopę wypadkową",
    "stopa_wypadkowa_zapisana": "Zapisano stopę wypadkową",
    "storno_czerwone": "Wystornowano dekret",
    "storno_zakupu_kpir": "Wystornowano zakup w KPiR",
    "strata_odliczenie_dodane": "Dodano odliczenie straty",
    "strata_odliczenie_usuniete": "Usunięto odliczenie straty",
    "strata_z_lat_dodana": "Dodano stratę z lat ubiegłych",
    "strata_z_lat_usunieta": "Usunięto stratę z lat ubiegłych",
    "strata_z_lat_wyliczona": "Wpisano stratę z lat ubiegłych wyliczoną z ksiąg",
    "szablon_cykliczny_dodany": "Dodano szablon cykliczny",
    "szablon_cykliczny_plany_znaczniki": "Zapisano znaczniki planów szablonu cyklicznego",
    "szablon_cykliczny_wznowiony": "Wznowiono szablon cykliczny",
    "szablon_cykliczny_zatrzymany": "Zatrzymano szablon cykliczny",
    "szablon_cykliczny_znaczniki": "Zapisano znaczniki szablonu cyklicznego",
    "teka_ksiegowa": "Przygotowano tekę dla księgowej",
    "ubezpieczony_dezaktywowany": "Dezaktywowano ubezpieczonego",
    "ubezpieczony_poprawiony": "Poprawiono dane osoby ubezpieczonej",
    "ubezpieczony_przywrocony": "Przywrócono ubezpieczonego",
    "ubezpieczony_zapisany": "Zapisano ubezpieczonego",
    "ulga_pit36_dodana": "Dodano ulgę PIT-36",
    "ulga_pit36_usunieta": "Usunięto ulgę PIT-36",
    "ulga_skladkowa_usunieta": "Usunięto ulgę składkową",
    "ulga_skladkowa_zapisana": "Zapisano ulgę składkową",
    "umowa_placowa_skorygowana": "Skorygowano umowę płacową",
    "umowa_placowa_zakonczona": "Zakończono umowę płacową",
    "umowa_placowa_zapisana": "Zapisano umowę płacową",
    "umowa_zamknieta": "Zamknięto umowę",
    "umowa_zapisana": "Zapisano umowę",
    "ustalenie_polityki_rachunkowosci": "Ustalono politykę rachunkowości",
    "ustalenie_profilu_cit": "Ustalono profil CIT",
    "ustalenie_statusu_vat_spolki": "Ustalono status VAT spółki",
    "ustalenie_stawki_amortyzacji_bilansowej": "Ustalono stawkę amortyzacji bilansowej",
    "ustawienia_zapisz_dane_firmy": "Zapisano dane firmy w ustawieniach",
    "ustawienie_danych_samochodu": "Ustawiono dane samochodu",
    "ustawienie_wynagrodzenia_natury": "Ustawiono wynagrodzenie w naturze",
    "usuniecie_okresu_obrotowego": "Usunięto okres obrotowy",
    "usuniecie_raportu_kasy": "Usunięto raport kasy",
    "usuniecie_roznicy_podatkowej": "Usunięto różnicę podatkową",
    "utworzenie_dekretu": "Utworzono dekret",
    "uzupelnienie_danych_jpk_st": "Uzupełniono dane JPK_ST",
    "uzupelnienie_dowodu": "Uzupełniono dowód dekretu",
    "uzupelnienie_kol3_nr_ksef": "Uzupełniono numer KSeF w kolumnie 3 KPiR",
    "uzupelnienie_roznicy_podatkowej": "Uzupełniono różnicę podatkową",
    "uzupelnienie_waluty_wyciagu": "Uzupełniono walutę wyciągu bankowego",
    "vat_kasowy_zaplata": "Zapisano zapłatę w VAT kasowym",
    "vat_kasowy_zaplata_cofnieta": "Cofnięto zapłatę w VAT kasowym",
    "vat_kasowy_zaplata_zakup": "Zapisano zapłatę zakupu w VAT kasowym",
    "vat_ue_wygenerowana": "Wygenerowano deklarację VAT UE",
    "vat_ue_call_off_odnotowana": "Odnotowano korektę call-off w informacji VAT UE",
    "weryfikacja_rachunku": "Zapytano wykaz podatników VAT o rachunek",
    "wezwanie_wystawiono": "Wystawiono wezwanie",
    "wniosek_rachunek_vat_dodany": "Dodano wniosek o rachunek VAT",
    "wniosek_rachunek_vat_postanowienie": "Zapisano postanowienie w sprawie rachunku VAT",
    "wniosek_wyrownania_macierzynskiego_cofniety": "Cofnięto wniosek o wyrównanie macierzyńskiego",
    "wplata_dowiazana_do_wyciagu": "Powiązano wpłatę z wyciągiem",
    "wplata_odpieta_od_wyciagu": "Odpięto wpłatę od wyciągu",
    "wplata_okres_ustalony": "Ustalono okres wpłaty",
    "wplata_przeklasyfikowana": "Przeklasyfikowano wpłatę",
    "wplata_rozdzielona": "Rozdzielono wpłatę na faktury",
    "wplata_usunieta": "Usunięto wpłatę",
    "wplata_zapisana": "Zapisano wpłatę",
    "wycena_zobowiazania": "Wyceniono zobowiązanie",
    "wyciag_pozycja_rozpieta_przy_wycofaniu": "Rozpięto pozycję wyciągu przy wycofaniu",
    "wynagrodzenie_platnika_ujeto": "Ujęto wynagrodzenie płatnika",
    "wynagrodzenie_platnika_ujeto_recznie": "Ujęto wynagrodzenie płatnika ręcznie",
    "wyplata_wspolnika_usuniecie": "Usunięto wypłatę wspólnika",
    "wyposazenie_dodane": "Dodano wyposażenie",
    "wyposazenie_zlikwidowane": "Zlikwidowano wyposażenie",
    "wyrownanie_macierzynskiego_zlozone": "Złożono wyrównanie macierzyńskiego",
    "wysylka_jpk_v7k": "Zapisano wysyłkę JPK_V7K",
    "wysylka_jpk_v7k.dopytanie": "Dopytano o wynik wysyłki JPK_V7K",
    "wysylka_jpk_v7k.odrzucona": "Bramka odrzuciła wysyłkę JPK_V7K",
    "wysylka_jpk_v7m": "Zapisano wysyłkę JPK_V7M",
    "wysylka_jpk_v7m.dopytanie": "Dopytano o wynik wysyłki JPK_V7M",
    "wysylka_jpk_v7m.odrzucona": "Bramka odrzuciła wysyłkę JPK_V7M",
    "zakup_data_wykonania_z_xml": "Ustawiono datę wykonania zakupu z XML",
    "zakup_nie_srodek": "Oznaczono zakup jako niebędący środkiem trwałym",
    "zakup_reprezentacja_ustawiona": "Zapisano, czy zakup jest reprezentacją",
    "zakup_zwiazany_ze_sprzedaza_cofniety": "Cofnięto oznaczenie zakupu związanego ze sprzedażą",
    "zakup_zwiazany_ze_sprzedaza_ustawiony": "Oznaczono zakup jako związany ze sprzedażą",
    "zaliczka_ruch_wyciagu_storno": "Wystornowano ruch zaliczki z wyciągu",
    "zaliczka_ruch_wyciagu_zastapienie": "Zastąpiono ruch zaliczki z wyciągu",
    "zaliczka_uproszczona_podstawa": "Zapisano podstawę zaliczki uproszczonej",
    "zamkniecie_konta": "Zamknięto konto",
    "zamkniecie_miesiaca": "Zamknięto miesiąc",
    "zamkniecie_miesiaca.mimo_ostrzezen": "Zamknięto miesiąc mimo ostrzeżeń",
    "zamkniecie_okresu_obrotowego": "Zamknięto okres obrotowy",
    "zamkniecie_roku": "Zamknięto rok",
    "nadplata_zwrot_odnotowany": "Odnotowano zwrot nadpłaty VAT",
    "nadplata_zwrot_usuniety": "Usunięto zwrot nadpłaty VAT",
    "zapis_raportu_kasy": "Zapisano raport kasy",
    "zapis_roznicy_podatkowej": "Zapisano różnicę podatkową",
    "zaplata_bez_rachunku": "Zapisano zapłatę bez rachunku",
    "zaplata_bez_rachunku_cofnieta": "Cofnięto zapłatę bez rachunku",
    "zaplata_rozdzial_cofniety": "Cofnięto rozdział zapłaty",
    "zaplata_rozdzielona": "Rozdzielono zapłatę na faktury zakupu",
    "zasianie_planu_kont": "Zasiano plan kont",
    "zastapienie_polityki_rachunkowosci": "Zastąpiono politykę rachunkowości",
    "zatwierdzenie_dekretu": "Zatwierdzono dekret",
    "zawiadomienie_zaw_nr": "Zapisano zawiadomienie ZAW-NR",
    "zawiadomienie_zaw_nr_usuniete": "Usunięto zawiadomienie ZAW-NR",
    "zawieszenie_przychody_kasowe": "Zapisano, czy przychody z okresu zawieszenia są kasowe",
    "zawieszenie_usuniete": "Usunięto zawieszenie działalności",
    "zawieszenie_wznowione": "Wznowiono działalność po zawieszeniu",
    "zawieszenie_zapisane": "Zapisano zawieszenie działalności",
    "zbycie_skladnika_majatku": "Zapisano zbycie składnika majątku",
    "zdalne.rezerwacja": "Zlecenie z okna: przyjęte do wykonania",
    "zdalne.zakonczenie": "Zlecenie z okna: zakończone",
    "zerowa_sprzedaz_vat_cofnieta": "Cofnięto zerową sprzedaż VAT",
    "zerowa_sprzedaz_vat_potwierdzona": "Potwierdzono zerową sprzedaż VAT",
    "zeznanie_pit36.dziecko.scalenie_powtorki": "Scalono powtórzone wpisy dziecka w PIT-36",
    "zeznanie_pit36_zapisane": "Zapisano XML PIT-36",
    "zeznanie_pit36l_zapisane": "Zapisano XML PIT-36L",
    "zfss_dobrowolny_ustawiony": "Ustawiono dobrowolny ZFŚS",
    "zgloszenie_zus_zapisane": "Zapisano zgłoszenie ZUS",
    "zlozenie_odnotowane": "Odnotowano złożenie",
    "zlozenie_status_zmieniony": "Zmieniono status złożenia",
    "zlozenie_potwierdzenie_uzupelnione": "Uzupełniono potwierdzenie złożenia",
    "zmiana_rolnika_rr": "Zmieniono dane rolnika ryczałtowego",
    "zmiana_stawki_amortyzacji_na_rok": "Zmieniono stawkę amortyzacji na rok",
    "znacznik_fep_ustawiony": "Ustawiono znacznik FEP",
    "znacznik_fep_zakonczony": "Zakończono znacznik FEP",
    "znacznik_jpk_kr": "Ustawiono znacznik JPK KR",
    "znacznik_mpp_ustawiony": "Ustawiono znacznik MPP",
    "znacznik_niepelnosprawnosci_usuniety": "Usunięto znacznik niepełnosprawności",
    "znacznik_niepelnosprawnosci_zamkniety": "Zamknięto znacznik niepełnosprawności",
    "znacznik_niepelnosprawnosci_zapisany": "Zapisano znacznik niepełnosprawności",
    "zwolnienie_art21_zapisane": "Zapisano zwolnienie art. 21",
    "zwolnienie_sme_dezaktywacja": "Dezaktywowano zwolnienie SME",
    "zwolnienie_sme_rezygnacja": "Zrezygnowano ze zwolnienia SME",
    "zwolnienie_sme_uprzednie_powiadomienie": "Zapisano uprzednie powiadomienie o zwolnieniu SME",
    "zwolnienie_sme_zapisane": "Zapisano zwolnienie SME",
    "zwrot_rr_w_koszcie": "Ujęto zwrot RR w kosztach",
}

#: Pełne zdania dla nieudanych prób (`.nieudana`), klucz to podstawa bez sufiksu. Nazwa z sufiksem, której tu nie ma,
#: dostaje w `opis_operacji` przedrostek „Nieudana próba: ” przed zwykły opis. Test pilnuje wpisów dla baz zapisu.
OPISY_NIEUDANYCH: dict[str, str] = {
    "backup_pliki": "Nie udało się wysłać plików kopii zapasowej",
    "backup_testuj_odtworzenie": "Próba odtworzenia z kopii zapasowej nie powiodła się",
    "backup_wyslij": "Nie udało się wysłać kopii zapasowej",
    "faktura_dekretacja": "Nie udało się zadekretować faktury",
    "faktura_dokonczenie_dekretacji": "Nie udało się dokończyć dekretacji faktury",
    "faktura_dokonczenie_ksiegowania": "Nie udało się dokończyć księgowania faktury",
    "faktura_email_wyslana": "Wysyłka faktury e-mailem nieudana albo niepotwierdzona",
    "faktura_korygujaca_zaksiegowanie": "Nie udało się zaksięgować faktury korygującej",
    "faktura_zaksiegowanie": "Nie udało się zaksięgować faktury sprzedaży",
    "ksiegowanie_faktury_zakupu": "Nie udało się zaksięgować faktury zakupu w KPiR",
    "podsumowanie_email_wyslane": "Wysyłka podsumowania e-mailem nieudana albo niepotwierdzona",
}

#: Encje dziennika (kolumna „Typ — czego dotyczy” i filtr) po polsku. Jedna mapa dla okna, strony i listy „Powiązane”
#: w oknie Dokumenty; nieznana encja zostaje surowa.
ETYKIETY_ENCJI: dict[str, str] = {
    "aktualizacja": "Aktualizacja programu",
    "backup": "Kopia zapasowa",
    "bank_regula": "Reguła bankowa",
    "bank_wyciag": "Wyciąg bankowy",
    "cit8": "CIT-8",
    "cit8_odpowiedz": "Odpowiedź do CIT-8",
    "cit_odliczenie_straty": "Odliczenie straty CIT",
    "cit_strata": "Strata CIT",
    "czynnosc_cywilnoprawna": "Czynność cywilnoprawna",
    "decyzja_organu": "Decyzja organu",
    "decyzja_organu_wplata": "Wpłata z decyzji organu",
    "decyzja_paczki": "Odpowiedź w paczce",
    "paczka_miesiaca": "Paczka miesiąca",
    "sytuacja_decyzja": "Decyzja w sprawie podatkowej",
    "sytuacja_odpowiedz": "Odpowiedź w sprawie podatkowej",
    "dekret": "Dekret",
    "dokument": "Dokument",
    "dowod_wdt_eksportu": "Dowód WDT/eksportu",
    "dowod_wywozu_przemieszczenia": "Dowód wywozu (przemieszczenie)",
    "dywidenda": "Dywidenda",
    "dzialalnosc": "Działalność",
    "dziennik": "Dziennik",
    "edeklaracje_wysylka": "Wysyłka e-Deklaracji",
    "ekwiwalent_urlopu_listy": "Ekwiwalent urlopu",
    "estonski_cit8e": "CIT-8E",
    "estonski_oswiadczenie": "Oświadczenie (estoński CIT)",
    "estonski_podstawa": "Podstawa (estoński CIT)",
    "estonski_status_roku": "Status roku (estoński CIT)",
    "estonski_zawiadomienie": "Zawiadomienie (estoński CIT)",
    "ewidencja_czasu_pracy_listy": "Ewidencja czasu pracy",
    "faktura_import": "Import faktury",
    "faktura_rr": "Faktura RR",
    "faktura_sprzedazy": "Faktura sprzedaży",
    "faktura_zakupu": "Faktura zakupu",
    "informacja_pit": "Informacja PIT",
    "ioss_brak_sprzedazy": "Brak sprzedaży IOSS",
    "ioss_zestawienie": "Zestawienie IOSS",
    "interpretacja_indywidualna": "Interpretacja indywidualna",
    "iwa_ciaglosc_zgloszenia": "Ciągłość zgłoszenia IWA",
    "jpk_ewp": "JPK EWP",
    "jpk_kr_pd": "JPK_KR_PD",
    "jpk_kr_pd_zakres": "Zakres JPK_KR_PD",
    "jpk_kr_pd_zera": "Zerowe pozycje JPK_KR_PD",
    "jpk_nadwyzka_otwarcia": "Nadwyżka otwarcia JPK",
    "jpk_pkpir": "JPK_PKPIR",
    "jpk_st": "JPK_ST",
    "jpk_v7k": "JPK_V7K",
    "jpk_v7k_deklaracja": "Deklaracja JPK_V7K",
    "jpk_v7k_wysylka": "Wysyłka JPK_V7K",
    "jpk_v7m": "JPK_V7M",
    "jpk_v7m_deklaracja": "Deklaracja JPK_V7M",
    "jpk_v7m_wysylka": "Wysyłka JPK_V7M",
    "kalendarz": "Kalendarz",
    "kolejka_zadan": "Zadanie w kolejce",
    "konto": "Konto",
    "kontrahenci": "Kontrahent",
    "kontrahenci_cache": "Pamięć kontrahentów",
    "kontrahent_powiazany": "Powiązany kontrahent",
    "kontrola_miesiaca": "Kontrola miesiąca",
    "kpir_wpis": "Wpis KPiR",
    "ksef": "KSeF",
    "ksef_identyfikator_zbiorczy": "Identyfikator zbiorczy KSeF",
    "ksef_pull": "Pobranie z KSeF",
    "kurs_ebc_waluty": "Kurs EBC",
    "kurs_euro_sme": "Kurs euro (SME)",
    "kurs_nbp": "Kurs NBP",
    "likwidacja": "Likwidacja",
    "lista_plac": "Lista płac",
    "mail": "E-mail",
    "mdr_informacja": "Informacja MDR",
    "monitoring_potwierdzenia": "Potwierdzenie monitoringu",
    "nieobecnosc_listy_plac": "Nieobecność na liście płac",
    "nieobecnosc_zus_rsa": "Nieobecność ZUS RSA",
    "obnizenie_zobowiazania_vat": "Obniżenie zobowiązania VAT",
    "odrzucona_propozycja_reguly": "Odrzucona propozycja reguły",
    "odsetki_wspolnika": "Odsetki wspólnika",
    "okres_obrotowy": "Okres obrotowy",
    "okres_ubezpieczenia": "Okres ubezpieczenia",
    "okres_wspolnika": "Okres wspólnika",
    "okres_zawieszenia": "Okres zawieszenia",
    "osoba_odpowiedzialna_ksiag": "Osoba odpowiedzialna za księgi",
    "oss_kurs_ebc": "Kurs EBC (OSS)",
    "oss_kwota_spoza_faktur": "Sprzedaż spoza faktur (OSS)",
    "oss_rejestracja": "Rejestracja OSS",
    "pelnomocnictwo": "Pełnomocnictwo",
    "pismo_organu": "Pismo",
    "pit4r": "PIT-4R",
    "pit8ar": "PIT-8AR",
    "plan_faktury": "Plan faktury",
    "plik_oczekujacy": "Plik oczekujący na zapis",
    "pkd_potwierdzenie": "Potwierdzenie PKD",
    "podatek_lokalny": "Podatek lokalny",
    "podmiot": "Podmiot",
    "podstawa_etatu": "Podstawa etatu",
    "podstawa_mzp_roku": "Podstawa MZP roku",
    "podsumowanie": "Podsumowanie",
    "polecenie_zdalne": "Zlecenie z okna",
    "polityka_rachunkowosci": "Polityka rachunkowości",
    "pominiecie_faktury_zakupu": "Pominięcie faktury zakupu",
    "postepowanie_podatkowe": "Postępowanie podatkowe",
    "pozycja_kartoteki": "Pozycja kartoteki",
    "pozycja_listy_plac": "Pozycja listy płac",
    "pozyczka_wspolnika": "Pożyczka wspólnika",
    "proba_wysylki_jpk": "Próba wysyłki JPK_V7M",
    "proba_wysylki_jpk_v7k": "Próba wysyłki JPK_V7K",
    "profil_cit": "Profil CIT",
    "profil_podatkowy": "Profil podatkowy",
    "profil_vat_spolki": "Status VAT spółki",
    "przeksztalcenie": "Przekształcenie",
    "przelew": "Przelew",
    "rachunek_bankowy": "Rachunek bankowy",
    "regula_zakupu": "Reguła zakupu",
    "regula_konta_zakupu": "Reguła konta kosztu zakupu",
    "rejestr_vat_call_off": "Wysyłka call-off (rejestr VAT)",
    "rejestr_vat_call_off_zdarzenie": "Zdarzenie wysyłki call-off (rejestr VAT)",
    "rejestr_vat_nabycie_towarow": "Nabycie towarów (rejestr VAT)",
    "rejestr_vat_przemieszczenie": "Przemieszczenie (rejestr VAT)",
    "rejestr_vat_raport_kasy": "Raport kasy (rejestr VAT)",
    "rejestr_vat_sprzedaz": "Sprzedaż (rejestr VAT)",
    "rejestr_vat_srodek_korekty": "Korekta środka trwałego (rejestr VAT)",
    "rejestr_vat_srodek_nabycia": "Nabycie środka trwałego (rejestr VAT)",
    "rejestr_vat_wewnetrzny": "Dokument wewnętrzny (rejestr VAT)",
    "rejestr_vat_zakup": "Zakup (rejestr VAT)",
    "remanent": "Remanent",
    "remanent_miesieczny": "Remanent miesięczny",
    "rezydencja_odbiorcy": "Rezydencja odbiorcy",
    "rok_podatkowy": "Rok podatkowy",
    "rolnik_ryczaltowy": "Rolnik ryczałtowy",
    "rozliczenie_miesiaca": "Rozliczenie miesiąca",
    "rozliczenie_rozrachunku": "Rozliczenie rozrachunku",
    "rozrachunek": "Rozrachunek",
    "roznica_kursowa": "Różnica kursowa",
    "roznica_podatkowa": "Różnica podatkowa",
    "rozstrzygniecie_duplikatu": "Rozstrzygnięcie duplikatu",
    "ryczalt_pit28": "PIT-28 (ryczałt)",
    "ryczalt_przychod": "Przychód ryczałtu",
    "ryczalt_przychod_roku": "Kompletność przychodu roku ryczałtu",
    "schema_migrations": "Migracja bazy",
    "skladka_reczna_miesiaca": "Składka ręczna za miesiąc",
    "skladki_wspolnika_spolki": "Składki wspólnika spółki",
    "sme_informacja_zlozona": "Informacja SME",
    "sprawozdanie": "Sprawozdanie",
    "srodek_trwaly": "Środek trwały",
    "status_poprzedniego_roku": "Status poprzedniego roku",
    "stawka_krajowa_pozycji": "Stawka krajowa pozycji",
    "stopa_wypadkowa_platnika": "Stopa wypadkowa płatnika",
    "strata_odliczenie": "Odliczenie straty",
    "strata_z_lat": "Strata z lat ubiegłych",
    "szablon_cykliczny": "Szablon cykliczny",
    "teka_ksiegowa": "Teka dla księgowej",
    "ubezpieczony": "Ubezpieczony",
    "ubezpieczony_fep": "Ubezpieczony (FEP)",
    "ulga_skladkowa": "Ulga składkowa",
    "umowa": "Umowa",
    "umowa_placowa": "Umowa płacowa",
    "ustawienia": "Ustawienia",
    "vat_ue_informacja": "Informacja VAT UE",
    "weryfikacja_rachunku": "Weryfikacja rachunku",
    "wezwanie": "Wezwanie",
    "wniosek_rachunek_vat": "Wniosek o rachunek VAT",
    "wniosek_wyrownania_macierzynskiego": "Wniosek o wyrównanie macierzyńskiego",
    "wplata": "Wpłata",
    "wspolnik_spolki": "Wspólnik spółki",
    "wspolnik_zgloszenie": "Zgłoszenie wspólnika",
    "wycena_zobowiazania": "Wycena zobowiązania",
    "wyciag_bankowy": "Wyciąg bankowy",
    "wyciag_pozycja": "Pozycja wyciągu",
    "wynagrodzenie_platnika_dra": "Wynagrodzenie płatnika (DRA)",
    "wyposazenie": "Wyposażenie",
    "zakup_zwiazany_ze_sprzedaza": "Zakup związany ze sprzedażą",
    "zaliczka_wspolnika": "Zaliczka wspólnika",
    "zamkniecie_miesiaca": "Zamknięcie miesiąca",
    "zamkniecie_roku": "Zamknięcie roku",
    "zaplata_bez_rachunku": "Zapłata bez rachunku",
    "zawiadomienie_zaw_nr": "Zawiadomienie ZAW-NR",
    "zdarzenie_podmiotu": "Zdarzenie spółki",
    "zerowa_sprzedaz_vat": "Zerowa sprzedaż VAT",
    "zeznanie": "Zeznanie roczne",
    "nadplata_zwrot": "Zwrot nadpłaty VAT",
    "zeznanie_pit36_dane": "Dane zeznania PIT-36",
    "zeznanie_pit36_dziecko": "Dziecko w zeznaniu PIT-36",
    "zeznanie_pit36_ulga": "Ulga w zeznaniu PIT-36",
    "zfss_fundusz": "Fundusz ZFŚS",
    "zgloszenie_zus": "Zgłoszenie ZUS",
    "zlozenie": "Złożenie",
    "znacznik_niepelnosprawnosci": "Znacznik niepełnosprawności",
    "zmiana_danych_podmiotu": "Zmiana danych podmiotu",
    "zus_brak_wyplat": "Brak wypłat (ZUS)",
    "zwolnienie_sme": "Zwolnienie SME",
}

#: Źródło polecenia (kolumna „Źródło”). Nieznane źródło zostaje bez zmian.
OPISY_ZRODEL: dict[str, str] = {
    "cli": "wiersz poleceń",
    "gui": "okno",
    "web": "strona",
    "worker": "zadanie w tle",
    "test": "test",
    "auto": "automatycznie",
}

#: Klucze pól `dane_przed`/`dane_po` po polsku. Nieznany klucz zostaje bez zmian, więc żadne pole nie znika.
NAZWY_POL_DANYCH: dict[str, str] = {
    "blad": "błąd",
    "data": "data",
    "faktura_id": "faktura (id)",
    "faktura_zakupu_id": "faktura zakupu (id)",
    "id": "id",
    "karta": "karta",
    "klucz": "sytuacja",
    "fakt": "pytanie",
    "rodzaj": "rodzaj decyzji",
    "wyjscie": "wyjście",
    "przypomnij_od": "przypomnij od",
    "kod_stanu": "kod stanu",
    "ile_kont": "liczba kont",
    "kpir_wpis_id": "wpis KPiR (id)",
    "kwota": "kwota",
    "liczba_wpisow": "liczba wpisów",
    "miesiac": "miesiąc",
    "nip": "NIP",
    "nip_kontrahenta": "NIP kontrahenta",
    "numer": "numer",
    "okres": "okres",
    "powod": "powód",
    "request_id": "identyfikator zapytania",
    "rok": "rok",
    "srodowisko": "środowisko",
    "status": "status",
    "suma_kontrolna": "suma kontrolna",
    "uzasadnienie": "uzasadnienie",
    "wartosc": "wartość",
    "wersja_regul": "wersja reguł",
    "wynik": "wynik",
}


def opis_operacji(operacja: str) -> str:
    """Operacja z dziennika po polsku, z opisem tego, co się stało; nieznana zostaje bez zmian.
    Sufiks `.nieudana` (wpis nieudanej próby) bierze pełne zdanie z `OPISY_NIEUDANYCH`, a gdy go tam nie ma,
    idzie przed zwykły opis jako „Nieudana próba: ”."""
    podstawa, kropka, sufiks = operacja.partition(".nieudana")
    if kropka and not sufiks and podstawa in OPISY_NIEUDANYCH:
        return OPISY_NIEUDANYCH[podstawa]
    opis = OPISY_OPERACJI.get(podstawa)
    if opis is None:
        return operacja
    if kropka and not sufiks:
        return f"Nieudana próba: {opis}"
    return opis


def opis_encji(encja: str) -> str:
    """Encja z dziennika po polsku; nieznana zostaje bez zmian."""
    return ETYKIETY_ENCJI.get(encja, encja)


def opis_zrodla(zrodlo: str) -> str:
    """Źródło polecenia po polsku; nieznane zostaje bez zmian."""
    return OPISY_ZRODEL.get(zrodlo, zrodlo)


def _wartosc_tekst(wartosc: object) -> str:
    if wartosc is None:
        return "brak"
    if wartosc is True:
        return "tak"
    if wartosc is False:
        return "nie"
    if isinstance(wartosc, str):
        return wartosc
    return json.dumps(wartosc, ensure_ascii=False)


def opis_danych(surowy: str) -> str:
    """Stan z dziennika (`dane_przed` / `dane_po`) jako wiersze „nazwa: wartość”.

    Każde pole zostaje: klucz idzie przez `NAZWY_POL_DANYCH`, a gdy go tam nie ma, zostaje surowy.
    Gdy zapis nie jest obiektem JSON, zwracany jest tekst bez zmian, żeby nic nie zniknęło."""
    if not surowy:
        return "—"
    try:
        dane = json.loads(surowy)
    except json.JSONDecodeError:
        return surowy
    if not isinstance(dane, dict):
        return surowy
    wiersze = [
        f"  {NAZWY_POL_DANYCH.get(klucz, klucz)}: {_wartosc_tekst(wartosc)}"
        for klucz, wartosc in dane.items()
    ]
    return "\n".join(wiersze) or "—"


def _klucz_sortowania(napis: str) -> str:
    """Porządek polski w przybliżeniu: bez ogonków i kreski w „ł”, bez wielkości liter."""
    bez_ogonkow = unicodedata.normalize("NFKD", napis.replace("ł", "l").replace("Ł", "L"))
    return "".join(znak for znak in bez_ogonkow if not unicodedata.combining(znak)).casefold()


def opcje_filtru(wartosci: Iterable[str], opis: Callable[[str], str]) -> tuple[tuple[str, str], ...]:
    """Pozycje listy filtru jako pary (wartość, napis). Wartość zostaje surowa (to ona idzie do
    `FiltrHistorii`), napis jest polski i decyduje o kolejności. Pierwsza zawsze „Wszystkie” z pustą wartością."""
    pozycje = sorted(((opis(wartosc), wartosc) for wartosc in wartosci), key=lambda p: _klucz_sortowania(p[0]))
    return ("", NAPIS_WSZYSTKIE), *((wartosc, napis) for napis, wartosc in pozycje)


def opcje_okresu(okresy: Iterable[str]) -> tuple[tuple[str, str], ...]:
    """Pozycje filtru „Okres”: napis to sam okres, a kolejność zostaje ta z `dostepne_okresy` (od najnowszego)."""
    return ("", NAPIS_WSZYSTKIE), *((okres, okres) for okres in okresy)

#: Filtr „Status" ekranu Historia. Rozstrzygnięcie po SUFIKSIE operacji,
#: nie po osobnej kolumnie: `core.dziennik.zapisz_probe` dokleja
#: `.nieudana` do nazwy operacji i to jest jedyny zapisany w bazie ślad
#: rozróżnienia „co się stało" od „czego spróbowano i nie wyszło".
#: Sufiksy kroków, które się nie udały (`_SUFIKSY_NIEUDANYCH`), też są tu: odrzucona przez bramkę,
#: odmowa wpisu w KPiR i zapis niedokończony. Patrz `_udana`.
Status = Literal["wszystkie", "udane", "nieudane"]


@dataclass(frozen=True)
class FiltrHistorii:
    """Pięć osi zawężania listy. Pusty napis znaczy „nie zawężaj" — nie
    „szukaj pustego napisu". Domyślny `FiltrHistorii` przepuszcza
    wszystko, więc `strona(conn)` bez argumentów daje całą historię."""

    #: 'RRRR-MM' w czasie polskim. `dziennik_zdarzen` nie ma kolumny okresu,
    #: a `ts` jest w UTC: miesiąc to miesiąc czasu polskiego, bo tak czyta go
    #: właściciel. Granice `ts` liczy `poczatek_okresu_utc`. To ŚWIADOMIE nie jest
    #: to samo co okres rozliczeniowy dokumentu: zaksięgowanie lipca zrobione
    #: w sierpniu wpada do sierpnia, bo w sierpniu się zdarzyło.
    okres: str = ""
    #: Nazwa tabeli/encji (`kpir_wpis`, `faktura_sprzedazy`, …) — filtr
    #: „Typ" w wariancie grubszym.
    encja: str = ""
    #: Dokładna nazwa operacji, RAZEM z ewentualnym sufiksem `.nieudana`
    #: — filtr „Typ" w wariancie dokładnym.
    operacja: str = ""
    #: `Kontekst.source` z koperty (`core.kontekst`): 'gui', 'cli', …
    #: Wpisy sprzed migracji 0016 i odczyty spoza warstwy usług mają tu
    #: NULL; filtr po źródle ich NIE pokaże i tak ma być — „nie wiadomo,
    #: skąd" nie jest tym samym co „stąd".
    zrodlo: str = ""
    status: Status = "wszystkie"


@dataclass(frozen=True)
class WpisHistorii:
    """Jeden wiersz listy i zarazem komplet panelu szczegółów. Wszystko
    napisami albo `int` — `gui/**` dostaje gotowy tekst, niczego nie
    formatuje samo."""

    id: int
    #: Surowy znacznik z bazy, 'RRRR-MM-DDTGG:MM:SS.sssZ' — do sortowania
    #: i do wiązania z innymi śladami. Ekran pokazuje `data_tekst`.
    ts: str
    #: 'DD.MM.RRRR GG:MM' — postać na ekranie („22.03.2026 10:42").
    #: Pusty, gdy `ts` ma nierozpoznany kształt: lepiej pokazać surowy
    #: `ts` obok pustego pola niż zmyśloną datę.
    data_tekst: str
    #: 'RRRR-MM' w czasie polskim, wyliczone z `ts` tą samą regułą co filtr
    #: `FiltrHistorii.okres`, żeby lista i filtr nie mogły się rozjechać.
    #: Pusty, gdy `ts` nie ma strefy.
    okres: str
    operacja: str
    encja: str
    encja_id: int | None
    #: `False` dla operacji nieudanej, odrzuconej, odmowionej albo niedokończonej (sufiksy
    #: `_SUFIKSY_NIEUDANYCH`, nazwy `_NAZWY_NIEUDANYCH`) i dla zakończenia zlecenia
    #: zdalnego z wynikiem `blad` (patrz `_udana`).
    udana: bool
    zrodlo: str
    #: `Kontekst.reason` — po co operację zrobiono. Pusty, gdy nie podano.
    powod: str
    command_id: str
    #: Surowy JSON z bazy albo pusty napis. Rozpakowanie należy do
    #: ekranu: ten moduł nie wie, które pola wolno pokazać, a które są
    #: danymi wrażliwymi konkretnej encji.
    dane_przed: str
    dane_po: str


@dataclass(frozen=True)
class StronaHistorii:
    wpisy: tuple[WpisHistorii, ...]
    strona: int
    rozmiar_strony: int
    #: Liczba wpisów pasujących do FILTRU, nie liczba wpisów w bazie.
    liczba_wszystkich: int
    liczba_stron: int
    #: „1–5 z 57" — gotowy napis paginatora. Pusty, gdy nie ma czego
    #: numerować.
    zakres_tekst: str
    #: `True` znaczy: filtr wyciął wszystko, ale dziennik NIE jest pusty.
    #: `False` przy pustej liście znaczy: dziennik jest pusty naprawdę.
    #: Dwa różne zdania dla właściciela, dwa różne fakty — patrz docstring
    #: modułu.
    pusta_z_filtru: bool = field(default=False)


_OKRES = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def _znacznik(chwila: datetime) -> str:
    """Zapis granicy tak jak `ts` w dzienniku, żeby porównanie napisów było porównaniem chwil."""
    return chwila.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _zakres_okresu(okres: str) -> tuple[str, str]:
    """Granice `[od, do)` miesiąca `okres` czasu polskiego jako znaczniki UTC."""
    if not _OKRES.fullmatch(okres):
        raise NieprawidloweDaneError(
            f"Okres {okres!r} nie ma postaci RRRR-MM.", kod="historia.okres_niepoprawny"
        )
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    nastepny = f"{rok + 1:04d}-01" if miesiac == 12 else f"{rok:04d}-{miesiac + 1:02d}"
    return _znacznik(poczatek_okresu_utc(okres)), _znacznik(poczatek_okresu_utc(nastepny))


def _warunki(filtr: FiltrHistorii) -> tuple[str, list[object]]:
    """Buduje fragment WHERE i listę parametrów. Zawsze parametryzowane —
    `encja`, `operacja` i `zrodlo` przychodzą z rozwijanych list ekranu,
    ale rozwijana lista nie jest gwarancją, tylko wygodą wołającego."""
    czesci: list[str] = []
    parametry: list[object] = []

    if filtr.okres:
        od, do = _zakres_okresu(filtr.okres)
        czesci.append("ts >= ? AND ts < ?")
        parametry.extend([od, do])
    if filtr.encja:
        czesci.append("encja = ?")
        parametry.append(filtr.encja)
    if filtr.operacja:
        czesci.append("operacja = ?")
        parametry.append(filtr.operacja)
    if filtr.zrodlo:
        czesci.append("source = ?")
        parametry.append(filtr.zrodlo)
    if filtr.status == "nieudane":
        czesci.append(_NIEUDANA_SQL)
    elif filtr.status == "udane":
        czesci.append(f"NOT {_NIEUDANA_SQL}")

    if not czesci:
        return "", parametry
    return " WHERE " + " AND ".join(czesci), parametry


def _tekst(wartosc: object) -> str:
    return "" if wartosc is None else str(wartosc)


#: Zakończenie zlecenia z okna zdalnego zapisuje wykonawca
#: (`klienci/wykonawca_zdalny._zakoncz`) także po odmowie adaptera, pod tą
#: samą nazwą operacji, z `dane_po.wynik` równym `blad`. Sufiks `.nieudana`
#: go nie niesie, więc o nieudaności decyduje ten wynik. Tak zapisane wpisy
#: są już w dzienniku, a dziennik nie jest przepisywany, więc odczyt liczy
#: status z tego wyniku.
_ZAKONCZENIE_ZDALNE = "zdalne.zakonczenie"
#: Sufiksy nazw operacji oznaczające krok, który się nie udał: próbę (`.nieudana`), odrzucenie przez bramkę
#: (`.odrzucona`), odmowę wpisu w KPiR (`.odmowa_kpir`) i zapis niedokończony po wysyłce (`.nie_dokonczono`).
_SUFIKSY_NIEUDANYCH = (".nieudana", ".odrzucona", ".odmowa_kpir", ".nie_dokonczono")
#: Nazwy bez sufiksu, które same niosą nieudany wynik: błąd i porzucenie zadania w kolejce, naprawa skrótu z KSeF,
#: odrzucona przez KSeF faktura i storno odrzuconej faktury.
_NAZWY_NIEUDANYCH = (
    "kolejka_blad",
    "kolejka_porzucono",
    "ksef_pull_naprawa_blad",
    "faktura_odrzucona_ksef",
    "faktura_storno_odrzuconej_nieudane",
)
#: Operacje, których wpis bywa nieudany przez wynik zapisany w `dane_po`: nazwa -> (klucz, wartość porażki).
#: Wpis bez tego klucza (stare zapisy) zostaje udany. JSON `false` w SQLite to 0, stąd `_sql_wartosci`.
_WARUNKI_BLEDU: dict[str, tuple[str, object]] = {
    _ZAKONCZENIE_ZDALNE: ("wynik", "blad"),
    "weryfikacja_rachunku": ("wynik", "blad"),
    "backup_sprawdz_integralnosc": ("wynik", "blad"),
    "edeklaracje_wynik": ("przyjete", False),
}


def _sql_wartosci(wartosc: object) -> str:
    return "0" if wartosc is False else f"'{wartosc}'"


_NIEUDANA_SQL = (
    "("
    + " OR ".join(f"operacja GLOB '*{sufiks}'" for sufiks in _SUFIKSY_NIEUDANYCH)
    + " OR operacja IN ("
    + ", ".join(f"'{nazwa}'" for nazwa in _NAZWY_NIEUDANYCH)
    + ")"
    + "".join(
        f" OR (operacja = '{operacja}' AND COALESCE(json_extract(dane_po, '$.{klucz}'), '') = {_sql_wartosci(zle)})"
        for operacja, (klucz, zle) in _WARUNKI_BLEDU.items()
    )
    + ")"
)


def _udana(operacja: str, dane_po: str) -> bool:
    """Ta sama reguła co `_NIEUDANA_SQL`, liczona po stronie Pythona."""
    if operacja.endswith(_SUFIKSY_NIEUDANYCH) or operacja in _NAZWY_NIEUDANYCH:
        return False
    warunek = _WARUNKI_BLEDU.get(operacja)
    if warunek is None or not dane_po:
        return True
    try:
        dane = json.loads(dane_po)
    except json.JSONDecodeError:
        return True
    if not isinstance(dane, dict):
        return True
    klucz, zle = warunek
    return not (klucz in dane and dane[klucz] == zle)


def _data_tekst(ts: str) -> str:
    """'2026-08-04T14:00:00.000Z' -> '04.08.2026 16:00' (czas polski). Pusty napis, gdy
    znacznik nie ma strefy albo nie jest chwilą — zgadywanie daty w dzienniku audytowym
    jest gorsze niż jej brak."""
    try:
        return czas_w_polsce(ts).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return ""


def _okres_lokalny(ts: str) -> str:
    """'RRRR-MM' czasu polskiego dla `ts`, pusty napis przy znaczniku bez strefy."""
    try:
        return czas_w_polsce(ts).strftime("%Y-%m")
    except ValueError:
        return ""


def _z_wiersza(wiersz: sqlite3.Row) -> WpisHistorii:
    ts = _tekst(wiersz["ts"])
    operacja = _tekst(wiersz["operacja"])
    encja_id = wiersz["encja_id"]
    dane_po = _tekst(wiersz["dane_po"])
    return WpisHistorii(
        id=int(wiersz["id"]),
        ts=ts,
        data_tekst=_data_tekst(ts),
        okres=_okres_lokalny(ts),
        operacja=operacja,
        encja=_tekst(wiersz["encja"]),
        encja_id=None if encja_id is None else int(encja_id),
        udana=_udana(operacja, dane_po),
        zrodlo=_tekst(wiersz["source"]),
        powod=_tekst(wiersz["reason"]),
        command_id=_tekst(wiersz["command_id"]),
        dane_przed=_tekst(wiersz["dane_przed"]),
        dane_po=dane_po,
    )


def strona(
    conn: sqlite3.Connection,
    *,
    filtr: FiltrHistorii | None = None,
    numer: int = 1,
    rozmiar: int = ROZMIAR_STRONY,
) -> StronaHistorii:
    """Jedna strona historii, od najnowszego wpisu. Nic nie mutuje.

    Kolejność jest malejąca po `id`, nie po `ts`: `id` jest kluczem
    rosnącym monotonicznie w obrębie bazy, a `ts` ma rozdzielczość
    milisekundy i dwa wpisy tej samej transakcji potrafią mieć znacznik
    identyczny. Sortowanie po `ts` postawiłoby je w kolejności zależnej
    od planu zapytania — czyli losowej między wywołaniami. Determinizm
    dwóch identycznych wywołań jest tu kontraktem dziennika audytowego,
    stąd `id`.

    `numer` większy niż `liczba_stron` daje pustą stronę, nie wyjątek:
    tak kończy się każde zawężenie filtru zrobione na dalszej stronie i
    ekran ma to obsłużyć cofnięciem na stronę pierwszą, nie komunikatem
    o błędzie."""
    if numer < 1:
        raise ValueError(f"Numer strony musi być dodatni, dostano {numer}.")
    if rozmiar < 1:
        raise ValueError(f"Rozmiar strony musi być dodatni, dostano {rozmiar}.")

    filtr = filtr or FiltrHistorii()
    conn.row_factory = sqlite3.Row
    where, parametry = _warunki(filtr)

    liczba_wszystkich = int(
        conn.execute(
            f"SELECT count(*) FROM dziennik_zdarzen{where}",  # noqa: S608 — `where` z `_warunki`, parametry osobno
            parametry,
        ).fetchone()[0]
    )
    wiersze = conn.execute(
        f"SELECT * FROM dziennik_zdarzen{where} ORDER BY id DESC LIMIT ? OFFSET ?",  # noqa: S608
        [*parametry, rozmiar, (numer - 1) * rozmiar],
    ).fetchall()

    liczba_stron = (liczba_wszystkich + rozmiar - 1) // rozmiar
    if wiersze:
        od = (numer - 1) * rozmiar + 1
        zakres_tekst = f"{od}–{od + len(wiersze) - 1} z {liczba_wszystkich}"
    else:
        zakres_tekst = ""

    pusta_z_filtru = False
    if not wiersze:
        wszystkie = int(
            conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
        )
        pusta_z_filtru = wszystkie > 0

    return StronaHistorii(
        wpisy=tuple(_z_wiersza(w) for w in wiersze),
        strona=numer,
        rozmiar_strony=rozmiar,
        liczba_wszystkich=liczba_wszystkich,
        liczba_stron=liczba_stron,
        zakres_tekst=zakres_tekst,
        pusta_z_filtru=pusta_z_filtru,
    )


def wpis(conn: sqlite3.Connection, wpis_id: int) -> WpisHistorii | None:
    """Jeden wpis po identyfikatorze — panel „Szczegóły zdarzenia"
    ekranu Historia. `None`, gdy wpisu nie ma: ekran otwarty na starym
    zaznaczeniu po zmianie filtru pyta o wpis, którego nie widać, i to
    nie jest awaria."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE id = ?", (wpis_id,)
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def _kolumna(conn: sqlite3.Connection, sql: str) -> tuple[str, ...]:
    return tuple(str(w[0]) for w in conn.execute(sql).fetchall())


def dostepne_okresy(conn: sqlite3.Connection) -> tuple[str, ...]:
    """'RRRR-MM' każdego miesiąca czasu polskiego, w którym cokolwiek się zdarzyło —
    od najnowszego. Zawartość rozwijanej listy „Okres” bierze się ze STANU dziennika,
    nie z kalendarza: miesiąc bez zdarzeń nie ma czego pokazać i nie ma po co być do wyboru."""
    # Przesunięcie Polski to pełne godziny, więc obcięcie znacznika do godziny
    # (zachowując jego strefę) nie zmienia miesiąca w czasie polskim, a zwija
    # tysiące wpisów z tej samej godziny do jednego klucza. Znacznik bez strefy
    # daje klucz, którego `czas_w_polsce` nie przyjmuje, więc nadal odpada.
    klucze = _kolumna(
        conn,
        "SELECT DISTINCT substr(ts,1,13) || ':00:00' || "
        "CASE WHEN ts LIKE '%Z' THEN 'Z' ELSE substr(ts,-6) END "
        "FROM dziennik_zdarzen",
    )
    okresy = {okres for klucz in klucze if (okres := _okres_lokalny(klucz))}
    return tuple(sorted(okresy, reverse=True))


def dostepne_encje(conn: sqlite3.Connection) -> tuple[str, ...]:
    return _kolumna(
        conn, "SELECT DISTINCT encja FROM dziennik_zdarzen ORDER BY encja"
    )


def dostepne_operacje(conn: sqlite3.Connection) -> tuple[str, ...]:
    return _kolumna(
        conn, "SELECT DISTINCT operacja FROM dziennik_zdarzen ORDER BY operacja"
    )


def dostepne_zrodla(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Źródła z koperty kontekstu. Wpisy z `source IS NULL` (odczyty i
    kod spoza warstwy usług — `core.dziennik._wpisz`) do listy NIE
    wchodzą: pusta pozycja w rozwijanej liście nie zawęża niczego, o
    czym właściciel wiedziałby, co wybiera."""
    return _kolumna(
        conn,
        "SELECT DISTINCT source FROM dziennik_zdarzen "
        "WHERE source IS NOT NULL AND source <> '' ORDER BY source",
    )
