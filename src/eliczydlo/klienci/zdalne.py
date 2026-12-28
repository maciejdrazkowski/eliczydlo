"""Listy wywołań zdalnych okna: co okno robi na lokalnej kopii, co na serwerze.

Okno na laptopie czyta lokalną kopię bazy otwartą tylko do odczytu, a każdy
zapis i każdy odczyt środowiska serwera wykonuje serwer. Ten moduł to zamknięty,
jawny podział nazw adapterów `klienci/polecenia.py` na trzy listy:

- `ODCZYTY_LOKALNE`: wykonywane na kopii, na configu serwera (odczyty z bazy i
  czyste funkcje pomocnicze, np. wydruki kontrolne);
- `ODCZYTY_SERWERA`: odczyty środowiska serwera, którego kopia nie niesie
  (katalog zrzutów, config, rejestr podmiotów, diagnostyka);
- `ZAPISY`: wszystko, co ma skutek trwały (baza albo plik), z opisem
  argumentów, których okno nie wysyła (dokłada je serwer), i argumentów
  plikowych (bajty zamiast ścieżki laptopa).

Funkcja spoza list to odmowa w oknie, nigdy wykonanie lokalne. Adapter, którego
argumentu nie da się przesłać (`Callable`, ścieżka z dysku laptopa), nie jest na żadnej liście i ma
zdalny odpowiednik w `ZASTEPOWANE_ZDALNIE`.

Moduł jest samymi danymi: nie koduje argumentów ani wyników i poza odmową
`OknoError` z `eliczydlo.bledy` niczego nie importuje z programu. Czytają go kodek łącza, wykonawca na serwerze i wątek
okna.
"""

from __future__ import annotations

from eliczydlo.bledy import OknoError

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

#: Okno wysyła plik z laptopa jako bajty, a zdalnie woła się `zastepca` zamiast
#: adaptera (ten sam skutek, argumenty napisowe i bajty).
BAJTY_ZASTEPUJA_WYWOLANIE: Final = "bajty_zastepuja_wywolanie"
#: Okno wysyła plik z laptopa jako bajty; najpierw `zastepca` zapisuje je na
#: serwerze i oddaje ścieżkę serwera, a ta ścieżka idzie w parametrze adaptera.
BAJTY_PRZEZ_ZAPIS: Final = "bajty_przez_zapis"
#: Ścieżka pochodzi z wcześniejszego wyniku serwera (np. `pobierz_stan_kopii`);
#: wykonawca sprawdza, że leży w dozwolonym katalogu serwera.
SCIEZKA_SERWERA: Final = "sciezka_serwera"
#: Okno argumentu nie wysyła: ścieżkę wybiera serwer, tak samo jak wiersz poleceń.
WYBIERA_SERWER: Final = "wybiera_serwer"
#: Ścieżka, która wskazuje miejsce na maszynie okna (np. pusty katalog nowego podmiotu):
#: zdalnie nie ma jak jej przesłać ani wybrać, więc wywołanie przez łącze to odmowa, a nic
#: nie idzie na serwer.
LOKALNY_TYLKO: Final = "lokalny_tylko"

RodzajArgumentuPlikowego = Literal[
    "bajty_zastepuja_wywolanie", "bajty_przez_zapis", "sciezka_serwera", "wybiera_serwer", "lokalny_tylko"
]


@dataclass(frozen=True)
class ArgumentPlikowy:
    """Parametr adaptera, który w oknie jest ścieżką, a przez łącze nie może
    przejść jako ścieżka laptopa. `zastepca` to nazwa adaptera na `ZAPISY`
    (tylko dla rodzajów z bajtami). `nazwa_parametr` to parametr zastępcy, pod
    którym idzie nazwa pliku; domyślnie `nazwa`, a `dodaj_umowe_z_bajtow` ma
    `nazwa_pliku`, bo `nazwa` tam to nazwa umowy."""

    parametr: str
    rodzaj: RodzajArgumentuPlikowego
    zastepca: str | None = None
    nazwa_parametr: str = "nazwa"


@dataclass(frozen=True)
class OpisZapisu:
    """Opis wywołania zapisu przez łącze.

    `dokladane_na_serwerze`: parametry, których okno nie przesyła, bo dokłada je
    wykonawca na serwerze (klient HTTP z poświadczeniami i proxy serwera).
    `pliki`: argumenty plikowe. `poufne`: parametry, których wartość nie może
    trafić do logu, dziennika ani kolejki (dane autoryzujące)."""

    dokladane_na_serwerze: tuple[str, ...] = ()
    pliki: tuple[ArgumentPlikowy, ...] = ()
    poufne: tuple[str, ...] = ()


