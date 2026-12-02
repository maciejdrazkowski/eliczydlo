"""Centrum / Backup na stronie: czynności lokalne (kopia z listą usuniętych
przez retencję, integralność, próbne odtworzenie z pisemnym potwierdzeniem)
oraz zlecanie wysyłek do kolejki (strona nie wykonuje sieci ani rclone).

MUTACJA-DOWOD: w `trasy/centrum_backup.py::wyslij_kopie`
zamiana `str(sciezka)` w parametrach zadania na `zrzut` (surowe pole
formularza) → czerwony `test_wysylka_sklada_sciezke_z_listy_kopii_a_nie_z_formularza`;
usunięcie `potwierdz(potwierdzenie, FRAZA_WYSYLKA)` → czerwony
`test_wysylka_bez_potwierdzenia_nie_zleca_zadania`. Po cofnięciu zielono."""

from __future__ import annotations

import json

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, tekst_widoczny, wiersze

URL = "/centrum/backup"
KOLEJKA = "SELECT token_operacji, rodzaj, parametry, stan FROM kolejka_zadan ORDER BY id"


def _post(klient, csrf, akcja, token=TOKEN, **pola):
    return klient.post(f"{URL}/{akcja}", data={"csrf": csrf, "token_operacji": token, **pola})


def _kopia(klient, csrf, token=TOKEN):
    odp = _post(klient, csrf, "kopia", token)
    assert odp.status_code == 200 and "Utworzono kopię" in odp.text, odp.text
    return odp


