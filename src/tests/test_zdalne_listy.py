"""Listy wywołań zdalnych okna (`klienci/zdalne.py`).

Okno woła `polecenia.<funkcja>` w ponad stu miejscach. Zdalnie każde takie
wywołanie musi trafić na dokładnie jedną z trzech list albo być odmówione.
Testy pilnują zupełności tych list wobec trzech źródeł prawdy, wyliczanych
z kodu (AST), nie przepisywanych ręcznie:

- wywołania w `gui/**`: każda funkcja adaptera użyta w oknie jest na jednej liście;
- klasyfikator funkcji mutujących (`tests/klasyfikator_mutujacych.py`), ten sam
  co pilnuje strony: `ZAPISY` zawiera cały zbiór mutujący;
- sygnatury adapterów: opis argumentów dokładanych na serwerze i plikowych
  zgadza się z parametrami (`httpx.Client`, `Path`, `Callable`).

Golden `ZAPISY_OKNA` to zapisy okna z inwentarza wiersz po wierszu (87 adapterów
w oknie z `gui/**`), przepisane jako dane niezależne od klasyfikatora.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from eliczydlo.bledy import OknoError
from eliczydlo.klienci import zdalne
from eliczydlo.klienci.zdalne import (

    BAJTY_PRZEZ_ZAPIS,
    BAJTY_ZASTEPUJA_WYWOLANIE,
    ODCZYTY_LOKALNE,
    ODCZYTY_SERWERA,
    SCIEZKA_SERWERA,
    WYBIERA_SERWER,
    ZAPISY,
    ZASTEPOWANE_ZDALNIE,
    rodzaj_wywolania,
)
from tests import klasyfikator_mutujacych
from tests.klasyfikator_mutujacych import POLECENIA, _otwiera_do_zapisu, funkcje_mutujace_adaptera
from tests.test_architektura import PACKAGE_ROOT, _parsuj

MODULY_POLECEN = {"eliczydlo.gui.polecenia", "eliczydlo.klienci.polecenia"}
BAJTOWE = {BAJTY_PRZEZ_ZAPIS, BAJTY_ZASTEPUJA_WYWOLANIE}

#: Zapisy okna z inwentarza (tabela wywołań okna, 87 wierszy; pięć z nich to zapisy
#: ewidencji strat z lat ubiegłych, art. 9 ust. 3, a trzy — PIT-11 i daniny).
#: Odnotowanie
#: złożenia DRA w KEDU (`odnotuj_zlozenie_dra_kedu`) ma w wierszu poleceń tylko
#: przybliżenie `zlozenia dodaj`, patrz `test_odnotowanie_dra_kedu_ma_swoje_wywolanie_w_cli`.
ZAPISY_OKNA = frozenset(
    {
        "cofnij_pominiecie_faktury_zakupu",
        "dezaktywuj_rachunek",
        "ujmij_koszt_samochodu",
        "odnotuj_korekte_call_off_vat_ue",
        # Ustanie wyłączenia zapisuje WDT w JPK_V7M i VAT-UE, więc jest w ZAPISY i w WYMAGAJA_POTWIERDZENIA.
        "ustanie_wylaczenia",
        "ustaw_dane_samochodu",
        "zatwierdz_naprawe_limitu_samochodu",
        "dodaj_rachunek",
        "dodaj_strate",
        "dodaj_zakup_zagraniczny",
        "dokoncz_ksiegowanie",
        "domknij_miesiac",
        "domknij_rozrachunki_z_wyciagu",
        "dopasuj_wyciag_i_eksportuj",
        "eksportuj_ksiege",
        "eksportuj_remanenty",
        "eksportuj_sprawozdanie",
        "generuj_jpk_pkpir",
        "generuj_jpk_st",
        "generuj_jpk_v7m",
        "odlicz_strate",
        "odnotuj_zlozenie",
        "odnotuj_zlozenie_dra_kedu",
        "odepnij_zastepowana_od_szkicu",
        "zmien_status_zlozenia",
        "oznacz_bez_dopasowania",
        "oznacz_dokument_duplikatem",
        "oznacz_dokumenty_rozne",
        "oznacz_kontrole_zakonczona",
        "oznacz_zakup_jako_nie_srodek",
        "oznacz_zakup_jako_reprezentacje",
        "korekta_vat_po_utracie",
        "pomin_fakture_zakupu",
        "potwierdz_monitoring",
        "powiaz_dokument_z_encja",
        "odwiaz_dokument_z_encja",
        "przelicz_liste_plac",
        "przyjmij_srodek_trwaly",
        "odrzuc_numer_zajety",
        "zamknij_szkic_nie_do_ponowienia",
        "rozstrzygnij_probe_ksef",
        "rozstrzygnij_probe_ksef_recznie",
        "sprawdz_integralnosc_bazy",
        "sprawdz_kontrahenta",
        "sprawdz_kontrahenta_gus",
        "sprawdz_rachunek_dostawcy",
        "sprawdz_vies_kontrahenta",
        "testuj_odtworzenie_kopii",
        "ustaw_date_dokumentu",
        "ustaw_podstawe_chorobowej_pozycji",
        "ustaw_rachunek_domyslny",
        "ustaw_rodzaj_zal15_faktury",
        "ustaw_znacznik_fep",
        "zakoncz_znacznik_fep",
        "dodaj_wspolnika_spolki",
        "popraw_wspolnika_spolki",
        "zakoncz_wspolnika_spolki",
        "uzupelnij_dane_jpk_st",
        "wniosek_certyfikat_ksef",
        "wyslij_jpk_v7m",
        "wyslij_podsumowanie_email",
        "wyslij_kopie_do_celow",
        "wyslij_zeznanie_testowo_edeklaracje",
        "wykonaj_ksef_pull",
        "wykonaj_ksef_zbiorcze",
        "wystaw_fakture",
        "zadekretuj_fakture_sprzedazy",
        "zadekretuj_fakture_zakupu",
        "zaksieguj_fakture_zakupu",
        "zaksieguj_odpis",
        "stornuj_odpis",
        "zamknij_miesiac",
        "zamknij_rok",
        "zapisz_dra_kedu",
        "zapisz_dra_rca_kedu",
        "zapisz_zaplate_bez_rachunku",
        "cofnij_zaplate_bez_rachunku",
        "zapisz_zawiadomienie_zaw_nr",
        "odnotuj_zlozenie_dra_rca_kedu",
        "potwierdz_brak_wyplat_zus",
        "zaplac_skladki_platnika",
        "ujmij_nkup_skladek_spolki",
        "zapisz_informacje_pit11",
        "zapisz_kod_qr_przelewu",
        "zapisz_okres_ubezpieczenia",
        "zamknij_okres_ubezpieczenia",
        "dezaktywuj_osobe_ubezpieczenia",
        "zamknij_podstawe_etatu",
        "popraw_podstawe_etatu",
        "usun_podstawe_etatu",
        "przywroc_osobe_ubezpieczenia",
        "popraw_osobe_ubezpieczenia",
        "popraw_podstawe_okresu",
        "zapisz_podstawe_mzp",
        "zapisz_profil_podatkowy",
        "zapisz_podsumowanie_pdf",
        "zapisz_profil_ubezpieczonego",
        "zapisz_remanent_koncowy",
        "zapisz_remanent_poczatkowy",
        "zapisz_skladke_reczna",
        "zapisz_ulge_skladkowa",
        "usun_ulge_skladkowa",
        "usun_okres_ubezpieczenia",
        "zapisz_ustawienia_firmy",
        "zapisz_wplate",
        "ustal_okres_wplaty_cit",
        "zapisz_wydruk_danina_solidarnosciowa",
        "zapisz_wydruk_pit36l",
        "zapisz_wydruk_skladki",
        "zapisz_wydruk_zaliczki",
        "koryguj_fakture_z_formularza",
        "zapisz_xml_pit36l",
        "zaplanuj_zmiane_profilu_podatkowego",
        "zarejestruj_zalacznik_roczny",
        "zatwierdz_dopasowanie",
        "zatwierdz_import_faktur",
        "zatwierdz_przeliczenie_listy_plac",
        "dodaj_przychod_ryczalt",
        "skoryguj_przychod_ryczalt",
        "zapisz_jpk_ewp",
        "potwierdz_przychod_roku_ryczalt",
        "zmien_srodowisko_ksef",
        "zrob_kopie_zapasowa",
        "usun_odliczenie_straty",
        "usun_strate",
        "usun_informacje_pit11",
        "usun_wplate",
        "dodaj_nieobecnosc_listy_plac",
        "usun_nieobecnosc_listy_plac",
        "usun_nieobecnosc_zus_rsa",
        "wylicz_strate_z_ksiag",
        "rozlicz_korekte_rr",
        "dodaj_rolnika_rr",
        "zmien_rolnika_rr",
        "pdf_faktury_rr",
        "wystaw_fakture_rr",
        "zaplac_fakture_rr",
        "cofnij_zaplate_rr",
        "skoryguj_fakture_rr",
        "potwierdz_zerowa_sprzedaz_vat",
        "cofnij_zerowa_sprzedaz_vat",
        "uzupelnij_dowod_dekretu",
    }
)

MUTUJACE = frozenset(funkcje_mutujace_adaptera())


# --- dane wyliczane z kodu --------------------------------------------------


def _funkcje_adaptera() -> dict[str, ast.FunctionDef]:
    return {
        n.name: n
        for n in _parsuj(POLECENIA).body
        if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")
    }


def _parametry(funkcja: ast.FunctionDef) -> dict[str, str]:
    """Parametry adaptera bez `cfg`, `conn` i `kontekst`: nazwa → adnotacja."""
    argumenty = [*funkcja.args.posonlyargs, *funkcja.args.args, *funkcja.args.kwonlyargs]
    return {
        a.arg: ast.unparse(a.annotation) if a.annotation else ""
        for a in argumenty
        if a.arg not in ("cfg", "conn", "kontekst")
    }


def uzycia_adapterow_w_oknie() -> dict[str, set[str]]:
    """Funkcje adaptera użyte w `gui/**` → miejsca (`plik:linia`). Rozpoznaje
    `polecenia.<nazwa>` przez alias modułu (też w `functools.partial` i jako
    sam odnośnik) oraz `from eliczydlo.gui.polecenia import <nazwa>`."""
    publiczne = _funkcje_adaptera()
    wynik: dict[str, set[str]] = {}
    for plik in sorted((PACKAGE_ROOT / "gui").rglob("*.py")):
        drzewo = _parsuj(plik)
        aliasy: set[str] = set()
        for node in ast.walk(drzewo):
            if isinstance(node, ast.ImportFrom):
                if node.module in ("eliczydlo.gui", "eliczydlo.klienci"):
                    aliasy |= {a.asname or a.name for a in node.names if a.name == "polecenia"}
                elif node.module in MODULY_POLECEN:
                    for a in node.names:
                        if a.name in publiczne:
                            wynik.setdefault(a.name, set()).add(f"{plik.name}:{node.lineno}")
            elif isinstance(node, ast.Import):
                aliasy |= {a.asname or a.name for a in node.names if a.name in MODULY_POLECEN}
        for node in ast.walk(drzewo):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in aliasy
                and node.attr in publiczne
            ):
                wynik.setdefault(node.attr, set()).add(f"{plik.name}:{node.lineno}")
    return wynik


UZYCIA = uzycia_adapterow_w_oknie()
NA_LISTACH = ODCZYTY_LOKALNE | ODCZYTY_SERWERA | frozenset(ZAPISY)


# --- listy jako dane ---------------------------------------------------------


def test_skaner_widzi_znane_wywolania_okna():
    assert len(UZYCIA) > 100
    assert {"pobierz_dane_pulpitu", "wystaw_fakture", "dodaj_zakup_zagraniczny", "zamknij_rok"} <= set(UZYCIA)
    assert "pobierz_podmioty_rejestru" not in UZYCIA


def test_listy_sa_rozlaczne():
    assert not ODCZYTY_LOKALNE & ODCZYTY_SERWERA
    assert not ODCZYTY_LOKALNE & set(ZAPISY)
    assert not ODCZYTY_SERWERA & set(ZAPISY)


def test_listy_nie_wskazuja_nieistniejacych_funkcji():
    publiczne = set(_funkcje_adaptera())
    assert not sorted(NA_LISTACH - publiczne)
    assert not sorted(set(ZASTEPOWANE_ZDALNIE) - publiczne)


def _wyslane_przez_okno() -> frozenset[str]:
    """Adaptery, które gui podaje do `wyslij(watek, identyfikator, adapter, ...)`, także owinięte w
    `potwierdzone_w_dialogu(...)`. Wątek bazy i wątek zdalny wołają je jako `f(cfg, conn, ..., kontekst=...)`."""
    nazwy: set[str] = set()
    for plik in sorted((PACKAGE_ROOT / "gui").rglob("*.py")):
        for wezel in ast.walk(_parsuj(plik)):
            if isinstance(wezel, ast.Call) and isinstance(wezel.func, ast.Attribute) and wezel.func.attr == "wyslij":
                for argument in wezel.args:
                    for ww in ast.walk(argument):
                        if (
                            isinstance(ww, ast.Attribute)
                            and isinstance(ww.value, ast.Name)
                            and ww.value.id == "polecenia"
                        ):
                            nazwy.add(ww.attr)
    return frozenset(nazwy)


def test_adaptery_z_baza_na_listach_maja_cfg_conn_i_kontekst():
    """Wykonawca serwera dokłada `cfg` i `conn` tylko wtedy, gdy adapter je przyjmuje, a wątek bazy okna
    woła każdy adapter jako `f(cfg, conn, ..., kontekst=...)`. Adapter z bazą bez `cfg` i `conn` na dwóch
    pierwszych miejscach albo bez `kontekst` to TypeError dopiero w oknie. Czysta funkcja bez `conn` jest
    poza tą regułą."""
    from eliczydlo.klienci import polecenia

    zle: list[str] = []
    for nazwa in sorted(NA_LISTACH):
        parametry = inspect.signature(getattr(polecenia, nazwa)).parameters
        if "conn" not in parametry:
            continue
        if list(parametry)[:2] != ["cfg", "conn"] or "kontekst" not in parametry:
            zle.append(nazwa)
    assert not zle, f"adaptery z listy bez cfg, conn i kontekst: {zle}"


def test_adaptery_wysylane_przez_okno_maja_cfg_conn_i_kontekst():
    """Każdy adapter, który okno wysyła przez `wyslij`, dostaje od wątku `cfg`, `conn` i `kontekst`.
    Brak któregokolwiek to TypeError w wątku, a okno pokazuje tylko błąd."""
    from eliczydlo.klienci import polecenia

    wyslane = _wyslane_przez_okno()
    assert len(wyslane) > 20
    zle: list[str] = []
    for nazwa in sorted(wyslane):
        funkcja = getattr(polecenia, nazwa, None)
        if not inspect.isfunction(funkcja):
            continue  # stałe i słowniki w argumencie `wyslij` (np. wybory), nie adaptery
        parametry = inspect.signature(funkcja).parameters
        if list(parametry)[:2] != ["cfg", "conn"] or "kontekst" not in parametry:
            zle.append(nazwa)
    assert not zle, f"adaptery wysyłane przez okno bez cfg, conn i kontekst: {zle}"


def test_podglady_w_probie_sa_odczytami_serwera_i_funkcjami_polecen():
    """Każdy podgląd z `PODGLADY_W_PROBIE` liczy na bazie serwera, więc stoi na `ODCZYTY_SERWERA`, i jest funkcją polecen."""
    from eliczydlo.klienci import polecenia

    from tests.web.mapa_pokrycia import PODGLADY_W_PROBIE

    for nazwa in PODGLADY_W_PROBIE:
        assert nazwa in ODCZYTY_SERWERA
        assert callable(getattr(polecenia, nazwa))


def test_odczyty_serwera_to_znany_zbior():
    assert ODCZYTY_SERWERA == {
        # Paczka miesiąca liczy skutki i stan na bazie serwera, więc okno zdalne czyta je stamtąd.
        "pobierz_widok_miesiaca",
        "pobierz_liczbe_do_przyjecia",
        "pobierz_propozycje_faktury",
        "pobierz_stan_kopii",
        "pobierz_diagnostyke",
        "pobierz_do_zaplaty",
        "pobierz_opis_srodowiska",
        "pobierz_dane_firmy",
        # Stan i wykaz przekształcenia oraz zestawienie ryczałtu od dochodów spółek czytają
        # stan z serwera, nie z kopii okna, tak jak dane firmy.
        "pobierz_stan_przeksztalcenia",
        "pobierz_wykaz_przeksztalcenia",
        "zestawienie_estonski",
        "oswiadczenia_estonski",
        "ostatni_okres_oswiadczen_estonski",
        # Stan zakończenia czyta datę z configu serwera, tak jak dane firmy.
        "pobierz_stan_zakonczenia",
        "pobierz_podmioty_rejestru",
        # Metoda podatnika (kwartalna albo miesięczna) leży w profilu z bazy
        # serwera; ekran czyta ją zawsze razem z rejestrami okresu.
        "stan_metody_jpk",
        # Podgląd JPK/UPO czyta pliki ZAPISANE NA SERWERZE (ścieżki z wierszy
        # `jpk_v7m_*`/`jpk_v7k_*`); podgląd pliku użytkownika idzie po
        # ODCZYTY_LOKALNE, bo plik czyta maszyna okna.
        "podglad_jpk_kr_pd",
        "podglad_jpk_wygenerowanego",
        "podglad_jpk_v7k_wygenerowanego",
        "podglad_przed_jpk_v7m",
        "podglad_przed_jpk_v7k",
        "skrot_jpk_wygenerowanego",
        "podglad_upo_wysylki",
        # PIT-11 czyta plik XML z `biezace/<rok>/pit11` na serwerze; okno zdalne bez tego odczytu odmawia.
        "plik_pit11",
        # Termin korekty art. 89b idzie z XML faktury zakupu na serwerze; kopia laptopa nie policzyłaby korekty.
        "pobierz_dane_okresu_jpk",
        # Lista zakupów bez MK czyta P_16 z XML zakupów na serwerze, tak jak termin korekty art. 89b.
        "zdania_zakupow_bez_mk_vat",
        "pobierz_dane_kwartalu_v7k",
        # Wezwanie czyta dane faktury z jej XML na serwerze; na kopii podgląd odmawiałby przy każdej fakturze.
        "przygotuj_wezwanie_do_zaplaty",
        # Patrz klienci/zdalne.py: podsumowanie zamknięcia czyta artefakty z dysku serwera.
        "pobierz_podsumowanie_zamkniecia",
        "pobierz_artefakty_miesiaca",
        "zdarzenia_podmiotu_z_id",
        # Nierozstrzygnięta próba wysyłki jest w bazie serwera, a kopia okna może jej jeszcze nie mieć.
        "otwarte_proby_wysylki_jpk",
        # Skrzynka czyta certyfikat KSeF z sekretów serwera, których kopia laptopa nie ma.
        "pobierz_skrzynke_pracy",
        # Odczyty VAT i rozliczeń czytają wpisy 89b oraz XML faktur; na kopii laptopa ich nie ma.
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
        # Potwierdzenie ponowienia czyta numer, środowisko próby i datę P_1 z bazy serwera.
        "podsumowanie_ponowienia",
        # Sytuacje liczą zaległości (XML zakupów i faktur leżą na serwerze) i skrzynkę pracy
        # (certyfikat KSeF w sekretach serwera); kopia laptopa tych plików i sekretów nie ma.
        "pobierz_sytuacje",
        "pobierz_karte_sytuacji",
        "katalog_sytuacji",
    }


def test_podsumowanie_zamkniecia_czyta_serwer():
    """Okno kroku 7 pokazuje `Artefakt.gotowy` z dysku serwera, na którym leżą JPK i eksporty, więc
    `pobierz_podsumowanie_zamkniecia` stoi na ODCZYTY_SERWERA. Na ODCZYTY_LOKALNE sprawdzałby dysk kopii
    laptopa i pokazywał „Niedostępne” przy plikach, które istnieją na serwerze."""
    assert "pobierz_podsumowanie_zamkniecia" in ODCZYTY_SERWERA
    assert "pobierz_podsumowanie_zamkniecia" not in ODCZYTY_LOKALNE


def test_dane_jpk_z_korekta_art_89b_czytaja_serwer():
    """Korekta nabywcy bierze termin z XML faktury zakupu pod ścieżką serwera. Na ODCZYTY_LOKALNE korekta
    znikałaby po cichu, a na ODCZYTY_SERWERA dane JPK są te same co w pliku, który idzie do urzędu."""
    for nazwa in ("pobierz_dane_okresu_jpk", "pobierz_dane_kwartalu_v7k"):
        assert rodzaj_wywolania(nazwa) == "odczyt_serwera"


def test_wezwanie_czyta_xml_na_serwerze():
    """Podgląd wezwania odtwarza fakturę z jej XML pod ścieżką serwera. Na ODCZYTY_LOKALNE odmawiałby na kopii."""
    assert rodzaj_wywolania("przygotuj_wezwanie_do_zaplaty") == "odczyt_serwera"


def test_plik_pit11_czyta_serwer():
    """Plik PIT-11 leży w `biezace/<rok>/pit11` na serwerze, a kopia laptopa tego katalogu nie ma. Na
    ODCZYTY_LOKALNE odczyt szukałby pliku na laptopie i odmawiał w oknie zdalnym za każdym razem."""
    assert rodzaj_wywolania("plik_pit11") == "odczyt_serwera"


def test_skrzynka_pracy_czyta_serwer():
    """Certyfikat KSeF wygasa w sekretach serwera, a kopia laptopa ich nie niesie: skrzynka liczona na kopii
    nie pokazywałaby wygasającego certyfikatu. Dlatego `pobierz_skrzynke_pracy` stoi na ODCZYTY_SERWERA."""
    assert "pobierz_skrzynke_pracy" in ODCZYTY_SERWERA
    assert "pobierz_skrzynke_pracy" not in ODCZYTY_LOKALNE


@pytest.mark.parametrize("funkcja", sorted(UZYCIA))
def test_kazda_funkcja_uzyta_w_oknie_jest_na_dokladnie_jednej_liscie(funkcja):
    if funkcja in ZASTEPOWANE_ZDALNIE:
        assert funkcja not in NA_LISTACH, f"{funkcja}: zastępowana zdalnie, nie może stać na liście"
        return
    wystapien = [
        nazwa
        for nazwa, lista in (
            ("ODCZYTY_LOKALNE", ODCZYTY_LOKALNE),
            ("ODCZYTY_SERWERA", ODCZYTY_SERWERA),
            ("ZAPISY", ZAPISY),
        )
        if funkcja in lista
    ]
    assert len(wystapien) == 1, (
        f"polecenia.{funkcja} (użyte w {sorted(UZYCIA[funkcja])[:3]}) jest na listach: {wystapien}. "
        "Dopisz do jednej z list w klienci/zdalne.py."
    )


def test_odczyty_lokalne_nie_obejmuja_funkcji_mutujacych():
    assert not sorted(ODCZYTY_LOKALNE & MUTUJACE)
    assert not sorted(ODCZYTY_SERWERA & MUTUJACE)


# --- zapisy ------------------------------------------------------------------


def test_klasyfikator_widzi_znane_zapisy():
    assert {"zamknij_rok", "wystaw_fakture", "wystaw_fakture_z_formularza", "zapisz_plik_zeznania_z_bajtow"} <= MUTUJACE
    assert not MUTUJACE & {"pobierz_dane_pulpitu", "pobierz_diagnostyke"}


def test_zapisy_zawieraja_caly_zbior_mutujacy():
    brak = sorted(MUTUJACE - set(ZAPISY) - set(ZASTEPOWANE_ZDALNIE))
    assert not brak, f"funkcje mutujące adaptera bez wpisu w ZAPISY: {brak}"


def test_zapisy_nie_obejmuja_funkcji_niemutujacych():
    assert not sorted(set(ZAPISY) - MUTUJACE)


def test_zapisy_okna_z_inwentarza_sa_zapisami_albo_maja_zastepce():
    # Zapisy z inwentarza okna i dopisane później; wszystkie są zapisami okna i trafiają na listę `ZAPISY`.
    # Zbiór ma wszystkie zapisy okna: 137 z tabeli okna, cztery z kartoteki ubezpieczeń i jeden zbiorczy KSeF.
    assert len(ZAPISY_OKNA) == 142
    assert ZAPISY_OKNA <= MUTUJACE
    assert ZAPISY_OKNA <= set(UZYCIA)
    assert not sorted(ZAPISY_OKNA - set(ZAPISY) - set(ZASTEPOWANE_ZDALNIE))


def _wysylane_bez_potwierdzenia() -> list[str]:
    """Polecenia z `WYMAGAJA_POTWIERDZENIA` wskazane w `gui/**` poza wywołaniem `potwierdzone...`. Argument
    `funkcja=` idzie do pomocnika, który sam owija go w `potwierdzone_w_dialogu` (anulowanie wpisów WEW i call-off)."""
    wynik: list[str] = []
    for plik in sorted((PACKAGE_ROOT / "gui").rglob("*.py")):
        drzewo = _parsuj(plik)
        owiniete: set[int] = set()
        for wezel in ast.walk(drzewo):
            if isinstance(wezel, ast.Call) and isinstance(wezel.func, ast.Name):
                if wezel.func.id in ("potwierdzone_w_dialogu", "potwierdzone"):
                    owiniete |= {id(w) for w in ast.walk(wezel)}
            if isinstance(wezel, ast.keyword) and wezel.arg == "funkcja":
                owiniete |= {id(w) for w in ast.walk(wezel.value)}
        for wezel in ast.walk(drzewo):
            if (
                isinstance(wezel, ast.Attribute)
                and isinstance(wezel.value, ast.Name)
                and wezel.value.id == "polecenia"
                and wezel.attr in zdalne.WYMAGAJA_POTWIERDZENIA
                and id(wezel) not in owiniete
            ):
                wynik.append(f"{plik.name}:{wezel.lineno}:{wezel.attr}")
    return wynik


def test_zapisy_z_potwierdzeniem_sa_owijane_w_dialog():
    """Wątek zdalny odmawia zapisu z `WYMAGAJA_POTWIERDZENIA` bez `potwierdzone`, zanim cokolwiek wyśle. Ekran,
    który wywołuje taki zapis bez owinięcia, zawsze kończy się odmową (tak padał zasiew planu kont)."""
    assert _wysylane_bez_potwierdzenia() == []


def test_ustanie_wylaczenia_jest_zapisem_zdalnym_z_potwierdzeniem():
    # Serwer przyjmuje zapis tylko z listy `ZAPISY`, a z potwierdzeniem tylko z `WYMAGAJA_POTWIERDZENIA`.
    # Brak którejkolwiek oznaczałby odmowę serwera albo zapis bez zgody, więc sprawdzamy obie.
    assert "ustanie_wylaczenia" in ZAPISY
    assert "ustanie_wylaczenia" in zdalne.WYMAGAJA_POTWIERDZENIA
    assert "ustanie_wylaczenia" not in zdalne.ODCZYTY_SERWERA
    assert "ustanie_wylaczenia" not in zdalne.ODCZYTY_LOKALNE


def test_mk_zakupu_z_okna_jest_zapisem_zdalnym():
    # Okno wysyła `uzupelnij_mk_zakupu_vat` przez łącze. Bez wpisu na liście `rodzaj_wywolania` odmawia, więc wiersz
    # sprzed reguły MK nie da się naprawić z laptopa, choć CLI i strona to robią.
    assert rodzaj_wywolania("uzupelnij_mk_zakupu_vat") == "zapis"
    assert "uzupelnij_mk_zakupu_vat" in ZAPISY


def test_dane_srodka_vat_z_okna_sa_zapisem_zdalnym():
    # Okno wysyła `zapisz_dane_srodka_vat` przez łącze. Bez wpisu na liście `rodzaj_wywolania` odmawia,
    # więc korekty z art. 91 nie da się uzupełnić z laptopa, choć CLI i strona to robią.
    assert rodzaj_wywolania("zapisz_dane_srodka_vat") == "zapis"
    assert "zapisz_dane_srodka_vat" in ZAPISY


def test_adapter_z_callable_nie_jest_na_zadnej_liscie_a_ma_zdalny_odpowiednik():
    z_callable = {
        nazwa
        for nazwa, funkcja in _funkcje_adaptera().items()
        if any("Callable" in adnotacja for adnotacja in _parametry(funkcja).values())
    }
    assert z_callable == {"wystaw_fakture", "wystaw_zaliczke_lub_rozliczenie"}
    assert not z_callable & NA_LISTACH
    assert ZASTEPOWANE_ZDALNIE == {
        "wystaw_fakture": "wystaw_fakture_z_formularza",
        "wystaw_zaliczke_lub_rozliczenie": "wystaw_zaliczke_z_formularza",
        "koryguj_fakture": "koryguj_fakture_z_formularza",
        "importuj_csv_wyciagu": "importuj_csv_wyciagu_z_bajtow",
        "importuj_mt940_wyciagu": "importuj_mt940_z_bajtow",
    }
    assert "wystaw_fakture_z_formularza" in ZAPISY
    assert "wystaw_zaliczke_z_formularza" in ZAPISY
    assert "zbuduj_dane" not in _parametry(_funkcje_adaptera()["wystaw_fakture_z_formularza"])


def test_dokladane_na_serwerze_to_dokladnie_klienci_sieciowi_z_sygnatur():
    """Transport (`httpx.Client` albo `KlientSMTP`) zawsze dokłada serwer:
    okno przesyła napisy, liczby i daty, nigdy żywe połączenie."""
    funkcje = _funkcje_adaptera()
    for nazwa, opis in ZAPISY.items():
        klienci = {
            p
            for p, adnotacja in _parametry(funkcje[nazwa]).items()
            if "httpx.Client" in adnotacja or "KlientSMTP" in adnotacja
        }
        assert set(opis.dokladane_na_serwerze) == klienci, f"{nazwa}: {opis.dokladane_na_serwerze} != {klienci}"
    assert ZAPISY["wyslij_fakture_email"].dokladane_na_serwerze == ("klient",)
    assert ZAPISY["wystaw_fakture_z_formularza"].dokladane_na_serwerze == ("http",)
    assert ZAPISY["wykonaj_ksef_pull"].dokladane_na_serwerze == ("client",)
    assert ZAPISY["zrob_kopie_zapasowa"].dokladane_na_serwerze == ()


def test_argumenty_plikowe_zgadzaja_sie_z_sygnaturami():
    funkcje = _funkcje_adaptera()
    for nazwa, opis in ZAPISY.items():
        parametry = _parametry(funkcje[nazwa])
        opisane = {a.parametr for a in opis.pliki}
        assert opisane <= set(parametry), f"{nazwa}: nieznany parametr plikowy {opisane - set(parametry)}"
        sciezki = {p for p, adnotacja in parametry.items() if adnotacja in ("Path", "Path | None")}
        assert sciezki <= opisane, f"{nazwa}: parametr ze ścieżką bez opisu plikowego: {sorted(sciezki - opisane)}"
        for plik in opis.pliki:
            if plik.rodzaj in BAJTOWE:
                assert plik.zastepca in ZAPISY, f"{nazwa}: zastępca {plik.zastepca} spoza ZAPISY"
                assert "bytes" in _parametry(funkcje[plik.zastepca]).values(), f"{plik.zastepca} nie bierze bajtów"
            else:
                assert plik.zastepca is None


def test_argumenty_plikowe_golden():
    assert [(a.parametr, a.rodzaj, a.zastepca) for a in ZAPISY["zarejestruj_zalacznik_roczny"].pliki] == [
        ("sciezka", BAJTY_ZASTEPUJA_WYWOLANIE, "zarejestruj_zalacznik_roczny_z_bajtow")
    ]
    # PIT-4R: plik składa płatnik na laptopie, więc idzie bajtami; zastępca jest w ZAPISY.
    assert [(a.parametr, a.rodzaj, a.zastepca) for a in ZAPISY["odnotuj_pit4r"].pliki] == [
        ("plik", BAJTY_ZASTEPUJA_WYWOLANIE, "odnotuj_pit4r_z_bajtow")
    ]
    assert "odnotuj_pit4r_z_bajtow" in ZAPISY
    # Potwierdzenie przelewu składek płatnika: plik idzie bajtami, zastępca jest w ZAPISY.
    assert [(a.parametr, a.rodzaj, a.zastepca) for a in ZAPISY["zaplac_skladki_platnika"].pliki] == [
        ("plik", BAJTY_ZASTEPUJA_WYWOLANIE, "zaplac_skladki_platnika_z_bajtow")
    ]
    assert "zaplac_skladki_platnika_z_bajtow" in ZAPISY
    for nazwa in (
        "wyslij_zeznanie_testowo_edeklaracje",
        "sprawdz_status_zeznania_testowo_edeklaracje",
        "wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji",
    ):
        assert [(a.parametr, a.rodzaj, a.zastepca) for a in ZAPISY[nazwa].pliki] == [
            ("sciezka_xml", BAJTY_PRZEZ_ZAPIS, "zapisz_plik_zeznania_z_bajtow")
        ]
    assert [(a.parametr, a.rodzaj) for a in ZAPISY["testuj_odtworzenie_kopii"].pliki] == [
        ("katalog_probny", WYBIERA_SERWER)
    ]
    assert [(a.parametr, a.rodzaj) for a in ZAPISY["wyslij_kopie_do_celow"].pliki] == [("zrzut", SCIEZKA_SERWERA)]


def test_dane_poufne_to_parametry_adaptera_i_tylko_kwota_przychodu():
    funkcje = _funkcje_adaptera()
    poufne = {n: o.poufne for n, o in ZAPISY.items() if o.poufne}
    assert poufne == {"wyslij_zeznanie_testowo_edeklaracje": ("kwota_przychodu",)}
    for nazwa, parametry in poufne.items():
        assert set(parametry) <= set(_parametry(funkcje[nazwa]))


def test_odnotowanie_dra_kedu_ma_swoje_wywolanie_w_cli():
    """Adapter z okna `odnotuj_zlozenie_dra_kedu` odpowiada poleceniu
    `zlozenia dodaj --kanal zus_dra --rodzaj "ZUS DRA" --plik-zlozony …`;
    ręczny wpis `zlozenia dodaj` nie niesie skrótu `oczekiwany_sha256`, którym adapter broni się
    przed podmianą pliku. Skrót niesie dopiero `zus dra-rca-kedu-zlozenie --sha256` (ta sama
    reguła co w oknie). Sprawdzane jest tylko ciało `_polecenie_zlozenia_dodaj`, nie cały plik."""
    from eliczydlo.uslugi import zus

    assert zus.KANAL_ZLOZENIA == "zus_dra"
    assert zus.RODZAJ_ZLOZENIA == "ZUS DRA"
    zrodlo = (PACKAGE_ROOT / "__main__.py").read_bytes().decode("utf-8")
    assert '"--plik-zlozony"' in zrodlo
    drzewo = ast.parse(zrodlo)
    handler = next(
        w for w in ast.walk(drzewo) if isinstance(w, ast.FunctionDef) and w.name == "_polecenie_zlozenia_dodaj"
    )
    assert "oczekiwany_sha256" not in ast.unparse(handler)
    assert "odnotuj_zlozenie_dra_kedu" in ZAPISY
    assert "oczekiwany_sha256" in _parametry(_funkcje_adaptera()["odnotuj_zlozenie_dra_kedu"])


# --- odmowa i rodzaj wywołania -----------------------------------------------


@pytest.mark.parametrize(
    ("nazwa", "oczekiwany"),
    [
        ("pobierz_dane_pulpitu", "odczyt_serwera"),
        ("pobierz_dane_pulpitu_z_kopii", "odczyt_lokalny"),
        ("pobierz_zalegle_terminy", "odczyt_lokalny"),
        ("wydruk_kontrolny_dra_kedu", "odczyt_lokalny"),
        ("rozrachunki_i_zapisy", "odczyt_lokalny"),
        ("pobierz_stan_kopii", "odczyt_serwera"),
        ("dane_zgloszenia_osoby_stan", "odczyt_lokalny"),
        ("pobierz_dane_firmy", "odczyt_serwera"),
        ("zamknij_rok", "zapis"),
        ("wystaw_fakture_z_formularza", "zapis"),
    ],
)
def test_rodzaj_wywolania(nazwa, oczekiwany):
    assert rodzaj_wywolania(nazwa) == oczekiwany


def test_funkcja_spoza_list_to_odmowa():
    with pytest.raises(OknoError, match="nie jest na żadnej liście"):
        rodzaj_wywolania("usun_cala_baze")
    with pytest.raises(OknoError, match="nie jest na żadnej liście"):
        rodzaj_wywolania("pobierz_stan_kopii_lokalny")
    with pytest.raises(OknoError, match="nie jest na żadnej liście"):
        rodzaj_wywolania("")


def test_adapter_z_callable_to_odmowa_ze_wskazaniem_odpowiednika():
    with pytest.raises(OknoError, match="wystaw_fakture_z_formularza"):
        rodzaj_wywolania("wystaw_fakture")


def test_wyciag_z_dysku_laptopa_przez_lacze_wskazuje_zastepce_z_bajtami():
    with pytest.raises(OknoError, match="importuj_mt940_z_bajtow"):
        rodzaj_wywolania("importuj_mt940_wyciagu")
    with pytest.raises(OknoError, match="importuj_csv_wyciagu_z_bajtow"):
        rodzaj_wywolania("importuj_csv_wyciagu")


def test_listy_sa_niezmienne():
    assert isinstance(ODCZYTY_LOKALNE, frozenset)
    assert isinstance(ODCZYTY_SERWERA, frozenset)
    with pytest.raises(TypeError):
        ZAPISY["zamknij_rok"] = zdalne.OpisZapisu()  # type: ignore[index]
    with pytest.raises(TypeError):
        ZASTEPOWANE_ZDALNIE["x"] = "y"  # type: ignore[index]


def test_modul_zdalne_nie_importuje_programu():
    drzewo = ast.parse(Path(zdalne.__file__).read_text(encoding="utf-8"))
    importy = [
        n.module or ""
        for n in ast.walk(drzewo)
        if isinstance(n, ast.ImportFrom)
    ] + [a.name for n in ast.walk(drzewo) if isinstance(n, ast.Import) for a in n.names]
    # wyjątkiem tylko liść `eliczydlo.bledy` (odmowa `okno.adapter_poza_listami`)
    assert not [i for i in importy if i.startswith("eliczydlo") and i != "eliczydlo.bledy"]


def test_skrzynka_bez_sieci_ma_wariant_z_kopii():
    """Bez połączenia okno liczy skrzynkę z kopii bez certyfikatu KSeF (ODCZYTY_LOKALNE). Wariant z serwerem
    zostaje na ODCZYTY_SERWERA, bo tam jest certyfikat. Oba mają ten sam kształt argumentów."""
    assert "pobierz_skrzynke_pracy_z_kopii" in ODCZYTY_LOKALNE
    assert "pobierz_skrzynke_pracy_z_kopii" not in ODCZYTY_SERWERA
    assert rodzaj_wywolania("pobierz_skrzynke_pracy_z_kopii") == "odczyt_lokalny"
    assert rodzaj_wywolania("pobierz_skrzynke_pracy") == "odczyt_serwera"


def test_pulpit_bez_sieci_ma_wariant_z_kopii():
    """Pulpit z serwerem zostaje na ODCZYTY_SERWERA, a bez połączenia okno woła wariant z kopii (ODCZYTY_LOKALNE).
    Zaległe terminy czytają tylko szablony i plany z bazy, więc są lokalne i nie potrzebują serwera."""
    assert "pobierz_dane_pulpitu" in ODCZYTY_SERWERA
    assert "pobierz_dane_pulpitu" not in ODCZYTY_LOKALNE
    assert "pobierz_dane_pulpitu_z_kopii" in ODCZYTY_LOKALNE
    assert rodzaj_wywolania("pobierz_dane_pulpitu_z_kopii") == "odczyt_lokalny"
    assert "pobierz_zalegle_terminy" in ODCZYTY_LOKALNE
    assert "pobierz_zalegle_terminy" not in ODCZYTY_SERWERA


def test_sumy_spisu_czyta_sie_z_kopii():
    """Podgląd spisu liczy wartość i VAT z samych wierszy spisu (bez bazy i bez serwera), więc działa na kopii
    bez połączenia: okno i strona mają go w ODCZYTY_LOKALNE, a nie w odmowie."""
    assert "sumy_spisu_zakonczenia" in ODCZYTY_LOKALNE
    assert rodzaj_wywolania("sumy_spisu_zakonczenia") == "odczyt_lokalny"


# --- klasyfikator: tryb "x" i prywatny pomocnik ------------------------------


@pytest.mark.parametrize("tryb", ["x", "xb"])
def test_klasyfikator_widzi_zapis_w_trybie_wylacznego_tworzenia(tryb):
    """`open("xb")` tworzy plik i nigdy go nie nadpisuje, ale to nadal zapis (`polecenia.py`, `_zapisz_kopie_wyciagu`)."""
    funkcja = ast.parse(f'def zapisz(p, t):\n    with p.open("{tryb}") as plik:\n        plik.write(t)\n').body[0]
    assert _otwiera_do_zapisu(funkcja)


def test_adapter_mutuje_przez_prywatny_pomocnik_piszacy_plik(tmp_path, monkeypatch):
    """Adapter sam nie pisze, tylko woła prywatny pomocnik `_zapisz`, który otwiera plik do zapisu.
    Klasyfikator liczy taki adapter jako mutujący; odczyt bez zapisu w pomocniku zostaje poza zbiorem."""
    polecenia = tmp_path / "polecenia.py"
    polecenia.write_text(
        "def _zapisz(sciezka, tresc):\n"
        "    with sciezka.open('wb') as plik:\n"
        "        plik.write(tresc)\n"
        "\n\n"
        "def zapisz_wyciag(sciezka, tresc):\n"
        "    _zapisz(sciezka, tresc)\n"
        "\n\n"
        "def czytaj_wyciag(sciezka):\n"
        "    return sciezka.read_bytes()\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(klasyfikator_mutujacych, "POLECENIA", polecenia)

    wynik = funkcje_mutujace_adaptera()

    assert "zapisz_wyciag" in wynik
    assert "czytaj_wyciag" not in wynik


# --- klasyfikator: węzeł osiągalny płyciej po wcześniejszym sprawdzeniu głębiej ------------------


def _klasyfikuj_syntetyczny(monkeypatch, zrodlo: str) -> bool:
    drzewo = ast.parse(zrodlo)
    funkcje = {n.name: n for n in drzewo.body if isinstance(n, ast.FunctionDef)}
    monkeypatch.setattr(klasyfikator_mutujacych, "_parsuj", lambda sciezka: drzewo)
    monkeypatch.setattr(klasyfikator_mutujacych, "_funkcje_modulu", lambda modul: funkcje)
    return klasyfikator_mutujacych._mutuje("eliczydlo.syntetyczny", "s", {("eliczydlo.syntetyczny", "zapisz")})


def test_klasyfikator_przeglada_wezel_ponownie_gdy_osiagalny_plyciej(monkeypatch):
    # s woła a (głębokość 1), a woła h na głębokości 2, gdzie nie schodzi do zapisz. Potem s woła h
    # bezpośrednio (głębokość 1) i ma zejść do zapisz (głębokość 2). Ręcznie: s -> h -> zapisz to dwa
    # kroki, więc s mutuje. Bez poprawki h jest zapamiętany z głębokości 2 i zwraca False.
    zrodlo = (
        "def s():\n    a()\n    h()\n"
        "def a():\n    h()\n"
        "def h():\n    zapisz()\n"
        "def zapisz():\n    pass\n"
    )
    assert _klasyfikuj_syntetyczny(monkeypatch, zrodlo) is True
    # Kontrola: s -> a -> h -> zapisz ma trzy kroki, czyli poza limitem głębokości, więc nadal False.
    zrodlo_poza_limitem = (
        "def s():\n    a()\n"
        "def a():\n    h()\n"
        "def h():\n    zapisz()\n"
        "def zapisz():\n    pass\n"
    )
    assert _klasyfikuj_syntetyczny(monkeypatch, zrodlo_poza_limitem) is False


def test_do_zaplaty_czyta_serwer_bo_komunikat_mpp_bierze_p18a_z_xml():
    """Komunikat MPP i tytuł przelewu zależą od P_18A i numeru KSeF z XML faktury zakupu, które leżą na serwerze.
    Kopia laptopa tych plików nie ma, więc lista na kopii pokazałaby zapłatę bez komunikatu. Dziś to odczyt lokalny."""
    assert rodzaj_wywolania("pobierz_do_zaplaty") == "odczyt_serwera"
    assert "pobierz_do_zaplaty" in ODCZYTY_SERWERA
    assert "pobierz_do_zaplaty" not in ODCZYTY_LOKALNE