ODCZYTY_LOKALNE: frozenset[str] = frozenset(
    {
        "dzien_dokumentacji_polityki",
        # Lista odrzuconych faktur do wyboru zastępstwa w formularzach okna i strony.
        "pobierz_odrzucone_faktury",
        "lista_zwrotow_nadplat",
        # Podgląd DRA czyta i liczy bez zapisu pliku (ta sama usługa co zapis, z `zapisz=False`).
        "podglad_dra_kedu",
        # Okno „Rozrachunki…” czyta obie listy jednym odczytem: zdalnie wołany jest adapter, nie funkcja ekranu.
        # Pojedynczych odczytów rozrachunków (lista, rozliczenia, wiekowanie) okno nie woła, więc nie stoją na liście.
        "rozrachunki_i_zapisy",
        "wyceny_zobowiazan",
        "dzien_obowiazku_importu",
        # Skrzynka bez połączenia z serwerem: te same pozycje z kopii, bez certyfikatu KSeF (leży na serwerze).
        "pobierz_skrzynke_pracy_z_kopii",
        # Pulpit bez połączenia: ten sam ekran z kopii laptopa. Zaległości VAT bez XML zakupu są zgłoszone z powodem.
        "pobierz_dane_pulpitu_z_kopii",
        "pobierz_zalegle_terminy",
        # Podgląd spisu liczy wartość i VAT z samych wierszy (bez bazy): okno i strona czytają go też na kopii.
        "sumy_spisu_zakonczenia",
        # Urząd i sprawy: czyste odczyty z bazy i podglądy bez zapisu (pisma, raty, lista spraw).
        "pobierz_sprawy_urzedu",
        "podglad_pisma",
        "organy_z_pism",
        "podglad_rat",
        "liczba_miesiecy_okresu",
        "podsumuj_zaliczkowa_z_formularza",
        "lista_stop_wypadkowych",
        "pobierz_plik_configu_podmiotu",
        "lista_umow_placowych",
        "lista_znacznikow_niepelnosprawnosci",
        "dane_zgloszenia_osoby_stan",
        "lista_umow",
        "lista_pozycji_kartoteki",
        "lista_szablonow_cyklicznych",
        "lista_wyposazenia",
        "zestawienie_pfron",
        "zestawienie_zfss",
        "stan_stop_wypadkowych",
        "pobierz_wykaz_zakonczenia",
        "odpowiedzi_cit8",
        "wiersze_strat_cit8",
        "stan_podatkow_lokalnych",
        "stan_czynnosci_cywilnoprawnych",
        "nieobecnosci_miesiaca_dra",
        "lista_list_plac_ze_stanem",
        "lista_pit11",
        "stan_ryczaltu_dywidendy",
        "wpis_dywidendy",
        "wpisy_wspolnikow",
        "zestawienie_ift1r",
        "lista_rezydencji_odbiorcow",
        "lista_podstaw_etatu",
        "pozycje_listy_plac",
        "wydruk_kontrolny_cit8",
        "wydruk_listy_plac",
        "faktury_zakupu_do_przyjecia_srodka",
        "opisz_danine",
        "pobierz_dane_danina_solidarnosciowa",
        "pobierz_zakupy_przed_utrata",
        "terminy_vat26_pojazdow",
        "lista_faktur_rr",
        "lista_rolnikow_rr",
        "zdania_harmonogramu_vat",
        "zdania_proporcji_vat",
        "zdania_zakupow_bez_zrodla_vat",
        "pobierz_informacje_vat_ue",
        "pobierz_lista_call_off_vat_ue",
        "wydruk_kontrolny_vat_ue",
        # Czysta funkcja: zamienia pole GTU z formularza faktury na kody, bez bazy i bez zapisu.
        "kody_gtu_z_formularza",
        # Czyste funkcje tekstu: odpowiedź JST albo GV i zdanie o zapisie znaczników z wyniku zapisu, bez bazy i bez zapisu.
        "opis_odpowiedzi",
        "opis_zapisu_znacznikow",
        "pozycje_wywozu_ue",
        # Opis przed skasowaniem nabycia albo wycofaniem dowodu: tylko odczyt, okno pyta przed zapisem.
        "opis_nabycia_do_potwierdzenia_ue",
        "opis_dowodu_do_potwierdzenia_ue",
        # Lista otwartych wysyłek czyta kopię bazy; okno i strona pokazują ją przed przejęciem, powrotem albo ustaniem.
        "otwarte_call_off",
        # Przejęcia i powroty z numerami do anulowania: okno pokazuje je przed anulowaniem zdarzenia call-off.
        "zdarzenia_call_off",
        # Lista wyłączeń bez powrotu i ustania tylko czyta rejestr.
        "otwarte_wylaczenia",
        # Odczyty OSS: stan progu i wydruk VIU-DO czytają kopię bazy, bez zapisu.
        "stan_oss",
        "wydruk_viu_do",
        "stan_ioss",
        "wydruk_ioss",
        "ewidencja_ioss",
        "lista_zestawienia_ioss",
        "opis_wpisu_zestawienia_ioss",
        "pobierz_dane_pit36l_roczny",
        "pokaz_ulgi_pit36",
        "lista_decyzji_organu",
        "lista_wnioskow_rachunek_vat",
        "stan_zer_jpk_kr_pd",
        "pobierz_progi",
        "pit28_ryczalt_roku",
        "zaliczka_ryczalt_miesiaca",
        "zaliczka_kwartalna_ryczalt",
        "skladka_zdrowotna_ryczalt_miesiaca",
        "rozliczenie_zdrowotnej_ryczalt_roku",
        "pobierz_dane_profili_podatkowych",
        "lista_postepowan_podatkowych",
        "lista_pozyczek_wspolnika",
        "lista_pelnomocnictw",
        "lista_interpretacji",
        "lista_pism",
        "lista_mdr",
        "lista_zawieszen",
        "lista_zaliczek_bez_przychodu",
        "kurs_malego_podatnika",
        "przychod_malego_podatnika_zdaniem",
        "podstawa_zaliczek_uproszczonych",
        "lista_zaplat_kasowych",
        "pobierz_dane_profili_ubezpieczeniowych",
        "pobierz_dane_rozliczenia_rocznego",
        "pobierz_dane_skladki_zdrowotnej",
        "pobierz_skladke_zdrowotnej_wspolnika",
        "lista_okresow_wspolnika",
        "pobierz_dane_zaliczki",
        "pobierz_decyzje_propozycji_bankowe",
        "pobierz_faktura_do_zaplaty",
        # Pytanie o wysyłkę pokazuje sumy i ostrzeżenie o walucie rachunku; odczyt idzie z kopii laptopa.
        "podsumuj_fakture_z_formularza",
        "pobierz_dokumenty_lezace",
        "pobierz_dokumenty_powiazane",
        "pobierz_dziennik",
        "wspolnicy_spolki",
        "zaliczki_wspolnikow",
        "skladki_wspolnika_spolki",
        "pobierz_ewidencje_roczna_cit",
        "pobierz_ewidencje_ryczalt",
        "pobierz_ewidencje_wplat",
        "pobierz_faktury_do_sprawdzenia_rachunku",
        # Lista zapłat bez rachunku do cofnięcia (okno i strona) czyta kopię bazy; cofnięcie to zapis w `ZAPISY`.
        "pobierz_faktury_z_zaplata_bez_rachunku",
        "pobierz_zawiadomienia_zaw_nr",
        "pobierz_faktury_sprzedazy",
        "pobierz_fakture_sprzedazy",
        "pobierz_dane_zastepczej",
        "pobierz_faktury_do_doslania",
        "pobierz_faktury_zakupu",
        "pobierz_historie_cit",
        "pobierz_historie_profilu_podatkowego",
        "pobierz_historie_ubezpieczenia",
        "pobierz_historie_weryfikacji_rachunku",
        "pobierz_import_historii",
        "pobierz_informacje_pit11",
        "komunikat_kosztu_faktury",
        "pobierz_kandydatow_zlych_dlugow",
        "pobierz_kontrahentow",
        "pobierz_liczniki_bialej_listy",
        "pobierz_miesiace_roku",
        "pobierz_nierozliczone_pozycje_wyciagu",
        "pobierz_zaplaty_bez_daty_zlecenia",
        "pobierz_pary_bez_roznicy_kursowej",
        "pobierz_zaplaty_bez_znacznika_mpp",
        "pobierz_nierozstrzygniete_duplikaty_okresu",
        "pobierz_obroty_i_salda",
        "pobierz_okresy_obrotowe",
        "pobierz_os_podatkow",
        "pobierz_otwarte_proby_ksef",
        "pobierz_plan_kont",
        "pobierz_plan_odpisow",
        "przychody_pit8ar",
        "pobierz_plan_faktury",
        "pobierz_plany_faktur",
        # Stan formularza i lista stałych klientów czytają tylko bazę kopii, bez XML.
        "pobierz_stalych_klientow",
        "pobierz_stan_formularza_faktury",
        "pobierz_polityke_rachunkowosci",
        "pobierz_podpowiedz_reguly_zakupu",
        "pobierz_podsumowanie",
        "pobierz_pozycje_remanentu",
        "pobierz_prog_uzasadnienia_korekty",
        "pobierz_potwierdzenie_stawki_cit",
        "pobierz_profil_cit",
        "pobierz_propozycje_bankowe",
        "pobierz_pominiete_propozycje_bankowe",
        "pobierz_propozycje_regul_zakupu",
        "pobierz_reguly_bankowe",
        "pobierz_regule_obowiazujaca",
        "pobierz_reguly_zakupu",
        "pobierz_reguly_konta",
        "pobierz_remanenty_roku",
        "pobierz_roznice_cit",
        "zaliczki_cit_bez_okresu",
        "pobierz_rozjazdy_sald",
        "pobierz_slowniki_historii",
        "pobierz_sprawozdanie",
        "pobierz_srodki_trwale",
        "pobierz_wpisy_faktur_do_zbycia",
        "pobierz_status_vat_biezacy",
        "pobierz_kartoteke_vat_spolki",
        "pobierz_strone_historii",
        "pobierz_szkic_do_wznowienia",
        "pobierz_wiersze_kontrahentow",
        "pobierz_encje_dla_dokumentu",
        "pobierz_encje_do_powiazania",
        "pobierz_wiersze_ksiegi",
        "pobierz_zrodla_wyliczen",
        "pobierz_wiersze_rachunkow",
        "pobierz_wpis_historii",
        "pobierz_zwolnienie_sme",
        "pobierz_zlozenia_miesiaca",
        "miesiac_listy_dla_dra",
        "miesiac_naleznosci_dla_dra",
        "policz_zaliczke_cit",
        "podglad_importu_faktur",
        "podglad_jpk_z_bajtow",
        "podglad_upo_z_bajtow",
        "porownaj_duplikat_dokumentow",
        "rok_kwoty_autoryzujacej_edeklaracji",
        "uzgodnij_kpir_jpk",
        "wydruk_kontrolny_dra_kedu",
        "wydruk_kontrolny_zgloszenia_zus",
        "wydruk_kod_qr_przelewu",
        "wymog_dra_rca_platnika",
        "wydruk_kontrolny_xml_pit36l",
        "wydruk_kontrolny_xml_pit36",
        "opis_dane_pit36",
        "pola_danych_pit36",
        "pola_podpisu_i_tekstow",
        "tekst_niezgodnosci_ciaglosci",
        "kwota_zlego_dlugu_tekst",
        "pobierz_straty_na_rok",
        "wskazowka_strat",
        "wiersze_roznic_do_poprawy",
        "przypadki_podwyzszenia_stawki",
        "fraza_zamkniecia_szkicu",
        # Podgląd naprawy limitu czyta kopię i niczego nie zapisuje; zatwierdzenie idzie na serwer jako zapis.
        "plan_naprawy_limitu_samochodu",
    }
)