def _nazwy_zrzutow(ustawienia) -> list[str]:
    katalog = ustawienia.cfg.katalog_glowny / "dane" / "backup"
    return sorted(p.name for p in katalog.iterdir() if p.is_file()) if katalog.is_dir() else []


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_widok_bez_kopii_pokazuje_pusty_stan_i_nie_uruchamia_rclone(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    strona = klient.get(URL)
    assert strona.status_code == 200
    tekst = tekst_widoczny(strona.text)
    assert "Brak kopii lokalnych." in tekst
    assert "Ostatnie udane próbne odtworzenie nigdy" in tekst
    assert "nie podaje jej jako werdyktu" in tekst
    for fraza in ("WYSLIJ KOPIE", "WYSLIJ PLIKI", "SPRAWDZ ODTWORZENIE"):
        assert (fraza in tekst) is (fraza != "WYSLIJ KOPIE")  # wysyłka kopii dopiero gdy jest kopia


@pokrywa_mutacje("zrob_kopie_zapasowa")
def test_kopia_tworzy_plik_wpis_dziennika_i_jeden_skutek_na_token(klient, konto, csrf_sesji, ustawienia):
    assert _nazwy_zrzutow(ustawienia) == []
    odp = _kopia(klient, csrf_sesji)
    nazwy = _nazwy_zrzutow(ustawienia)
    assert len(nazwy) == 1 and nazwy[0] in odp.text
    assert liczba_dziennika(ustawienia, "backup_zrzut") == 1
    powtorka = _post(klient, csrf_sesji, "kopia")
    assert "nie została wykonana drugi raz" in powtorka.text
    assert _nazwy_zrzutow(ustawienia) == nazwy and liczba_dziennika(ustawienia, "backup_zrzut") == 1
    strona = klient.get(URL)
    assert nazwy[0] in strona.text and 'value="' + nazwy[0] + '"' in strona.text


@pokrywa_mutacje("sprawdz_integralnosc_bazy")
def test_integralnosc_zwraca_wynik_pragmy_i_slad(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "integralnosc")
    assert "Wynik PRAGMA integrity_check: ok" in odp.text
    n = [r[0] for r in wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'backup_sprawdz_integralnosc'")]
    assert n[0] >= 1


@pokrywa_mutacje("testuj_odtworzenie_kopii")
def test_odtworzenie_wymaga_frazy_i_zostawia_slad_w_dzienniku(klient, konto, csrf_sesji, ustawienia):
    zle = _post(klient, csrf_sesji, "odtworzenie", potwierdzenie="tak")
    assert "komunikat-blad" in zle.text and "SPRAWDZ ODTWORZENIE" in zle.text
    probne = ustawienia.cfg.katalog_glowny / "dane" / "probne-odtworzenie"
    assert not probne.exists()
    odp = _post(klient, csrf_sesji, "odtworzenie", token=TOKEN + "2", potwierdzenie="SPRAWDZ ODTWORZENIE")
    assert "Próbne odtworzenie UDANE" in odp.text, odp.text
    assert probne.is_dir() and any(probne.iterdir())
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'backup_testuj_odtworzenie'")[0][0] >= 1
    assert "nigdy" not in tekst_widoczny(klient.get(URL).text).split("Ostatnie udane próbne odtworzenie")[1][:12]


def test_wysylka_bez_potwierdzenia_nie_zleca_zadania(klient, konto, csrf_sesji, ustawienia):
    _kopia(klient, csrf_sesji)
    nazwa = _nazwy_zrzutow(ustawienia)[0]
    odp = _post(klient, csrf_sesji, "wyslij", token=TOKEN + "w", zrzut=nazwa, potwierdzenie="tak")
    assert "WYSLIJ KOPIE" in odp.text and "komunikat" not in odp.text.replace("zadanie", "")
    plik = _post(klient, csrf_sesji, "pliki", token=TOKEN + "p", potwierdzenie="")
    assert "WYSLIJ PLIKI" in plik.text
    assert wiersze(ustawienia, KOLEJKA) == []


@pokrywa_mutacje("wyslij_kopie_do_celow")
def test_wysylka_sklada_sciezke_z_listy_kopii_a_nie_z_formularza(klient, konto, csrf_sesji, ustawienia):
    _kopia(klient, csrf_sesji)
    nazwa = _nazwy_zrzutow(ustawienia)[0]
    odp = _post(klient, csrf_sesji, "wyslij", token=TOKEN + "w", zrzut=nazwa, potwierdzenie="WYSLIJ KOPIE", sciezka="/etc/passwd")
    assert odp.status_code == 200 and "backup_wyslij" in odp.text
    zadania = wiersze(ustawienia, KOLEJKA)
    assert len(zadania) == 1 and zadania[0][1] == "backup_wyslij" and zadania[0][3] == "oczekuje"
    sciezka = json.loads(zadania[0][2])["zrzut"].replace("\\", "/")
    assert sciezka.endswith("/dane/backup/" + nazwa) and "passwd" not in sciezka
    #: ten sam token = to samo zadanie, bez drugiego wiersza.
    _post(klient, csrf_sesji, "wyslij", token=TOKEN + "w", zrzut=nazwa, potwierdzenie="WYSLIJ KOPIE")
    assert len(wiersze(ustawienia, KOLEJKA)) == 1


@pytest.mark.parametrize("zrzut", ["../eliczydlo.db", "/etc/passwd", "nie-ma-takiej.db", ""])
def test_wysylka_zrzutu_spoza_listy_jest_odmowiona(klient, konto, csrf_sesji, ustawienia, zrzut):
    _kopia(klient, csrf_sesji)
    odp = _post(klient, csrf_sesji, "wyslij", token=TOKEN + "x", zrzut=zrzut, potwierdzenie="WYSLIJ KOPIE")
    assert "wśród kopii lokalnych" in odp.text
    assert wiersze(ustawienia, KOLEJKA) == []


@pokrywa_mutacje("wyslij_pliki_do_celow")
def test_wysylka_plikow_zleca_zadanie_bez_parametrow(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "pliki", potwierdzenie="WYSLIJ PLIKI", sciezka="/etc", rclone_exe="x")
    assert odp.status_code == 200 and "backup_pliki" in odp.text
    zadania = wiersze(ustawienia, KOLEJKA)
    assert [(z[1], json.loads(z[2])) for z in zadania] == [("backup_pliki", {})]
    # Strona nie wysyła nic sama: zadanie czeka na workera.
    assert zadania[0][3] == "oczekuje"


def test_strona_nie_zna_stanu_szyfrowania_wiec_nie_pokazuje_gotowosci(ustawienia, baza_ksiegowa):
    stan = polecenia.pobierz_stan_kopii_lokalny(
        ustawienia.cfg, baza_ksiegowa, kontekst=sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")
    )
    assert stan.powod_blokady_wysylki == ""