ODCZYTY_SERWERA: frozenset[str] = frozenset(
    {
        # Termin płatności z XML faktury (`zbuduj_raport`), więc odczyt idzie przez serwer.
        "pobierz_sprzedaz_miesiaca",
        # Pozycje z XML i termin dosyłki z przypadku: odczyt idzie przez serwer, bo XML jest tam.
        "pobierz_panel_faktury",
        # Komunikat MPP i tytuł przelewu biorą P_18A i numer KSeF z XML zakupu, którego kopia laptopa nie niesie.
        "pobierz_do_zaplaty",
        # Czyta P_16 z XML zakupów, których plików może nie być na laptopie, więc idzie przez serwer.
        "zdania_zakupow_bez_mk_vat",
        "stan_metody_jpk",
        "pobierz_dane_firmy",
        # Stan i wykaz przekształcenia oraz zestawienie ryczałtu od dochodów spółek czytają stan z serwera, nie z kopii okna, tak jak dane firmy.
        "pobierz_stan_przeksztalcenia",
        "pobierz_wykaz_przeksztalcenia",
        "zestawienie_estonski",
        "oswiadczenia_estonski",
        "ostatni_okres_oswiadczen_estonski",
        "pobierz_stan_zakonczenia",
        "pobierz_diagnostyke",
        "pobierz_opis_srodowiska",
        "pobierz_podmioty_rejestru",
        # Propozycja czyta XML ostatniej faktury nabywcy, a ten plik leży na serwerze.
        "pobierz_propozycje_faktury",
        "pobierz_stan_kopii",
        # Podglądy plików JPK czytają pliki zapisane na serwerze, nie na laptopie: JPK_KR_PD
        # generuje serwer do `biezace/<rok>/jpk`, a kopia laptopa tego katalogu nie ma.
        "podglad_jpk_kr_pd",
        "podglad_jpk_wygenerowanego",
        "podglad_jpk_v7k_wygenerowanego",
        # Podgląd przed zapisem składa bajty z zakupów zapisanych na serwerze. Laptop nie ma tych plików XML,
        # policzyłby inny skrót, więc skrót i kwoty liczy serwer.
        "podglad_przed_jpk_v7m",
        "podglad_przed_jpk_v7k",
        # Skrót pliku wygenerowanego na serwerze: potwierdzenie wysyłki pokazuje ten sam skrót, który wysyłka sprawdzi.
        "skrot_jpk_wygenerowanego",
        "podglad_upo_wysylki",
        # PIT-11 leży w `biezace/<rok>/pit11` na serwerze; kopia laptopa tego katalogu nie ma.
        "plik_pit11",
        # Wezwanie czyta dane faktury z jej XML, a ten plik leży na serwerze; kopia laptopa go nie ma.
        "przygotuj_wezwanie_do_zaplaty",
        # Korekta nabywcy (art. 89b) bierze termin z XML faktury zakupu, a ten plik leży pod ścieżką serwera.
        # Na kopii laptopa korekta by znikała po cichu, więc dane JPK czyta serwer, tak jak sam plik JPK.
        "pobierz_dane_okresu_jpk",
        "pobierz_dane_kwartalu_v7k",
        # Podsumowanie zamknięcia niesie artefakty (JPK, eksport KPiR), a `gotowy` sprawdza dysk serwera,
        # gdzie te pliki leżą; kopia laptopa ich nie ma, więc odczyt idzie na serwer.
        "pobierz_podsumowanie_zamkniecia",
        # Pobranie artefaktu z tej listy wysyła plik z dysku serwera, więc lista artefaktów też idzie na serwer.
        "pobierz_artefakty_miesiaca",
        # Lista dat zdarzeń z numerami wpisów do wycofania: numer ma być ten sam, który widzi serwer.
        "zdarzenia_podmiotu_z_id",
        # Sytuacje liczą zaległości (XML zakupów i faktur leżą na serwerze) i skrzynkę pracy
        # (certyfikat KSeF w sekretach serwera); kopia laptopa tych plików i sekretów nie ma.
        "pobierz_sytuacje",
        "pobierz_karte_sytuacji",
        "katalog_sytuacji",
        # Próba wysyłki leży w bazie serwera; w kopii okna mogłoby jej jeszcze nie być.
        "otwarte_proby_wysylki_jpk",
        # Skrzynka czyta certyfikat KSeF z katalogu sekretów serwera; kopia laptopa sekretów nie ma,
        # więc policzona lokalnie skrzynka ukrywałaby wygasający certyfikat zamiast go pokazać.
        # Bez połączenia okno woła `pobierz_skrzynke_pracy_z_kopii`, który to źródło zgłasza jako niesprawdzone.
        "pobierz_skrzynke_pracy",
        # Odczyty, które przez `zbierz` i korekty art. 89b czytają XML faktur. Na kopii laptopa tych plików nie ma,
        # więc odczyt tam odmawia albo po cichu gubi kwotę. Liczy je serwer.
        "pobierz_wyliczenia_miesiaca",
        "pobierz_platnosci_miesiaca_z_kodem",
        "pobierz_stan_rozliczenia_miesiaca",
        "pobierz_wysylki_miesiaca",
        "pobierz_gotowosc_roku",
        "pobierz_prognoze_gotowki",
        "pobierz_ile_odlozyc",
        "pobierz_zestawienie_nalezne_wplacone",
        "pobierz_dane_platnosci",
        "pobierz_dane_pulpitu",
        "pobierz_stan_sme",
        "lista_obnizen_zobowiazania_vat",
        # Potwierdzenie ponowienia czyta numer, środowisko próby i datę P_1 z bazy serwera, a nie z kopii okna.
        "podsumowanie_ponowienia",
    }
)

_KLIENT_HTTP = ("client",)

#: Zapisy bez argumentów dokładanych na serwerze i bez argumentów plikowych
#: (wszystkie parametry to napisy, liczby, daty, kwoty i dane formularza).
_ZAPISY_PROSTE: tuple[str, ...] = (
    "zapisz_zwrot_nadplaty",
    "usun_zwrot_nadplaty",
    "zaksieguj_dekret",
    "zaksieguj_wykonanie_zaliczki",
    "stornuj_dekret",
    "wycofaj_wiersz_vat_zakupu",
    "uzupelnij_dowod_dekretu",
    "wprowadz_bilans_otwarcia",
    "otworz_rozrachunek",
    "ustal_stawke_amortyzacji_bilansowej",
    "zasiej_plan_kont",
    "potwierdz_zerowa_sprzedaz_vat",
    "cofnij_zerowa_sprzedaz_vat",
    "dodaj_konto",
    "ustaw_konto_sprawozdania",
    "ustaw_status_roku_poprzedniego",
    "ustaw_znacznik_jpk_kr",
    "zamknij_konto",
    "cofnij_decyzje_propozycji_bankowa",
    "rozdziel_zaplate_zakupu",
    "cofnij_rozdzial_zakupu",
    "cofnij_brak_dopasowania",
    "cofnij_pominiecie_faktury_zakupu",
    "cofnij_zwiazek_zakupu",
    "dezaktywuj_rachunek",
    "dodaj_wspolnika_spolki",
    "popraw_kwote_roznicy",
    "popraw_wspolnika_spolki",
    "zakoncz_wspolnika_spolki",
    "usun_wspolnika_spolki",
    "zapisz_skladki_wspolnika_spolki",
    "cit8e_estonski",
    "dodaj_podstawe_estonski",
    "zapisz_odpowiedz_sytuacji",
    "zapisz_decyzje_sytuacji",
    "usun_podstawe_estonski",
    "cofnij_dywidende",
    "zapisz_dywidende",
    "zapisz_odsetki_wspolnika",
    "usun_wpis_wspolnika",
    "zapisz_pozyczke_wspolnika",
    "usun_pozyczke_wspolnika",
    "zapisz_rezydencje_odbiorcy",
    "zapisz_oswiadczenia_estonski",
    "zapisz_status_roku_estonski",
    "zapisz_przeksztalcenia",
    "korekta_przeksztalcenia",
    "zapisz_spis_przeksztalcenia",
    "zaplac_podstawe_estonski",
    "cofnij_wplate_estonski",
    "zloz_zawiadomienie_estonski",
    "dodaj_nieobecnosc_listy_plac",
    "dodaj_nieobecnosc_zus_rsa",
    "zloz_wniosek_wyrownania_macierzynskiego",
    "usun_wniosek_wyrownania",
    "dodaj_przychod_ryczalt",
    "potwierdz_przychod_roku_ryczalt",
    "zaksieguj_przychod",
    "drukuj_ksiege",
    "eksportuj_srodki_trwale",
    "eksportuj_zamkniecia",
    "eksportuj_rejestr_vat",
    "eksportuj_wyciagi",
    "dodaj_rachunek",
    "dodaj_regule_bankowa",
    "dodaj_regule_zakupu",
    "dodaj_regule_konta",
    "dodaj_strate",
    "dodaj_ulge_pit36",
    "usun_ulge_pit36",
    "dodaj_decyzje_organu",
    "usun_decyzje_organu",
    "zaplac_rate_decyzji",
    "dodaj_wniosek_rachunek_vat",
    "zapisz_postanowienie_rachunek_vat",
    "dodaj_obnizenie_zobowiazania_vat",
    "usun_obnizenie_zobowiazania_vat",
    "dodaj_zakup_zagraniczny",
    "uzupelnij_adres_dostawcy_zakupu",
    "dodaj_rolnika_rr",
    "zmien_rolnika_rr",
    "pdf_faktury_rr",
    "wystaw_fakture_rr",
    "zaplac_fakture_rr",
    "cofnij_zaplate_rr",
    "skoryguj_fakture_rr",
    "rozlicz_korekte_rr",
    "odlicz_strate_cit8",
    "usun_odliczenie_straty_cit8",
    "usun_strate_cit8",
    "odpowiedz_cit8",
    "ustaw_dzialalnosc_art38ae_cit",
    "zapisz_dokument_wewnetrzny",
    "anuluj_dokument_wewnetrzny",
    "zapisz_przemieszczenie",
    "zamknij_wylaczenie",
    "ustanie_wylaczenia",
    "zapisz_call_off",
    "przejecie_call_off",
    "powrot_call_off",
    "ustanie_call_off",
    "rozlicz_call_off",
    "anuluj_przemieszczenie",
    "anuluj_call_off",
    "anuluj_zdarzenie_call_off",
    "zapisz_dowod_przemieszczenia",
    "zapisz_stawke_przemieszczenia",
    "wycofaj_zakup_poza_ksef",
    "zapisz_kontrahenta",
    "dodaj_pozycje_listy_plac",
    "dokoncz_ksiegowanie",
    "domknij_miesiac",
    "domknij_rozrachunki_z_wyciagu",
    "rozlicz_rozrachunek",
    "cofnij_rozliczenie",
    "ksieguj_ruch_zaliczki_z_wyciagu",
    "dopasuj_wyciag_i_eksportuj",
    "importuj_csv_wyciagu_z_bajtow",
    "eksportuj_ksiege",
    "eksportuj_remanenty",
    "eksportuj_sprawozdanie",
    "generuj_jpk_kr_pd",
    "generuj_jpk_pkpir",
    "generuj_jpk_st",
    "generuj_jpk_v7k",
    "generuj_jpk_v7m",
    "importuj_mt940_z_bajtow",
    "korekta_vat_po_utracie",
    "odlicz_strate",
    "odnotuj_pit4r_z_bajtow",
    "odnotuj_zlozenie",
    "odnotuj_zlozenie_dra_kedu",
    "odnotuj_zlozenie_dra_rca_kedu",
    "potwierdz_brak_wyplat_zus",
    "odnotuj_zlozenie_vat_ue",
    "odnotuj_korekte_call_off_vat_ue",
    "zmien_status_zlozenia",
    "odrzuc_propozycje_bankowa",
    "odrzuc_propozycje_reguly",
    "oznacz_bez_dopasowania",
    "oznacz_dokument_duplikatem",
    "potwierdz_zakres_jpk_kr_pd",
    "potwierdz_zera_jpk_kr_pd",
    "oznacz_dokumenty_rozne",
    "oznacz_kontrole_zakonczona",
    "otworz_likwidacje",
    "wpisz_ogloszenie_likwidacji",
    "oznacz_zakup_jako_nie_srodek",
    "oznacz_zakup_jako_reprezentacje",
    "pomin_fakture_zakupu",
    "potwierdz_monitoring",
    "potwierdz_pkd",
    "powiaz_dokument_z_encja",
    "odwiaz_dokument_z_encja",
    "porzuc_plan",
    "przygotuj_plany_cykliczne",
    "zapisz_strate_cit8",
    "zapisz_xml_cit8",
    "zeznanie_pit28_ryczalt_xml",
    "eksportuj_sprawozdanie_xml",
    "zapisz_podpis",
    "zapisz_raport_kasy",
    "usun_raport_kasy",
    "storno_raportu_kasy",
    "zapisz_teksty_sprawozdania",
    "zapisz_zatrudnienie",
    "zapisz_zdarzenie_podmiotu",
    "wycofaj_zdarzenie",
    "przyjmij_srodek_trwaly",
    "rozstrzygnij_probe_ksef_recznie",
    "odrzuc_numer_zajety",
    "zadeklaruj_przypadek_offline",
    "ustaw_srodowisko_offline",
    "ustaw_rodzaj_zal15_faktury",
    "rozstrzygnij_rozjazd_salda_bankowy",
    "skoryguj_przychod_ryczalt",
    "ustaw_najem_prywatny_ryczalt",
    "ustaw_dane_kontrahenta_ryczalt",
    "sprawdz_aktualizacje_programu",
    "sprawdz_integralnosc_bazy",
    "ujmij_nkup_skladek_spolki",
    "dodaj_roznice_cit",
    "ustal_profil_cit",
    "usun_roznice_cit",
    "uzupelnij_roznice_cit",
    "ujmij_koszt_samochodu",
    "ustaw_dane_samochodu",
    "zatwierdz_naprawe_limitu_samochodu",
    "ujmij_zly_dlug",
    "ustaw_adres_pit11",
    "ustaw_date_dokumentu",
    "popraw_profil_podatkowy",
    "ustaw_metode_kasowa_profilu",
    "ustaw_rachunek_domyslny",
    "ustaw_walute_rachunku",
    "ustaw_date_zlecenia",
    "ustaw_znacznik_mpp",
    "uzupelnij_roznice_kursowa",
    "ustaw_zwiazek_zakupu",
    "usun_informacje_pit11",
    "usun_regule_bankowa",
    "usun_nieobecnosc_listy_plac",
    "usun_pozycje_listy_plac",
    "ustaw_rodzaj_pozycji_listy_plac",
    "ustaw_autorskie_pozycji_listy_plac",
    "ustaw_podstawe_chorobowej_pozycji",
    "usun_liste_plac",
    "usun_nieobecnosc_zus_rsa",
    "usun_regule_zakupu",
    "usun_regule_konta",
    "usun_wplate",
    "przeklasyfikuj_zaliczke_na_ryczalt",
    "ustal_okres_wplaty_cit",
    "uzupelnij_dane_jpk_st",
    "utworz_liste_plac",
    "usun_odliczenie_straty",
    "usun_strate",
    "usun_przychod_pit8ar",
    "wpisz_przychod_pit8ar",
    "wydruk_dziennika",
    "wydruk_dokumentacji_polityki",
    "wylicz_strate_z_ksiag",
    "wyslij_pliki_do_celow",
    "wystaw_pit11",
    "wystaw_wezwanie_do_zaplaty",
    "zadekretuj_fakture_sprzedazy",
    "zadekretuj_fakture_zakupu",
    "zadekretuj_fakture_zakupu_z_formularza",
    "zaksieguj_fakture_zakupu",
    "zaksieguj_liste_plac",
    "zaksieguj_odpis",
    "zapisz_kurs_oryginalu_korekty",
    "stornuj_odpis",
    "ustaw_wynagrodzenie_natura",
    "ustaw_przekazanie_ppk_listy",
    "zamknij_miesiac",
    "zakoncz_stope_wypadkowa",
    "zakoncz_umowe_placowa",
    "dodaj_pozycje_kartoteki",
    "ustaw_cene_pozycji_kartoteki",
    "zmien_stan_pozycji_kartoteki",
    "dodaj_szablon_cykliczny",
    "zatrzymaj_szablon_cykliczny",
    "wznow_szablon_cykliczny",
    "ustaw_znaczniki_szablonu_cyklicznego",
    "odepnij_zastepowana_od_szkicu",
    "dodaj_wyposazenie",
    "zlikwiduj_wyposazenie",
    "dodaj_umowe",
    "dodaj_umowe_z_bajtow",
    "zamknij_umowe",
    "ustaw_zwolnienie_art21_umowy",
    "potwierdz_ciaglosc_zgloszenia_iwa",
    "zamknij_rok",
    "zaplanuj_podobna",
    "zapisz_zgloszenie_zus",
    "zapisz_dra_kedu",
    "zapisz_dra_rca_kedu",
    # Podgląd płatnika woła `dra_rca_kedu_platnika(zapisz=False)`, a klasyfikator widzi tam zapis (`_zapisz_atomowo`
    # pod warunkiem), więc idzie na serwer jak zapis.
    "podglad_dra_rca_kedu",
    "zapisz_informacje_pit11",
    "zapisz_jpk_ewp",
    "zapisz_ekwiwalent_urlopu_listy",
    "zapisz_ewidencje_czasu_pracy_listy",
    "zapisz_kalendarz",
    "zapisz_kod_qr_przelewu",
    "zapisz_okres_ubezpieczenia",
    "zamknij_okres_ubezpieczenia",
    "usun_okres_ubezpieczenia",
    "dezaktywuj_osobe_ubezpieczenia",
    "przywroc_osobe_ubezpieczenia",
    "popraw_osobe_ubezpieczenia",
    "popraw_podstawe_okresu",
    "zapisz_podstawe_mzp",
    "zapisz_okres_wspolnika",
    "zamknij_okres_wspolnika",
    "popraw_okres_wspolnika",
    "usun_okres_wspolnika",
    "oznacz_wynagrodzenie_ujete_recznie",
    "ustaw_tytul_skladek_wspolnika",
    "ustaw_chorobowa_wspolnika",
    "zapisz_podstawe_etatu",
    "zamknij_podstawe_etatu",
    "popraw_podstawe_etatu",
    "usun_podstawe_etatu",
    "zapisz_wniosek_pit11",
    "zapisz_pit4r",
    "zapisz_pit8ar",
    "zapisz_plik_zeznania_z_bajtow",
    "zapisz_podsumowanie_pdf",
    "zapisz_profil_podatkowy",
    "zapisz_zawieszenie",
    "usun_zawieszenie",
    "wznow_zawieszenie",
    "zapisz_postepowanie_podatkowe",
    "zakoncz_postepowanie_podatkowe",
    "anuluj_zakonczenie_postepowania",
    "zapisz_doreczenie_postepowania",
    "zapisz_pelnomocnictwo",
    "odwolaj_pelnomocnictwo",
    "zapisz_interpretacje",
    "zapisz_doreczenie_interpretacji",
    "zapisz_zmiane_interpretacji",
    "zmien_dni_wylaczone",
    "zapisz_wydanie_interpretacji",
    "zapisz_daty_interpretacji",
    "zamknij_wniosek",
    "zapisz_pismo_organu",
    "zapisz_odbior_pisma",
    "dopisz_dowod_otrzymania",
    "uniewaznij_wpis",
    "zalatw_pismo",
    "zapisz_mdr_schemat",
    "zapisz_mdr_otrzymano",
    "zapisz_mdr_stosowanie",
    "zapisz_przekazanie_mdr",
    "zapisz_podstawe_zaliczek_uproszczonych",
    "zapisz_przychod_roku_malego_podatnika",
    "ustaw_przychody_kasowe_zawieszenia",
    "ustaw_podmiot_powiazany_kontrahenta",
    "ustal_kartoteke_vat_spolki",
    "popraw_kartoteke_vat_spolki",
    "wpisz_pojazd_vat",
    "uzupelnij_zrodlo_proporcji_vat",
    "uzupelnij_mk_zakupu_vat",
    "zapisz_dane_srodka_vat",
    "zapisz_dane_srodka_nabycia_vat",
    "zmiana_przeznaczenia_vat",
    "popraw_oddanie_korekty_vat",
    "zastosuj_ulge_zle_dlugi_vat",
    "ustal_osobe_odpowiedzialna",
    "ustal_polityke_rachunkowosci",
    "otworz_okres_obrotowy",
    "popraw_okres_obrotowy",
    "usun_okres_obrotowy",
    "rozlicz_wynik_finansowy",
    "zamknij_okres",
    "wycen_zobowiazania_walutowe",
    "cofnij_wycene_zobowiazania",
    "zapisz_profil_ubezpieczonego",
    "zapisz_remanent_koncowy",
    "zapisz_remanent_miesieczny",
    "wycofaj_remanent_miesieczny",
    "zapisz_decyzje_podatku_lokalnego",
    "policz_zaliczki_wspolnikow",
    "cofnij_zaliczki_wspolnikow",
    "zapisz_czynnosc_cywilnoprawna",
    "wycofaj_czynnosc_cywilnoprawna",
    "zapisz_remanent_poczatkowy",
    "zapisz_skladke_reczna",
    "skoryguj_stope_wypadkowa",
    "skoryguj_umowe_placowa",
    "ustaw_znacznik_fep",
    "zakoncz_znacznik_fep",
    "zapisz_spis_zakonczenia",
    "zapisz_stope_wypadkowa",
    "zapisz_ulge_skladkowa",
    "usun_ulge_skladkowa",
    "zapisz_umowe_placowa",
    "zapisz_status_osoby",
    "zapisz_dane_zgloszenia_osoby",
    "zapisz_znacznik_niepelnosprawnosci",
    "zamknij_znacznik_niepelnosprawnosci",
    "usun_znacznik_niepelnosprawnosci",
    "ustaw_zfss_dobrowolny",
    "zapisz_ustawienia_firmy",
    "zapisz_wplate",
    "zapisz_vat_ue",
    "zarejestruj_oss",
    "korekta_rejestracji_oss",
    "przelicz_wiersze_oss",
    "ustaw_kurs_ebc_oss",
    "zapisz_kwote_spoza_faktur_oss",
    "usun_kwote_spoza_faktur_oss",
    "zloz_viu_do",
    "zarejestruj_ioss",
    "zloz_ioss",
    "zapisz_zestawienie_ioss",
    "usun_zestawienie_ioss",
    "potwierdz_brak_sprzedazy_ioss",
    "cofnij_brak_sprzedazy_ioss",
    "zapisz_zaplate_bez_rachunku",
    "cofnij_zaplate_bez_rachunku",
    "zapisz_zawiadomienie_zaw_nr",
    "usun_zawiadomienie_zaw_nr",
    "zapisz_wnt_ue",
    "zapisz_import_ue",
    "zapisz_dowod_wdt_ue",
    "zapisz_korekte_nabycia_ue",
    "usun_nabycie_ue",
    "zapisz_stawke_krajowa_ue",
    "ustaw_odliczenie_nabycia_ue",
    "wycofaj_nabycie_ue",
    "wycofaj_dowod_ue",
    "ustaw_odliczenie_zakupu_zagranicznego",
    "zapisz_wydruk_danina_solidarnosciowa",
    "zapisz_wydruk_pit36",
    "zapisz_wydruk_ewidencji_rocznej_cit",
    "zapisz_zestawienie_obrotow_csv",
    "zapisz_ksiege_glowna_csv",
    "zamknij_probe_jpk",
    "dopytaj_status_jpk",
    "ustaw_nadwyzke_otwarcia_jpk",
    "zapisz_wydruk_pit36l",
    "zapisz_wydruk_skladki",
    "zapisz_wydruk_zaliczki",
    "zapisz_xml_pit36",
    "zapisz_xml_pit36l",
    "zapisz_xml_pit36",
    "zapisz_dane_pit36",
    "zapisz_zakonczenie_dzialalnosci",
    "zapisz_zmiane_danych_podmiotu",
    "rezygnuj_zwolnienie_sme",
    "popraw_kurs_euro_sme",
    "popraw_kurs_waluty_sme",
    "dezaktywuj_numer_ex_sme",
    "ustaw_uprzednie_powiadomienie_sme",
    "wydruk_informacji_sme",
    "zapisz_kurs_euro_sme",
    "zapisz_kurs_waluty_sme",
    "zapisz_zlozenie_informacji_sme",
    "zapisz_zwolnienie_sme",
    "ponow_zalegle_pliki",
    "zaplac_skladki_platnika_z_bajtow",
    "zaplanuj_zmiane_profilu_podatkowego",
    "zarejestruj_zalacznik_roczny_z_bajtow",
    "cofnij_przypisanie",
    "rozdziel_wplate",
    "zatwierdz_dopasowanie",
    "zatwierdz_import_faktur",
    "zatwierdz_liste_plac",
    # Podgląd przeliczenia bierze blokadę pisarza (`transakcja`) i się wycofuje; kopia laptopa jest otwarta
    # tylko do odczytu, więc podgląd idzie na serwer jak zapis. Zatwierdzenie zapisuje na serwerze.
    "przelicz_liste_plac",
    "zatwierdz_przeliczenie_listy_plac",
    "zatwierdz_propozycje_bankowa",
    "zbadz_skladnik",
    "zbuduj_teke_ksiegowa",
    "zmien_srodowisko_ksef",
    "zmien_stawke_roku",
    "zrob_kopie_przed_aktualizacja",
    "zrob_kopie_zapasowa",
)

_ZAPISY_Z_OPISEM: dict[str, OpisZapisu] = {
    # Sieć: klienta HTTP dokłada wykonawca, okno przesyła tylko resztę.
    "sprawdz_kontrahenta": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "pobierz_kurs_nbp": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "uzupelnij_kurs_zakupu": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "uzupelnij_kurs_sprzedazy": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    # Kurs euro małego podatnika z NBP: sieć po stronie serwera, okno przesyła tylko rok.
    "potwierdz_kurs_malego_podatnika": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "potwierdz_stawke_cit": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "zapisz_kurs_roku_art38ae_cit": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "sprawdz_rachunek_dostawcy": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "sprawdz_kontrahenta_gus": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "sprawdz_vies_kontrahenta": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "rozstrzygnij_probe_ksef": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "wykonaj_ksef_pull": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    # Sprawdzenie identyfikatorów zbiorczych idzie zapytaniami do KSeF, więc klienta HTTP dokłada serwer.
    "wykonaj_ksef_zbiorcze": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    # Dosyłka faktur offline: klienta KSeF dokłada serwer, tak jak przy wystawieniu; wysyłka jest nieodwracalna (lista niżej).
    "wykonaj_ksef_dosylke": OpisZapisu(dokladane_na_serwerze=("http",)),
    "ponow_wysylke_zapisanej": OpisZapisu(dokladane_na_serwerze=("http",)),
    # Zamknięcie szkicu odpytuje KSeF, więc idzie z klientem dokładanym na serwerze, jak wysyłka.
    "zamknij_szkic_nie_do_ponowienia": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    # Identyfikator zbiorczy KSeF: wysyłka do KSeF, więc klienta HTTP dokłada serwer (jak przy dosyłce).
    "wykonaj_ksef_identyfikator_zbiorczy": OpisZapisu(dokladane_na_serwerze=("http",)),
    # Wniosek o certyfikat KSeF: siec jak pull i wysylka wychodzi z serwera,
    # certyfikat z kluczem trafia do sekretow podmiotu na serwerze.
    "wniosek_certyfikat_ksef": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "wyslij_jpk_v7k": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    "wyslij_jpk_v7m": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    # Dopytanie o status przerwanej wysyłki: odpytuje bramkę, więc klienta HTTP dokłada wykonawca.
    "dopytaj_status_jpk": OpisZapisu(dokladane_na_serwerze=_KLIENT_HTTP),
    # Odpowiednik `wystaw_fakture` z napisami formularza (ta sama droga co
    # rodzaj kolejki `faktura_wystaw`); klienta KSeF dokłada serwer.
    "wystaw_fakture_z_formularza": OpisZapisu(dokladane_na_serwerze=("http",)),
    # ZAL i ROZ: odpowiednik z napisami formularza (`faktura_zaliczkowa`); klienta KSeF dokłada serwer.
    "wystaw_zaliczke_z_formularza": OpisZapisu(dokladane_na_serwerze=("http",)),
    # Korekta FV, ZAL i ROZ z napisami (rodzaj kolejki `faktura_korekta`); klienta KSeF dokłada serwer.
    "koryguj_fakture_z_formularza": OpisZapisu(dokladane_na_serwerze=("http",)),
    # SMTP: transportu okno nie przesyła (`klient` jest wstrzykiwany w
    # testach, na serwerze połączenie buduje sama usługa), a list wychodzi
    # poza księgę — potwierdzenie na liście niżej.
    "wyslij_fakture_email": OpisZapisu(dokladane_na_serwerze=("klient",)),
    # SMTP podsumowania miesiąca: ten sam kształt co `wyslij_fakture_email`
    # — transportu okno nie przesyła, list wychodzi z serwera.
    "wyslij_podsumowanie_email": OpisZapisu(dokladane_na_serwerze=("klient",)),

    # Zatwierdzenie planu (`plan_faktury`) — ta sama droga wystawienia
    # co `wystaw_fakture_z_formularza` i rodzaj kolejki
    # `faktura_wystaw_z_planu`; klienta KSeF dokłada serwer.
    "wystaw_fakture_z_planu": OpisZapisu(dokladane_na_serwerze=("http",)),
    # Wznowienie planu po przerwanym wystawieniu: pyta KSeF o numer i domyka
    # księgi, bez wysyłki. Klienta KSeF dokłada serwer, tak jak przy wysyłce.
    "wznow_plan_faktury": OpisZapisu(dokladane_na_serwerze=("http",)),
    # E-Deklaracje: plik XML leży na laptopie, na serwer idą jego bajty.
    # `kwota_przychodu` to dane autoryzujące.
    "wyslij_zeznanie_testowo_edeklaracje": OpisZapisu(
        dokladane_na_serwerze=_KLIENT_HTTP,
        pliki=(ArgumentPlikowy("sciezka_xml", BAJTY_PRZEZ_ZAPIS, "zapisz_plik_zeznania_z_bajtow"),),
        poufne=("kwota_przychodu",),
    ),
    "sprawdz_status_zeznania_testowo_edeklaracje": OpisZapisu(
        dokladane_na_serwerze=_KLIENT_HTTP,
        pliki=(ArgumentPlikowy("sciezka_xml", BAJTY_PRZEZ_ZAPIS, "zapisz_plik_zeznania_z_bajtow"),),
    ),
    "wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji": OpisZapisu(
        dokladane_na_serwerze=_KLIENT_HTTP,
        pliki=(ArgumentPlikowy("sciezka_xml", BAJTY_PRZEZ_ZAPIS, "zapisz_plik_zeznania_z_bajtow"),),
    ),
    # Załącznik rozliczenia rocznego: zdalnie jego odpowiednik z bajtami.
    "zarejestruj_zalacznik_roczny": OpisZapisu(
        pliki=(
            ArgumentPlikowy("sciezka", BAJTY_ZASTEPUJA_WYWOLANIE, "zarejestruj_zalacznik_roczny_z_bajtow"),
        ),
    ),
    # Potwierdzenie przelewu składek płatnika: plik idzie bajtami, jak przy PIT-4R.
    "zaplac_skladki_platnika": OpisZapisu(
        pliki=(ArgumentPlikowy("plik", BAJTY_ZASTEPUJA_WYWOLANIE, "zaplac_skladki_platnika_z_bajtow"),),
    ),
    # Metoda kasowa VAT: zapłata spoza wyciągu za fakturę sprzedaży (art. 21 ust. 1 ustawy o VAT); same parametry, bez plików.
    "zaplac_fakture_kasowo": OpisZapisu(),
    "zaloz_podmiot": OpisZapisu(pliki=(ArgumentPlikowy("katalog", LOKALNY_TYLKO),)),
    # Ta sama metoda kasowa po stronie zakupu (art. 86 ust. 10e): zapłata spoza wyciągu za zakup.
    "zaplac_zakup_kasowo": OpisZapisu(),
    # Podział zbiorczej korekty zakupu między faktury pierwotne: same parametry, bez plików; zastępuje poprzedni podział.
    "podziel_korekte_zakupu_kasowo": OpisZapisu(),
    # Cofnięcie błędnej zapłaty kasowej (sprzedaż albo zakup): same parametry, bez plików; potwierdza się przed zapisem.
    "cofnij_zaplate_kasowa": OpisZapisu(),
    # PIT-4R składa płatnik na laptopie: plik idzie bajtami, program liczy SHA-256 z nich.
    "odnotuj_pit4r": OpisZapisu(
        pliki=(ArgumentPlikowy("plik", BAJTY_ZASTEPUJA_WYWOLANIE, "odnotuj_pit4r_z_bajtow"),),
    ),
    # Skan umowy z laptopa idzie bajtami do `dodaj_umowe_z_bajtow`; umowa bez skanu to `None` na tym parametrze.
    "dodaj_umowe": OpisZapisu(
        pliki=(
            ArgumentPlikowy(
                "plik", BAJTY_ZASTEPUJA_WYWOLANIE, "dodaj_umowe_z_bajtow", nazwa_parametr="nazwa_pliku"
            ),
        ),
    ),
    # Kopie zapasowe: katalog próby wybiera serwer, zrzut pochodzi z odczytu serwera.
    "testuj_odtworzenie_kopii": OpisZapisu(pliki=(ArgumentPlikowy("katalog_probny", WYBIERA_SERWER),)),
    "wyslij_kopie_do_celow": OpisZapisu(pliki=(ArgumentPlikowy("zrzut", SCIEZKA_SERWERA),)),
}

#: Zapisy wykonywane na serwerze, nazwa adaptera do opisu wywołania.
ZAPISY: Mapping[str, OpisZapisu] = MappingProxyType(
    {**{nazwa: OpisZapisu() for nazwa in _ZAPISY_PROSTE}, **_ZAPISY_Z_OPISEM}
)

#: Zapisy o skutku nieodwracalnym albo wychodzącym poza księgę: wysyłka
#: dokumentu do KSeF (wystawienie z wysyłką, dosyłka, korekta), wznowienie planu
#: (księgi dokanczane po wysyłce), wysyłka JPK do
#: bramki, zamknięcie miesiąca, roku i okresu obrotowego spółki, usunięcie okresu obrotowego, ręczne rozstrzygnięcie próby KSeF,
#: wysyłka faktury e-mailem do kontrahenta i podsumowania miesiąca mailem.
#: Potwierdzenia tych kroków żyją w dialogach okna, więc wykonawca przyjmie je
#: tylko z jawnym potwierdzeniem w żądaniu.
WYMAGAJA_POTWIERDZENIA: frozenset[str] = frozenset(
    {
        "wystaw_fakture_z_formularza",
        "wystaw_fakture_z_planu",
        "wznow_plan_faktury",
        "wykonaj_ksef_dosylke",
        "usun_nabycie_ue",
        "wycofaj_dowod_ue",
        "ponow_wysylke_zapisanej",
        "wykonaj_ksef_identyfikator_zbiorczy",
        "wyslij_jpk_v7k",
        "wystaw_zaliczke_z_formularza",
        "koryguj_fakture_z_formularza",
        "wyslij_jpk_v7m",
        "zamknij_miesiac",
        "zamknij_rok",
        "zamknij_okres",
        "usun_okres_obrotowy",
        "wycen_zobowiazania_walutowe",
        "cofnij_wycene_zobowiazania",
        "rozstrzygnij_probe_ksef_recznie",
        "odrzuc_numer_zajety",
        "zamknij_szkic_nie_do_ponowienia",
        "zamknij_probe_jpk",
        "wyslij_fakture_email",
        "wyslij_podsumowanie_email",
        "usun_odliczenie_straty",
        "usun_odliczenie_straty_cit8",
        "usun_strate_cit8",
        "usun_strate",
        # Anulowanie WEW zostaje w rejestrze i wychodzi z JPK, a cofnięcia nie ma.
        "anuluj_dokument_wewnetrzny",
        # Anulowanie przemieszczenia, wysyłki i zdarzenia call-off wychodzi z JPK_V7M i VAT-UE, a cofnięcia nie ma.
        "anuluj_przemieszczenie",
        "anuluj_call_off",
        "anuluj_zdarzenie_call_off",
        # Ustanie wyłączenia dodaje WDT do JPK_V7M i VAT-UE, a cofnięcia nie ma.
        "ustanie_wylaczenia",
        # Usunięcie raportu kasy zmienia rejestr VAT (RO wchodzi do JPK_V7M), więc potwierdza się je przed zapisem.
        "usun_raport_kasy",
        # Usunięcie pożyczki wspólnika znika z rejestru (dziennik trzyma tylko stan sprzed), a cofnięcia nie ma.
        "usun_pozyczke_wspolnika",
        # Storno wpisuje do rejestru VAT ujemny RO (wchodzi do JPK_V7M), więc potwierdza się je przed zapisem.
        "storno_raportu_kasy",
        # Cofnięcie zapłaty kasowej usuwa wiersz VAT z kwotą, od której liczy się JPK, więc potwierdza się je przed zapisem.
        "cofnij_zaplate_kasowa",
        # Cofnięcie zapłaty gotówką zmienia koszt w KPiR i zapis dziennika, więc potwierdza się je przed zapisem.
        "cofnij_zaplate_bez_rachunku",
        # Wycofanie czynności PCC usuwa wpis z rejestru i pozycję w skrzynce, więc potwierdza się je przed zapisem.
        "wycofaj_czynnosc_cywilnoprawna",
        # Wycofanie remanentu miesięcznego usuwa stan z łańcucha różnic roku, więc potwierdza się je przed zapisem.
        "wycofaj_remanent_miesieczny",
        # Zasianie planu kont zakłada wszystkie konta spółki naraz, więc potwierdza się je jak zamknięcie roku.
        "zasiej_plan_kont",
        # Storno zapisuje nowy dekret w dzienniku i zdejmuje kwoty z kont, więc potwierdza się je przed zapisem.
        "stornuj_dekret",
        # Wycofanie wiersza VAT zakupu zdejmuje go z rejestru, z którego liczy się JPK, więc potwierdza się je przed zapisem.
        "wycofaj_wiersz_vat_zakupu",
        # Uzupełnienie dowodu zatwierdzonego zapisu zmienia to, co JPK_KR_PD i księgi wykazują za rok, a ślad
        # zostaje w dzienniku bez możliwości cofnięcia, więc potwierdza się je przed zapisem.
        "uzupelnij_dowod_dekretu",
        # Korekta daty wpisu przekształcenia zmienia datę, od której liczą się księgi, skutki CIT i wykaz, więc
        # potwierdza się ją przed zapisem, jak cofnięcie zapłaty.
        "korekta_przeksztalcenia",
        # Wycofanie dostawy z art. 17 zostawia wiersze rejestru VAT ze znacznikiem, wypada z JPK i stornuje koszt w KPiR,
        # a cofnięcia nie ma, więc potwierdza się je przed zapisem.
        "wycofaj_zakup_poza_ksef",
        # Odnotowanie korekty call-off zmienia stan BYŁO, z którego liczy się korekta VAT-UEK, a cofnięcia nie ma,
        # więc potwierdza się je przed zapisem.
        "odnotuj_korekte_call_off_vat_ue",
    }
)

#: Adaptery wołane przez okno, których argumentu nie da się przesłać, więc nie
#: stoją na żadnej liście; wartość to adapter wykonywany zdalnie zamiast nich.
ZASTEPOWANE_ZDALNIE: Mapping[str, str] = MappingProxyType(
    {
        # `zbuduj_dane` to funkcja (`Callable`): zdalnie idą napisy formularza,
        # a odmowa przed rezerwacją numeru zostaje po stronie usługi.
        "wystaw_fakture": "wystaw_fakture_z_formularza",
        # ZAL/ROZ: `zbuduj_dane` to `Callable`, zdalnie idą napisy formularza (ta sama droga).
        "wystaw_zaliczke_lub_rozliczenie": "wystaw_zaliczke_z_formularza",
        # Korekta: `pozycje` i `kwota_zaplaty` to typy domenowe, zdalnie idą napisy (ta sama droga).
        "koryguj_fakture": "koryguj_fakture_z_formularza",
        # Wyciągi z dysku laptopa: ścieżki nie przejdą przez łącze, zdalnie idzie plik jako bajty do zastępcy z tą samą usługą.
        "importuj_csv_wyciagu": "importuj_csv_wyciagu_z_bajtow",
        "importuj_mt940_wyciagu": "importuj_mt940_z_bajtow",
    }
)


Rodzaj = Literal["odczyt_lokalny", "odczyt_serwera", "zapis"]


def rodzaj_wywolania(nazwa: str) -> Rodzaj:
    """Lista, na której stoi adapter `nazwa`. Nazwa spoza list to odmowa."""
    if nazwa in ODCZYTY_LOKALNE:
        return "odczyt_lokalny"
    if nazwa in ODCZYTY_SERWERA:
        return "odczyt_serwera"
    if nazwa in ZAPISY:
        return "zapis"
    if nazwa in ZASTEPOWANE_ZDALNIE:
        raise OknoError(
            f"Adapter „{nazwa}” nie przechodzi przez łącze zdalne; zdalnie wołaj „{ZASTEPOWANE_ZDALNIE[nazwa]}”.", kod="okno.adapter_poza_listami"
        )
    raise OknoError(f"Adapter „{nazwa}” nie jest na żadnej liście wywołań zdalnych.", kod="okno.adapter_poza_listami")
